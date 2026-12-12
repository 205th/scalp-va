# -*- coding: utf-8 -*-
"""CARTEL ALGOS — entry point and interface: scanners for the five strategies of TT/strategies.docx.
Stage 1: public market data only. No orders, no API keys. Analysis lives in the cartel/ package."""
import math, os, queue, sys, threading, traceback
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cartel import VERSION
from cartel.common import EXCHANGES, DATA_DIR

SETTINGS=DATA_DIR/'settings.json'
def load_settings():
    """Exchanges, strategies and parameters from the last session; {} when absent or unreadable."""
    import json
    try:
        data=json.loads(SETTINGS.read_text(encoding='utf-8'))
        return data if isinstance(data,dict) else {}
    except (OSError,ValueError): return {}

def save_settings(data):
    import json
    try:
        tmp=SETTINGS.with_suffix('.tmp'); tmp.write_text(json.dumps(data,ensure_ascii=False,indent=1),encoding='utf-8'); os.replace(tmp,SETTINGS)
    except OSError: pass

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
    from cartel.engine import Hub,STRATEGIES
    setup_dpi()
    root=tk.Tk(); root.title(f'CARTEL ALGOS {VERSION} | Сканеры стратегий')
    px,F=apply_theme(root)
    root.geometry(f'{min(px(1480),root.winfo_screenwidth()-px(60))}x{min(px(960),root.winfo_screenheight()-px(90))}')
    root.minsize(px(1040),px(680)); dark_titlebar(root)
    COL=lambda name:C.get(name,C['text'])
    saved=load_settings()
    def remembered(group,key,default):
        v=(saved.get(group) or {}).get(key) if isinstance(saved.get(group),dict) else None
        return default if v is None or type(v)!=type(default) else v

    def card(parent,title=None):
        outer=tk.Frame(parent,bg=C['surface'],highlightthickness=1,highlightbackground=C['border'],highlightcolor=C['border'])
        body=tk.Frame(outer,bg=C['surface']); body.pack(fill='both',expand=True,padx=px(14),pady=px(10))
        header=None
        if title:
            header=tk.Frame(body,bg=C['surface']); header.pack(fill='x',pady=(0,px(8)))
            tk.Label(header,text=title,bg=C['surface'],fg=C['text'],font=F['bold']).pack(side='left')
        return outer,body,header
    def link(parent,text,command):
        l=tk.Label(parent,text=text,bg=parent['bg'],fg=C['accent'],font=F['small'],cursor='hand2')
        l.bind('<Button-1>',lambda e:command()); l.bind('<Enter>',lambda e:l.config(fg=C['accent_hover']))
        l.bind('<Leave>',lambda e:l.config(fg=C['accent'])); return l
    def chip(parent,text,var):
        l=tk.Label(parent,text=text,font=F['ui'],padx=px(12),pady=px(4),cursor='hand2',bd=0,highlightthickness=1)
        def paint(*_):
            on=var.get()
            l.config(bg=C['accent_soft'] if on else C['surface2'],fg=C['text'] if on else C['muted'],
                     highlightbackground=C['accent'] if on else C['border'],highlightcolor=C['accent'] if on else C['border'])
        l.bind('<Button-1>',lambda e:var.set(not var.get())); var.trace_add('write',paint); paint(); return l

    main=ttk.Frame(root,padding=(px(18),px(12))); main.pack(fill='both',expand=True)
    # ---- header
    head=ttk.Frame(main); head.pack(fill='x')
    brand=ttk.Frame(head); brand.pack(side='left')
    line=ttk.Frame(brand); line.pack(anchor='w')
    ttk.Label(line,text='CARTEL',style='Title.TLabel',foreground=C['accent']).pack(side='left')
    ttk.Label(line,text='  Algos',style='Title.TLabel').pack(side='left')
    tk.Label(line,text=f'v{VERSION}',bg=C['raised'],fg=C['muted'],font=F['small'],padx=px(7),pady=px(1)).pack(side='left',padx=(px(10),0),pady=(px(5),0))
    ttk.Label(brand,text='Сканеры 5 стратегий по ТЗ  ·  только публичные данные  ·  ордера не выставляются',style='Muted.TLabel').pack(anchor='w',pady=(px(2),0))
    actions=ttk.Frame(head); actions.pack(side='right')
    out=queue.Queue(maxsize=2); stop=threading.Event(); thread=None; closing=False
    snap={'status':{},'progress':{},'notes':{},'rows':{},'charts':{},'logs':[]}
    start_btn=ttk.Button(actions,text='▶  Запустить',style='Accent.TButton'); start_btn.pack(side='right')
    stop_btn=ttk.Button(actions,text='■  Стоп',state='disabled'); stop_btn.pack(side='right',padx=(0,px(8)))
    sound=tk.BooleanVar(value=saved.get('sound') is not False); chip(actions,'Звук',sound).pack(side='right',padx=(0,px(8)))
    ttk.Button(actions,text='Справка',command=lambda:messagebox.showinfo('Как пользоваться',
        '1. Выберите биржи и стратегии, при необходимости поправьте параметры на вкладках.\n2. Нажмите «Запустить».\n'
        '3. Зелёные строки — кандидаты, прошедшие все фильтры ТЗ; у остальных в последней колонке причина.\n'
        '4. Щелчок по строке — график. Наведите курсор на график — значение и время.\n'
        '5. Сигналы пишутся в CSV (signals_s1_spread.csv … signals_s5_spikes.csv) рядом с журналом.\n\n'
        'Это этап 1: только сканирование публичных данных. Реальных ордеров нет. Параметры «требует теста» из ТЗ — заготовки.')).pack(side='right',padx=(0,px(8)))
    pill=tk.Label(actions,font=F['small'],padx=px(12),pady=px(5)); pill.pack(side='right',padx=(0,px(14)))
    def set_pill(state):
        text,fg,bg={'idle':('●  Остановлен',C['muted'],C['surface2']),'run':('●  Сканирование',C['green'],C['green_soft']),
                    'stopping':('●  Остановка…',C['amber'],C['amber_soft'])}[state]
        pill.config(text=text,fg=fg,bg=bg)
    set_pill('idle')

    # ---- exchanges + strategies
    top=ttk.Frame(main); top.pack(fill='x',pady=(px(12),0)); top.columnconfigure(0,weight=3); top.columnconfigure(1,weight=2)
    exc,exb,exh=card(top,'Биржи'); exc.grid(row=0,column=0,sticky='nswe',padx=(0,px(12)))
    checks={n:tk.BooleanVar(value=remembered('exchanges',n,n!='BitMart')) for n in EXCHANGES}
    link(exh,'Снять все',lambda:[v.set(False) for v in checks.values()]).pack(side='right')
    link(exh,'Выбрать все',lambda:[v.set(True) for v in checks.values()]).pack(side='right',padx=(0,px(12)))
    chips=tk.Frame(exb,bg=C['surface']); chips.pack(fill='x')
    for i,name in enumerate(EXCHANGES):
        chip(chips,name,checks[name]).grid(row=i//7,column=i%7,padx=(0,px(8)),pady=(0,px(6)),sticky='we')
    stc,stb,sth=card(top,'Стратегии'); stc.grid(row=0,column=1,sticky='nswe')
    enabled={m.ID:tk.BooleanVar(value=remembered('strategies',m.ID,True)) for m in STRATEGIES}
    link(sth,'Все',lambda:[v.set(True) for v in enabled.values()]).pack(side='right')
    link(sth,'Параметры по умолчанию',lambda:reset_params()).pack(side='right',padx=(0,px(12)))
    schips=tk.Frame(stb,bg=C['surface']); schips.pack(fill='x')
    for i,m in enumerate(STRATEGIES):
        chip(schips,m.SHORT,enabled[m.ID]).grid(row=i//3,column=i%3,padx=(0,px(8)),pady=(0,px(6)),sticky='we')

    # ---- KPI tiles: one per strategy + exchanges
    kpis=ttk.Frame(main); kpis.pack(fill='x',pady=(px(10),0)); kv={}
    tiles=[(m.ID,m.SHORT) for m in STRATEGIES]+[('ex','Биржи в работе')]
    for i,(k,title) in enumerate(tiles):
        kpis.columnconfigure(i,weight=1)
        o,b,_=card(kpis); o.grid(row=0,column=i,sticky='we',padx=(0 if i==0 else px(10),0))
        kv[k]=(tk.StringVar(value='—'),tk.StringVar(value=''))
        ws=[tk.Label(b,text=title,bg=C['surface'],fg=C['muted'],font=F['small']),
            tk.Label(b,textvariable=kv[k][0],bg=C['surface'],fg=C['green'] if k!='ex' else C['text'],font=F['kpi']),
            tk.Label(b,textvariable=kv[k][1],bg=C['surface'],fg=C['faint'],font=F['small'])]
        for w in ws: w.pack(anchor='w')
        if k!='ex':
            for w in (o,b,*ws):
                w.bind('<Button-1>',lambda e,k=k:tabs.select(tab_of[k])); w.config(cursor='hand2')

    # ---- tabs
    tabs=ttk.Notebook(main); tabs.pack(fill='both',expand=True,pady=(px(12),0))
    tab_of={}; S={}
    def treebox(parent,cols):
        box=tk.Frame(parent,bg=C['surface']); box.pack(fill='both',expand=True,padx=px(4),pady=px(4))
        t=ttk.Treeview(box,columns=[c[0] for c in cols],show='headings',selectmode='browse')
        sb=ttk.Scrollbar(box,orient='vertical',command=t.yview); h=ttk.Scrollbar(box,orient='horizontal',command=t.xview)
        t.configure(yscrollcommand=sb.set,xscrollcommand=h.set)
        sb.pack(side='right',fill='y'); h.pack(side='bottom',fill='x'); t.pack(fill='both',expand=True)
        for i,(c,hd,w,a,_) in enumerate(cols):
            t.heading(c,text=hd,anchor=a); t.column(c,width=px(w),minwidth=px(50),anchor=a,stretch=i==len(cols)-1)
        t.tag_configure('odd',background=C['stripe']); t.tag_configure('ok',foreground=C['green']); t.tag_configure('error',foreground=C['red'])
        return t
    for m in STRATEGIES:
        page=tk.Frame(tabs,bg=C['surface'],highlightthickness=1,highlightbackground=C['border'])
        tabs.add(page,text=f'{m.SHORT}  0'); tab_of[m.ID]=page
        st=S[m.ID]=dict(mod=m,page=page,fields={},selected=None,sort=None,desc=True,view={},mouse=None,count=(0,0))
        top_=tk.Frame(page,bg=C['surface']); top_.pack(fill='x',padx=px(12),pady=(px(10),px(4)))
        tk.Label(top_,text=m.TITLE,bg=C['surface'],fg=C['text'],font=F['bold']).pack(anchor='w')
        tk.Label(top_,text=m.DESC,bg=C['surface'],fg=C['muted'],font=F['small'],justify='left',wraplength=px(1300)).pack(anchor='w')
        grid=tk.Frame(top_,bg=C['surface']); grid.pack(fill='x',pady=(px(8),0))
        per=8
        for i,(k,label,default,lo,hi,is_int) in enumerate(m.PARAMS):
            cell=tk.Frame(grid,bg=C['surface']); cell.grid(row=i//per,column=i%per,sticky='w',padx=(0,px(14)),pady=(0,px(4)))
            tk.Label(cell,text=label,bg=C['surface'],fg=C['muted'],font=F['small']).pack(anchor='w')
            var=tk.StringVar(value=remembered('params',f'{m.ID}.{k}',f'{default:g}')); st['fields'][k]=var
            ttk.Entry(cell,textvariable=var,width=12).pack(anchor='w',pady=(px(2),0))
        st['note']=tk.StringVar(); st['prog']=tk.StringVar()
        tk.Label(top_,textvariable=st['note'],bg=C['surface'],fg=C['text'],font=F['small'],justify='left',wraplength=px(1300)).pack(anchor='w')
        tk.Label(top_,textvariable=st['prog'],bg=C['surface'],fg=C['faint'],font=F['small'],justify='left',wraplength=px(1300)).pack(anchor='w')
        pane=ttk.Panedwindow(page,orient='vertical'); pane.pack(fill='both',expand=True,padx=px(4),pady=(0,px(4)))
        up=tk.Frame(pane,bg=C['surface']); low=tk.Frame(pane,bg=C['surface']); pane.add(up,weight=3); pane.add(low,weight=2)
        st['tree']=treebox(up,m.COLUMNS)
        titles=tk.Frame(low,bg=C['surface']); titles.pack(fill='x',padx=px(12),pady=(px(6),0))
        st['ctitle']=tk.StringVar(value='График'); st['csub']=tk.StringVar()
        tk.Label(titles,textvariable=st['ctitle'],bg=C['surface'],fg=C['text'],font=F['bold']).pack(side='left')
        tk.Label(titles,textvariable=st['csub'],bg=C['surface'],fg=C['muted'],font=F['small']).pack(side='left',padx=(px(10),0))
        cv=tk.Canvas(low,bg=C['surface'],height=px(190),highlightthickness=0); cv.pack(fill='both',expand=True,padx=px(8),pady=(px(4),px(6)))
        st['canvas']=cv
        st['tree'].bind('<<TreeviewSelect>>',lambda e,st=st:choose(st))
        for c,hd,*_ in m.COLUMNS: st['tree'].heading(c,command=lambda c=c,st=st:sort_by(st,c))
        cv.bind('<Configure>',lambda e,st=st:draw(st)); cv.bind('<Motion>',lambda e,st=st:hover(st,e.x,e.y))
        cv.bind('<Leave>',lambda e,st=st:(st.__setitem__('mouse',None),st['canvas'].delete('hover')))
    xtab=tk.Frame(tabs,bg=C['surface'],highlightthickness=1,highlightbackground=C['border']); tabs.add(xtab,text='Подключения')
    status=treebox(xtab,[('ex','Биржа',140,'w',None),('st','Статус',1100,'w',None)])
    tabs.bind('<<NotebookTabChanged>>',lambda e:refresh_current())

    foot=ttk.Frame(main); foot.pack(fill='x',pady=(px(8),0))
    msg=tk.StringVar(value='Выберите биржи и стратегии, затем «Запустить».')
    ttk.Label(foot,textvariable=msg,style='Muted.TLabel').pack(anchor='w')
    log=tk.Text(main,height=3,wrap='none',state='disabled',bg=C['bg'],fg=C['faint'],relief='flat',bd=0,font=F['mono'],highlightthickness=0)
    log.pack(fill='x',pady=(px(4),0))

    # ---- formatting / sorting / tables
    def fmt_cell(v,f):
        if v is None or v=='': return '—'
        if f and isinstance(v,(int,float)):
            if f=='{:d}': return str(int(v))
            return f.format(v).replace(',',' ')
        return str(v)
    def sort_by(st,col):
        st['desc']=not st['desc'] if st['sort']==col else True; st['sort']=col; mark(st); refresh(st)
    def mark(st):
        for c,hd,*_ in st['mod'].COLUMNS:
            st['tree'].heading(c,text=(('▼ ' if st['desc'] else '▲ ') if c==st['sort'] else '')+hd)
    def ordered(st):
        rows=snap['rows'].get(st['mod'].ID,[]); key=st['sort'] or st['mod'].SORT
        def k(r):
            v=r.get(key); none=v is None
            return (bool(r.get('ok')) if st['sort'] is None else 0, not none, v if not none else 0)
        try: return sorted(rows,key=k,reverse=st['desc'])
        except TypeError: return rows
    def refresh(st):
        tree=st['tree']; rows=ordered(st); cols=st['mod'].COLUMNS
        wanted={}
        for r in rows: wanted[str(r['key'])]=r
        for iid in tree.get_children():
            if iid not in wanted: tree.delete(iid)
        for i,(iid,r) in enumerate(wanted.items()):
            vals=tuple(fmt_cell(r.get(c),f) for c,_,_,_,f in cols)
            tags=(('odd',) if i%2 else ())+(('ok',) if r.get('ok') else ())
            if tree.exists(iid): tree.item(iid,values=vals,tags=tags); tree.move(iid,'',i)
            else: tree.insert('',i,iid=iid,values=vals,tags=tags)
        draw(st)
    def current():
        sel=tabs.select()
        return next((st for st in S.values() if str(st['page'])==sel),None)
    def refresh_current():
        st=current()
        if st: refresh(st)
    def choose(st):
        s=st['tree'].selection()
        if s: st['selected']=s[0]; draw(st)

    # ---- charts
    def tag(cv,st,Y,text,bg,fg='white',t=None):
        i=cv.create_text(st['view']['right']+px(10),Y,text=text,fill=fg,font=F['small'],anchor='w',tags=t)
        x1,y1,x2,y2=cv.bbox(i); cv.tag_lower(cv.create_rectangle(x1-px(5),y1-px(2),x2+px(5),y2+px(2),fill=bg,outline='',tags=t),i)
    def draw(st):
        cv=st['canvas']; cv.delete('all'); st['view']={}
        data=snap['charts'].get(st['mod'].ID,{}); key=st['selected']
        d=next((v for k,v in data.items() if str(k)==key),None) if key else None
        W=max(cv.winfo_width(),100); H=max(cv.winfo_height(),80)
        if not d:
            st['ctitle'].set('График'); st['csub'].set('')
            cv.create_text(W/2,H/2,text='Выберите строку в таблице',fill=C['faint'],font=F['small']); return
        st['ctitle'].set(d.get('title','')); st['csub'].set(d.get('sub',''))
        if d['kind']=='bars': return draw_bars(cv,d,W,H)
        left=px(8); right=W-px(96); top=px(8); bottom=H-px(22)
        if d['kind']=='candles':
            rows=list(d['rows'])
            if not rows: return
            vals=[r[3] for r in rows]+[r[2] for r in rows]+[b[0] for b in d.get('bands',()) if b[0]]
            t0=rows[0][0]; t1=rows[-1][0]+d.get('tf',60000)
        else:
            pts=[p for s in d['series'] for p in s[2]]
            if len(pts)<2: return
            vals=[v for _,v in pts]; t0=min(t for t,_ in pts); t1=max(t for t,_ in pts)
        lo=min(vals); hi=max(vals); pad=max((hi-lo)*.08,hi*1e-6); lo-=pad; hi+=pad; span=max(1,t1-t0)
        st['view'].update(left=left,right=right,top=top,bottom=bottom,lo=lo,hi=hi,start=t0,span=span)
        x=lambda t:left+(right-left)*(t-t0)/span; y=lambda v:bottom-(bottom-top)*(v-lo)/(hi-lo)
        for i in range(5): Y=top+(bottom-top)*i/4; cv.create_line(left,Y,right,Y,fill=C['grid'])
        if d.get('zone'): cv.create_rectangle(left,y(d['zone'][1]),right,y(d['zone'][0]),fill=C['accent_soft'],outline='')
        tagged=[]
        if d['kind']=='candles':
            tf=d.get('tf',60000); bw=max(1,min(px(12),(right-left)*tf/span*.62))
            for t,o,h,l,c,v in rows:
                X=x(t+tf/2); col=C['green'] if c>=o else C['red']
                cv.create_line(X,y(h),X,y(l),fill=col); y1,y2=sorted((y(o),y(c))); cv.create_rectangle(X-bw/2,y1,X+bw/2,max(y1+1,y2),fill=col,outline='')
            r=px(1.6)
            for t,p in d.get('dots',()):
                if t0<=t<=t1 and lo<=p<=hi: cv.create_oval(x(t)-r,y(p)-r,x(t)+r,y(p)+r,fill=C['amber'],outline='')
            for t,p,col,*side in d.get('marks',()):
                if not t0<=t<=t1: continue
                up=not side or side[0]>0       # above a high: ▼ pointing at it; below a low: ▲
                cv.create_text(x(t+tf/2),y(p)+(-px(8) if up else px(8)),text='▼' if up else '▲',fill=COL(col),font=F['small'])
            for p,label,col in d.get('bands',()):
                if not p: continue
                cv.create_line(left,y(p),right,y(p),fill=COL(col),dash=(6,4)); tag(cv,st,y(p),f'{label} {p:.6g}',COL(col)); tagged.append(y(p))
            last=rows[-1][4]; tag(cv,st,y(last),f'{last:.6g}',C['raised'],C['text']); tagged.append(y(last))
        else:
            for label,col,pts in d['series']:
                if len(pts)>1:
                    cv.create_line(*[c for t,v in pts for c in (x(t),y(v))],fill=COL(col),width=max(1,px(1.5)))
                    tag(cv,st,y(pts[-1][1]),f'{label} {pts[-1][1]:.6g}',COL(col) if col!='muted' else C['raised'],'white' if col!='muted' else C['text']); tagged.append(y(pts[-1][1]))
        for i in range(5):
            v=lo+(hi-lo)*i/4; Y=y(v)
            if all(abs(Y-T)>px(14) for T in tagged): cv.create_text(right+px(10),Y,text=f'{v:.6g}',fill=C['faint'],font=F['small'],anchor='w')
        fmt_t='%H:%M' if span<2*86400000 else '%d.%m'
        for i in range(5):
            t=t0+span*i/4; cv.create_text(x(t),H-px(8),text=datetime.fromtimestamp(t/1000).strftime(fmt_t),fill=C['faint'],font=F['small'],
                                          anchor='w' if i==0 else 'e' if i==4 else 'center')
        if st['mouse']: hover(st,*st['mouse'])
    def draw_bars(cv,d,W,H):
        bars=d['bars'][:12]
        if not bars: return
        m=max(abs(v) for _,v,_ in bars) or 1; lw=px(190); mid=lw+(W-lw-px(80))/2; half=(W-lw-px(80))/2
        h=min(px(22),(H-px(10))/len(bars))
        cv.create_line(mid,0,mid,H,fill=C['grid'])
        for i,(label,v,col) in enumerate(bars):
            Y=px(6)+i*h+h/2
            cv.create_text(px(8),Y,text=label,fill=COL(col) if col!='muted' else C['text'],font=F['small'],anchor='w')
            x2=mid+half*v/m; cv.create_rectangle(min(mid,x2),Y-h*.3,max(mid,x2),Y+h*.3,fill=COL(col) if col!='muted' else C['raised'],outline='')
            cv.create_text(max(mid,x2)+px(6) if v>=0 else min(mid,x2)-px(6),Y,text=f'{v:+.2f}%',fill=C['muted'],font=F['small'],anchor='w' if v>=0 else 'e')
    def hover(st,ex,ey):
        cv=st['canvas']; cv.delete('hover'); st['mouse']=(ex,ey); v=st['view']
        if not v or not (v['left']<=ex<=v['right'] and v['top']<=ey<=v['bottom']): return
        cv.create_line(ex,v['top'],ex,v['bottom'],fill=C['faint'],dash=(2,3),tags='hover')
        cv.create_line(v['left'],ey,v['right'],ey,fill=C['faint'],dash=(2,3),tags='hover')
        price=v['lo']+(v['bottom']-ey)/(v['bottom']-v['top'])*(v['hi']-v['lo'])
        t=v['start']+(ex-v['left'])/(v['right']-v['left'])*v['span']
        tag(cv,st,ey,f'{price:.6g}',C['raised'],C['text'],'hover')
        i=cv.create_text(ex,v['bottom']+px(10),text=datetime.fromtimestamp(t/1000).strftime('%d.%m %H:%M:%S'),fill=C['text'],font=F['small'],tags='hover')
        x1,y1,x2,y2=cv.bbox(i); cv.tag_lower(cv.create_rectangle(x1-px(5),y1-px(1),x2+px(5),y2+px(1),fill=C['raised'],outline='',tags='hover'),i)

    # ---- run control
    def remember():
        """Persist what is on screen: exchanges, strategies, raw parameter text."""
        save_settings(dict(version=VERSION,sound=bool(sound.get()),
                           exchanges={n:bool(v.get()) for n,v in checks.items()},
                           strategies={k:bool(v.get()) for k,v in enabled.items()},
                           params={f'{sid}.{k}':v.get() for sid,st in S.items() for k,v in st['fields'].items()}))
    def reset_params():
        for m in STRATEGIES:
            for k,label,default,*_ in m.PARAMS: S[m.ID]['fields'][k].set(f'{default:g}')
        remember(); msg.set('Параметры сброшены к значениям из ТЗ.')
    def start():
        nonlocal thread,stop
        if thread and thread.is_alive(): return
        remember()
        names=[n for n,v in checks.items() if v.get()]; cfgs={}
        if not names: messagebox.showerror('Биржи','Выберите хотя бы одну биржу.'); return
        for m in STRATEGIES:
            if not enabled[m.ID].get(): continue
            cfg={}
            for k,label,default,lo,hi,is_int in m.PARAMS:
                try:
                    v=float(S[m.ID]['fields'][k].get().replace(',','.').replace(' ',''))
                    if not (math.isfinite(v) and lo<=v<=hi): raise ValueError
                except ValueError:
                    tabs.select(tab_of[m.ID])
                    messagebox.showerror('Параметры',f'{m.TITLE}\n«{label}»: число от {lo:g} до {hi:g}.'); return
                cfg[k]=int(round(v)) if is_int else v
            cfgs[m.ID]=cfg
        if not cfgs: messagebox.showerror('Стратегии','Выберите хотя бы одну стратегию.'); return
        while not out.empty():
            try: out.get_nowait()
            except queue.Empty: break
        stop=threading.Event(); hub=Hub(names,cfgs,out,stop); seen.clear()
        thread=threading.Thread(target=hub.thread,daemon=True); thread.start()
        start_btn.config(state='disabled'); stop_btn.config(state='normal'); set_pill('run'); msg.set('Подключение к биржам…')
        tabs.select(xtab)
    def halt(): stop.set(); msg.set('Остановка…'); stop_btn.config(state='disabled'); set_pill('stopping')
    start_btn.config(command=start); stop_btn.config(command=halt)
    seen=set()

    def tick():
        nonlocal snap
        if closing: return
        latest=None
        while not out.empty():
            try: latest=out.get_nowait()
            except queue.Empty: break
        if latest:
            snap=latest
            for i,(n,s) in enumerate(snap['status'].items()):
                tags=(('odd',) if i%2 else ())+(('error',) if s.startswith(('Ошибка','Пропущена')) else ())
                if status.exists(n): status.item(n,values=(n,s),tags=tags)
                else: status.insert('','end',iid=n,values=(n,s),tags=tags)
            total_ok=0; fresh=False
            for sid,st in S.items():
                rows=snap['rows'].get(sid,[]); ok=[r for r in rows if r.get('ok')]; total_ok+=len(ok)
                for r in ok:
                    k=(sid,str(r['key']))
                    if k not in seen: seen.add(k); fresh=True
                tabs.tab(st['page'],text=f'{st["mod"].SHORT}  {len(ok)}/{len(rows)}' if rows else f'{st["mod"].SHORT}  0')
                kv[sid][0].set(str(len(ok)) if sid in snap['rows'] else '—'); kv[sid][1].set(f'кандидатов {len(rows)}' if sid in snap['rows'] else 'выключена')
                st['note'].set(snap['notes'].get(sid,''))
                pr=snap['progress'].get(sid,{}); st['prog'].set('   ·   '.join(f'{n}: {p}' for n,p in pr.items()))
            bad=sum(1 for s in snap['status'].values() if s.startswith(('Ошибка','Пропущена')))
            kv['ex'][0].set(f'{len(snap["status"])-bad} / {len(snap["status"])}'); kv['ex'][1].set(f'с ошибками: {bad}' if bad else 'все подключены')
            if fresh and sound.get(): root.bell()
            msg.set(f'Сигналов (зелёных строк): {total_ok}  ·  только сканирование, ордеров нет')
            refresh_current()
            log.config(state='normal'); log.delete('1.0','end'); log.insert('end','\n'.join(snap['logs'])); log.see('end'); log.config(state='disabled')
        if thread and not thread.is_alive() and str(start_btn['state'])=='disabled':
            start_btn.config(state='normal'); stop_btn.config(state='disabled'); set_pill('idle'); msg.set('Остановлено.')
        root.after(1000,tick)
    def close():
        nonlocal closing
        closing=True; stop.set(); remember(); root.destroy()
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
