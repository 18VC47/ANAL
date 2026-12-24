"""Public Binance candle retrieval. No trading/account endpoints are used."""
import json, time, urllib.parse, urllib.request
from datetime import datetime, timezone
from config import BASE_URL, SYMBOL


def _get(url, timeout=25):
    req = urllib.request.Request(url, headers={'User-Agent': 'ChartLab-Research/2.0'})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode('utf-8'))


def _normalise(rows):
    return [{'t': int(r[0]), 'o': float(r[1]), 'h': float(r[2]), 'l': float(r[3]),
             'c': float(r[4]), 'v': float(r[5]), 'close_t': int(r[6])} for r in rows]


def fetch_recent(interval, limit=1000):
    q = urllib.parse.urlencode({'symbol': SYMBOL, 'interval': interval, 'limit': min(1000, limit)})
    rows = _normalise(_get(BASE_URL + '?' + q))
    now = int(time.time() * 1000)
    return [x for x in rows if x['close_t'] <= now]


def fetch_history(interval, days=120, max_candles=30000):
    """Paginate backwards from now; returns only completed candles, oldest first."""
    end = int(time.time() * 1000)
    start = end - days * 86400 * 1000
    all_rows, cursor = [], start
    while cursor < end and len(all_rows) < max_candles:
        params = urllib.parse.urlencode({'symbol': SYMBOL, 'interval': interval, 'limit': 1000,
                                         'startTime': cursor, 'endTime': end})
        batch = _normalise(_get(BASE_URL + '?' + params))
        if not batch:
            break
        all_rows.extend(batch)
        next_cursor = batch[-1]['close_t'] + 1
        if next_cursor <= cursor:
            break
        cursor = next_cursor
        if len(batch) < 1000:
            break
        time.sleep(0.08)
    now = int(time.time() * 1000)
    unique = {x['t']: x for x in all_rows if x['t'] >= start and x['close_t'] <= now}
    return [unique[k] for k in sorted(unique)][:max_candles]


def aggregate(candles, minutes):
    """Aggregate source candles to UTC-aligned minute bars (e.g. 45m from 15m)."""
    width = minutes * 60 * 1000
    buckets = {}
    for c in candles:
        key = (c['t'] // width) * width
        b = buckets.get(key)
        if b is None:
            buckets[key] = {'t': key, 'o': c['o'], 'h': c['h'], 'l': c['l'], 'c': c['c'],
                            'v': c['v'], 'close_t': key + width - 1}
        else:
            b['h'] = max(b['h'], c['h']); b['l'] = min(b['l'], c['l'])
            b['c'] = c['c']; b['v'] += c['v']
    return [buckets[k] for k in sorted(buckets) if buckets[k]['close_t'] <= int(time.time()*1000)]


def load_live_timeframes():
    data = {tf: fetch_recent(tf, 1000) for tf in ('5m', '15m', '30m', '1h', '2h', '4h', '1d')}
    # 45m is derived from 15m, not fetched as an unsupported Binance interval.
    data['45m'] = aggregate(data['15m'], 45)
    return data
