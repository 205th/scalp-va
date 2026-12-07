# -*- coding: utf-8 -*-
"""Strategy 4 — grid in a long flat: illiquid perps that stayed between two levels for 30+ days
with enough amplitude inside to pay the fees."""
import asyncio, time
from . import common
from .common import percentile, width

ID='s4'; TITLE='4 · Сетка во флэте'; SHORT='4 · Сетка'
DESC='Цена ≥ 30 дней в коридоре без пробоя, колебания внутри ≥ 3–5%. Границы — по перцентилям, чтобы шпильки не сдвигали их.'
PARAMS=[('days','История, дней',30,7,120,True),('min_width','Ширина коридора от, %',3.,.5,100,False),('max_width','Ширина до, %',30.,1,300,False),
        ('trim','Отсечь шпильки, %',2.,0,20,False),('breakout','Пробой, %',5.,.5,50,False),('hold','Удержание пробоя, ч',3,1,72,True),('min_swings','Проходов низ↔верх от',8,1,500,True),
        ('vol_hi','Объём до, $/сутки',2e6,1,1e12,False),('vol_lo','Объём от, $/сутки',5000.,0,1e12,False),('refresh','Пересчёт, мин',60,5,1440,True)]
COLUMNS=[('exchange','Биржа',100,'w',None),('symbol','Контракт',160,'w',None),('width','Коридор %',90,'e','{:.2f}'),
         ('amp','Амплитуда/сут %',120,'e','{:.2f}'),('swings','Проходов',80,'e','{:d}'),('days','Дней',60,'e','{:.0f}'),
         ('pos','Цена в коридоре %',130,'e','{:.0f}'),('step','Шаг сетки %',100,'e','{:.2f}'),('levels','Уровней',70,'e','{:d}'),
         ('vol','Объём $/сут',110,'e','{:,.0f}'),('status','Причина / статус',290,'w',None)]
SORT='swings'; CHART='candles'
CSV=common.Journal('signals_s4_grid.csv',['exchange','symbol','width','amp','swings','days','pos','step','levels','vol','low','high'])

# ---------------------------------------------------------------- pure analysis --
def grid_metrics(rows,cfg,maker):
    """rows: hourly (t,o,h,l,c,v). Range from trimmed percentiles of lows/highs; swings = full
    low-third <-> high-third traversals; breakouts = closes beyond the band by `breakout`%."""
    if len(rows)<48: return None
    p=cfg['trim']/100
    lo=percentile([r[3] for r in rows],p); hi=percentile([r[2] for r in rows],1-p)
    if not 0<lo<hi: return None
    w=width(lo,hi); b=cfg['breakout']/100
    out=[r[4]>hi*(1+b) or r[4]<lo*(1-b) for r in rows]
    broke=0; run=0                              # breakouts = runs of >= hold consecutive hours outside
    for o in out:
        run=run+1 if o else 0
        broke+=int(run==int(cfg['hold']))
    third=(hi-lo)/3; zone=0; swings=0
    for r in rows:
        z=-1 if r[4]<=lo+third else 1 if r[4]>=hi-third else 0
        if z and z!=zone:
            swings+=int(zone!=0); zone=z
    days={}
    for r in rows:
        d=r[0]//86400000; h,l=days.get(d,(0,float('inf'))); days[d]=(max(h,r[2]),min(l,r[3]))
    amp=percentile([(h/l-1)*100 for h,l in days.values() if l>0],.5)
    last=rows[-1][4]; pos=(last-lo)/(hi-lo)*100
    # step >= 2x round-trip maker fee (TT), and ~1/4 of the daily swing so the grid fills several times a day
    step=max(4*maker*100,amp/4,.1)
    levels=int(w/step) if step>0 else 0
    run=0
    for o in reversed(out):
        if not o: break
        run+=1
    now_out=run>=int(cfg['hold'])
    return dict(low=lo,high=hi,width=w,amp=amp,swings=swings,broke=broke,days=(rows[-1][0]-rows[0][0])/86400000,
                pos=pos,step=step,levels=levels,now_out=now_out)

# ---------------------------------------------------------------- scanner --
async def run(hub,cfg):
    from .engine import per_exchange
    hub.notes[ID]=f'Отбор неликвидных контрактов по суточному объёму → часовые свечи за {cfg["days"]} дн. Первый проход долгий.'
    cache={}
    async def scan(name):
        ex=hub.ex[name]; markets=hub.perps[name]
        if not ex.has.get('fetchOHLCV'): hub.progress[ID][name]='нет API свечей'; return
        while not hub.stop.is_set():
            try: tk=await common.tickers(ex,list(markets) if name=='Hyperliquid' else None)
            except Exception as e: hub.progress[ID][name]='тикеры: '+str(e)[:80]; await common.sleep_unless(hub.stop,60); continue
            pool=[]
            for s,m in markets.items():
                v=common.quote_volume(tk.get(s,{}),m)
                if v is not None and cfg['vol_lo']<=v<=cfg['vol_hi']: pool.append((s,v))
            pool.sort(key=lambda x:x[1]); done=0
            for s,v in pool:
                if hub.stop.is_set(): return
                key=(name,s); done+=1
                if time.time()-cache.get(key,0)<cfg['refresh']*60: continue
                try:
                    rows=await asyncio.wait_for(common.history(ex,s,'1h',common.now_ms()-cfg['days']*86400000),120)
                    cache[key]=time.time(); evaluate(name,ex,markets[s],rows,v)
                except asyncio.CancelledError: raise
                except Exception as e:
                    if common.is_rate_limit(e): await asyncio.sleep(15)
                hub.progress[ID][name]=f'проверено {done}/{len(pool)} (неликвидных из {len(markets)}), кандидатов {sum(1 for k in hub.rows[ID] if k[0]==name)}'
            await common.sleep_unless(hub.stop,60)
    def evaluate(name,ex,m,rows,vol):
        key=(name,m['symbol']); g=grid_metrics(rows,cfg,common.fee(ex,m,'maker'))
        if (g is None or g['width']<cfg['min_width']*.5 or g['width']>cfg['max_width']*1.5 or g['swings']<cfg['min_swings']/2):
            hub.drop(ID,key); CSV.signal(key,{},False); return   # show near misses only, not every illiquid contract
        reasons=[]
        if g['days']<cfg['days']*.9: reasons.append(f'история {g["days"]:.0f} дн.')
        if not cfg['min_width']<=g['width']<=cfg['max_width']: reasons.append('ширина вне диапазона')
        if g['broke']: reasons.append(f'пробоев: {g["broke"]}')
        if g['now_out']: reasons.append('пробой сейчас — снять сетку')
        if g['swings']<cfg['min_swings']: reasons.append('мало проходов')
        if g['levels']<2: reasons.append('шаг сетки не помещается')
        ok=not reasons
        row=dict(exchange=name,symbol=m['symbol'],vol=vol,ok=ok,status='Кандидат на сетку' if ok else '; '.join(reasons),**g)
        tail=tuple(rows[-24*min(int(cfg['days']),30):])
        hub.put(ID,key,row,dict(kind='candles',tf=3600000,rows=tail,zone=(g['low'],g['high']),
                                bands=[(g['low'],'низ','accent'),(g['high'],'верх','accent')],dots=(),
                                title=f'{name} · {m["symbol"]}',sub=f'коридор {g["width"]:.2f}% · шаг {g["step"]:.2f}% · свечи 1ч'))
        if CSV.signal(key,row,ok): hub.note(f'S4 {name} {m["symbol"]}: коридор {g["width"]:.2f}%, проходов {g["swings"]}')
    await per_exchange(hub,ID,scan)
