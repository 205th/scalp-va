# -*- coding: utf-8 -*-
"""Strategy 1 — bot-in-spread. Find illiquid perps where a market-making bot keeps trading
between its own bid and ask: regular tape, price cycling between two levels, wide spread."""
import asyncio, statistics
from . import common
from .common import number, percentile, width

ID='s1'; TITLE='1 · Спред-провокация'; SHORT='1 · Спред'
DESC='Бот гоняет цену между своими bid/ask: регулярная лента, цикл между уровнями, широкий спред.'
PARAMS=[('spread_lo','Спред от, %',.5,.01,50,False),('spread_hi','Спред до, %',5.,.05,50,False),
        ('vol_lo','Объём от, $/мин',100.,0,1e7,False),('vol_hi','Объём до, $/мин',50000.,1,1e9,False),
        ('minutes','История, мин',30,5,120,True),('score','Сходство от, %',75.,0,100,False),
        ('int_lo','Интервал сделок от, сек',1.,0,600,False),('int_hi','Интервал до, сек',60.,1,3600,False),
        ('tolerance','Допуск, % диапазона',12.,1,30,False),('drop','Падение частоты, %',80.,1,99,False)]
COLUMNS=[('exchange','Биржа',100,'w',None),('symbol','Контракт',160,'w',None),
         ('spread','Спред %',80,'e','{:.2f}'),('range','Диапазон %',90,'e','{:.2f}'),('score','Сходство %',90,'e','{:.0f}'),
         ('vol_min','Объём $/мин',100,'e','{:,.0f}'),('tpm','Сделок/мин',90,'e','{:.1f}'),('interval','Интервал, с',90,'e','{:.1f}'),
         ('moves','Переходы',80,'e','{:d}'),('freq','Частота, % баз.',110,'e','{:.0f}'),('fee_rt','Комиссия круг %',120,'e','{:.3f}'),
         ('status','Причина / статус',330,'w',None)]
SORT='score'; CHART='candles'
CSV=common.Journal('signals_s1_spread.csv',['exchange','symbol','spread','range','score','vol_min','tpm','interval','moves','fee_rt','bid','ask'])

# ---------------------------------------------------------------- pure analysis --
def level_of(p,lo,hi,tol):
    if abs(p-lo)<=tol: return -1
    if abs(p-hi)<=tol: return 1
    return 0

def levels_for_candles(rows):
    lows=[r[3] for r in rows]; highs=[r[2] for r in rows]
    endpoints=[p for r in rows for p in (r[1],r[2],r[3],r[4])]
    return [(statistics.median(lows),statistics.median(highs)),
            (percentile(endpoints,.15),percentile(endpoints,.85)),
            (percentile(lows,.2),percentile(highs,.8))]

def candle_evidence(rows,lo,hi,tol,gap):
    """Bars reveal touches, not intrabar order. Requires both levels touched and repeated cycling."""
    n=len(rows); inside=edges=full=0; last=0; transitions=0; both=[0,0]; event_times=[]
    for t,o,h,l,c,v in rows:
        L=level_of(l,lo,hi,tol); H=level_of(h,lo,hi,tol)
        inside+=int(l>=lo-tol and h<=hi+tol)
        both[0]+=int(L==-1 or H==-1); both[1]+=int(L==1 or H==1)
        edges+=int(L!=0 and H!=0)
        if L==-1 and H==1: full+=1
        if L or H: event_times.append(t)
        for p in (o,c):
            s=level_of(p,lo,hi,tol)
            if s: transitions+=int(last!=0 and last!=s); last=s
    if min(both)<2 or max(full,transitions)<2: return None
    gaps=[(b-a)/1000 for a,b in zip(event_times,event_times[1:])]
    if gaps and max(gaps)>gap+60: return None
    if inside/n<.7: return None
    score=100*(.35*inside/n+.40*edges/n+.25*min(1,(2*min(both))/n))
    return dict(score=score,low=lo,high=hi,range=width(lo,hi),bars=n,start=rows[0][0],end=rows[-1][0]+60000)

def candle_pattern(rows,cfg,gap=300):
    best=None
    for minutes in sorted({5,10,20,int(cfg['minutes'])}):
        if minutes>cfg['minutes'] or not rows: continue
        tail=[r for r in rows if r[0]>=rows[-1][0]-(minutes-1)*60000]
        if len(tail)<3: continue
        for lo,hi in levels_for_candles(tail):
            w=width(lo,hi)
            # the bot's levels are its bid/ask, so the candle range follows the spread bounds
            if not cfg['spread_lo']*.5<=w<=cfg['spread_hi']*1.5: continue
            p=candle_evidence(tail,lo,hi,(hi-lo)*cfg['tolerance']/100,gap)
            if p and (best is None or (p['score'],p['bars'])>(best['score'],best['bars'])): best=p
    return best

def spread_of(book):
    bids=book.get('bids') or []; asks=book.get('asks') or []
    if not bids or not asks: return None
    bid,ask=number(bids[0][0]),number(asks[0][0])
    if not 0<bid<ask: return None
    return bid,ask,(ask/bid-1)*100

def tape_stats(trades,lo,hi,cfg,now):
    """Regularity of the tape and cycling of executed prices between the two levels."""
    tol=(hi-lo)*cfg['tolerance']/100; win=cfg['minutes']*60000
    raw=[(number(t.get('timestamp')),number(t.get('price')),number(t.get('cost'))) for t in trades or []]
    raw=sorted((x for x in raw if x[0]>0 and x[1]>0 and now-win<=x[0]<=now+2000),key=lambda x:x[0])
    seq=[(t,p) for t,p,_ in raw]
    if len(seq)<3: return dict(n=len(seq),tpm=len(seq)/max(1,cfg['minutes']),interval=None,regular=0.,moves=0,hits=0.,freq=None,usd_pm=None)
    costs=[c for *_,c in raw if c>0]
    gaps=[(b[0]-a[0])/1000 for a,b in zip(seq,seq[1:])]
    regular=sum(cfg['int_lo']<=g<=cfg['int_hi'] for g in gaps)/len(gaps)*100
    marks=[level_of(p,lo,hi,tol) for _,p in seq]; hits=sum(1 for m in marks if m)/len(marks)*100
    moves=0; last=0
    for m in marks:
        if m:
            moves+=int(last!=0 and m!=last); last=m
    span_min=max(1.,(seq[-1][0]-seq[0][0])/60000)
    recent=[t for t,_ in seq if t>=now-5*60000]
    base=len(seq)/span_min; freq=(len(recent)/5)/base*100 if base>0 and span_min>=10 else None
    # $ per minute from the tape (CCXT cost is in quote currency); a lower bound if the fetch did not cover the window
    usd_pm=sum(costs)/span_min if len(costs)==len(seq) else None
    return dict(n=len(seq),tpm=len(seq)/span_min,interval=statistics.median(gaps),regular=regular,moves=moves,hits=hits,freq=freq,usd_pm=usd_pm)

def candle_volume_per_min(rows,market,minutes):
    # base volume is reliable only when one contract equals one base unit
    if number(market.get('contractSize') or 1)!=1 or not rows: return None
    return sum((r[1]+r[2]+r[3]+r[4])/4*r[5] for r in rows)/max(1,minutes)

# ---------------------------------------------------------------- scanner --
async def run(hub,cfg):
    from .engine import per_exchange
    hub.notes[ID]='Свечи 1м по всем бессрочным контрактам → стакан и лента для кандидатов.'
    async def scan(name):
        ex=hub.ex[name]; markets=hub.perps[name]; cycle=0
        if not ex.has.get('fetchOHLCV'): hub.progress[ID][name]='нет публичных свечей'; return
        while not hub.stop.is_set():
            cycle+=1; done=errors=0; total=len(markets)
            order=sorted(markets,key=lambda s:(name,s) not in hub.rows[ID])  # re-check known candidates first
            for sym in order:
                if hub.stop.is_set(): return
                try: await asyncio.wait_for(check(name,ex,markets[sym]),30)
                except asyncio.CancelledError: raise
                except Exception as e:
                    errors+=1
                    if common.is_rate_limit(e): await asyncio.sleep(12)
                done+=1
                cnt=sum(1 for k in hub.rows[ID] if k[0]==name)
                hub.progress[ID][name]=f'цикл {cycle}: {done}/{total}, ошибок {errors}, кандидатов {cnt}'
            await common.sleep_unless(hub.stop,10)
    async def check(name,ex,m):
        key=(name,m['symbol']); now=common.now_ms(); minutes=int(cfg['minutes'])
        data=await ex.fetch_ohlcv(m['symbol'],'1m',since=now-(minutes+2)*60000,limit=minutes+2)
        rows=[r for r in common.clean_ohlcv(data,until=now-60000) if r[0]>=(now//60000)*60000-minutes*60000 and r[5]>0]
        vpm=candle_volume_per_min(rows,m,minutes)
        p=candle_pattern(rows,cfg) if len(rows)>=3 else None
        if p is None or (vpm is not None and not cfg['vol_lo']<=vpm<=cfg['vol_hi']):
            hub.drop(ID,key); CSV.signal(key,{},False); return
        book=await common.order_book(ex,name,m['symbol'])
        sp=spread_of(book)
        trades=await common.recent_trades(ex,m['symbol'])
        tape=tape_stats(trades,p['low'],p['high'],cfg,common.now_ms())
        if vpm is None: vpm=tape['usd_pm']   # candle volume in contracts: use the tape in $
        if vpm is not None and not cfg['vol_lo']<=vpm<=cfg['vol_hi']:
            hub.drop(ID,key); CSV.signal(key,{},False); return
        maker=common.fee(ex,m,'maker'); fee_rt=2*maker*100
        spread=sp[2] if sp else None
        reasons=[]
        if spread is None: reasons.append('нет стакана')
        elif not cfg['spread_lo']<=spread<=cfg['spread_hi']: reasons.append('спред вне диапазона')
        elif fee_rt*2>spread: reasons.append('комиссия > ½ спреда')
        if vpm is None: reasons.append('объём неизвестен')
        if p['score']<cfg['score']: reasons.append('слабое сходство')
        if tape['interval'] is None or not cfg['int_lo']<=tape['interval']<=cfg['int_hi']: reasons.append('лента нерегулярна')
        if tape['moves']<2 or tape['hits']<50: reasons.append('цена не ходит по уровням')
        if tape['freq'] is not None and tape['freq']<100-cfg['drop']: reasons.append(f'частота упала до {tape["freq"]:.0f}%')
        ok=not reasons
        row=dict(exchange=name,symbol=m['symbol'],spread=spread,range=p['range'],score=p['score'],vol_min=vpm,tpm=tape['tpm'],
                 interval=tape['interval'],moves=tape['moves'],freq=tape['freq'],fee_rt=fee_rt,ok=ok,
                 bid=sp[0] if sp else None,ask=sp[1] if sp else None,
                 status='Кандидат: бот в спреде' if ok else '; '.join(reasons))
        dots=tuple((number(t.get('timestamp')),number(t.get('price'))) for t in trades or [])
        bands=[(p['low'],'низ','accent'),(p['high'],'верх','accent')]
        if sp: bands+=[(sp[0],'bid','green'),(sp[1],'ask','red')]
        hub.put(ID,key,row,dict(kind='candles',tf=60000,rows=tuple(rows),zone=(p['low'],p['high']),bands=bands,dots=dots,
                                title=f'{name} · {m["symbol"]}',sub=f'спред {spread or 0:.2f}% · диапазон {p["range"]:.2f}% · свечи 1м, точки — сделки'))
        if CSV.signal(key,row,ok): hub.note(f'S1 {name} {m["symbol"]}: спред {spread:.2f}%, {tape["tpm"]:.1f} сделок/мин')
    await per_exchange(hub,ID,scan)
