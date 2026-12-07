# -*- coding: utf-8 -*-
"""CARTEL ALGOS — public price-pattern research. No orders or credentials."""
import asyncio, csv, math, os, queue, statistics, sys, threading, time, traceback
from pathlib import Path
from datetime import datetime

VERSION='2.1'
# Folder for startup.log and algos_signals.csv. The launcher (bootstrap.py or the
# macOS app) sets CARTEL_DATA_DIR; when run directly, files go next to this script.
DATA_DIR=Path(os.environ.get('CARTEL_DATA_DIR') or Path(__file__).resolve().parent)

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


# ---------------------------------------------------------------- interface --
# Shared dark theme: used by the scanner window and by bootstrap.py.
C=dict(bg='#0e1016',surface='#161923',stripe='#1a1e29',surface2='#1e2230',raised='#272c3d',
       hover='#323850',border='#262b3b',text='#e7e9f0',muted='#8a92a6',faint='#5c6479',
       accent='#7c5cff',accent_hover='#9479ff',accent_soft='#262046',
       green='#2fd28a',green_soft='#13291f',red='#ff5d6c',amber='#f5b544',amber_soft='#2e2512',grid='#20253a')

def setup_dpi():
    """Sharp text on scaled Windows displays. Must run before the first tk.Tk()."""
    if os.name!='nt': return
    import ctypes
    try: ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try: ctypes.windll.user32.SetProcessDPIAware()
        except Exception: pass

def dark_titlebar(root):
    """Dark window title bar: Windows 10 (20H1+) / 11 via DWM, macOS via the Tk appearance hook."""
    if sys.platform=='darwin':
        try: root.tk.call('::tk::unsupported::MacWindowStyle','appearance',root._w,'darkaqua')  # Tk 8.6.10+
        except Exception: pass
        return
    if os.name!='nt': return
    try:
        import ctypes
        root.update_idletasks()
        hwnd=ctypes.windll.user32.GetParent(root.winfo_id()); on=ctypes.c_int(1)
        for attr in (20,19):
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd,attr,ctypes.byref(on),ctypes.sizeof(on))==0: break
    except Exception: pass

def apply_theme(root):
    """Configure ttk styles. Returns (px, fonts): px() scales design pixels to the screen DPI."""
    from tkinter import ttk, font as tkfont
    k=max(1.0,root.winfo_fpixels('1i')/96)
    def px(v): return max(1,int(round(v*k)))
    fams=set(tkfont.families(root))
    def pick(*names): return next((n for n in names if n in fams),'TkDefaultFont')
    ui=pick('Segoe UI Variable Text','Segoe UI','Helvetica Neue','Arial')
    disp=pick('Segoe UI Variable Display','Segoe UI Semibold','Segoe UI','Helvetica Neue','Arial')
    mono=pick('Cascadia Mono','Consolas','Menlo','Courier New')
    # Tk on macOS maps 1 pt to 1 logical px (72 dpi), so the same sizes look ~25% smaller than on Windows.
    z=1.25 if sys.platform=='darwin' else 1
    def size(n): return int(round(n*z))
    F=dict(ui=(ui,size(10)),small=(ui,size(9)),bold=(ui,size(10),'bold'),head=(ui,size(9),'bold'),
           title=(disp,size(17),'bold'),kpi=(disp,size(19),'bold'),mono=(mono,size(9)))
    root.configure(bg=C['bg'])
    st=ttk.Style(root); st.theme_use('clam')
    st.configure('.',background=C['bg'],foreground=C['text'],font=F['ui'],bordercolor=C['border'],
                 lightcolor=C['bg'],darkcolor=C['bg'],troughcolor=C['bg'],focuscolor=C['bg'],
                 selectbackground=C['accent'],selectforeground='white',insertcolor=C['text'])
    st.configure('TFrame',background=C['bg']); st.configure('Card.TFrame',background=C['surface'])
    st.configure('TLabel',background=C['bg'],foreground=C['text'])
    st.configure('Muted.TLabel',foreground=C['muted'],font=F['small'])
    st.configure('Title.TLabel',font=F['title'])
    def button(name,bg,hover,fg):
        st.configure(name,background=bg,foreground=fg,bordercolor=bg,lightcolor=bg,darkcolor=bg,
                     relief='flat',padding=(px(14),px(6)),font=F['ui'])
        states=[('disabled',C['surface2']),('pressed',hover),('active',hover)]
        st.map(name,background=states,bordercolor=states,lightcolor=states,darkcolor=states,
               foreground=[('disabled',C['faint'])])
    button('TButton',C['raised'],C['hover'],C['text'])
    button('Accent.TButton',C['accent'],C['accent_hover'],'white')
    button('Ghost.TButton',C['surface'],C['raised'],C['muted'])
    st.configure('TEntry',fieldbackground=C['surface2'],foreground=C['text'],bordercolor=C['border'],
                 lightcolor=C['surface2'],darkcolor=C['surface2'],padding=(px(8),px(4)))
    st.map('TEntry',bordercolor=[('focus',C['accent'])],lightcolor=[('focus',C['accent'])])
    st.configure('Horizontal.TProgressbar',background=C['accent'],troughcolor=C['surface2'],
                 bordercolor=C['surface2'],lightcolor=C['accent'],darkcolor=C['accent'],thickness=px(4))
    st.configure('Treeview',background=C['surface'],fieldbackground=C['surface'],foreground=C['text'],
                 bordercolor=C['surface'],lightcolor=C['surface'],darkcolor=C['surface'],
                 rowheight=px(30),borderwidth=0,font=F['ui'])
    st.map('Treeview',background=[('selected',C['accent_soft'])],foreground=[('selected','white')])
    st.layout('Treeview',[('Treeview.treearea',{'sticky':'nswe'})])
    st.layout('Treeview.Item',[('Treeitem.padding',{'sticky':'nswe','children':[
        ('Treeitem.indicator',{'side':'left','sticky':''}),('Treeitem.image',{'side':'left','sticky':''}),
        ('Treeitem.text',{'side':'left','sticky':''})]})])
    st.configure('Treeview.Heading',background=C['surface'],foreground=C['muted'],bordercolor=C['border'],
                 lightcolor=C['surface'],darkcolor=C['surface'],relief='flat',padding=(px(8),px(7)),font=F['head'])
    st.map('Treeview.Heading',background=[('active',C['surface2'])],foreground=[('active',C['text'])])
    st.configure('TNotebook',background=C['bg'],borderwidth=0,tabmargins=(0,0,0,0),bordercolor=C['bg'],
                 lightcolor=C['bg'],darkcolor=C['bg'])
    st.layout('TNotebook.Tab',[('Notebook.tab',{'sticky':'nswe','children':[('Notebook.padding',{'side':'top',
        'sticky':'nswe','children':[('Notebook.label',{'side':'top','sticky':''})]})]})])
    st.configure('TNotebook.Tab',background=C['bg'],foreground=C['muted'],padding=(px(16),px(8)),
                 bordercolor=C['bg'],lightcolor=C['bg'],darkcolor=C['bg'],font=F['ui'])
    st.map('TNotebook.Tab',background=[('selected',C['surface']),('active',C['surface2'])],
           foreground=[('selected',C['text']),('active',C['text'])],
           bordercolor=[('selected',C['surface'])],lightcolor=[('selected',C['surface'])],
           expand=[('selected',(0,0,0,0))])
    for o in ('Vertical','Horizontal'):
        st.layout(f'{o}.TScrollbar',[(f'{o}.Scrollbar.trough',{'sticky':'nswe','children':[
            (f'{o}.Scrollbar.thumb',{'expand':'1','sticky':'nswe'})]})])
        st.configure(f'{o}.TScrollbar',troughcolor=C['surface'],background=C['raised'],bordercolor=C['surface'],
                     lightcolor=C['raised'],darkcolor=C['raised'],arrowsize=px(9),gripcount=0)
        st.map(f'{o}.TScrollbar',background=[('active',C['hover'])],lightcolor=[('active',C['hover'])],
               darkcolor=[('active',C['hover'])])
    st.configure('TPanedwindow',background=C['bg']); st.configure('Sash',sashthickness=px(10),gripcount=0,
                 background=C['bg'],bordercolor=C['bg'],lightcolor=C['bg'],darkcolor=C['bg'])
    return px,F


def gui():
    import tkinter as tk
    from tkinter import ttk,messagebox
    setup_dpi()
    root=tk.Tk(); root.title(f'CARTEL ALGOS SCANNER {VERSION} | Исследование рынка')
    px,F=apply_theme(root)
    root.geometry(f'{min(px(1420),root.winfo_screenwidth()-px(60))}x{min(px(920),root.winfo_screenheight()-px(90))}')
    root.minsize(px(980),px(640)); dark_titlebar(root)

    def card(parent,title=None):
        """Bordered surface. Returns (outer, body, header-or-None)."""
        outer=tk.Frame(parent,bg=C['surface'],highlightthickness=1,highlightbackground=C['border'],highlightcolor=C['border'])
        body=tk.Frame(outer,bg=C['surface']); body.pack(fill='both',expand=True,padx=px(14),pady=px(12))
        header=None
        if title:
            header=tk.Frame(body,bg=C['surface']); header.pack(fill='x',pady=(0,px(10)))
            tk.Label(header,text=title,bg=C['surface'],fg=C['text'],font=F['bold']).pack(side='left')
        return outer,body,header
    def link(parent,text,command):
        l=tk.Label(parent,text=text,bg=parent['bg'],fg=C['accent'],font=F['small'],cursor='hand2')
        l.bind('<Button-1>',lambda e:command()); l.bind('<Enter>',lambda e:l.config(fg=C['accent_hover']))
        l.bind('<Leave>',lambda e:l.config(fg=C['accent'])); return l
    def chip(parent,text,var,on_bg=C['accent_soft'],on_border=C['accent']):
        """Toggle pill bound to a BooleanVar."""
        l=tk.Label(parent,text=text,font=F['ui'],padx=px(12),pady=px(4),cursor='hand2',bd=0,highlightthickness=1)
        def paint(*_):
            on=var.get()
            l.config(bg=on_bg if on else C['surface2'],fg=C['text'] if on else C['muted'],
                     highlightbackground=on_border if on else C['border'],highlightcolor=on_border if on else C['border'])
        l.bind('<Button-1>',lambda e:var.set(not var.get())); var.trace_add('write',paint); paint(); return l

    main=ttk.Frame(root,padding=(px(18),px(14))); main.pack(fill='both',expand=True)

    # Header: brand on the left, state and actions on the right.
    head=ttk.Frame(main); head.pack(fill='x')
    brand=ttk.Frame(head); brand.pack(side='left')
    line=ttk.Frame(brand); line.pack(anchor='w')
    ttk.Label(line,text='CARTEL',style='Title.TLabel',foreground=C['accent']).pack(side='left')
    ttk.Label(line,text='  Algos Scanner',style='Title.TLabel').pack(side='left')
    tk.Label(line,text=f'v{VERSION}',bg=C['raised'],fg=C['muted'],font=F['small'],padx=px(7),pady=px(1)).pack(side='left',padx=(px(10),0),pady=(px(5),0))
    ttk.Label(brand,text='Повторяющиеся ценовые уровни  ·  свечи 1м + лента сделок  ·  только публичные данные, без ордеров',style='Muted.TLabel').pack(anchor='w',pady=(px(2),0))
    actions=ttk.Frame(head); actions.pack(side='right')
    out=queue.Queue(maxsize=2); stop=threading.Event(); thread=None; current_charts={}; current_rows={}; previous=set(); closing=False
    last_signal=['—','']
    start_btn=ttk.Button(actions,text='▶  Запустить',style='Accent.TButton'); start_btn.pack(side='right')
    stop_btn=ttk.Button(actions,text='■  Стоп',state='disabled'); stop_btn.pack(side='right',padx=(0,px(8)))
    sound=tk.BooleanVar(value=True)
    chip(actions,'Звук',sound).pack(side='right',padx=(0,px(8)))
    ttk.Button(actions,text='Справка',command=lambda:messagebox.showinfo('Как пользоваться',
        '1. Выбери биржи и параметры.\n2. Нажми «Запустить».\n3. «Кандидаты» — рисунок по свечам; «Подтверждённые» — рисунок и лента сделок.\n'
        '4. Выбери строку, чтобы увидеть график. Наведи курсор на график — цена и время.\n'
        '5. Щелчок по заголовку колонки — сортировка.\n\nСходство — оценка рисунка, не вероятность прибыли. Реальных ордеров нет.')).pack(side='right',padx=(0,px(8)))
    pill=tk.Label(actions,font=F['small'],padx=px(12),pady=px(5)); pill.pack(side='right',padx=(0,px(14)))
    def set_pill(state):
        text,fg,bg={'idle':('●  Остановлен',C['muted'],C['surface2']),'run':('●  Сканирование',C['green'],C['green_soft']),
                    'stopping':('●  Остановка…',C['amber'],C['amber_soft'])}[state]
        pill.config(text=text,fg=fg,bg=bg)
    set_pill('idle')

    # Exchanges and parameters, side by side.
    top=ttk.Frame(main); top.pack(fill='x',pady=(px(14),0)); top.columnconfigure(0,weight=3); top.columnconfigure(1,weight=2)
    exc,exb,exh=card(top,'Биржи  ·  бессрочные USDT / USDC'); exc.grid(row=0,column=0,sticky='nswe',padx=(0,px(12)))
    checks={n:tk.BooleanVar(value=True) for n in EXCHANGES}
    link(exh,'Снять все',lambda:[v.set(False) for v in checks.values()]).pack(side='right')
    link(exh,'Выбрать все',lambda:[v.set(True) for v in checks.values()]).pack(side='right',padx=(0,px(12)))
    chips=tk.Frame(exb,bg=C['surface']); chips.pack(fill='x')
    for i,name in enumerate(EXCHANGES):
        chip(chips,name,checks[name]).grid(row=i//6,column=i%6,padx=(0,px(8)),pady=(0,px(8)),sticky='we')
    prc,prcard,_=card(top,'Параметры поиска'); prc.grid(row=0,column=1,sticky='nswe')
    prb=tk.Frame(prcard,bg=C['surface']); prb.pack(fill='x'); fields={}
    specs=[('lo','Диапазон от, %'),('hi','Диапазон до, %'),('volume','Объём от, $'),('minutes','История, мин'),
           ('score','Сходство от, %'),('gap','Пауза до, сек'),('tolerance','Допуск, % диапазона'),('live_cap','Лент на биржу')]
    for i,(k,label) in enumerate(specs):
        cell=tk.Frame(prb,bg=C['surface']); cell.grid(row=i//4,column=i%4,sticky='we',padx=(0,px(10)),pady=(0,px(6)))
        prb.columnconfigure(i%4,weight=1)
        tk.Label(cell,text=label,bg=C['surface'],fg=C['muted'],font=F['small']).pack(anchor='w')
        fields[k]=tk.StringVar(value=f'{DEFAULT[k]:g}'); ttk.Entry(cell,textvariable=fields[k],width=10).pack(fill='x',pady=(px(2),0))

    # Key numbers.
    kpis=ttk.Frame(main); kpis.pack(fill='x',pady=(px(12),0)); kv={}
    for i,(k,title) in enumerate((('cand','Кандидаты'),('conf','Подтверждено'),('ex','Биржи в работе'),('last','Последний сигнал'))):
        kpis.columnconfigure(i,weight=1)
        o,b,_=card(kpis); o.grid(row=0,column=i,sticky='we',padx=(0 if i==0 else px(12),0))
        tk.Label(b,text=title,bg=C['surface'],fg=C['muted'],font=F['small']).pack(anchor='w')
        kv[k]=(tk.StringVar(value='—'),tk.StringVar(value=''))
        tk.Label(b,textvariable=kv[k][0],bg=C['surface'],fg=C['green'] if k=='conf' else C['text'],font=F['kpi']).pack(anchor='w')
        tk.Label(b,textvariable=kv[k][1],bg=C['surface'],fg=C['faint'],font=F['small']).pack(anchor='w')

    # Tables (upper) and chart (lower), resizable.
    pane=ttk.Panedwindow(main,orient='vertical'); pane.pack(fill='both',expand=True,pady=(px(14),0))
    upper=ttk.Frame(pane); lower=ttk.Frame(pane); pane.add(upper,weight=3); pane.add(lower,weight=2)
    tabs=ttk.Notebook(upper); tabs.pack(fill='both',expand=True)
    def page():
        f=tk.Frame(tabs,bg=C['surface'],highlightthickness=1,highlightbackground=C['border']); return f
    ctab,stab,xtab=page(),page(),page()
    tabs.add(ctab,text='Кандидаты  0'); tabs.add(stab,text='Подтверждённые  0'); tabs.add(xtab,text='Подключения')
    def treebox(parent,cols,heads,widths,anchors,stretch):
        box=tk.Frame(parent,bg=C['surface']); box.pack(fill='both',expand=True,padx=px(4),pady=px(4))
        t=ttk.Treeview(box,columns=cols,show='headings',selectmode='browse')
        sb=ttk.Scrollbar(box,orient='vertical',command=t.yview); h=ttk.Scrollbar(box,orient='horizontal',command=t.xview)
        t.configure(yscrollcommand=sb.set,xscrollcommand=h.set)
        sb.pack(side='right',fill='y'); h.pack(side='bottom',fill='x'); t.pack(fill='both',expand=True)
        for c,hd,w,a in zip(cols,heads,widths,anchors):
            t.heading(c,text=hd,anchor=a); t.column(c,width=px(w),minwidth=px(56),anchor=a,stretch=c==stretch)
        t.tag_configure('odd',background=C['stripe']); t.tag_configure('confirmed',foreground=C['green'])
        t.tag_configure('muted',foreground=C['muted']); t.tag_configure('error',foreground=C['red'])
        return t
    cols=('exchange','symbol','range','score','low','high','volume','moves','gap','status')
    heads=('Биржа','Контракт','Диапазон %','Сходство %','Низ','Верх','Общий объём $','Переходы','Пауза, сек','Причина / статус')
    widths=(105,165,110,115,105,105,210,95,100,360)
    anchors=('w','w','e','e','e','e','e','e','e','w')
    candidates=treebox(ctab,cols,heads,widths,anchors,'status'); signals=treebox(stab,cols,heads,widths,anchors,'status')
    status=treebox(xtab,('ex','st'),('Биржа','Статус'),(140,1100),('w','w'),'st')

    chc,chb,chh=card(lower); chc.pack(fill='both',expand=True)
    chart_title=tk.StringVar(); chart_sub=tk.StringVar()
    titles=tk.Frame(chb,bg=C['surface']); titles.pack(fill='x')
    tk.Label(titles,textvariable=chart_title,bg=C['surface'],fg=C['text'],font=F['bold']).pack(side='left')
    tk.Label(titles,textvariable=chart_sub,bg=C['surface'],fg=C['muted'],font=F['small']).pack(side='left',padx=(px(10),0))
    legend=tk.Frame(titles,bg=C['surface']); legend.pack(side='right')
    for sym,col,txt in (('■',C['accent_soft'],'диапазон'),('━',C['accent'],'границы'),('●',C['amber'],'сделки')):
        tk.Label(legend,text=sym,bg=C['surface'],fg=col,font=F['small']).pack(side='left')
        tk.Label(legend,text=txt,bg=C['surface'],fg=C['faint'],font=F['small']).pack(side='left',padx=(px(3),px(12)))
    canvas=tk.Canvas(chb,bg=C['surface'],height=px(210),highlightthickness=0); canvas.pack(fill='both',expand=True,pady=(px(6),0))

    foot=ttk.Frame(main); foot.pack(fill='x',pady=(px(10),0))
    msg=tk.StringVar(value='Выберите биржи и нажмите «Запустить».')
    ttk.Label(foot,textvariable=msg,style='Muted.TLabel').pack(anchor='w')
    log=tk.Text(main,height=3,wrap='none',state='disabled',bg=C['bg'],fg=C['faint'],relief='flat',bd=0,
                font=F['mono'],highlightthickness=0); log.pack(fill='x',pady=(px(4),0))

    def start():
        nonlocal thread,stop,previous
        if thread and thread.is_alive():return
        names=[n for n,v in checks.items() if v.get()]
        try:
            cfg={k:float(v.get().replace(',','.')) for k,v in fields.items()}
            if not all(math.isfinite(v) for v in cfg.values()) or not names or not 0<cfg['lo']<cfg['hi']<=100 or not 0<=cfg['volume'] or not 5<=cfg['minutes']<=120 or not 0<=cfg['score']<=100 or not 1<=cfg['gap']<=3600 or not 1<=cfg['tolerance']<=30 or not 1<=cfg['live_cap']<=100: raise ValueError()
            cfg['minutes']=int(cfg['minutes']); cfg['live_cap']=int(cfg['live_cap'])
        except ValueError:
            messagebox.showerror('Настройки','Проверь биржи и числа: диапазон 0 < от < до ≤ 100, история 5–120 мин, сходство 0–100, пауза 1–3600 сек, допуск 1–30%, ленты 1–100.'); return
        while not out.empty():
            try:out.get_nowait()
            except queue.Empty:break
        previous=set(); stop=threading.Event(); thread=threading.Thread(target=Engine(names,cfg,out,stop).thread,daemon=True); thread.start()
        start_btn.config(state='disabled'); stop_btn.config(state='normal'); set_pill('run'); msg.set('Загрузка рынков…')
        tabs.select(xtab)
    def halt(): stop.set(); msg.set('Остановка…'); stop_btn.config(state='disabled'); set_pill('stopping')
    start_btn.config(command=start); stop_btn.config(command=halt)

    selected=[None]; sort_col=['score']; descending=[True]
    def mark_sorted():
        for tree in (candidates,signals):
            for c,hd in zip(cols,heads):
                tree.heading(c,text=(('▼ ' if descending[0] else '▲ ') if c==sort_col[0] else '')+hd)
    def sort_by(col):
        if sort_col[0]==col:descending[0]=not descending[0]
        else:sort_col[0]=col; descending[0]=True
        mark_sorted(); refresh_rows()
    for tree in (candidates,signals):
        for c in cols:tree.heading(c,command=lambda c=c:sort_by(c))
    mark_sorted()

    view={}; mouse=[None]
    def price_tag(Y,text,bg,fg='white',tag=None):
        t=canvas.create_text(view['right']+px(10),Y,text=text,fill=fg,font=F['small'],anchor='w',tags=tag)
        x1,y1,x2,y2=canvas.bbox(t)
        canvas.tag_lower(canvas.create_rectangle(x1-px(5),y1-px(2),x2+px(5),y2+px(2),fill=bg,outline='',tags=tag),t)
    def chart():
        canvas.delete('all'); view.clear(); key=selected[0]; data=current_charts.get(key)
        W=max(canvas.winfo_width(),100); H=max(canvas.winfo_height(),100)
        if not data:
            chart_title.set('График'); chart_sub.set('')
            canvas.create_text(W/2,H/2-px(10),text='Контракт не выбран',fill=C['muted'],font=F['bold'])
            canvas.create_text(W/2,H/2+px(12),text='Выберите строку в таблице: свечи 1м, границы диапазона и сделки',fill=C['faint'],font=F['small']); return
        rows,p,trades=data; rows=list(rows); trades=[x for x in trades if x[0]>=p['start']]
        if not rows:return
        chart_title.set(f'{key[0]}  ·  {key[1]}')
        chart_sub.set(f'диапазон {p["range"]:.3f}%   ·   сходство {p["score"]:.0f}%   ·   1м')
        left=px(8); right=W-px(92); top=px(10); bottom=H-px(24)
        lo=min([r[3] for r in rows]+[p['low']]); hi=max([r[2] for r in rows]+[p['high']]); pad=max((hi-lo)*.08,hi*1e-8); lo-=pad; hi+=pad
        start_t=rows[0][0]; end_t=max(rows[-1][0]+60000,max((x[0] for x in trades),default=0)); span=max(60000,end_t-start_t)
        view.update(left=left,right=right,top=top,bottom=bottom,lo=lo,hi=hi,start=start_t,span=span)
        def x(t):return left+(right-left)*(t-start_t)/span
        def y(v):return bottom-(bottom-top)*(v-lo)/(hi-lo)
        last=rows[-1]; tagged=(y(p['high']),y(p['low']),y(last[4]))
        for i in range(5):
            v=lo+(hi-lo)*i/4; Y=y(v); canvas.create_line(left,Y,right,Y,fill=C['grid'])
            if all(abs(Y-T)>px(16) for T in tagged):  # keep the axis readable under the price tags
                canvas.create_text(right+px(10),Y,text=f'{v:.8g}',fill=C['faint'],font=F['small'],anchor='w')
        canvas.create_rectangle(left,y(p['high']),right,y(p['low']),fill=C['accent_soft'],outline='')
        for val in (p['low'],p['high']):canvas.create_line(left,y(val),right,y(val),fill=C['accent'],dash=(6,4),width=max(1,px(1.4)))
        bw=max(px(2),min(px(12),(right-left)*60000/span*.62))
        for t,o,h,l,c,v in rows:
            X=x(t+30000); color=C['green'] if c>=o else C['red']; canvas.create_line(X,y(h),X,y(l),fill=color,width=max(1,px(1)))
            y1,y2=sorted((y(o),y(c))); canvas.create_rectangle(X-bw/2,y1,X+bw/2,max(y1+1,y2),fill=color,outline='')
        r=px(1.7)
        for t,pr,cost in trades:
            if start_t<=t<=end_t and lo<=pr<=hi:canvas.create_oval(x(t)-r,y(pr)-r,x(t)+r,y(pr)+r,fill=C['amber'],outline='')
        for i in range(5):
            t=start_t+span*i/4; canvas.create_text(x(t),H-px(9),text=datetime.fromtimestamp(t/1000).strftime('%H:%M'),
                                                   fill=C['faint'],font=F['small'],anchor='w' if i==0 else 'e' if i==4 else 'center')
        price_tag(y(p['high']),f'{p["high"]:.8g}',C['accent']); price_tag(y(p['low']),f'{p["low"]:.8g}',C['accent'])
        price_tag(y(last[4]),f'{last[4]:.8g}',C['green'] if last[4]>=last[1] else C['red'],'#0e1016')
        if mouse[0]:hover(*mouse[0])
    def hover(ex,ey):
        canvas.delete('hover'); mouse[0]=(ex,ey); v=view
        if not v or not (v['left']<=ex<=v['right'] and v['top']<=ey<=v['bottom']):return
        canvas.create_line(ex,v['top'],ex,v['bottom'],fill=C['faint'],dash=(2,3),tags='hover')
        canvas.create_line(v['left'],ey,v['right'],ey,fill=C['faint'],dash=(2,3),tags='hover')
        price=v['lo']+(v['bottom']-ey)/(v['bottom']-v['top'])*(v['hi']-v['lo'])
        t=v['start']+(ex-v['left'])/(v['right']-v['left'])*v['span']
        price_tag(ey,f'{price:.8g}',C['raised'],C['text'],'hover')
        tt=canvas.create_text(ex,v['bottom']+px(10),text=datetime.fromtimestamp(t/1000).strftime('%H:%M:%S'),fill=C['text'],font=F['small'],tags='hover')
        x1,y1,x2,y2=canvas.bbox(tt); canvas.tag_lower(canvas.create_rectangle(x1-px(5),y1-px(1),x2+px(5),y2+px(1),fill=C['raised'],outline='',tags='hover'),tt)
    canvas.bind('<Motion>',lambda e:hover(e.x,e.y))
    canvas.bind('<Leave>',lambda e:(mouse.__setitem__(0,None),canvas.delete('hover')))
    canvas.bind('<Configure>',lambda e:chart())
    def choose(tree):
        s=tree.selection()
        if s:
            vals=tree.item(s[0],'values'); selected[0]=(vals[0],vals[1]); chart()
    candidates.bind('<<TreeviewSelect>>',lambda e:choose(candidates)); signals.bind('<<TreeviewSelect>>',lambda e:choose(signals))

    def fmt(r):
        vol='—' if r['volume'] is None else f'{r["volume"]:,.0f}'.replace(',',' ')+f'  ({r["volume_src"]})'
        return (r['exchange'],r['symbol'],f'{r["range"]:.3f}',f'{r["score"]:.0f}',f'{r["low"]:.9g}',f'{r["high"]:.9g}',vol,r['moves'],f'{r["trade_gap"]:.1f}' if r['moves'] else '—',r['status'])
    def row_tags(i,r):
        tags=['odd'] if i%2 else []
        if r['confirmed']:tags.append('confirmed')
        elif r['status'].startswith(('Старый','Слабое','Мало','Объём неизвестен')):tags.append('muted')
        return tuple(tags)
    def refresh_rows():
        key=sort_col[0]; key={'gap':'trade_gap'}.get(key,key)
        def sorter(r):
            v=r.get(key); return -1 if v is None else v
        rows=sorted(current_rows.values(),key=sorter,reverse=descending[0]); n=0
        for tree,only in ((candidates,False),(signals,True)):
            wanted={}
            for r in rows:
                if only and not r['confirmed']:continue
                wanted[r['exchange']+'|'+r['symbol']]=r
            for iid in tree.get_children():
                if iid not in wanted:tree.delete(iid)
            for i,(iid,r) in enumerate(wanted.items()):
                if tree.exists(iid):tree.item(iid,values=fmt(r),tags=row_tags(i,r)); tree.move(iid,'',i)
                else:tree.insert('',i,iid=iid,values=fmt(r),tags=row_tags(i,r))
            if only:n=len(wanted)
        tabs.tab(ctab,text=f'Кандидаты  {len(rows)}'); tabs.tab(stab,text=f'Подтверждённые  {n}')
    def tick():
        nonlocal current_rows,current_charts,previous
        if closing:return
        latest=None
        while not out.empty():
            try:latest=out.get_nowait()
            except queue.Empty:break
        if latest:
            states,rows,current_charts,logs=latest; current_rows={(r['exchange'],r['symbol']):r for r in rows}
            for i,(n,s) in enumerate(states.items()):
                tags=(('odd',) if i%2 else ())+(('error',) if s.startswith('Ошибка') else ())
                if status.exists(n):status.item(n,values=(n,s),tags=tags)
                else:status.insert('','end',iid=n,values=(n,s),tags=tags)
            for n in status.get_children():
                if n not in states:status.delete(n)
            refresh_rows(); chart(); confirmed={k for k,r in current_rows.items() if r['confirmed']}
            fresh=confirmed-previous
            if fresh:
                k=sorted(fresh)[0]; last_signal[:]=[datetime.now().strftime('%H:%M:%S'),f'{k[0]} · {k[1]}']
                if sound.get():root.bell()
            previous=confirmed
            failed=sum(1 for s in states.values() if s.startswith('Ошибка'))
            kv['cand'][0].set(str(len(rows))); kv['cand'][1].set('рисунок по свечам')
            kv['conf'][0].set(str(len(confirmed))); kv['conf'][1].set('рисунок + лента сделок')
            kv['ex'][0].set(f'{len(states)-failed} / {len(states)}'); kv['ex'][1].set(f'ошибок подключения: {failed}' if failed else 'все подключены')
            kv['last'][0].set(last_signal[0]); kv['last'][1].set(last_signal[1])
            msg.set(f'Кандидатов: {len(rows)}  ·  подтверждено: {len(confirmed)}  ·  свечи 1м, не торговый сигнал')
            log.config(state='normal'); log.delete('1.0','end'); log.insert('end','\n'.join(logs)); log.see('end'); log.config(state='disabled')
        if thread and not thread.is_alive() and str(start_btn['state'])=='disabled':
            start_btn.config(state='normal'); stop_btn.config(state='disabled'); set_pill('idle')
            if not current_rows:msg.set('Остановлено.')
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
