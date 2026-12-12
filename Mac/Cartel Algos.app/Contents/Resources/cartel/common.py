# -*- coding: utf-8 -*-
"""Shared helpers: exchanges, markets, fees, history download, CSV journal."""
import asyncio, csv, math, os, re, time
from datetime import datetime
from pathlib import Path

# Display name -> (ccxt id, default market type)
EXCHANGES={'AsterDex':('aster','swap'),'MEXC':('mexc','swap'),'Gate.io':('gate','swap'),
 'Bitget':('bitget','swap'),'Bybit':('bybit','swap'),'Binance':('binanceusdm','future'),
 'OKX':('okx','swap'),'KuCoin':('kucoinfutures','swap'),'BingX':('bingx','swap'),
 'BitMart':('bitmart','swap'),'Hyperliquid':('hyperliquid','swap'),
 'Lighter':('lighter','swap'),'Paradex':('paradex','swap'),'Extended':('extended','swap'),'ApeX':('apex','swap'),
 'Pacifica':('pacifica','swap'),'WOOFi Pro':('woofipro','swap'),'GRVT':('grvt','swap'),'dYdX':('dydx','swap'),'Nado':('nado','swap')}
CEX_TRUTH=('Bybit','OKX')            # strategy 2: price source ("truth")
TRUTH_FALLBACK=('Binance','Bitget','Gate.io')  # used only when neither Bybit nor OKX is reachable
DEX=('AsterDex','Hyperliquid','Lighter','Paradex','Extended','ApeX','Pacifica','WOOFi Pro','GRVT','dYdX','Nado')  # perp DEX that may lag
QUOTES=('USDT','USDC')
PERP_QUOTES=QUOTES+('USD','USDT0')   # Paradex quotes in USD (settles USDC), Nado in USDT0
SYMBOLS_REQUIRED=('Hyperliquid',)    # fetch_tickers needs an explicit symbol list
PRIVATE_OHLCV=('WOOFi Pro',)         # candles only with an API key: strategies 1, 4, 5 skip it
# Candle volume is in contracts on these venues: multiply by contractSize to get the base amount
CONTRACT_VOLUME=('Gate.io','OKX','MEXC','KuCoin','BitMart')
DEFAULT_FEE={'taker':.0006,'maker':.0002}  # used only when the exchange reports no fee

DATA_DIR=Path(os.environ.get('CARTEL_DATA_DIR') or Path(__file__).resolve().parent.parent)

def now_ms(): return int(time.time()*1000)

def number(x):
    try:
        x=float(x); return x if math.isfinite(x) else 0.
    except (ValueError,TypeError,OverflowError): return 0.

def percentile(seq,p):
    v=sorted(seq)
    if not v: return 0.
    k=(len(v)-1)*p; i=int(k)
    return v[i]+(v[min(i+1,len(v)-1)]-v[i])*(k-i)

def median(seq):
    return percentile(seq,.5)

def width(lo,hi): return (hi/lo-1)*100 if 0<lo<hi else 0.

def fee(ex,market,kind='taker'):
    """Fee rate (fraction) from the market, then the exchange schedule, then a conservative default."""
    for src in (market or {}, (getattr(ex,'fees',None) or {}).get('trading',{})):
        v=src.get(kind)
        if v is not None and number(v)>=0: return number(v)
    return DEFAULT_FEE[kind]

_MULT=re.compile(r'^(1000000|100000|10000|1000|100)([A-Z0-9].*)$')
def base_key(market,exchange=''):
    """Normalise a base asset for cross-exchange comparison: ('PEPE', 1000) for '1000PEPE' / 'kPEPE'.
    Price of the market divided by the multiplier gives the price of one unit of the asset."""
    b=str(market.get('base') or '').upper()
    m=_MULT.match(b)
    if m: return m.group(2),float(m.group(1))
    if exchange=='Hyperliquid' and len(b)>1 and b.startswith('K') and str(market.get('base',''))[:1]=='k':
        return b[1:],1000.
    return b,1.

def perp_markets(ex):
    return {m['symbol']:m for m in ex.markets.values() if m.get('swap') and m.get('linear') and m.get('active') is not False
            and m.get('quote') in PERP_QUOTES and m.get('settle') in PERP_QUOTES}

def spot_markets(ex):
    return {m['symbol']:m for m in ex.markets.values() if m.get('spot') and m.get('active') is not False and m.get('quote') in QUOTES}

def ccxt_version():
    try:
        import ccxt; return ccxt.__version__
    except Exception: return '?'

def make_exchange(name):
    """WebSocket client (ccxt.pro) when available, plain async REST otherwise. Raises LookupError if absent."""
    ident,kind=EXCHANGES[name]
    import ccxt.pro as pro, ccxt.async_support as rest
    cls=getattr(pro,ident,None) or getattr(rest,ident,None)
    if cls is None: raise LookupError(f'нет в установленной CCXT {ccxt_version()}')
    ex=cls({'enableRateLimit':True,'timeout':20000,'options':{'defaultType':kind}})
    if name in PRIVATE_OHLCV: ex.has['fetchOHLCV']=False   # candles need an API key there
    return ex

TF_MS={'1m':60000,'5m':300000,'15m':900000,'30m':1800000,'1h':3600000,'4h':14400000,'1d':86400000}

def clean_ohlcv(rows,until=None):
    """Closed, valid, de-duplicated bars sorted by time: (t,o,h,l,c,v)."""
    out={}
    for r in rows or []:
        if len(r)<6: continue
        t,o,h,l,c,v=map(number,r[:6])
        if until is not None and t>until: continue
        if t>0 and 0<l<=min(o,c)<=max(o,c)<=h: out[int(t)]=(int(t),o,h,l,c,v)
    return sorted(out.values())

async def history(ex,symbol,tf,since,max_calls=40):
    """Download candles from `since` to now with manual pagination (ccxt's built-in pagination
    is not supported by every exchange). Returns closed bars only."""
    step=TF_MS[tf]; end=now_ms(); rows=[]; cursor=since
    for _ in range(max_calls):
        part=await ex.fetch_ohlcv(symbol,tf,since=cursor)
        if not part: break
        rows+=part; last=int(number(part[-1][0]))
        if last<=cursor or last+step>=end: break
        cursor=last+step
    return clean_ohlcv(rows,until=end-step)

async def tickers(ex,symbols=None,kind='swap'):
    """Tickers with bid/ask where the exchange can give them in bulk."""
    try: data=await ex.fetch_tickers(symbols,{'type':kind})
    except Exception:
        data=await ex.fetch_tickers(symbols)
    if ex.has.get('fetchBidsAsks') and data and not any(t.get('bid') for t in data.values()):
        try:
            ba=await ex.fetch_bids_asks(symbols,{'type':kind})
            for s,t in ba.items():
                if s in data: data[s]=dict(data[s],bid=t.get('bid'),ask=t.get('ask'))
        except Exception: pass
    return data

_BOOK_LIMIT={'Bybit':25,'Binance':20,'KuCoin':20,'Bitget':15,'OKX':20,'Gate.io':20,'MEXC':20,'BingX':20,'AsterDex':20,'Hyperliquid':20}
async def order_book(ex,name,symbol):
    """Top of the book; retries without a depth limit when the exchange rejects the value."""
    try: return await ex.fetch_order_book(symbol,limit=_BOOK_LIMIT.get(name,20))
    except Exception:
        return await ex.fetch_order_book(symbol)

async def recent_trades(ex,symbol,limit=200):
    """Public tape. Some venues (Hyperliquid) give it only over WebSocket: then use the WS snapshot."""
    if ex.has.get('fetchTrades'):
        try: return await ex.fetch_trades(symbol,limit=limit)
        except Exception as e:
            if type(e).__name__!='ArgumentsRequired' or not ex.has.get('watchTrades'): raise
    if ex.has.get('watchTrades'):
        return await asyncio.wait_for(ex.watch_trades(symbol),20)
    return []

def quote_volume(t,market=None):
    """24h volume in quote currency from a ticker; None when unknown."""
    qv=number(t.get('quoteVolume'))
    if qv>0: return qv
    bv=number(t.get('baseVolume')); px=number(t.get('last') or t.get('close'))
    if bv>0 and px>0 and (market is None or number(market.get('contractSize') or 1)==1): return bv*px
    return None

def symbols_arg(name,markets):
    return list(markets) if name in SYMBOLS_REQUIRED else None

def candle_usd(rows,name,market):
    """Dollar volume of candles: volume x close, in contracts on some venues (x contractSize)."""
    cs=number(market.get('contractSize') or 1) if name in CONTRACT_VOLUME else 1.
    return sum(r[5]*r[4] for r in rows)*(cs or 1.)

VOL_WINDOWS=(1,5,15,30,60,240,1440)
def vol_window(minutes):
    """Snap a requested window to the nearest supported one."""
    return min(VOL_WINDOWS,key=lambda w:abs(w-minutes))

def window_label(minutes):
    return f'{minutes} мин' if minutes<60 else f'{minutes//60} ч' if minutes<1440 else 'сутки'

async def period_volume(ex,name,market,minutes):
    """$ volume over the last `minutes` closed minutes, from candles (the same way a terminal sums it)."""
    tf='1m' if minutes<=30 else '5m' if minutes<=240 else '1h'
    step=TF_MS[tf]; n=max(1,minutes*60000//step); end=now_ms()
    rows=clean_ohlcv(await ex.fetch_ohlcv(market['symbol'],tf,since=end-(n+2)*step,limit=n+2),until=end-step)
    return candle_usd(rows[-n:],name,market)

def is_rate_limit(err):
    s=str(err).lower()
    return any(x in s for x in ('429','rate limit','too many requests','418'))

class Journal:
    """Append-only CSV per strategy (';' separated, UTF-8 BOM on creation for Excel)."""
    def __init__(self,name,header):
        self.path=DATA_DIR/name; self.header=header; self.seen=set()
    def signal(self,key,row,active):
        """Write once when a key becomes active; forget it when inactive so a return is logged again."""
        if not active: self.seen.discard(key); return False
        if key in self.seen: return False
        self.seen.add(key)
        try:
            fresh=not self.path.exists() or not self.path.stat().st_size
            with self.path.open('a',encoding='utf-8-sig' if fresh else 'utf-8',newline='') as f:
                w=csv.writer(f,delimiter=';')
                if fresh: w.writerow(['time',*self.header])
                w.writerow([datetime.now().isoformat(timespec='seconds'),*[row.get(h,'') for h in self.header]])
        except OSError: pass
        return True

async def sleep_unless(stop,seconds):
    """Sleep in short steps so Stop reacts quickly."""
    end=time.monotonic()+seconds
    while not stop.is_set() and time.monotonic()<end:
        await asyncio.sleep(min(.5,end-time.monotonic()))
