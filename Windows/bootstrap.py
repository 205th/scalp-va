# -*- coding: utf-8 -*-
"""Graphical dependency installer and launcher for CARTEL ALGOS.

Flow:
  1. If this interpreter is not a virtual environment, create (or reuse) a private
     venv and install CCXT there, so the system Python is never modified and no
     administrator rights are needed. The macOS app already starts us inside a venv.
  2. If the venv cannot be created, fall back to this Python (pip, then pip --user).
  3. Start the scanner: in this process when CCXT lives here, otherwise as a
     separate windowless process of the venv interpreter.
"""
import os, sys, subprocess, threading, queue, traceback
from datetime import datetime
from pathlib import Path

BASE=Path(__file__).resolve().parent
CCXT_REQ='ccxt>=4.5,<5'
CHECK='import ccxt.pro, tkinter; print("CCXT", ccxt.pro.__version__)'
LOG_LIMIT=1_000_000  # bytes; the log is appended to and reset when it grows past this

def writable(folder):
    try:
        folder.mkdir(parents=True,exist_ok=True)
        probe=folder/'.cartel_write_test'
        probe.write_text('ok',encoding='utf-8'); probe.unlink()
        return True
    except OSError:
        return False

def app_home():
    """Per-user folder outside the program folder (venv and fallback data)."""
    if os.name=='nt':
        return Path(os.environ.get('LOCALAPPDATA') or Path.home()/'AppData'/'Local')/'Cartel Algos'
    if sys.platform=='darwin':
        return Path.home()/'Library'/'Application Support'/'Cartel Algos'
    return Path(os.environ.get('XDG_DATA_HOME') or Path.home()/'.local'/'share')/'cartel-algos'

def data_dir():
    # Explicit setting wins (macOS app). Otherwise keep files next to the program,
    # where users look for them, unless that folder is read-only.
    if os.environ.get('CARTEL_DATA_DIR'):
        d=Path(os.environ['CARTEL_DATA_DIR'])
    elif writable(BASE):
        d=BASE
    else:
        d=app_home()
    d.mkdir(parents=True,exist_ok=True)
    return d

DATA=data_dir()
os.environ['CARTEL_DATA_DIR']=str(DATA)  # inherited by scanner.py, also in a subprocess
LOG=DATA/'startup.log'
VENV=Path(os.environ.get('CARTEL_VENV') or app_home()/'venv')

try:
    import scanner as ui  # stdlib-only at import time: version and the shared dark theme
    VERSION=ui.VERSION
except Exception:
    ui=None; VERSION=''

def in_venv():
    return sys.prefix!=getattr(sys,'base_prefix',sys.prefix)

def console_python(exe):
    """pip and checks need python.exe; pythonw.exe has no stdout."""
    exe=Path(exe)
    if exe.name.lower()=='pythonw.exe' and exe.with_name('python.exe').exists():return exe.with_name('python.exe')
    return exe

def venv_python(gui=False):
    if os.name=='nt':
        return VENV/'Scripts'/('pythonw.exe' if gui else 'python.exe')
    return VENV/'bin'/'python'

def open_log_file():
    try:
        if LOG.exists() and LOG.stat().st_size>LOG_LIMIT: LOG.unlink()
    except OSError:pass
    return LOG.open('a',encoding='utf-8')

def main():
    import tkinter as tk
    from tkinter import ttk, messagebox
    title=('CARTEL ALGOS '+VERSION).strip()
    if ui: ui.setup_dpi()
    root=tk.Tk(); root.title('CARTEL • Запуск')
    if ui:
        px,F=ui.apply_theme(root); C=ui.C; ui.dark_titlebar(root)
    else:  # scanner.py could not be imported: plain dark fallback
        def px(v): return int(v)
        C=dict(bg='#0e1016',surface='#161923',accent='#7c5cff',muted='#8a92a6',faint='#5c6479',text='#e7e9f0')
        F=dict(ui=('Segoe UI',10),small=('Segoe UI',9),title=('Segoe UI',17,'bold'),mono=('Consolas',9))
        root.configure(bg=C['bg']); ttk.Style(root).theme_use('clam')
        for s in ('TFrame','TLabel'): ttk.Style(root).configure(s,background=C['bg'],foreground=C['text'])
    root.geometry(f'{px(640)}x{px(390)}'); root.minsize(px(540),px(330))
    frame=ttk.Frame(root,padding=(px(24),px(20))); frame.pack(fill='both',expand=True)
    line=ttk.Frame(frame); line.pack(anchor='w')
    ttk.Label(line,text='CARTEL',style='Title.TLabel',foreground=C['accent']).pack(side='left')
    ttk.Label(line,text='  Algos Scanner',style='Title.TLabel').pack(side='left')
    if VERSION: tk.Label(line,text='v'+VERSION,bg=C.get('raised',C['surface']),fg=C['muted'],font=F['small'],padx=px(7)).pack(side='left',padx=(px(10),0),pady=(px(5),0))
    status=tk.StringVar(value='Проверяем Python и библиотеки…')
    ttk.Label(frame,textvariable=status,font=F['ui']).pack(anchor='w',pady=(px(14),px(2)))
    ttk.Label(frame,text='Python '+sys.version.split()[0]+'  ·  '+sys.executable,foreground=C['faint'],font=F['small'],wraplength=px(580)).pack(anchor='w')
    bar=ttk.Progressbar(frame,mode='indeterminate'); bar.pack(fill='x',pady=(px(14),px(12))); bar.start(12)
    box=tk.Frame(frame,bg=C['surface'],highlightthickness=1,highlightbackground=C.get('border',C['surface'])); box.pack(fill='both',expand=True)
    txt=tk.Text(box,height=7,bg=C['surface'],fg=C['muted'],font=F['mono'],relief='flat',bd=0,wrap='word',state='disabled',highlightthickness=0,padx=px(10),pady=px(8)); txt.pack(fill='both',expand=True)
    buttons=ttk.Frame(frame); buttons.pack(fill='x',pady=(px(14),0))
    q=queue.Queue(); result=[None]; running=[True]; canceled=[False]; proc=[None]
    def put(s): q.put(('line',str(s)))
    def work():
        try:
            with open_log_file() as f:
                def log(s):
                    f.write(str(s)+'\n'); f.flush(); put(s)
                log(f'===== {datetime.now():%Y-%m-%d %H:%M:%S} | {title} =====')
                log('Python: '+sys.executable)
                log('Папка программы: '+str(BASE))
                log('Папка данных: '+str(DATA))
                env=os.environ.copy(); env['PYTHONIOENCODING']='utf-8'; env['PIP_DISABLE_PIP_VERSION_CHECK']='1'
                flags=getattr(subprocess,'CREATE_NO_WINDOW',0)
                def run(exe,args):
                    if canceled[0]:return 1
                    try:
                        p=subprocess.Popen([str(exe),*args],cwd=BASE,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding='utf-8',errors='replace',creationflags=flags)
                    except OSError as e:
                        log(f'Не удалось запустить {exe}: {e}'); return 1
                    proc[0]=p
                    for line in p.stdout: log(line.rstrip())
                    code=p.wait(); proc[0]=None; return code
                def pip(exe,*extra):
                    q.put(('status','Установка CCXT — требуется интернет…'))
                    return run(exe,['-m','pip','install','--disable-pip-version-check',*extra,CCXT_REQ])
                if not (BASE/'scanner.py').is_file() or not (BASE/'cartel'/'engine.py').is_file():
                    raise RuntimeError('Не найден scanner.py или папка cartel. Распакуйте весь архив, включая папки.')
                here=console_python(sys.executable)
                target=here
                if not in_venv():
                    vpy=venv_python()
                    if vpy.exists() and run(vpy,['-c','import tkinter'])==0:
                        log('Окружение: '+str(VENV))
                        target=vpy
                    else:
                        q.put(('status','Создаём окружение программы…'))
                        log('Создаём окружение: '+str(VENV))
                        if run(here,['-m','venv','--clear',str(VENV)])==0 and vpy.exists():
                            target=vpy
                        else:
                            log('Окружение создать не удалось, ставим CCXT в текущий Python.')
                if canceled[0]:return
                if run(target,['-c',CHECK]):
                    ok=pip(target)==0
                    if not ok and target==here and not in_venv():
                        log('Повтор установки в папку пользователя (--user)…')
                        ok=pip(target,'--user')==0
                    if canceled[0]:return
                    if not ok:raise RuntimeError('Не удалось установить библиотеки. См. startup.log.')
                    if run(target,['-c',CHECK]):raise RuntimeError('Проверка библиотеки не прошла.')
                log('Подготовка завершена.')
            if not canceled[0]:q.put(('done',None if target==here else target))
        except Exception as e:
            try:
                with LOG.open('a',encoding='utf-8') as f:f.write(traceback.format_exc())
            except OSError:pass
            if not canceled[0]:q.put(('line',str(e))); q.put(('done',False))
    def close():
        canceled[0]=True
        p=proc[0]
        if p and p.poll() is None:
            try:p.terminate()
            except OSError:pass
        root.destroy()
    ttk.Button(buttons,text='Закрыть',command=close).pack(side='right')
    def open_log():
        if LOG.exists():
            if os.name=='nt':os.startfile(str(LOG))
            elif sys.platform=='darwin':subprocess.Popen(['/usr/bin/open',str(LOG)])
            else:messagebox.showinfo('Журнал',str(LOG))
    ttk.Button(buttons,text='Открыть журнал',command=open_log).pack(side='left')
    def poll():
        while True:
            try:k,v=q.get_nowait()
            except queue.Empty:break
            if k=='line':
                txt.config(state='normal'); txt.insert('end',v+'\n'); txt.see('end'); txt.config(state='disabled')
            elif k=='status':status.set(v)
            elif k=='done':
                running[0]=False; bar.stop()
                if v is not False:
                    result[0]=('here',) if v is None else ('venv',v); status.set('Готово. Открываем сканер…'); root.after(350,root.destroy); return
                status.set('Ошибка запуска. Откройте журнал startup.log.'); messagebox.showerror('CARTEL','Не удалось подготовить программу. Подробности в startup.log.',parent=root)
        if running[0]:root.after(100,poll)
    root.protocol('WM_DELETE_WINDOW',close); threading.Thread(target=work,daemon=True).start(); root.after(100,poll); root.mainloop()
    if canceled[0] or not result[0]:return
    if result[0][0]=='here':
        import scanner
        scanner.gui()
    else:
        # Scanner runs in the venv interpreter; its output and crashes go to startup.log.
        exe=venv_python(gui=True)
        if not exe.exists():exe=result[0][1]
        log=open_log_file()
        subprocess.Popen([str(exe),str(BASE/'scanner.py')],cwd=BASE,stdout=log,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,
                         creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),close_fds=True)
        log.close()

if __name__=='__main__':
    try:main()
    except Exception:
        err=traceback.format_exc()
        try:
            with LOG.open('a',encoding='utf-8') as f:f.write(err)
        except OSError:pass
        if os.name=='nt':
            import ctypes
            ctypes.windll.user32.MessageBoxW(None,'Ошибка запуска. Подробности в startup.log:\n'+err[-900:],'CARTEL ALGOS',16)
        else:raise
