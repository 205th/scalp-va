# -*- coding: utf-8 -*-
"""Strategy 4 — grid in a long flat: illiquid perps that stayed between two levels for 30+ days
with enough amplitude inside to pay the fees."""
import asyncio, time
from . import common
from .common import percentile, width

ID='s4'; TITLE='4 · Сетка во флэте'; SHORT='4 · Сетка'
DESC=('Коридор — самый длинный отрезок до текущего момента, в котором часовые закрытия не выходят из полосы шириной 1–20%. '
      'Чем дольше цена в коридоре, тем лучше (от 1–2 недель). Шпильки-тени не считаются выходом.')
PARAMS=[('days','История, дней',60,14,180,True),('min_width','Ширина коридора от, %',1.,.2,100,False),('max_width','Ширина до, %',20.,1,300,False),
        ('min_days','В коридоре от, дней',7.,1,180,False),('min_swings','Проходов низ↔верх от',6,1,500,True),
        ('breakout','Пробой, %',5.,.5,50,False),('hold','Удержание пробоя, ч',3,1,72,True),
        ('vol_hi','Объём до, $/сутки',2e6,1,1e12,False),('vol_lo','Объём от, $/сутки',5000.,0,1e12,False),
        ('vol_win','Объём за, мин (1/5/30/60)',60,1,1440,True),('refresh','Пересчёт, мин',60,5,1440,True)]
COLUMNS=[('exchange','Биржа',100,'w',None),('symbol','Контракт',160,'w',None),('in_days','В коридоре, дней',120,'e','{:.1f}'),
         ('width','Коридор %',90,'e','{:.2f}'),('amp','Амплитуда/сут %',120,'e','{:.2f}'),('swings','Проходов',80,'e','{:d}'),
         ('pos','Цена в коридоре %',130,'e','{:.0f}'),('step','Шаг сетки %',100,'e','{:.2f}'),('levels','Уровней',70,'e','{:d}'),
         ('vol_p','Объём за период $',130,'e','{:,.0f}'),('vol','Объём $/сут',110,'e','{:,.0f}'),('status','Причина / статус',290,'w',None)]
SORT='in_days'; CHART='candles'
CSV=common.Journal('signals_s4_grid.csv',['exchange','symbol','in_days','width','amp','swings','pos','step','levels','vol_p','vol','low','high'])

# ---------------------------------------------------------------- pure analysis --
def corridor(closes,max_w):
    """Longest run of closes ending at the last one that fits in a band of at most max_w %.
    Returns (start index, low, high)."""
    if not closes: return 0,0.,0.
    lo=hi=closes[-1]; i=len(closes)-1
    while i>0:
        c=closes[i-1]; nlo=min(lo,c); nhi=max(hi,c)
        if nlo<=0 or width(nlo,nhi)>max_w: break
        lo,hi=nlo,nhi; i-=1
    return i,lo,hi

def grid_metrics(rows,cfg,maker):
    """rows: hourly (t,o,h,l,c,v). Corridor = longest stretch up to now with closes inside max_width %;
    swings = full low-third <-> high-third traversals inside it; breakout now = the last `hold` hours left
    the corridor that held before them by `breakout`%."""
    if len(rows)<48: return None
    closes=[r[4] for r in rows]
    i,lo,hi=corridor(closes,cfg['max_width'])
    if not 0<lo<hi: return None
    w=width(lo,hi); b=cfg['breakout']/100; hold=int(cfg['hold']); now_out=False
    for k in range(hold,min(49,len(closes)-48)):  # the last k hours (k >= hold, up to 2 days) left a long corridor
        j,plo,phi=corridor(closes[:-k],cfg['max_width'])
        if (len(closes)-k-j)>=cfg['min_days']*24 and all(c>phi*(1+b) or c<plo*(1-b) for c in closes[-k:]):
            now_out=True; i,lo,hi=j,plo,phi; w=width(lo,hi)   # report the corridor that was just broken
            break
    inside=rows[i:]
    third=(hi-lo)/3; zone=0; swings=0
    for r in inside:
        z=-1 if r[4]<=lo+third else 1 if r[4]>=hi-third else 0
        if z and z!=zone:
            swings+=int(zone!=0); zone=z
    days={}
    for r in inside:
        d=r[0]//86400000; h,l=days.get(d,(0,float('inf'))); days[d]=(max(h,r[2]),min(l,r[3]))
    amp=percentile([(h/l-1)*100 for h,l in days.values() if l>0],.5)
    last=rows[-1][4]; pos=(last-lo)/(hi-lo)*100
    # step >= 2x round-trip maker fee (TT), and ~1/4 of the daily swing so the grid fills several times a day
    step=max(4*maker*100,amp/4,.1)
    levels=int(w/step) if step>0 else 0
    return dict(low=lo,high=hi,width=w,amp=amp,swings=swings,in_days=(rows[-1][0]-rows[i][0]+3600000)/86400000,
                start=i,whole=i==0,days=(rows[-1][0]-rows[0][0])/86400000,pos=pos,step=step,levels=levels,now_out=now_out)

# ---------------------------------------------------------------- scanner --
async def run(hub,cfg):
    from .engine import per_exchange
    win=common.vol_window(cfg['vol_win'])
    hub.notes[ID]=(f'Отбор неликвидных контрактов по суточному объёму → часовые свечи за {cfg["days"]} дн. '
                   f'Объём за период: {common.window_label(win)}. Первый проход долгий.')
    cache={}
    async def scan(name):
        ex=hub.ex[name]; markets=hub.perps[name]
        if not ex.has.get('fetchOHLCV'): hub.progress[ID][name]='нет публичных свечей'; return
        if not ex.has.get('fetchTickers'): hub.progress[ID][name]='биржа не отдаёт объёмы списком'; return
        while not hub.stop.is_set():
            try: tk=await common.tickers(ex,common.symbols_arg(name,markets))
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
                    rows=await asyncio.wait_for(common.history(ex,s,'1h',common.now_ms()-cfg['days']*86400000),180)
                    cache[key]=time.time()
                    if evaluate(name,ex,markets[s],rows,v):
                        hub.rows[ID][key]['vol_p']=await common.period_volume(ex,name,markets[s],win)
                except asyncio.CancelledError: raise
                except Exception as e:
                    if common.is_rate_limit(e): await asyncio.sleep(15)
                hub.progress[ID][name]=f'проверено {done}/{len(pool)} (неликвидных из {len(markets)}), кандидатов {sum(1 for k in hub.rows[ID] if k[0]==name)}'
            await common.sleep_unless(hub.stop,60)
    def evaluate(name,ex,m,rows,vol):
        key=(name,m['symbol']); g=grid_metrics(rows,cfg,common.fee(ex,m,'maker'))
        if (g is None or g['in_days']<cfg['min_days']*.5 or g['width']<cfg['min_width']*.5 or g['swings']<cfg['min_swings']/2):
            hub.drop(ID,key); CSV.signal(key,{},False); return False  # show near misses only, not every illiquid contract
        reasons=[]
        if g['days']<14: reasons.append(f'история только {g["days"]:.0f} дн.')
        if g['in_days']<cfg['min_days']: reasons.append(f'в коридоре {g["in_days"]:.1f} дн.')
        if g['width']<cfg['min_width']: reasons.append('коридор узкий')
        if g['now_out']: reasons.append('пробой сейчас — снять сетку')
        if g['swings']<cfg['min_swings']: reasons.append('мало проходов')
        if g['levels']<2: reasons.append('шаг сетки не помещается')
        ok=not reasons
        old=hub.rows[ID].get(key,{})
        row=dict(exchange=name,symbol=m['symbol'],vol=vol,vol_p=old.get('vol_p'),ok=ok,
                 status=('Кандидат на сетку'+(' (коридор на всю загруженную историю)' if g['whole'] else '')) if ok else '; '.join(reasons),**g)
        tail=tuple(rows[max(0,min(g['start']-48,len(rows)-24*30)):][-24*45:])
        hub.put(ID,key,row,dict(kind='candles',tf=3600000,rows=tail,zone=(g['low'],g['high']),
                                bands=[(g['low'],'низ','accent'),(g['high'],'верх','accent')],dots=(),
                                title=f'{name} · {m["symbol"]}',sub=f'в коридоре {g["in_days"]:.1f} дн. · ширина {g["width"]:.2f}% · шаг {g["step"]:.2f}% · свечи 1ч'))
        if CSV.signal(key,row,ok): hub.note(f'S4 {name} {m["symbol"]}: {g["in_days"]:.0f} дн. в коридоре {g["width"]:.2f}%')
        return True
    await per_exchange(hub,ID,scan)
