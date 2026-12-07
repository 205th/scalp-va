# -*- coding: utf-8 -*-
"""Graphical dependency installer and launcher for CARTEL ALGOS."""
import os, sys, subprocess, threading, queue, traceback
from pathlib import Path

BASE=Path(__file__).resolve().parent
DATA=Path(os.environ.get('CARTEL_DATA_DIR', str(BASE)))
DATA.mkdir(parents=True,exist_ok=True)
LOG=DATA/'startup.log'

def main():
    import tkinter as tk
    from tkinter import ttk, messagebox
    root=tk.Tk(); root.title('CARTEL • Запуск'); root.geometry('620x365'); root.minsize(540,320)
    root.configure(bg='#101521')
    st=ttk.Style(root); st.theme_use('clam'); st.configure('TFrame',background='#101521'); st.configure('TLabel',background='#101521',foreground='#e5e9f4',font=('Helvetica Neue',10)); st.configure('Title.TLabel',foreground='#b79aff',font=('Helvetica Neue',22,'bold')); st.configure('TButton',font=('Helvetica Neue',10),padding=6); st.configure('Horizontal.TProgressbar',background='#9463df',troughcolor='#293146')
    frame=ttk.Frame(root,padding=20); frame.pack(fill='both',expand=True)
    ttk.Label(frame,text='CARTEL ALGOS 2.1',style='Title.TLabel').pack(anchor='w')
    status=tk.StringVar(value='Проверяем Python и библиотеки…'); ttk.Label(frame,textvariable=status).pack(anchor='w',pady=(8,8))
    ttk.Label(frame,text='Python '+sys.version.split()[0],wraplength=550).pack(anchor='w')
    bar=ttk.Progressbar(frame,mode='indeterminate'); bar.pack(fill='x',pady=12); bar.start(12)
    txt=tk.Text(frame,height=7,bg='#1a2233',fg='#d6def1',font=('Menlo',9),relief='flat',wrap='word',state='disabled'); txt.pack(fill='both',expand=True)
    buttons=ttk.Frame(frame); buttons.pack(fill='x',pady=(10,0))
    q=queue.Queue(); result=[False]; running=[True]; canceled=[False]; proc=[None]
    def put(s): q.put(('line',str(s)))
    def python_exe():
        exe=Path(sys.executable)
        if exe.name.lower()=='pythonw.exe' and exe.with_name('python.exe').exists():return str(exe.with_name('python.exe'))
        return str(exe)
    def work():
        try:
            with LOG.open('a',encoding='utf-8') as f:
                def log(s):
                    f.write(str(s)+'\n'); f.flush(); put(s)
                log('Python: '+sys.executable)
                log('Папка: '+str(BASE))
                env=os.environ.copy(); env['PYTHONIOENCODING']='utf-8'; env['PIP_DISABLE_PIP_VERSION_CHECK']='1'
                flags=getattr(subprocess,'CREATE_NO_WINDOW',0)
                def run(args):
                    p=subprocess.Popen([python_exe(),*args],cwd=BASE,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding='utf-8',errors='replace',creationflags=flags)
                    proc[0]=p
                    for line in p.stdout: log(line.rstrip())
                    code=p.wait(); proc[0]=None; return code
                if not (BASE/'scanner.py').is_file():raise RuntimeError('Не найден scanner.py. Распакуйте весь архив.')
                if run(['-c','import ccxt.pro; import tkinter; print("CCXT ready")']):
                    if canceled[0]:return
                    q.put(('status','Установка CCXT — требуется интернет…'))
                    if run(['-m','pip','install','--disable-pip-version-check','ccxt>=4.5,<5']):raise RuntimeError('Не удалось установить библиотеки. См. startup.log.')
                    if canceled[0]:return
                    if run(['-c','import ccxt.pro; import tkinter; print("CCXT ready")']):raise RuntimeError('Проверка библиотеки не прошла.')
                log('Подготовка завершена.')
            if not canceled[0]:q.put(('done',True))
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
                if v:
                    result[0]=True; status.set('Готово. Открываем сканер…'); root.after(350,root.destroy); return
                status.set('Ошибка запуска. Откройте журнал startup.log.'); messagebox.showerror('CARTEL','Не удалось подготовить программу. Подробности в startup.log.',parent=root)
        if running[0]:root.after(100,poll)
    root.protocol('WM_DELETE_WINDOW',close); threading.Thread(target=work,daemon=True).start(); root.after(100,poll); root.mainloop()
    if result[0] and not canceled[0]:
        import scanner
        scanner.gui()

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
