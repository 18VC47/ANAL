"""Transparent, mechanical market-structure candidates; not discretionary SMC truth."""
from datetime import datetime, timezone


def ema(values, period):
    if not values: return []
    alpha = 2 / (period + 1); out = [values[0]]
    for value in values[1:]: out.append(alpha * value + (1-alpha) * out[-1])
    return out


def pivots(candles, left=3, right=3):
    highs, lows = [], []
    for i in range(left, len(candles)-right):
        h, l = candles[i]['h'], candles[i]['l']
        if all(h > candles[j]['h'] for j in range(i-left, i)) and all(h >= candles[j]['h'] for j in range(i+1, i+right+1)):
            highs.append({'index': i, 'price': h, 'time': candles[i]['t']})
        if all(l < candles[j]['l'] for j in range(i-left, i)) and all(l <= candles[j]['l'] for j in range(i+1, i+right+1)):
            lows.append({'index': i, 'price': l, 'time': candles[i]['t']})
    return highs, lows


def structure(candles):
    highs, lows = pivots(candles)
    bias = 'Neutral'
    if len(highs) >= 2 and len(lows) >= 2:
        if highs[-1]['price'] > highs[-2]['price'] and lows[-1]['price'] > lows[-2]['price']: bias = 'Bullish'
        elif highs[-1]['price'] < highs[-2]['price'] and lows[-1]['price'] < lows[-2]['price']: bias = 'Bearish'
    last = candles[-1]
    event = 'No confirmed swing break'
    if highs and last['c'] > highs[-1]['price']: event = 'Bullish BOS candidate'
    elif lows and last['c'] < lows[-1]['price']: event = 'Bearish BOS candidate'
    return {'bias': bias, 'event': event, 'swing_high': highs[-1]['price'] if highs else None,
            'swing_low': lows[-1]['price'] if lows else None, 'highs': highs, 'lows': lows}


def zones(candles):
    fvgs, obs = [], []
    for i in range(2, len(candles)):
        a, x = candles[i-2], candles[i]
        if x['l'] > a['h']: fvgs.append({'side':'LONG','low':a['h'],'high':x['l'],'index':i,'kind':'FVG'})
        if x['h'] < a['l']: fvgs.append({'side':'SHORT','low':x['h'],'high':a['l'],'index':i,'kind':'FVG'})
        prev, rng = candles[i-1], max(x['h']-x['l'], 1e-12)
        body_ratio = abs(x['c']-x['o'])/rng
        if body_ratio >= .65 and x['c'] > x['o'] and prev['c'] < prev['o'] and x['c'] > a['h']:
            obs.append({'side':'LONG','low':prev['l'],'high':prev['h'],'index':i-1,'kind':'Displacement OB proxy'})
        if body_ratio >= .65 and x['c'] < x['o'] and prev['c'] > prev['o'] and x['c'] < a['l']:
            obs.append({'side':'SHORT','low':prev['l'],'high':prev['h'],'index':i-1,'kind':'Displacement OB proxy'})
    return fvgs[-20:], obs[-20:]


def fib(candles, lookback=120):
    sample = candles[-lookback:]
    hi, lo = max(x['h'] for x in sample), min(x['l'] for x in sample)
    d = hi-lo
    return {'high':hi,'low':lo,'levels':{str(x):hi-d*x for x in (0,.236,.382,.5,.618,.786,1)},
            'location':'Discount' if candles[-1]['c'] < (hi+lo)/2 else 'Premium'}


def liquidity(candles):
    highs, lows = pivots(candles)
    def clusters(items):
        vals=[]
        for p in items[-20:]:
            if any(abs(p['price']-v)/max(v,1e-9) < .001 for v in vals): continue
            near=[x['price'] for x in items if abs(x['price']-p['price'])/max(p['price'],1e-9)<.001]
            if len(near)>=2: vals.append(sum(near)/len(near))
        return [round(x,2) for x in vals[-5:]]
    return {'equal_highs':clusters(highs),'equal_lows':clusters(lows)}


def snapshot(candles):
    s=structure(candles); f,o=zones(candles)
    return {'bias':s['bias'],'event':s['event'],'swing_high':s['swing_high'],'swing_low':s['swing_low'],
            'fvgs':f,'order_blocks':o,'fib':fib(candles),'liquidity':liquidity(candles),
            'last_close_time_utc':datetime.fromtimestamp(candles[-1]['close_t']/1000,timezone.utc).isoformat()}
