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
    from scanner import VERSION
except Exception:
    VERSION=''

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
    if sys.platform=='darwin': font,mono='Helvetica Neue','Menlo'
    else: font,mono='Segoe UI','Consolas'
    title=('CARTEL ALGOS '+VERSION).strip()
    root=tk.Tk(); root.title('CARTEL • Запуск'); root.geometry('620x365'); root.minsize(540,320)
    root.configure(bg='#101521')
    st=ttk.Style(root); st.theme_use('clam'); st.configure('TFrame',background='#101521'); st.configure('TLabel',background='#101521',foreground='#e5e9f4',font=(font,10)); st.configure('Title.TLabel',foreground='#b79aff',font=(font,22,'bold')); st.configure('TButton',font=(font,10),padding=6); st.configure('Horizontal.TProgressbar',background='#9463df',troughcolor='#293146')
    frame=ttk.Frame(root,padding=20); frame.pack(fill='both',expand=True)
    ttk.Label(frame,text=title,style='Title.TLabel').pack(anchor='w')
    status=tk.StringVar(value='Проверяем Python и библиотеки…'); ttk.Label(frame,textvariable=status).pack(anchor='w',pady=(8,8))
    ttk.Label(frame,text='Python '+sys.version.split()[0],wraplength=550).pack(anchor='w')
    bar=ttk.Progressbar(frame,mode='indeterminate'); bar.pack(fill='x',pady=12); bar.start(12)
    txt=tk.Text(frame,height=7,bg='#1a2233',fg='#d6def1',font=(mono,9),relief='flat',wrap='word',state='disabled'); txt.pack(fill='both',expand=True)
    buttons=ttk.Frame(frame); buttons.pack(fill='x',pady=(10,0))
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
                if not (BASE/'scanner.py').is_file():raise RuntimeError('Не найден scanner.py. Распакуйте весь архив.')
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
