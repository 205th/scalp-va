# -*- coding: utf-8 -*-
"""Strategy 5 — spike and revert: illiquid perps with frequent sharp 2–10% wicks that come back.
A pair is judged by history statistics; the tail risk is limited only by position size."""
import asyncio, time
from . import common
from .common import median, percentile

ID='s5'; TITLE='5 · Прострелы'; SHORT='5 · Прострелы'
DESC='Резкий вылет 2–10% от предыдущего закрытия и откат. Лимитка на ~85% типичной глубины, тейк на откате, выход по времени.'
PARAMS=[('days','История, дней',30,3,90,True),('tf','Свечи, мин (5/15/30/60)',15,5,60,True),('depth_lo','Глубина от, %',2.,.3,50,False),
        ('depth_hi','Глубина до, %',10.,1,90,False),('retrace','Откат, % глубины',50.,10,100,False),('revert_h','Ждать отката, ч',2.,.25,24,False),
        ('min_rate','Прострелов на 4 ч от',1.,.01,50,False),('min_revert','Откатов от, %',70.,0,100,False),('entry','Лимитка, % типичной глубины',85.,30,100,False),
        ('risk','Риск на сделку, $',50.,1,1e6,False),('vol_hi','Объём до, $/сутки',5e6,1,1e12,False),('refresh','Пересчёт, мин',60,5,1440,True)]
COLUMNS=[('exchange','Биржа',100,'w',None),('symbol','Контракт',160,'w',None),('rate','На 4 ч',70,'e','{:.2f}'),
         ('count','Всего',60,'e','{:d}'),('depth','Глубина мед. %',110,'e','{:.2f}'),('revert','Откат %',80,'e','{:.0f}'),
         ('entry_pct','Лимитка %',90,'e','{:.2f}'),('fill','Исполнится %',100,'e','{:.0f}'),('edge','Ожид. на сделку %',130,'e','{:+.2f}'),
         ('size','Позиция до $',100,'e','{:,.0f}'),('status','Причина / статус',280,'w',None)]
SORT='rate'; CHART='candles'
CSV=common.Journal('signals_s5_spikes.csv',['exchange','symbol','rate','count','depth','revert','entry_pct','fill','edge','size'])
TF={5:'5m',15:'15m',30:'30m',60:'1h'}

# ---------------------------------------------------------------- pure analysis --
def find_spikes(rows,cfg):
    """Spike on bar i: high (low) deviates from the previous close by depth_lo..depth_hi %.
    Reverted if within revert_h a close comes back by `retrace`% of the depth."""
    tf=(rows[1][0]-rows[0][0]) if len(rows)>1 else 60000
    horizon=max(1,int(cfg['revert_h']*3600000/tf)); out=[]
    lo_d,hi_d=cfg['depth_lo']/100,cfg['depth_hi']/100; back=cfg['retrace']/100
    for i in range(1,len(rows)):
        ref=rows[i-1][4]; t,o,h,l,c,v=rows[i]
        if ref<=0: continue
        for side,ext in ((1,h),(-1,l)):
            d=side*(ext-ref)/ref
            if not lo_d<=d<=hi_d: continue
            target=ext-side*back*(ext-ref)          # price that counts as a revert
            window=rows[i:i+horizon+1]
            reverted=any(side*(r[4]-target)<=0 for r in window)
            end=window[-1][4]                         # forced exit at the time limit
            end_dev=side*(end-ref)/ref*100            # where price stands at the time limit, % from ref
            out.append(dict(t=t,side=side,depth=d*100,ref=ref,ext=ext,reverted=reverted,end_dev=end_dev,
                            done=len(window)>horizon))
    return out

def spike_metrics(rows,cfg,maker):
    if len(rows)<100: return None
    sp=[s for s in find_spikes(rows,cfg) if s['done']]
    days=(rows[-1][0]-rows[0][0])/86400000
    if not sp or days<=0: return dict(count=0,rate=0.,depth=0.,revert=0.,entry_pct=0.,fill=0.,edge=0.,size=0.,days=days,spikes=[])
    depths=[s['depth'] for s in sp]; typ=median(depths); entry=typ*cfg['entry']/100
    filled=[s for s in sp if s['depth']>=entry]
    rev=sum(s['reverted'] for s in sp)/len(sp)*100
    # Per filled trade, in % of the pre-spike price: sell (buy) at `entry` against the spike;
    # take profit at the revert target = depth*(1-retrace); otherwise exit at the time limit.
    back=cfg['retrace']/100; gains=[]
    for s in filled:
        gains.append(entry-s['depth']*(1-back) if s['reverted'] else entry-s['end_dev'])
    edge=(sum(gains)/len(gains)-2*maker*100) if gains else 0.
    losses=[s['end_dev']-entry for s in filled if not s['reverted'] and s['end_dev']>entry]
    worst=percentile(losses,.9) if losses else entry   # no history of losses: assume a loss of one entry depth
    size=cfg['risk']/(worst/100) if worst>0 else 0.
    return dict(count=len(sp),rate=len(sp)/(days*6),depth=typ,revert=rev,entry_pct=entry,fill=len(filled)/len(sp)*100,
                edge=edge,size=size,days=days,spikes=sp)

# ---------------------------------------------------------------- scanner --
async def run(hub,cfg):
    from .engine import per_exchange
    tf=TF.get(int(cfg['tf']),'15m')
    hub.notes[ID]=f'Отбор неликвидных контрактов → свечи {tf} за {cfg["days"]} дн., статистика прострелов. Первый проход долгий.'
    cache={}
    async def scan(name):
        ex=hub.ex[name]; markets=hub.perps[name]
        if not ex.has.get('fetchOHLCV'): hub.progress[ID][name]='нет API свечей'; return
        while not hub.stop.is_set():
            try: tk=await common.tickers(ex,list(markets) if name=='Hyperliquid' else None)
            except Exception as e: hub.progress[ID][name]='тикеры: '+str(e)[:80]; await common.sleep_unless(hub.stop,60); continue
            pool=sorted(((s,common.quote_volume(tk.get(s,{}),m)) for s,m in markets.items()),key=lambda x:x[1] or 0)
            pool=[(s,v) for s,v in pool if v is not None and v<=cfg['vol_hi']]; done=0
            for s,v in pool:
                if hub.stop.is_set(): return
                key=(name,s); done+=1
                if time.time()-cache.get(key,0)<cfg['refresh']*60: continue
                try:
                    rows=await asyncio.wait_for(common.history(ex,s,tf,common.now_ms()-cfg['days']*86400000,max_calls=60),180)
                    cache[key]=time.time(); evaluate(name,ex,markets[s],rows)
                except asyncio.CancelledError: raise
                except Exception as e:
                    if common.is_rate_limit(e): await asyncio.sleep(15)
                hub.progress[ID][name]=f'проверено {done}/{len(pool)}, кандидатов {sum(1 for k in hub.rows[ID] if k[0]==name)}'
            await common.sleep_unless(hub.stop,60)
    def evaluate(name,ex,m,rows):
        key=(name,m['symbol']); maker=common.fee(ex,m,'maker'); g=spike_metrics(rows,cfg,maker)
        if g is None or g['count']==0 or g['rate']<cfg['min_rate']*.3: hub.drop(ID,key); CSV.signal(key,{},False); return
        reasons=[]
        if g['rate']<cfg['min_rate']: reasons.append('редко')
        if g['revert']<cfg['min_revert']: reasons.append(f'откатов {g["revert"]:.0f}%'+(' — пара не подходит' if g['revert']<50 else ''))
        if not cfg['depth_lo']<=g['depth']<=cfg['depth_hi']: reasons.append('глубина вне диапазона')
        if 4*maker*100>g['entry_pct']: reasons.append('комиссия съедает')
        if g['edge']<=0: reasons.append('ожидание ≤ 0')
        if g['days']<cfg['days']*.9: reasons.append(f'история {g["days"]:.0f} дн.')
        ok=not reasons
        spikes=g.pop('spikes')
        row=dict(exchange=name,symbol=m['symbol'],ok=ok,status='Кандидат: лимитки на прострел' if ok else '; '.join(reasons),**g)
        tail=tuple(rows[-300:]); t0=tail[0][0] if tail else 0
        marks=tuple((s['t'],s['ext'],'green' if s['reverted'] else 'red') for s in spikes if s['t']>=t0)
        hub.put(ID,key,row,dict(kind='candles',tf=rows[1][0]-rows[0][0] if len(rows)>1 else 900000,rows=tail,zone=None,bands=(),dots=(),marks=marks,
                                title=f'{name} · {m["symbol"]}',sub=f'последние {len(tail)} свечей · ▲▼ прострелы: зелёные — откатились, красные — нет'))
        if CSV.signal(key,row,ok): hub.note(f'S5 {name} {m["symbol"]}: {g["rate"]:.1f} прострела/4ч, откат {g["revert"]:.0f}%')
    await per_exchange(hub,ID,scan)
