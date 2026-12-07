# -*- coding: utf-8 -*-
"""Strategy 3 — the same asset at different prices: perp/perp across exchanges and spot/perp
on one exchange. Long the cheap leg, short the expensive leg, earn the convergence."""
from . import common
from .common import number

ID='s3'; TITLE='3 · Раскорреляции'; SHORT='3 · Раскорреляции'
DESC='Long на дешёвой площадке, short на дорогой. Спот можно только покупать, поэтому спот — всегда long-нога.'
PARAMS=[('min_spread','Расхождение от, %',1.,.05,50,False),('max_spread','Подозрительно от, %',20.,1,500,False),
        ('exit','Выход при, %',.3,0,5,False),('max_funding','Фандинг против нас до, %/сутки',.1,0,10,False),
        ('min_vol','Объём ноги от, $/сутки',50000.,0,1e10,False),('hold','Удержание, ч',24,1,240,True),
        ('spot','Спот-ноги (1 — да)',1,0,1,True),('period','Обновление, сек',60,15,3600,True)]
COLUMNS=[('asset','Актив',100,'w',None),('long','Long (дешевле)',170,'w',None),('short','Short (дороже)',170,'w',None),
         ('spread','Расхождение %',110,'e','{:.2f}'),('funding','Фандинг %/сут',110,'e','{:+.3f}'),('fees','Комиссии %',90,'e','{:.2f}'),
         ('net','Чистыми %',90,'e','{:+.2f}'),('vol','Мин. объём $',110,'e','{:,.0f}'),('status','Причина / статус',300,'w',None)]
SORT='net'; CHART='bars'
CSV=common.Journal('signals_s3_basis.csv',['asset','long','short','spread','funding','fees','net','vol'])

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
async def run(hub,cfg):
    funding={}; funding_at={}
    while not hub.stop.is_set():
        legs=[]
        for name in hub.connected():
            ex=hub.ex[name]; got=0
            try:
                kinds=[('perp',hub.perps[name],'swap')]+([('spot',hub.spots[name],'spot')] if cfg['spot'] and hub.spots[name] else [])
                if ex.has.get('fetchFundingRates') and common.now_ms()-funding_at.get(name,0)>300000:
                    try:
                        fr=await ex.fetch_funding_rates(list(hub.perps[name]) if name=='Hyperliquid' else None)
                        funding[name]={s:(number(f.get('fundingRate')),interval_h(f.get('interval'))) for s,f in fr.items()}
                        funding_at[name]=common.now_ms()
                    except Exception as e: hub.progress[ID][name]='фандинг: '+str(e)[:60]
                for kind,markets,typ in kinds:
                    tk=await common.tickers(ex,list(markets) if name=='Hyperliquid' else None,typ)
                    for s,t in tk.items():
                        m=markets.get(s)
                        if not m: continue
                        asset,mult=common.base_key(m,name)
                        bid=number(t.get('bid')); ask=number(t.get('ask')); last=number(t.get('last'))
                        if not (bid>0 and ask>0) and last>0: bid=ask=last  # some venues give no book in bulk
                        if not (0<bid<=ask*1.2): continue
                        f,iv=funding.get(name,{}).get(s,(0.,8.))
                        legs.append(dict(asset=asset,exchange=name,kind=kind,symbol=s,bid=bid/mult,ask=ask/mult,vol=common.quote_volume(t,m),
                                         funding=f if kind=='perp' else 0.,interval=iv,taker=common.fee(ex,m,'taker')))
                        got+=1
                hub.progress[ID][name]=f'котировок {got}'
            except Exception as e:
                hub.progress[ID][name]='ошибка: '+str(e).split('\n')[0][:90]
        ops=opportunities(legs,cfg)
        keep=set()
        for o in ops:
            if o['spread']<cfg['min_spread']*.5: continue  # show near misses, hide noise
            key=(o['asset'],o['long'],o['short']); keep.add(key)
            ls=sorted(o.pop('legs'),key=lambda l:l['ask']); a,b=o.pop('pick')
            mid=sorted((l['bid']+l['ask'])/2 for l in ls)[len(ls)//2]
            bars=[(f'{l["exchange"]} {"спот" if l["kind"]=="spot" else "фьюч"}',((l['bid']+l['ask'])/2/mid-1)*100,
                   'green' if l is a else 'red' if l is b else 'muted') for l in ls]
            hub.put(ID,key,o,dict(kind='bars',title=f'{o["asset"]}: цены по площадкам',sub='отклонение от медианы, %; зелёная — long, красная — short',bars=bars))
            if CSV.signal(key,o,o['ok']): hub.note(f'S3 {o["asset"]}: {o["spread"]:.2f}% {o["long"]} → {o["short"]}')
        for key in [k for k in hub.rows[ID] if k not in keep]: hub.drop(ID,key)
        hub.notes[ID]=f'Котировок: {len(legs)}, активов на 2+ площадках: {len(ops)}. Обновление раз в {cfg["period"]} с.'
        await common.sleep_unless(hub.stop,cfg['period'])

def interval_h(v):
    s=str(v or '').strip().lower()
    try:
        if s.endswith('h'): return float(s[:-1])
        if s.endswith('m'): return float(s[:-1])/60
    except ValueError: pass
    return 8.
