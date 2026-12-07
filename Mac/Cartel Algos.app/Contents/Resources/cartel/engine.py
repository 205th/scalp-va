# -*- coding: utf-8 -*-
"""Asyncio engine shared by all strategy scanners. Runs in a background thread; the GUI
receives immutable snapshots through a small queue."""
import asyncio, queue
from datetime import datetime
from . import common
from . import s1_spread, s2_lag, s3_basis, s4_grid, s5_spikes

STRATEGIES=(s1_spread,s2_lag,s3_basis,s4_grid,s5_spikes)
BY_ID={s.ID:s for s in STRATEGIES}

class Hub:
    """State shared by the scanners. Only the engine thread mutates it; publish() copies it."""
    def __init__(self,names,cfgs,out,stop):
        self.names=list(names); self.cfgs=cfgs; self.out=out; self.stop=stop
        self.ex={}; self.perps={}; self.spots={}
        self.status={n:'Ожидание…' for n in self.names}       # per exchange
        self.progress={sid:{} for sid in cfgs}                 # per strategy -> exchange -> text
        self.notes={sid:'' for sid in cfgs}                    # per strategy one-line status
        self.rows={sid:{} for sid in cfgs}                     # per strategy -> key -> row dict
        self.charts={sid:{} for sid in cfgs}                   # per strategy -> key -> chart data
        self.logs=[]
    # -- helpers for strategies
    def note(self,msg):
        self.logs.append(f'{datetime.now():%H:%M:%S} {msg}'); self.logs=self.logs[-120:]
    def put(self,sid,key,row,chart=None):
        row['key']=key; self.rows[sid][key]=row
        if chart is not None: self.charts[sid][key]=chart
    def drop(self,sid,key):
        self.rows[sid].pop(key,None); self.charts[sid].pop(key,None)
    def connected(self,names=None):
        return [n for n in (names or self.names) if n in self.ex]
    def publish(self):
        snap=dict(status=dict(self.status),progress={k:dict(v) for k,v in self.progress.items()},notes=dict(self.notes),
                  rows={k:[dict(r) for r in v.values()] for k,v in self.rows.items()},
                  charts={k:dict(v) for k,v in self.charts.items()},logs=list(self.logs))
        try: self.out.put_nowait(snap)
        except queue.Full:
            try: self.out.get_nowait()
            except queue.Empty: pass
            try: self.out.put_nowait(snap)
            except queue.Full: pass
    # -- lifecycle
    async def connect(self,name):
        try:
            self.status[name]='Подключение…'
            ex=common.make_exchange(name)
        except LookupError as e:
            self.status[name]='Пропущена: '+str(e); return
        except Exception as e:
            self.status[name]='Ошибка: '+str(e)[:160]; return
        for attempt in range(3):
            try:
                await ex.load_markets()
                self.perps[name]=common.perp_markets(ex); self.spots[name]=common.spot_markets(ex); self.ex[name]=ex
                ws='WebSocket' if ex.has.get('watchOrderBook') else 'только REST'
                self.status[name]=f'Подключено ({ws}): фьючерсов {len(self.perps[name])}, спот {len(self.spots[name])}'
                return
            except asyncio.CancelledError: raise
            except Exception as e:
                self.status[name]='Ошибка: '+str(e).split('\n')[0][:160]
                if self.stop.is_set(): break
                await common.sleep_unless(self.stop,5*(attempt+1))
        try: await ex.close()
        except Exception: pass
    async def run(self):
        await asyncio.gather(*(self.connect(n) for n in self.names))
        if not self.ex: self.note('Ни одна биржа не подключилась.')
        tasks=[asyncio.create_task(self.guard(BY_ID[sid],cfg)) for sid,cfg in self.cfgs.items()]
        try:
            while not self.stop.is_set() and any(not t.done() for t in tasks):
                self.publish(); await asyncio.sleep(1)
        finally:
            for t in tasks: t.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
            for ex in self.ex.values():
                try: await ex.close()
                except Exception: pass
            self.publish()
    async def guard(self,mod,cfg):
        """Run a strategy; a crash is reported in its tab instead of stopping the others."""
        try: await mod.run(self,cfg)
        except asyncio.CancelledError: raise
        except Exception as e:
            import traceback
            self.notes[mod.ID]='Сбой сканера: '+str(e)[:160]; self.note(f'{mod.TITLE}: сбой {e}')
            try:
                with (common.DATA_DIR/'startup.log').open('a',encoding='utf-8') as f: f.write(traceback.format_exc())
            except OSError: pass
    def thread(self):
        try: asyncio.run(self.run())
        except Exception as e: self.note('Сбой движка: '+str(e)); self.publish()

async def per_exchange(hub,sid,worker,names=None):
    """Run worker(name) for every connected exchange concurrently; errors stay per exchange."""
    async def one(n):
        try: await worker(n)
        except asyncio.CancelledError: raise
        except Exception as e:
            hub.progress[sid][n]='ошибка: '+str(e).split('\n')[0][:100]
    await asyncio.gather(*(one(n) for n in hub.connected(names)))
