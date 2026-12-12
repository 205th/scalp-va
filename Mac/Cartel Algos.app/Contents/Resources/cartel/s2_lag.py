# -*- coding: utf-8 -*-
"""Strategy 2 — DEX lags CEX. Stream top-of-book from a CEX ("truth": Bybit/OKX) and a perp DEX
(AsterDex/Hyperliquid) for the same asset, measure the lag and the current divergence."""
import asyncio, math, time
from collections import deque
from . import common
from .common import number

ID='s2'; TITLE='2 · Отставание DEX от CEX'; SHORT='2 · Лаг DEX'
DESC='CEX (Bybit, OKX) — «истина», perp-DEX (AsterDex, Hyperliquid) догоняет. Время — по часам этого компьютера.'
PARAMS=[('pairs','Пар на DEX',10,1,60,True),('min_pct','Порог от, %',.3,.01,10,False),('margin','Запас к комиссиям, %',.05,0,5,False),
        ('lag_lo','Лаг от, сек',.4,0,10,False),('lag_hi','Лаг до, сек',3.,.2,10,False),('corr','Корреляция от',.15,0,1,False),
        ('window','Окно анализа, мин',5,1,30,True),('converge','Схождение за, сек',30,5,600,True)]
COLUMNS=[('pair','Пара',150,'w',None),('cex','CEX',70,'w',None),('dex','DEX',90,'w',None),
         ('div','Расхождение %',110,'e','{:+.3f}'),('thr','Порог %',80,'e','{:.3f}'),('lag','Лаг, с',70,'e','{:.1f}'),
         ('corr','Корр.',70,'e','{:.2f}'),('events','Событий/ч',90,'e','{:.0f}'),('conv','Сошлось %',90,'e','{:.0f}'),
         ('side','Действие',110,'w',None),('status','Статус',300,'w',None)]
SORT='div_abs'; CHART='lines'
CSV=common.Journal('signals_s2_lag.csv',['pair','cex','dex','div','thr','lag','corr','events','conv','side'])
STEP=.25  # seconds, resampling grid

# ---------------------------------------------------------------- pure analysis --
def resample(series,t0,t1,step=STEP):
    """Forward-filled values on a regular grid; None before the first observation."""
    out=[]; i=0; last=None; n=len(series); t=t0
    while t<=t1:
        while i<n and series[i][0]<=t: last=series[i][1]; i+=1
        out.append(last); t+=step
    return out

def returns(vals):
    return [math.log(b/a) if a and b else 0. for a,b in zip(vals,vals[1:])]

def corr(a,b):
    n=min(len(a),len(b))
    if n<20: return 0.
    a=a[:n]; b=b[:n]; ma=sum(a)/n; mb=sum(b)/n
    sa=sum((x-ma)**2 for x in a); sb=sum((y-mb)**2 for y in b)
    if sa<=0 or sb<=0: return 0.
    return sum((x-ma)*(y-mb) for x,y in zip(a,b))/math.sqrt(sa*sb)

def lag_stats(cex,dex,now,cfg,thr):
    """cex/dex: [(t_sec, price)] sorted. Returns lag/correlation/divergence/event statistics."""
    t0=max(now-cfg['window']*60,cex[0][0] if cex else now,dex[0][0] if dex else now); t1=now
    if not cex or not dex or t1-t0<30: return None
    c=resample(cex,t0,t1); d=resample(dex,t0,t1)
    k=next((i for i,(x,y) in enumerate(zip(c,d)) if x and y),None)
    if k is None: return None
    c=c[k:]; d=d[k:]
    rc=returns(c); rd=returns(d)
    best=(0.,0.)
    for j in range(0,int(cfg['lag_hi']/STEP)+1):  # DEX return j steps after the CEX return
        r=corr(rc[:len(rc)-j] if j else rc,rd[j:])
        if r>best[1]: best=(j*STEP,r)
    div=[y/x-1 for x,y in zip(c,d)]
    # events: divergence crosses the threshold; converged if it falls below half within the window
    horizon=int(cfg['converge']/STEP); events=conv=0; i=0
    while i<len(div):
        if abs(div[i])>thr:
            events+=1; sign=1 if div[i]>0 else -1
            hit=next((j for j in range(i+1,min(len(div),i+horizon+1)) if sign*div[j]<=thr/2),None)
            if hit is not None: conv+=1; i=hit
            else: i+=horizon
        i+=1
    span_h=max(len(div)*STEP/3600,1e-9)
    back=int(2/STEP); move=c[-1]/c[-1-back]-1 if len(c)>back and c[-1-back] else 0.
    return dict(lag=best[0],corr=best[1],div=div[-1]*100,events=events/span_h,conv=(conv/events*100) if events else None,
                cex_move=move*100,span=len(div)*STEP)

# ---------------------------------------------------------------- scanner --
async def run(hub,cfg):
    truth=hub.connected(common.CEX_TRUTH) or hub.connected(common.TRUTH_FALLBACK)[:1]; dexes=hub.connected(common.DEX)
    if not truth or not dexes:
        hub.notes[ID]=('Нужны подключённые CEX (Bybit или OKX; запасной вариант — Binance, Bitget, Gate.io) и хотя бы одна DEX. '
                       f'Сейчас CEX: {", ".join(truth) or "нет"}; DEX: {", ".join(dexes) or "нет"}.'); return
    pairs=[]
    for dn in dexes:
        dex=hub.ex[dn]; tk={}
        if dex.has.get('fetchTickers'):
            try: tk=await common.tickers(dex,common.symbols_arg(dn,hub.perps[dn]))
            except Exception as e: hub.progress[ID][dn]='тикеры: '+str(e)[:80]
        by_base={}
        for s,m in hub.perps[dn].items():
            b,mult=common.base_key(m,dn); by_base.setdefault(b,(s,mult,common.quote_volume(tk.get(s,{}),m) or 0))
        for tn in truth:
            tb={}
            for s,m in hub.perps[tn].items():
                b,mult=common.base_key(m,tn)
                if m.get('quote')=='USDT' or b not in tb: tb[b]=(s,mult)
            common_bases=sorted((b for b in by_base if b in tb),key=lambda b:-by_base[b][2])[:int(cfg['pairs'])]
            for b in common_bases:
                pairs.append(dict(base=b,cex=tn,csym=tb[b][0],cmult=tb[b][1],dex=dn,dsym=by_base[b][0],dmult=by_base[b][1],
                                  taker=common.fee(dex,hub.perps[dn][by_base[b][0]],'taker')))
    if not pairs: hub.notes[ID]='Нет общих контрактов между CEX и DEX.'; return
    hub.notes[ID]=f'Потоков стаканов: {len({(p["cex"],p["csym"]) for p in pairs}|{(p["dex"],p["dsym"]) for p in pairs})}, пар: {len(pairs)}. Набираем историю {cfg["window"]} мин…'
    feeds={}
    def feed(name,sym,mult):
        key=(name,sym)
        if key not in feeds: feeds[key]=(deque(maxlen=20000),mult)
        return key
    for p in pairs: p['ck']=feed(p['cex'],p['csym'],p['cmult']); p['dk']=feed(p['dex'],p['dsym'],p['dmult'])
    async def stream(key):
        name,sym=key; ex=hub.ex[name]; buf,mult=feeds[key]; ws=bool(ex.has.get('watchOrderBook')); fails=0
        while not hub.stop.is_set():
            try:
                book=await asyncio.wait_for(ex.watch_order_book(sym) if ws else common.order_book(ex,name,sym),30)
                if book['bids'] and book['asks']:
                    mid=(number(book['bids'][0][0])+number(book['asks'][0][0]))/2/mult
                    if mid>0 and (not buf or buf[-1][1]!=mid): buf.append((time.time(),mid))
                fails=0
                if not ws: await asyncio.sleep(1)
            except asyncio.CancelledError: raise
            except asyncio.TimeoutError: continue
            except Exception as e:
                fails+=1; hub.progress[ID][name]=f'{sym}: {str(e)[:70]}'
                if ws and fails>=3: ws=False
                await asyncio.sleep(min(30,2*fails))
    tasks=[asyncio.create_task(stream(k)) for k in feeds]
    try:
        while not hub.stop.is_set():
            await common.sleep_unless(hub.stop,3)
            now=time.time(); live=0
            for p in pairs:
                cb=list(feeds[p['ck']][0]); db=list(feeds[p['dk']][0])
                thr=max(cfg['min_pct'],2*p['taker']*100+cfg['margin'])
                st=lag_stats(cb,db,now,cfg,thr/100) if cb and db else None
                key=(p['dex'],p['dsym'],p['cex'])
                if st is None:
                    hub.put(ID,key,dict(pair=p['base'],cex=p['cex'],dex=p['dex'],exchange=p['dex'],symbol=p['dsym'],div=None,div_abs=0,thr=thr,
                                        lag=None,corr=None,events=None,conv=None,side='',ok=False,status='набираем данные…')); continue
                live+=1
                side='LONG DEX' if st['div']<0 else 'SHORT DEX'
                with_cex=(st['cex_move']>0)==(st['div']<0) and abs(st['cex_move'])>0
                reasons=[]
                if abs(st['div'])>=10: reasons.append('цены не совпадают — вероятно, разные токены с одним тикером')
                if abs(st['div'])<=thr: reasons.append('расхождение ниже порога')
                if not cfg['lag_lo']<=st['lag']<=cfg['lag_hi'] or st['corr']<cfg['corr']: reasons.append('лаг не подтверждён')
                if not with_cex: reasons.append('не по движению CEX')
                ok=not reasons
                row=dict(pair=p['base'],cex=p['cex'],dex=p['dex'],exchange=p['dex'],symbol=p['dsym'],div=st['div'],div_abs=abs(st['div']),
                         thr=thr,lag=st['lag'],corr=st['corr'],events=st['events'],conv=st['conv'],side=side if abs(st['div'])>thr else '',
                         ok=ok,status=f'Сигнал: {side}, выход при схождении или через {cfg["converge"]} с' if ok else '; '.join(reasons))
                t_from=now-180
                hub.put(ID,key,row,dict(kind='lines',title=f'{p["base"]}: {p["cex"]} vs {p["dex"]}',
                                        sub=f'лаг {st["lag"]:.2f} с · корр. {st["corr"]:.2f} · порог {thr:.3f}% · последние 3 мин',
                                        series=[(p['cex'],'muted',tuple((t*1000,v) for t,v in cb if t>=t_from)),
                                                (p['dex'],'accent',tuple((t*1000,v) for t,v in db if t>=t_from))]))
                if CSV.signal(key,row,ok): hub.note(f'S2 {p["base"]} {p["dex"]}: {st["div"]:+.3f}% → {side}')
            for n in set(p['cex'] for p in pairs)|set(p['dex'] for p in pairs):
                hub.progress[ID].setdefault(n,'')
                if not hub.progress[ID][n] or 'потоков' in hub.progress[ID][n]:
                    hub.progress[ID][n]=f'потоков {sum(1 for k in feeds if k[0]==n)}'
            hub.notes[ID]=f'Пар: {len(pairs)}, с данными: {live}. Лаг — по корреляции движений, окно {cfg["window"]} мин.'
    finally:
        for t in tasks: t.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
