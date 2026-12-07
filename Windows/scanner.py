# -*- coding: utf-8 -*-
"""CARTEL ALGOS — public price-pattern research. No orders or credentials."""
import asyncio, csv, math, os, queue, statistics, sys, threading, time, traceback
from pathlib import Path
from datetime import datetime

VERSION='2.1'
# Folder for startup.log and algos_signals.csv. The launcher (bootstrap.py or the
# macOS app) sets CARTEL_DATA_DIR; when run directly, files go next to this script.
DATA_DIR=Path(os.environ.get('CARTEL_DATA_DIR') or Path(__file__).resolve().parent)
if sys.platform=='darwin': FONT,MONO='Helvetica Neue','Menlo'
else: FONT,MONO='Segoe UI','Consolas'

EXCHANGES={'AsterDex':('aster','swap'),'MEXC':('mexc','swap'),'Gate.io':('gate','swap'),
 'Bitget':('bitget','swap'),'Bybit':('bybit','swap'),'Binance':('binanceusdm','future'),
 'OKX':('okx','swap'),'KuCoin':('kucoinfutures','swap'),'BingX':('bingx','swap'),
 'BitMart':('bitmart','swap'),'Hyperliquid':('hyperliquid','swap')}
CSV=DATA_DIR/'algos_signals.csv'
DEFAULT=dict(lo=.4,hi=5.,volume=500.,minutes=30,score=75.,gap=300.,tolerance=12.,live_cap=16)

def number(x):
    try:
        x=float(x); return x if math.isfinite(x) else 0.
    except (ValueError,TypeError,OverflowError): return 0.

def percentile(seq,p):
    v=sorted(seq); k=(len(v)-1)*p; i=int(k)
    return v[i]+(v[min(i+1,len(v)-1)]-v[i])*(k-i)

def width(lo,hi): return (hi/lo-1)*100 if 0<lo<hi else 0.

def clean_candles(rows, now, minutes):
    out={}; cutoff=(now//60000)*60000-minutes*60000
    for r in rows or []:
        if len(r)<6: continue
        t,o,h,l,c,v=map(number,r[:6])
        # Only closed, non-empty bars. Missing minutes remain missing.
        if cutoff<=t and t+60000<=now and v>0 and 0<l<=min(o,c)<=max(o,c)<=h:
            out[int(t)]=(int(t),o,h,l,c,v)
    return sorted(out.values())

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
    # Bars reveal touches, not intrabar order. Flat alternating closes count too.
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
            if s:
                transitions+=int(last!=0 and last!=s); last=s
    if min(both)<2 or max(full,transitions)<2: return None
    # The timestamp of a minute bar gives only a coarse interval estimate.
    gaps=[(b-a)/1000 for a,b in zip(event_times,event_times[1:])]
    if gaps and max(gaps)>gap+60: return None
    score=100*(.35*inside/n+.40*edges/n+.25*min(1,(2*min(both))/n))
    if inside/n<.7: return None
    return dict(score=score,low=lo,high=hi,range=width(lo,hi),bars=n,
                full=full,transitions=transitions,gap=max(gaps,default=0),
                start=rows[0][0],end=rows[-1][0]+60000)

def candle_pattern(rows,cfg):
    best=None
    # Recent tails: supports a range moving, then settling again.
    for minutes in sorted({5,10,20,int(cfg['minutes'])}):
        if minutes>cfg['minutes']: continue
        if not rows: continue
        tail=[r for r in rows if r[0]>=rows[-1][0]-(minutes-1)*60000]
        if len(tail)<3: continue  # minimum evidence, not a consecutive-trade filter
        for lo,hi in levels_for_candles(tail):
            w=width(lo,hi)
            if not cfg['lo']<=w<=cfg['hi']: continue
            tol=(hi-lo)*cfg['tolerance']/100
            p=candle_evidence(tail,lo,hi,tol,cfg['gap'])
            if p is None: continue
            if best is None or (p['score'],p['bars'])>(best['score'],best['bars']): best=p
    return best

def trade_evidence(trades,p,cfg,now):
    """Use actual executed prices, no order-book or side matching."""
    lo,hi=p['low'],p['high']; tol=(hi-lo)*cfg['tolerance']/100
    cutoff=max(now-int(cfg['minutes']*60000),p['start'])
    seq=sorted((x for x in trades if cutoff<=x[0]<=now+2000),key=lambda x:x[0])
    volume=sum(x[2] for x in seq if x[2] is not None)
    known=sum(x[2] is not None for x in seq)
    # Repeated trades at the same price are allowed; off-level trades do not reset history.
    marks=[(t,level_of(price,lo,hi,tol)) for t,price,cost in seq]
    hits=[(t,s) for t,s in marks if s]
    moves=[]; last=0; last_t=0
    for t,s in hits:
        if last and s!=last:
            moves.append((t,(t-last_t)/1000))
        last=s; last_t=t
    # Measure delay between actual changes of level (not between every tick).
    gaps=[(b[0]-a[0])/1000 for a,b in zip(moves,moves[1:])]
    max_gap=max([g for _,g in moves]+gaps,default=0.)
    hit_rate=len(hits)/len(seq) if seq else 0.
    recent=bool(moves and now-moves[-1][0]<=cfg['gap']*1000)
    matched=len(moves)>=2 and hit_rate>=.65 and max_gap<=cfg['gap'] and recent
    return dict(n=len(seq),moves=len(moves),hits=hit_rate*100,gap=max_gap,
                volume=volume,known=known,matched=matched,last=hits[-1][0] if hits else 0)

def trade_rows(items,market):
    for t in items or []:
        ts=int(number(t.get('timestamp'))); price=number(t.get('price'))
        if ts<=0 or price<=0: continue
        cost=number(t.get('cost'))
        # CCXT unified cost is quote currency. If unavailable, only infer where
        # one contract equals one base unit; do not silently guess multipliers.
        if cost<=0 and number(market.get('contractSize'))==1:
            cost=price*number(t.get('amount'))
        yield str(t.get('id') or (ts,price,t.get('amount'),t.get('side'))),(ts,price,cost if cost>0 else None)

def candle_volume(rows,market):
    # CCXT documents base volume, but derivative adapters can report contracts.
    # For non-unit contracts leave it unknown rather than assume a conversion.
    if number(market.get('contractSize'))!=1: return None
    return sum((r[1]+r[2]+r[3]+r[4])/4*r[5] for r in rows)

class Engine:
    def __init__(self,names,cfg,out,stop):
        self.names=names; self.cfg=cfg; self.out=out; self.stop=stop
        self.status={}; self.results={}; self.charts={}; self.research={}; self.trades={}; self.live_errors={}; self.modes={}; self.logged=set(); self.logs=[]
    def note(self,msg):
        self.logs.append(f'{datetime.now():%H:%M:%S} {msg}'); self.logs=self.logs[-80:]
    def publish(self):
        snapshot=(dict(self.status),[dict(v) for v in self.results.values()],dict(self.charts),list(self.logs))
        try: self.out.put_nowait(snapshot)
        except queue.Full:
            try: self.out.get_nowait()
            except queue.Empty: pass
            try: self.out.put_nowait(snapshot)
            except queue.Full: pass
    def update(self,key,market):
        info=self.research.get(key)
        if not info: return
        p,rows=info; now=int(time.time()*1000)
        cache=self.trades.get(key,{})
        cutoff=now-int(self.cfg['minutes']*60000)
        if cache:
            cache={k:v for k,v in cache.items() if cutoff<=v[0]<=now+2000}
            # Bound memory for extremely active markets; volume is then a lower bound.
            if len(cache)>20000: cache=dict(sorted(cache.items(),key=lambda x:x[1][0])[-20000:])
            self.trades[key]=cache
        tr=trade_evidence(cache.values(),p,self.cfg,now)
        cv=candle_volume(rows,market)
        # Volume is for the full selected time window, not a consecutive sequence.
        tv=sum(x[2] for x in cache.values() if x[2] is not None)
        vol=max(tv,cv or 0.) if cv is not None or tv>0 else None
        vol_src='свечи, оценка' if cv is not None and cv>=tv else 'лента, не менее' if tv>0 else 'нет данных'
        age=(now-p['end'])/1000
        confirmed=(p['score']>=self.cfg['score'] and vol is not None and vol>=self.cfg['volume'] and tr['matched'] and age<=self.cfg['gap']+60 and not self.live_errors.get(key))
        if age>self.cfg['gap']+60: state='Старый рисунок'
        elif p['score']<self.cfg['score']: state='Слабое сходство'
        elif vol is None: state='Объём неизвестен'
        elif vol<self.cfg['volume']: state='Мало объёма'
        elif confirmed: state='Подтверждён лентой'
        else: state='По свечам; проверка ленты'
        err=self.live_errors.get(key,'')
        if err and not confirmed: state+=' / '+err[:70]
        if self.modes.get(key): state+=' ['+self.modes[key]+']'
        row=dict(exchange=key[0],symbol=key[1],**p,volume=vol,volume_src=vol_src,
                 trade_n=tr['n'],moves=tr['moves'],trade_gap=tr['gap'],hits=tr['hits'],status=state,confirmed=confirmed)
        self.results[key]=row
        self.charts[key]=(tuple(rows),p,tuple(sorted(cache.values(),key=lambda x:x[0])[-1200:]))
        if confirmed and key not in self.logged:
            self.logged.add(key); self.note(f'ПАТТЕРН {key[0]} {key[1]} | {p["range"]:.3f}% | сходство {p["score"]:.0f}%')
            try:
                fresh=not CSV.exists() or not CSV.stat().st_size
                with CSV.open('a',encoding='utf-8-sig' if fresh else 'utf-8',newline='') as f:
                    w=csv.writer(f,delimiter=';')
                    if fresh: w.writerow(['time','exchange','symbol','low','high','range_pct','score','volume_quote','volume_source','moves','max_gap_sec'])
                    w.writerow([datetime.now().isoformat(timespec='seconds'),key[0],key[1],p['low'],p['high'],p['range'],p['score'],vol,vol_src,tr['moves'],tr['gap']])
            except OSError as e: self.note(f'CSV: {e}')
        if not confirmed: self.logged.discard(key)
    async def fetch_candles(self,name,ex,m):
        key=(name,m['symbol']); now=int(time.time()*1000)
        data=await ex.fetch_ohlcv(m['symbol'],'1m',since=now-int((self.cfg['minutes']+2)*60000),limit=int(self.cfg['minutes'])+2)
        rows=clean_candles(data,now,self.cfg['minutes']); p=candle_pattern(rows,self.cfg)
        if p is None:
            self.research.pop(key,None); self.results.pop(key,None); self.charts.pop(key,None); self.trades.pop(key,None); self.logged.discard(key); return
        self.research[key]=(p,rows); self.update(key,m)
    async def tape(self,name,ex,m):
        key=(name,m['symbol']); fails=0; ws=bool(ex.has.get('watchTrades') and (ex.has.get('unWatchTrades') or not ex.has.get('fetchTrades')))
        self.modes[key]='WS' if ws else 'REST'
        if ex.has.get('fetchTrades'):
            try:
                data=await asyncio.wait_for(ex.fetch_trades(m['symbol'],limit=100),18)
                if key in self.research:
                    self.trades.setdefault(key,{}).update(trade_rows(data,m)); self.update(key,m)
            except Exception as e: self.live_errors[key]='История: '+str(e)[:80]
        while key in self.research and not self.stop.is_set():
            try:
                if ws:
                    # No update on illiquid instruments is not a connection failure.
                    try: data=await asyncio.wait_for(ex.watch_trades(m['symbol']),35)
                    except asyncio.TimeoutError:
                        if key in self.research: self.update(key,m)
                        continue
                elif ex.has.get('fetchTrades'):
                    data=await asyncio.wait_for(ex.fetch_trades(m['symbol'],limit=100),20)
                else:
                    self.live_errors[key]='Лента недоступна'; self.update(key,m); return
                if key not in self.research: return
                self.trades.setdefault(key,{}).update(trade_rows(data,m)); self.live_errors.pop(key,None); fails=0; self.update(key,m)
                if not ws: await asyncio.sleep(10)
            except asyncio.CancelledError: raise
            except Exception as e:
                fails+=1; self.live_errors[key]=('WS: ' if ws else 'REST: ')+str(e)[:80]; self.update(key,m)
                if ws and fails>=3 and ex.has.get('fetchTrades'):
                    ws=False; self.modes[key]='REST'
                await asyncio.sleep(min(60,3*2**min(fails,4)))
    async def live_manager(self,name,ex,markets):
        active={}; rotation=0; tick=0
        try:
            while not self.stop.is_set():
                ranked=sorted((k for k in self.research if k[0]==name),key=lambda k:self.results.get(k,{}).get('score',0),reverse=True)
                cap=self.cfg['live_cap']; top=ranked[:max(1,cap//2)]; rest=ranked[len(top):]; slots=cap-len(top)
                if rest and slots:
                    if tick%12==0: rotation=(rotation+slots)%len(rest)
                    top+= (rest+rest)[rotation%len(rest):rotation%len(rest)+min(slots,len(rest))]
                desired=set(top)
                for k,task in list(active.items()):
                    if k not in desired or task.done():
                        task.cancel(); await asyncio.gather(task,return_exceptions=True); active.pop(k,None)
                        # Some exchanges keep subscriptions unless unwatch is supported.
                        if ex.has.get('unWatchTrades'):
                            try: await asyncio.wait_for(ex.un_watch_trades(k[1]),4)
                            except Exception: pass
                for k in desired:
                    if k not in active: active[k]=asyncio.create_task(self.tape(name,ex,markets[k[1]]))
                tick+=1; await asyncio.sleep(5)
        finally:
            for t in active.values():t.cancel()
            await asyncio.gather(*active.values(),return_exceptions=True)
    async def exchange(self,name,ccxt):
        ident,kind=EXCHANGES[name]; ex=None; manager=None
        try:
            self.status[name]='Подключение…'
            ex=getattr(ccxt,ident)({'enableRateLimit':True,'timeout':18000,'options':{'defaultType':kind}})
            await ex.load_markets()
            markets={m['symbol']:m for m in ex.markets.values() if m.get('swap') and m.get('linear') and m.get('active') is not False and m.get('quote') in ('USDT','USDC') and m.get('settle') in ('USDT','USDC')}
            if not markets: raise RuntimeError('Нет подходящих бессрочных контрактов')
            if not ex.has.get('fetchOHLCV'): raise RuntimeError('API свечей недоступен')
            manager=asyncio.create_task(self.live_manager(name,ex,markets)); total=len(markets); cycle=0
            # Every contract is scanned, independent of order-book spread.
            while not self.stop.is_set():
                cycle+=1; checked=0; errors=0; last_error=''; syms=list(markets)
                if cycle>1: syms.sort(key=lambda s:(name,s) not in self.research)
                jobs=asyncio.Queue()
                for s in syms: jobs.put_nowait(s)
                async def worker():
                    nonlocal checked,errors,last_error
                    while not jobs.empty() and not self.stop.is_set():
                        try: s=jobs.get_nowait()
                        except asyncio.QueueEmpty: return
                        try: await asyncio.wait_for(self.fetch_candles(name,ex,markets[s]),25)
                        except asyncio.CancelledError: raise
                        except Exception as e:
                            errors+=1; last_error=str(e).split('\n')[0][:115]
                            if any(x in last_error.lower() for x in ('429','rate limit','too many requests','418')): await asyncio.sleep(12)
                        finally:
                            checked+=1
                            cnt=sum(1 for k in self.research if k[0]==name)
                            self.status[name]=f'Цикл {cycle} | свечи {checked-errors}/{total} | ошибки {errors} | кандидаты {cnt}'+(f' | {last_error}' if last_error else '')
                        await asyncio.sleep(.15)
                # CCXT enforces the exchange rate limiter; no bypass.
                await asyncio.gather(worker(),worker())
                for _ in range(10):
                    if self.stop.is_set(): break
                    await asyncio.sleep(1)
        except asyncio.CancelledError: raise
        except Exception as e:
            self.status[name]='Ошибка: '+str(e)[:180]; self.note(name+': '+str(e)[:160])
        finally:
            if manager: manager.cancel(); await asyncio.gather(manager,return_exceptions=True)
            if ex:
                try: await ex.close()
                except Exception: pass
    async def run(self):
        import ccxt.pro as ccxt
        tasks=[asyncio.create_task(self.exchange(n,ccxt)) for n in self.names]
        try:
            while not self.stop.is_set() and any(not t.done() for t in tasks):
                # Mark old evidence inactive even if a REST scan fails.
                now=time.time()*1000
                for k,r in self.results.items():
                    if now-r['end']>(self.cfg['gap']+60)*1000:
                        r['status']='Старый рисунок'; r['confirmed']=False; self.logged.discard(k)
                self.publish(); await asyncio.sleep(1)
            self.publish()
        finally:
            for t in tasks:t.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
            self.publish()
    def thread(self):
        try: asyncio.run(self.run())
        except Exception as e: self.note('Сбой: '+str(e)); self.publish()


def gui():
    import tkinter as tk
    from tkinter import ttk,messagebox
    root=tk.Tk(); root.title(f'CARTEL ALGOS SCANNER {VERSION} | Исследование рынка'); root.geometry(f'{min(1370,root.winfo_screenwidth()-70)}x{min(880,root.winfo_screenheight()-90)}'); root.minsize(900,600); root.configure(bg='#101521')
    style=ttk.Style(root); style.theme_use('clam')
    bg='#101521'; panel='#1a2233'; fg='#e1e6f2'; accent='#b79aff'
    style.configure('.',background=bg,foreground=fg,font=(FONT,10))
    style.configure('TFrame',background=bg); style.configure('TLabel',background=bg,foreground=fg)
    style.configure('Title.TLabel',font=(FONT,20,'bold'),foreground=accent)
    style.configure('TLabelframe',background=bg,bordercolor='#34405a'); style.configure('TLabelframe.Label',background=bg,foreground=accent)
    style.configure('TButton',background='#29344b',foreground=fg,padding=(10,5),bordercolor='#3f4b65'); style.map('TButton',background=[('active','#433b66')],foreground=[('disabled','#788398')])
    style.configure('Accent.TButton',background='#7350b9',foreground='white'); style.map('Accent.TButton',background=[('active','#8d65db'),('disabled','#394157')])
    style.configure('TCheckbutton',background=bg,foreground=fg); style.map('TCheckbutton',background=[('active',bg)])
    style.configure('TEntry',fieldbackground=panel,foreground=fg,insertcolor=fg,bordercolor='#34405a')
    style.configure('Treeview',rowheight=27,background=panel,fieldbackground=panel,foreground=fg,bordercolor='#34405a'); style.map('Treeview',background=[('selected','#58418b')],foreground=[('selected','white')])
    style.configure('Treeview.Heading',background='#29344b',foreground=fg,padding=5); style.map('Treeview.Heading',background=[('active','#433b66')])
    style.configure('TNotebook',background=bg,bordercolor='#34405a'); style.configure('TNotebook.Tab',background='#29344b',foreground=fg,padding=(12,6)); style.map('TNotebook.Tab',background=[('selected','#58418b')],foreground=[('selected','white')])
    main=ttk.Frame(root,padding=10); main.pack(fill='both',expand=True)
    ttk.Label(main,text=f'CARTEL  /  ALGOS SCANNER {VERSION}',style='Title.TLabel').pack(anchor='w')
    ttk.Label(main,text='Повторяющиеся ценовые уровни • история свечей 1м + лента • только публичные данные').pack(anchor='w',pady=(0,5))
    sel=ttk.LabelFrame(main,text='USDT / USDC бессрочные контракты',padding=5); sel.pack(fill='x'); checks={}
    for i,name in enumerate(EXCHANGES):
        v=tk.BooleanVar(value=True); checks[name]=v; ttk.Checkbutton(sel,text=name,variable=v).grid(row=i//6,column=i%6,padx=10,sticky='w')
    ttk.Button(sel,text='Все',command=lambda:[v.set(True) for v in checks.values()]).grid(row=0,column=6,padx=4)
    ttk.Button(sel,text='Снять',command=lambda:[v.set(False) for v in checks.values()]).grid(row=1,column=6,padx=4)
    controls=ttk.Frame(main); controls.pack(fill='x',pady=6); fields={}
    specs=[('lo','Диапазон от %'),('hi','до %'),('volume','Объём от $'),('minutes','История, мин'),('score','Сходство от %'),('gap','Пауза до сек'),('tolerance','Допуск % диапазона'),('live_cap','Лент на биржу')]
    for i,(k,label) in enumerate(specs):
        var=tk.StringVar(value=f'{DEFAULT[k]:g}'); fields[k]=var; ttk.Label(controls,text=label).grid(row=i//4,column=(i%4)*2,sticky='w',padx=(4,2),pady=2); ttk.Entry(controls,textvariable=var,width=9).grid(row=i//4,column=(i%4)*2+1,sticky='w')
    bar=ttk.Frame(main); bar.pack(fill='x'); msg=tk.StringVar(value='Нажми «Запустить».'); ttk.Label(bar,textvariable=msg).pack(side='left'); sound=tk.BooleanVar(value=True); ttk.Checkbutton(bar,text='Звук',variable=sound).pack(side='right')
    ttk.Button(bar,text='Справка',command=lambda:messagebox.showinfo('Как пользоваться','1. Выбери биржи и диапазон цен.\n2. Нажми Запустить.\n3. Кандидаты — рисунок по свечам; Подтверждённые — рисунок и лента сделок.\n4. Выбери строку для просмотра графика.\nСходство — оценка рисунка, не вероятность прибыли. Реальных ордеров нет.')).pack(side='right',padx=4)
    out=queue.Queue(maxsize=2); stop=threading.Event(); thread=None; current_charts={}; current_rows={}; previous=set(); closing=False
    def start():
        nonlocal thread,stop,previous
        if thread and thread.is_alive():return
        names=[n for n,v in checks.items() if v.get()]
        try:
            cfg={k:float(v.get().replace(',','.')) for k,v in fields.items()}
            if not all(math.isfinite(v) for v in cfg.values()) or not names or not 0<cfg['lo']<cfg['hi']<=100 or not 0<=cfg['volume'] or not 5<=cfg['minutes']<=120 or not 0<=cfg['score']<=100 or not 1<=cfg['gap']<=3600 or not 1<=cfg['tolerance']<=30 or not 1<=cfg['live_cap']<=100: raise ValueError()
            cfg['minutes']=int(cfg['minutes']); cfg['live_cap']=int(cfg['live_cap'])
        except ValueError:
            messagebox.showerror('Настройки','Проверь числа: история 5–120 мин, допуск 1–30%, ленты 1–100.'); return
        while not out.empty():
            try:out.get_nowait()
            except queue.Empty:break
        previous=set(); stop=threading.Event(); thread=threading.Thread(target=Engine(names,cfg,out,stop).thread,daemon=True); thread.start(); start_btn.config(state='disabled'); stop_btn.config(state='normal'); msg.set('Загрузка рынков…')
    def halt(): stop.set(); msg.set('Остановка…'); stop_btn.config(state='disabled')
    start_btn=ttk.Button(bar,text='Запустить',command=start,style='Accent.TButton'); start_btn.pack(side='right',padx=4); stop_btn=ttk.Button(bar,text='Стоп',command=halt,state='disabled'); stop_btn.pack(side='right',padx=4)
    def treebox(parent,cols,heads,widths,height):
        box=ttk.Frame(parent); box.pack(fill='both',expand=True)
        t=ttk.Treeview(box,columns=cols,show='headings',height=height); sb=ttk.Scrollbar(box,orient='vertical',command=t.yview); h=ttk.Scrollbar(box,orient='horizontal',command=t.xview); t.configure(yscrollcommand=sb.set,xscrollcommand=h.set)
        sb.pack(side='right',fill='y'); h.pack(side='bottom',fill='x'); t.pack(fill='both',expand=True)
        for c,hd,w in zip(cols,heads,widths):t.heading(c,text=hd); t.column(c,width=w,minwidth=60,stretch=False)
        return t
    statusbox=ttk.LabelFrame(main,text='Подключения и прогресс проверки',padding=3); statusbox.pack(fill='x',pady=3)
    status=treebox(statusbox,('ex','st'),('Биржа','Статус'),(120,1130),5)
    pane=ttk.Panedwindow(main,orient='vertical'); pane.pack(fill='both',expand=True)
    upper=ttk.Frame(pane); lower=ttk.Frame(pane); pane.add(upper,weight=3); pane.add(lower,weight=2)
    tabs=ttk.Notebook(upper); tabs.pack(fill='both',expand=True); ctab=ttk.Frame(tabs); stab=ttk.Frame(tabs); tabs.add(ctab,text='Кандидаты (0)'); tabs.add(stab,text='Подтверждённые (0)')
    cols=('exchange','symbol','range','score','low','high','volume','moves','gap','status')
    heads=('Биржа','Контракт','Диапазон %','Сходство %','Низ','Верх','Общий объём $','Переходы','Пауза, сек','Причина / статус')
    widths=(100,150,90,90,95,95,180,85,80,330)
    candidates=treebox(ctab,cols,heads,widths,10); signals=treebox(stab,cols,heads,widths,10)
    for tree in (candidates,signals):tree.tag_configure('confirmed',foreground='#55dfa1')
    graph_label=tk.StringVar(value='Выбери монету в таблице: график свечей и границы'); ttk.Label(lower,textvariable=graph_label).pack(anchor='w')
    canvas=tk.Canvas(lower,bg='#101722',height=205,highlightthickness=0); canvas.pack(fill='both',expand=True)
    log=tk.Text(main,height=3,wrap='none',state='disabled',bg='#1a2233',fg='#d6def1',relief='flat',font=(MONO,9)); log.pack(fill='x',pady=(4,0))
    selected=[None]; sort_col=['score']; descending=[True]
    def sort_by(col):
        if sort_col[0]==col:descending[0]=not descending[0]
        else:sort_col[0]=col; descending[0]=True
        refresh_rows()
    for tree in (candidates,signals):
        for c in cols:tree.heading(c,command=lambda c=c:sort_by(c))
    def chart():
        canvas.delete('all'); key=selected[0]; data=current_charts.get(key)
        W=max(canvas.winfo_width(),100); H=max(canvas.winfo_height(),100)
        if not data:
            canvas.create_text(W/2,H/2,text='Выбери кандидата для просмотра графика',fill='#b9c3cf'); return
        rows,p,trades=data; rows=list(rows); trades=[x for x in trades if x[0]>=p['start']]
        if not rows:return
        graph_label.set(f'{key[0]} {key[1]} | диапазон {p["range"]:.3f}% | сходство {p["score"]:.0f}% | 1м, точки — сделки')
        left=45; right=W-100; top=12; bottom=H-22
        lo=min([r[3] for r in rows]+[p['low']]); hi=max([r[2] for r in rows]+[p['high']]); pad=max((hi-lo)*.08,hi*1e-8); lo-=pad; hi+=pad
        start_t=rows[0][0]; end_t=max(rows[-1][0]+60000,max((x[0] for x in trades),default=0)); span=max(60000,end_t-start_t)
        def x(t):return left+(right-left)*(t-start_t)/span
        def y(v):return bottom-(bottom-top)*(v-lo)/(hi-lo)
        canvas.create_rectangle(left,y(p['high']),right,y(p['low']),fill='#25243c',outline='')
        for i in range(5):
            v=lo+(hi-lo)*i/4; Y=y(v); canvas.create_line(left,Y,right,Y,fill='#283346'); canvas.create_text(right+5,Y,text=f'{v:.8g}',fill='#b9c3cf',anchor='w')
        for val in (p['low'],p['high']):canvas.create_line(left,y(val),right,y(val),fill='#bca2ff',dash=(5,4),width=2)
        bw=max(2,min(13,(right-left)*60000/span*.65))
        for t,o,h,l,c,v in rows:
            X=x(t+30000); color='#4bd7a0' if c>=o else '#ff717d'; canvas.create_line(X,y(h),X,y(l),fill=color); y1,y2=sorted((y(o),y(c))); canvas.create_rectangle(X-bw/2,y1,X+bw/2,max(y1+1,y2),fill=color,outline='')
        for t,pr,cost in trades:
            if start_t<=t<=end_t and lo<=pr<=hi:canvas.create_oval(x(t)-1.5,y(pr)-1.5,x(t)+1.5,y(pr)+1.5,fill='#f8ca77',outline='')
        for t in (start_t,(start_t+end_t)//2,end_t):canvas.create_text(x(t),H-8,text=datetime.fromtimestamp(t/1000).strftime('%H:%M'),fill='#b9c3cf')
    def choose(tree):
        s=tree.selection()
        if s:
            vals=tree.item(s[0],'values'); selected[0]=(vals[0],vals[1]); chart()
    candidates.bind('<<TreeviewSelect>>',lambda e:choose(candidates)); signals.bind('<<TreeviewSelect>>',lambda e:choose(signals)); canvas.bind('<Configure>',lambda e:chart())
    def fmt(r):
        vol='—' if r['volume'] is None else f'{r["volume"]:,.0f} ({r["volume_src"]})'
        return (r['exchange'],r['symbol'],f'{r["range"]:.3f}',f'{r["score"]:.0f}',f'{r["low"]:.9g}',f'{r["high"]:.9g}',vol,r['moves'],f'{r["trade_gap"]:.1f}' if r['moves'] else '—',r['status'])
    def refresh_rows():
        key=sort_col[0]; key={'gap':'trade_gap'}.get(key,key)
        def sorter(r):
            v=r.get(key); return -1 if v is None else v
        rows=sorted(current_rows.values(),key=sorter,reverse=descending[0]); n=0
        for tree,only in ((candidates,False),(signals,True)):
            wanted={}
            for r in rows:
                if only and not r['confirmed']:continue
                iid=r['exchange']+'|'+r['symbol']; wanted[iid]=r
            for iid in tree.get_children():
                if iid not in wanted:tree.delete(iid)
            for i,(iid,r) in enumerate(wanted.items()):
                if tree.exists(iid):tree.item(iid,values=fmt(r),tags=('confirmed',) if r['confirmed'] else ()); tree.move(iid,'',i)
                else:tree.insert('',i,iid=iid,values=fmt(r),tags=('confirmed',) if r['confirmed'] else ())
            if only:n=len(wanted)
        tabs.tab(ctab,text=f'Кандидаты ({len(rows)})'); tabs.tab(stab,text=f'Подтверждённые ({n})')
    def tick():
        nonlocal current_rows,current_charts,previous
        if closing:return
        latest=None
        while not out.empty():
            try:latest=out.get_nowait()
            except queue.Empty:break
        if latest:
            states,rows,current_charts,logs=latest; current_rows={(r['exchange'],r['symbol']):r for r in rows}
            for n,s in states.items():
                if status.exists(n):status.item(n,values=(n,s))
                else:status.insert('','end',iid=n,values=(n,s))
            for n in status.get_children():
                if n not in states:status.delete(n)
            refresh_rows(); chart(); confirmed={k for k,r in current_rows.items() if r['confirmed']}
            if confirmed-previous and sound.get():root.bell()
            previous=confirmed; msg.set(f'Кандидатов: {len(rows)} | подтверждено: {len(confirmed)} | свечи 1м, не торговый сигнал')
            log.config(state='normal'); log.delete('1.0','end'); log.insert('end','\n'.join(logs)); log.see('end'); log.config(state='disabled')
        if thread and not thread.is_alive(): start_btn.config(state='normal'); stop_btn.config(state='disabled')
        root.after(1000,tick)
    def close():
        nonlocal closing
        closing=True; stop.set(); root.destroy()
    root.protocol('WM_DELETE_WINDOW',close); root.after(500,tick); root.mainloop()

def report_crash():
    """Under pythonw there is no console: keep the traceback in startup.log and show it."""
    err=traceback.format_exc()
    try:
        with (DATA_DIR/'startup.log').open('a',encoding='utf-8') as f: f.write(err)
    except OSError: pass
    if os.name=='nt':
        import ctypes
        ctypes.windll.user32.MessageBoxW(None,'Сбой сканера. Подробности в startup.log:\n'+err[-900:],'CARTEL ALGOS',16)
    else: print(err,file=sys.stderr)

if __name__=='__main__':
    try: gui()
    except Exception:
        report_crash(); sys.exit(1)
