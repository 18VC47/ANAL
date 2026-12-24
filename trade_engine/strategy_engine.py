"""Conservative setup finder. Labels are mechanical proxies and require chart review."""
from market_structure import ema, snapshot, zones, structure, fib
from config import MIN_RR


def _trend(candles):
    closes=[x['c'] for x in candles]
    if len(closes)<60: return 'Neutral'
    e20,e50=ema(closes,20)[-1],ema(closes,50)[-1]
    if closes[-1]>e20>e50: return 'Bullish'
    if closes[-1]<e20<e50: return 'Bearish'
    return 'Neutral'


def analyse_timeframe(candles, timeframe):
    if len(candles)<80: return None
    s=snapshot(candles)
    return {'timeframe':timeframe,'price':candles[-1]['c'],'trend':_trend(candles),**s}


def find_setups(data):
    """Build candidate from HTF agreement + execution TF sweep/CHoCH proxy + zone retest."""
    setups=[]
    for tf in ('5m','15m','30m','45m','1h'):
        c=data.get(tf,[])
        if len(c)<100: continue
        h1,h4=data.get('1h',[]),data.get('4h',[])
        if len(h1)<60 or len(h4)<60: continue
        bias1,bias4=_trend(h1),_trend(h4)
        if bias1 not in ('Bullish','Bearish') or bias1!=bias4: continue
        side=bias1
        fvg,obs=zones(c)
        price=c[-1]['c']; previous=c[-2]
        # Only zones formed before the latest completed candle are considered.
        matching=[z for z in fvg+obs if z['side']==('LONG' if side=='Bullish' else 'SHORT') and z['index']<len(c)-1]
        if not matching: continue
        zone=matching[-1]
        midpoint=(zone['low']+zone['high'])/2
        # Price must be testing/near the zone; avoid chasing extended moves.
        width=max(zone['high']-zone['low'], price*.0005)
        if abs(price-midpoint)>max(width*1.5,price*.0025): continue
        # Basic rejection/continuation confirmation.
        if side=='Bullish':
            confirmed= c[-1]['c']>c[-1]['o'] and c[-1]['c']>previous['h']*.999
            stop=min(zone['low'],c[-1]['l'])-price*.0008
            risk=price-stop
            target=max((h1[-1]['h'] if h1 else price), price+risk*MIN_RR)
        else:
            confirmed= c[-1]['c']<c[-1]['o'] and c[-1]['c']<previous['l']*1.001
            stop=max(zone['high'],c[-1]['h'])+price*.0008
            risk=stop-price
            target=min((h1[-1]['l'] if h1 else price), price-risk*MIN_RR)
        if not confirmed or risk<=0: continue
        reward=abs(target-price); rr=reward/risk
        if rr<MIN_RR:
            target=price+(risk*MIN_RR if side=='Bullish' else -risk*MIN_RR); rr=MIN_RR
        # Target must not be a fabricated extension: require a real opposing swing/level.
        opposing = (structure(h1)['swing_high'] if side=='Bullish' else structure(h1)['swing_low'])
        if opposing is None or (side=='Bullish' and opposing<=price) or (side=='Bearish' and opposing>=price):
            continue
        target=opposing
        rr=abs(target-price)/risk
        if rr<MIN_RR: continue
        score=0
        score+=2 # 1H and 4H directional agreement
        score+=1 if zone['kind']=='FVG' else 1
        score+=1 if c[-1]['c']>c[-1]['o'] and side=='Bullish' or c[-1]['c']<c[-1]['o'] and side=='Bearish' else 0
        score+=1 if rr>=3 else 0
        setups.append({'symbol':'BTCUSDT','side':'LONG' if side=='Bullish' else 'SHORT','timeframe':tf,
            'entry':price,'entry_zone':[min(zone['low'],zone['high']),max(zone['low'],zone['high'])],
            'stop_loss':stop,'take_profit':target,'rr':round(rr,2),'score':score,'zone':zone,
            'htf_bias':{'1h':bias1,'4h':bias4},'confirmation':'Completed-candle rejection/continuation near POI',
            'fib':fib(c),'notes':['1H and 4H EMA trend alignment','FVG/OB proxy retest','Entry confirmation on completed candle'],
            'signal_key':f"{tf}:{side}:{round(midpoint,1)}"})
    setups.sort(key=lambda x:(x['score'],x['rr']),reverse=True)
    return setups
