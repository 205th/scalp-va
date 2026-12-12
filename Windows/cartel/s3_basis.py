# -*- coding: utf-8 -*-
"""Strategy 3 — the same asset at different prices: perp/perp across exchanges and spot/perp
on one exchange. Long the cheap leg, short the expensive leg, earn the convergence."""
import asyncio, time
from collections import deque
from . import common
from .common import number

ID='s3'; TITLE='3 · Раскорреляции'; SHORT='3 · Раскорреляции'
DESC='Long на дешёвой площадке, short на дорогой. Спот можно только покупать, поэтому спот — всегда long-нога.'
PARAMS=[('min_spread','Расхождение от, %',1.,.05,50,False),('max_spread','Подозрительно от, %',20.,1,500,False),
        ('exit','Выход при, %',.3,0,5,False),('max_funding','Фандинг против нас до, %/сутки',.1,0,10,False),
        ('min_vol','Объём ноги от, $/сутки',50000.,0,1e10,False),('hold','Удержание, ч',24,1,240,True),
        ('spot','Спот-ноги (1 — да)',1,0,1,True),('vol_win','Объём за, мин (1/5/30/60)',60,1,1440,True),('period','Обновление, сек',60,15,3600,True)]
COLUMNS=[('asset','Актив',100,'w',None),('long','Long (дешевле)',170,'w',None),('short','Short (дороже)',170,'w',None),
         ('spread','Расхождение %',110,'e','{:.2f}'),('funding','Фандинг %/сут',110,'e','{:+.3f}'),('fees','Комиссии %',90,'e','{:.2f}'),
         ('net','Чистыми %',90,'e','{:+.2f}'),('vol_p','Мин. объём за период $',160,'e','{:,.0f}'),('vol','Мин. объём $/сут',120,'e','{:,.0f}'),
         ('status','Причина / статус',300,'w',None)]
SORT='net'; CHART='lines'
CSV=common.Journal('signals_s3_basis.csv',['asset','long','short','spread','funding','fees','net','vol_p','vol'])
CHART_N=40          # pairs that get a spread history (top by net)
CHART_REFRESH=600   # s between history/volume reloads per pair

# ---------------------------------------------------------------- pure analysis --
def funding_per_day(rate,interval_h):
    return number(rate)*24/(interval_h or 8)

def legs_cost(long,short,hold_h):
    """Funding we pay (positive) over the holding period, in %. Long perp pays positive funding, short receives it."""
    c=0.
    if long['kind']=='perp': c+=funding_per_day(long['funding'],long['interval'])
    if short['kind']=='perp': c-=funding_per_day(short['funding'],short['interval'])
    return c*100*hold_h/24

def opportunities(legs,cfg):
    """legs: dicts with asset, exchange, kind ('perp'|'spot'), symbol, bid, ask (per asset unit), vol, funding, interval, taker.
    Returns the best long/short combination per asset."""
    by={}
    for l in legs: by.setdefault(l['asset'],[]).append(l)
    out=[]
    for asset,ls in by.items():
        best=None
        for a in ls:                      # long leg: buy at ask
            for b in ls:                  # short leg: sell at bid, must be a perp
                if a is b or b['kind']!='perp' or a['exchange']==b['exchange'] and a['kind']==b['kind']: continue
                if not (a['ask']>0 and b['bid']>0): continue
                spread=(b['bid']/a['ask']-1)*100
                if best is None or spread>best[0]: best=(spread,a,b)
        if best is None or best[0]<=0: continue
        spread,a,b=best
        fees=2*(a['taker']+b['taker'])*100
        fund=legs_cost(a,b,cfg['hold'])
        net=spread-cfg['exit']-fees-max(0.,fund)
        vol=min(a['vol'] or 0,b['vol'] or 0)
        reasons=[]
        if spread<cfg['min_spread']: reasons.append('расхождение мало')
        if spread>=cfg['max_spread']: reasons.append('подозрительно: возможно разные токены или делистинг')
        if fund/cfg['hold']*24>cfg['max_funding']: reasons.append('фандинг против нас')
        if net<=0: reasons.append('не покрывает комиссии и фандинг')
        if vol<cfg['min_vol']: reasons.append('мало объёма')
        out.append(dict(asset=asset,long=f'{a["exchange"]} {"спот" if a["kind"]=="spot" else "фьюч"}',
                        short=f'{b["exchange"]} фьюч',spread=spread,funding=fund/cfg['hold']*24,fees=fees,net=net,vol=vol,
                        exchange=a['exchange'],symbol=a['symbol'],ok=not reasons,
                        status='Кандидат: ' + f'long {a["symbol"]} / short {b["symbol"]}' if not reasons else '; '.join(reasons),
                        legs=ls,pick=(a,b)))
    return out

# ---------------------------------------------------------------- scanner --
def spread_series(back,live,la,lb):
    """Both legs in % from the first long price, and the spread between them, on one time axis."""
    t_live=live[0][0] if live else None
    pts=[p for p in back if t_live is None or p[0]<t_live]+list(live)
    if len(pts)<2: return None
    base=pts[0][1]
    return [(f'Long {la}','green',tuple((t,(pa/base-1)*100) for t,pa,pb in pts)),
            (f'Short {lb}','red',tuple((t,(pb/base-1)*100) for t,pa,pb in pts)),
            ('Расхождение','amber',tuple((t,(pb/pa-1)*100) for t,pa,pb in pts))]

async def run(hub,cfg):
    tasks=set()
    try: await scan(hub,cfg,tasks)
    finally:
        for t in tasks: t.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)

async def scan(hub,cfg,tasks):
    funding={}; funding_at={}; hist={}; busy=set(); sem=asyncio.Semaphore(6); win=common.vol_window(cfg['vol_win'])
    async def enrich(key,a,b):
        """5m history of both legs for the chart and the period volume of each leg."""
        h=hist[key]
        try:
            async with sem:
                end=common.now_ms()
                async def closes(l):
                    rows=await hub.ex[l['exchange']].fetch_ohlcv(l['symbol'],'5m',since=end-288*300000,limit=288)
                    return {r[0]:r[4]/l['mult'] for r in common.clean_ohlcv(rows,until=end-300000)}
                ca,cb=await asyncio.gather(closes(a),closes(b))
                h['back']=[(t,ca[t],cb[t]) for t in sorted(set(ca)&set(cb))]
                va,vb=await asyncio.gather(*(common.period_volume(hub.ex[l['exchange']],l['exchange'],l['market'],win) for l in (a,b)))
                h['vol_p']=min(va,vb)
        except asyncio.CancelledError: raise
        except Exception: pass
        finally:
            h['at']=time.time(); busy.discard(key)
    async def quotes(name):
        ex=hub.ex[name]; got=0; legs=[]
        if not ex.has.get('fetchTickers'): hub.progress[ID][name]='биржа не отдаёт котировки списком'; return legs
        try:
                kinds=[('perp',hub.perps[name],'swap')]+([('spot',hub.spots[name],'spot')] if cfg['spot'] and hub.spots[name] else [])
                if ex.has.get('fetchFundingRates') and common.now_ms()-funding_at.get(name,0)>300000:
                    try:
                        fr=await ex.fetch_funding_rates(common.symbols_arg(name,hub.perps[name]))
                        funding[name]={s:(number(f.get('fundingRate')),interval_h(f.get('interval'))) for s,f in fr.items()}
                        funding_at[name]=common.now_ms()
                    except Exception as e: hub.progress[ID][name]='фандинг: '+str(e)[:60]
                for kind,markets,typ in kinds:
                    tk=await common.tickers(ex,common.symbols_arg(name,markets),typ)
                    for s,t in tk.items():
                        m=markets.get(s)
                        if not m: continue
                        asset,mult=common.base_key(m,name)
                        bid=number(t.get('bid')); ask=number(t.get('ask')); last=number(t.get('last'))
                        if not (bid>0 and ask>0) and last>0: bid=ask=last  # some venues give no book in bulk
                        if not (0<bid<=ask*1.2): continue
                        f,iv=funding.get(name,{}).get(s,(0.,8.))
                        legs.append(dict(asset=asset,exchange=name,kind=kind,symbol=s,market=m,mult=mult,bid=bid/mult,ask=ask/mult,vol=common.quote_volume(t,m),
                                         funding=f if kind=='perp' else 0.,interval=iv,taker=common.fee(ex,m,'taker')))
                        got+=1
                hub.progress[ID][name]=f'котировок {got}'
        except asyncio.CancelledError: raise
        except Exception as e:
            hub.progress[ID][name]='ошибка: '+str(e).split('\n')[0][:90]
        return legs
    while not hub.stop.is_set():
        legs=[l for part in await asyncio.gather(*(quotes(n) for n in hub.connected())) for l in part]
        ops=[o for o in opportunities(legs,cfg) if o['spread']>=cfg['min_spread']*.5]  # show near misses, hide noise
        ops.sort(key=lambda o:(not o['ok'],-o['net']))
        keep=set(); now=time.time()
        for n,o in enumerate(ops):
            key=(o['asset'],o['long'],o['short']); keep.add(key)
            o.pop('legs'); a,b=o.pop('pick')
            h=hist.setdefault(key,dict(back=[],live=deque(maxlen=2000),at=0.,vol_p=None))
            h['live'].append((common.now_ms(),(a['bid']+a['ask'])/2,(b['bid']+b['ask'])/2))
            if n<CHART_N and key not in busy and now-h['at']>CHART_REFRESH:
                busy.add(key); t=asyncio.create_task(enrich(key,a,b)); tasks.add(t); t.add_done_callback(tasks.discard)
            o['vol_p']=h['vol_p']
            la=f'{a["exchange"]} {"спот" if a["kind"]=="spot" else "фьюч"}'; lb=f'{b["exchange"]} фьюч'
            series=spread_series(h['back'],h['live'],la,lb)
            chart=dict(kind='lines',title=f'{o["asset"]}: {la} vs {lb}',
                       sub=f'цены в % от начала и расхождение (жёлтая); сейчас {o["spread"]:.2f}%'+('' if h['back'] else ' · история догружается'),
                       series=series) if series else None
            hub.put(ID,key,o,chart)
            if CSV.signal(key,o,o['ok']): hub.note(f'S3 {o["asset"]}: {o["spread"]:.2f}% {o["long"]} → {o["short"]}')
        for key in [k for k in hub.rows[ID] if k not in keep]: hub.drop(ID,key)
        for key in [k for k in hist if k not in keep and k not in busy]: del hist[key]
        hub.notes[ID]=f'Котировок: {len(legs)}, активов на 2+ площадках: {len(ops)}. Обновление раз в {cfg["period"]} с.'
        await common.sleep_unless(hub.stop,cfg['period'])

def interval_h(v):
    s=str(v or '').strip().lower()
    try:
        if s.endswith('h'): return float(s[:-1])
        if s.endswith('m'): return float(s[:-1])/60
    except ValueError: pass
    return 8.
