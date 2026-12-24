"""Mechanical ICT/SMC-inspired BTC candidate and watchlist analysis.

These are transparent OHLCV heuristics, not proof of institutional order flow.
All calculations use completed candles supplied by market_data.py.
"""
from market_structure import ema, snapshot, zones, structure, fib, liquidity, pivots
from config import MIN_RR


def _trend(candles):
    closes = [x['c'] for x in candles]
    if len(closes) < 60:
        return 'Neutral'
    e20, e50 = ema(closes, 20)[-1], ema(closes, 50)[-1]
    if closes[-1] > e20 > e50:
        return 'Bullish'
    if closes[-1] < e20 < e50:
        return 'Bearish'
    return 'Neutral'


def _candle_tags(candles):
    c = candles[-1]
    rng = max(c['h'] - c['l'], 1e-12)
    body = abs(c['c'] - c['o'])
    upper = c['h'] - max(c['o'], c['c'])
    lower = min(c['o'], c['c']) - c['l']
    tags = []
    if body / rng <= 0.10:
        tags.append('Doji')
    if body / rng <= 0.30 and lower / rng >= 0.55:
        tags.append('Hammer / bullish rejection')
    if body / rng <= 0.30 and upper / rng >= 0.55:
        tags.append('Shooting-star / bearish rejection')
    if len(candles) >= 2:
        p = candles[-2]
        if c['c'] > c['o'] and p['c'] < p['o'] and c['c'] >= p['o'] and c['o'] <= p['c']:
            tags.append('Bullish engulfing')
        if c['c'] < c['o'] and p['c'] > p['o'] and c['c'] <= p['o'] and c['o'] >= p['c']:
            tags.append('Bearish engulfing')
    return tags or ['No standout candle pattern']


def _sweep(candles, lookback=20):
    if len(candles) < lookback + 2:
        return None
    prior = candles[-lookback-1:-1]
    last = candles[-1]
    prior_high = max(x['h'] for x in prior)
    prior_low = min(x['l'] for x in prior)
    if last['l'] < prior_low and last['c'] > prior_low:
        return {'side': 'LONG', 'level': prior_low, 'kind': 'Sell-side liquidity sweep'}
    if last['h'] > prior_high and last['c'] < prior_high:
        return {'side': 'SHORT', 'level': prior_high, 'kind': 'Buy-side liquidity sweep'}
    return None


def _zone_catalog(candles):
    fvg, obs = zones(candles)
    # Add a conservative breaker-block proxy: a prior displacement OB whose
    # zone has subsequently been closed through and is now approached from the other side.
    catalog = list(fvg) + list(obs)
    for z in obs:
        later = candles[z['index']+1:]
        if not later:
            continue
        broken = any((x['c'] < z['low'] if z['side'] == 'LONG' else x['c'] > z['high']) for x in later)
        if broken:
            catalog.append({**z, 'side': 'SHORT' if z['side'] == 'LONG' else 'LONG',
                            'kind': 'Breaker-block proxy'})
    return catalog[-60:]


def _context(candles):
    s = structure(candles)
    liq = liquidity(candles)
    return s, liq, fib(candles), _candle_tags(candles), _sweep(candles)


def analyse_timeframe(candles, timeframe):
    if len(candles) < 80:
        return None
    s = snapshot(candles)
    return {'timeframe': timeframe, 'price': candles[-1]['c'], 'trend': _trend(candles), **s}


def find_watchlist(data):
    """Return unconfirmed, conditional ideas. They are explicitly WAIT, never entries."""
    ideas = []
    h1, h4 = data.get('1h', []), data.get('4h', [])
    if len(h1) < 80 or len(h4) < 80:
        return ideas
    b1, b4 = _trend(h1), _trend(h4)
    # Conflicting HTF structure is still useful context, but not a directional alert.
    for tf in ('5m', '15m', '30m', '45m'):
        c = data.get(tf, [])
        if len(c) < 100:
            continue
        current = c[-1]
        s, liq, fib_map, candle_tags, sweep = _context(c)
        cat = _zone_catalog(c)
        candidates = []
        for z in cat:
            side = z['side']
            # Ignore stale zones and only keep zones within 0.8% of current price.
            if z['index'] >= len(c) - 1 or current['c'] <= 0:
                continue
            mid = (z['low'] + z['high']) / 2
            if abs(current['c'] - mid) / current['c'] > 0.008:
                continue
            htf_ok = (b1 == b4 == ('Bullish' if side == 'LONG' else 'Bearish'))
            sweep_ok = bool(sweep and sweep['side'] == side)
            # Conditional trigger: reclaim/lose the latest completed candle extreme.
            trigger = current['h'] if side == 'LONG' else current['l']
            invalidation = z['low'] if side == 'LONG' else z['high']
            candidates.append({
                'type': 'WATCHLIST', 'symbol': 'BTCUSDT', 'side': side, 'timeframe': tf,
                'entry_zone': [round(min(z['low'], z['high']), 2), round(max(z['low'], z['high']), 2)],
                'trigger': round(trigger, 2), 'invalidation': round(invalidation, 2),
                'zone_kind': z['kind'], 'htf_bias': {'1h': b1, '4h': b4},
                'htf_aligned': htf_ok, 'sweep': sweep_ok,
                'premium_discount': fib_map['location'],
                'candle_tags': candle_tags,
                'liquidity_context': ('sweep: ' + sweep['kind']) if sweep_ok else 'No fresh sweep on latest candle',
                'reason': 'Wait for a completed-candle break of the trigger and a retest; cancel if invalidation is hit first.',
                'signal_key': f"watch:{tf}:{side}:{z['kind']}:{round(mid, 1)}"
            })
        if candidates:
            candidates.sort(key=lambda x: (x['htf_aligned'], x['sweep']), reverse=True)
            ideas.append(candidates[0])
    return ideas


def find_setups(data):
    """Confirmed candidate filter: HTF agreement, POI retest and candle confirmation."""
    setups = []
    h1, h4 = data.get('1h', []), data.get('4h', [])
    if len(h1) < 80 or len(h4) < 80:
        return setups
    bias1, bias4 = _trend(h1), _trend(h4)
    if bias1 not in ('Bullish', 'Bearish') or bias1 != bias4:
        return setups
    for tf in ('5m', '15m', '30m', '45m'):
        c = data.get(tf, [])
        if len(c) < 100:
            continue
        side = 'LONG' if bias1 == 'Bullish' else 'SHORT'
        fvg, obs = zones(c)
        price, previous = c[-1]['c'], c[-2]
        matching = [z for z in fvg + obs if z['side'] == side and z['index'] < len(c)-1]
        if not matching:
            continue
        zone = matching[-1]
        midpoint = (zone['low'] + zone['high']) / 2
        width = max(zone['high'] - zone['low'], price * 0.0005)
        if abs(price - midpoint) > max(width * 1.5, price * 0.0025):
            continue
        if side == 'LONG':
            confirmed = c[-1]['c'] > c[-1]['o'] and c[-1]['c'] > previous['h'] * .999
            stop = min(zone['low'], c[-1]['l']) - price * .0008
        else:
            confirmed = c[-1]['c'] < c[-1]['o'] and c[-1]['c'] < previous['l'] * 1.001
            stop = max(zone['high'], c[-1]['h']) + price * .0008
        risk = price - stop if side == 'LONG' else stop - price
        if not confirmed or risk <= 0:
            continue
        opposing = structure(h1)['swing_high' if side == 'LONG' else 'swing_low']
        if opposing is None or (side == 'LONG' and opposing <= price) or (side == 'SHORT' and opposing >= price):
            continue
        rr = abs(opposing - price) / risk
        if rr < MIN_RR:
            continue
        s, liq, fib_map, candle_tags, sweep = _context(c)
        tags = [zone['kind']]
        if sweep and sweep['side'] == side:
            tags.append(sweep['kind'])
        tags.extend(candle_tags)
        setups.append({
            'type': 'TRADE', 'symbol': 'BTCUSDT', 'side': side, 'timeframe': tf,
            'entry': price, 'entry_zone': [round(min(zone['low'], zone['high']), 2), round(max(zone['low'], zone['high']), 2)],
            'stop_loss': stop, 'take_profit': opposing, 'rr': round(rr, 2),
            'score': min(5, 2 + int(bool(sweep and sweep['side'] == side)) + int(rr >= 3) + int(fib_map['location'] == ('Discount' if side == 'LONG' else 'Premium'))),
            'htf_bias': {'1h': bias1, '4h': bias4}, 'fib': fib_map,
            'candle_tags': candle_tags, 'liquidity': liq, 'confluences': tags,
            'notes': ['1H/4H trend alignment', zone['kind'] + ' retest', 'Completed-candle confirmation'],
            'signal_key': f"trade:{tf}:{side}:{round(midpoint, 1)}"
        })
    setups.sort(key=lambda x: (x['score'], x['rr']), reverse=True)
    return setups
