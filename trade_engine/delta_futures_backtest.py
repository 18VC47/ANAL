#!/usr/bin/env python3
"""Delta Exchange India BTCUSD perpetual research backtest. No private API or orders.

This is a conservative OHLCV approximation, not an exchange liquidation simulator.
Funding and mark-price histories are fetched from Delta's public history endpoint.
"""
import json, math, os, time, urllib.parse, urllib.request
from datetime import datetime, timezone

BASE = "https://api.india.delta.exchange"
SYMBOL = os.getenv("DELTA_SYMBOL", "BTCUSD")
DAYS = int(os.getenv("BACKTEST_DAYS") or "180")
CAPITALS = [1000.0, 2500.0, 5000.0, 10000.0]
LEVERAGES = [1, 2, 3, 5]
RISK_PCT = float(os.getenv("RISK_PER_TRADE_PCT", "1.0")) / 100
TAKER_FEE = float(os.getenv("TAKER_FEE_PCT", "0.05")) / 100
GST_ON_FEE = 0.18
SLIPPAGE_BPS = float(os.getenv("SLIPPAGE_BPS_PER_SIDE", "2.0"))
MAINT_MARGIN = float(os.getenv("MAINT_MARGIN_PCT", "0.25")) / 100
USD_INR = float(os.getenv("USD_INR_ASSUMPTION") or "86.0")
LOT_BTC = float(os.getenv("LOT_BTC", "0.001"))
RR = float(os.getenv("RISK_REWARD", "2.0"))
MAX_HOLD = 48
WARMUP = 1200

def get_json(path, params):
    url = BASE + path + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"Accept":"application/json","User-Agent":"ChartLab-Research/1.0"})
    with urllib.request.urlopen(req, timeout=35) as r:
        obj = json.loads(r.read().decode())
    if not obj.get("success", False):
        raise RuntimeError("Delta API returned unsuccessful response: " + str(obj)[:500])
    return obj.get("result", [])

def fetch_history(series, resolution, start, end):
    """Delta history endpoint allows max 2000 bars/request."""
    step = {"5m":300,"15m":900,"1h":3600,"4h":14400,"1d":86400}[resolution]
    rows, cursor = [], start
    while cursor < end:
        stop = min(end, cursor + step * 1900)
        batch = get_json("/v2/history/candles", {
            "resolution":resolution, "symbol":series, "start":str(cursor), "end":str(stop)
        })
        if isinstance(batch, dict):
            batch = batch.get("result", [])
        if not batch:
            cursor = stop
            continue
        rows.extend(batch)
        last = int(batch[-1].get("time", 0))
        nxt = max(stop, last + step)
        if nxt <= cursor: break
        cursor = nxt
        time.sleep(0.06)
    out = {}
    for x in rows:
        t = int(x["time"])
        if start <= t < end:
            out[t] = {"t":t,"o":float(x["open"]),"h":float(x["high"]),
                      "l":float(x["low"]),"c":float(x["close"]),
                      "v":float(x.get("volume") or 0)}
    return [out[k] for k in sorted(out)]

def ema(vals, n):
    out=[None]*len(vals)
    if len(vals)<n: return out
    a=2/(n+1); v=sum(vals[:n])/n; out[n-1]=v
    for i in range(n,len(vals)):
        v=vals[i]*a+v*(1-a); out[i]=v
    return out

def atr(cs, n=14):
    out=[None]*len(cs); trs=[None]*len(cs)
    for i in range(1,len(cs)):
        c,p=cs[i],cs[i-1]
        trs[i]=max(c["h"]-c["l"],abs(c["h"]-p["c"]),abs(c["l"]-p["c"]))
    if len(cs)>n:
        v=sum(trs[1:n+1])/n; out[n]=v
        for i in range(n+1,len(cs)):
            v=(v*(n-1)+trs[i])/n; out[i]=v
    return out

def add_indicators(cs):
    close=[x["c"] for x in cs]
    e20,e50,e200=ema(close,20),ema(close,50),ema(close,200)
    av=atr(cs)
    for i,x in enumerate(cs):
        x.update(e20=e20[i],e50=e50[i],e200=e200[i],atr=av[i])
    return cs

def aggregate(cs, seconds):
    """Build only complete contiguous UTC-aligned higher-timeframe bars."""
    buckets = {}
    for candle in cs:
        key = candle["t"] // seconds * seconds
        bucket = buckets.get(key)
        if bucket is None:
            bucket = {"t": key, "o": candle["o"], "h": candle["h"], "l": candle["l"],
                      "c": candle["c"], "v": candle["v"], "_count": 0, "_first_t": candle["t"],
                      "_last_t": candle["t"]}
            buckets[key] = bucket
        else:
            bucket["h"] = max(bucket["h"], candle["h"])
            bucket["l"] = min(bucket["l"], candle["l"])
            bucket["c"] = candle["c"]
            bucket["v"] += candle["v"]
            bucket["_last_t"] = candle["t"]
        bucket["_count"] += 1
    expected = seconds // 300
    out = []
    for key in sorted(buckets):
        bucket = buckets[key]
        if (bucket["_count"] == expected and bucket["_first_t"] == key
                and bucket["_last_t"] == key + seconds - 300):
            bucket.pop("_count"); bucket.pop("_first_t"); bucket.pop("_last_t")
            out.append(bucket)
    return out


def latest(cs, t, interval_seconds=300):
    """Index of last bar whose actual interval close is no later than t."""
    lo, hi = 0, len(cs)
    while lo < hi:
        mid = (lo + hi) // 2
        if cs[mid]["t"] + interval_seconds <= t:
            lo = mid + 1
        else:
            hi = mid
    return lo - 1


def size_btc_to_inr_notional(target_notional_inr, entry_usd, usd_inr, lot_btc=None):
    """Convert INR notional to BTC quantity, rounding down to the exchange lot step."""
    lot_btc = LOT_BTC if lot_btc is None else float(lot_btc)
    values = (target_notional_inr, entry_usd, usd_inr, lot_btc)
    if any(float(value) <= 0 for value in values):
        return 0.0, 0.0
    target_btc = float(target_notional_inr) / (float(entry_usd) * float(usd_inr))
    lots = math.floor(target_btc / lot_btc + 1e-12)
    quantity_btc = lots * lot_btc
    actual_notional_inr = quantity_btc * float(entry_usd) * float(usd_inr)
    return round(quantity_btc, 8), round(actual_notional_inr, 2)


def maintenance_margin_rate(notional_usd):
    """Simplified published Delta BTCUSD MMR scaling above USD 100k."""
    if notional_usd <= 100000:
        return MAINT_MARGIN
    slope_decimal_per_usd = 0.00000125 / 100.0
    return MAINT_MARGIN + slope_decimal_per_usd * (notional_usd - 100000)


def liquidation_price_proxy(side, entry_usd, leverage, maintenance_rate):
    """Simplified isolated-margin threshold, not exchange-certified."""
    if leverage <= 0 or entry_usd <= 0:
        raise ValueError("leverage and entry price must be positive")
    adverse_fraction = (1.0 / leverage) - maintenance_rate
    if adverse_fraction <= 0:
        return None
    return entry_usd * (1 - adverse_fraction if side == "LONG" else 1 + adverse_fraction)

def map_funding(rows):
    # Delta documents FUNDING:SYMBOL as a supported historical series.
    # The timestamped close is interpreted as the rate for that funding event.
    return sorted([(int(x["t"]), float(x["c"])) for x in rows])

def funding_cost(funding, entry_t, exit_t, side, notional_usd):
    total=0.0; count=0
    for t,rate in funding:
        if entry_t < t <= exit_t:
            # Positive funding: longs pay shorts.
            total += (1 if side=="LONG" else -1) * notional_usd * rate
            count += 1
    return total, count

def signal_at(i, m5, m15, h1, h4, d1):
    # The current 5m candle is known only at its close (open timestamp + 300s).
    decision_t = m5[i]["t"] + 300
    a = latest(m15, decision_t, 900)
    b = latest(h1, decision_t, 3600)
    c = latest(h4, decision_t, 14400)
    d = latest(d1, decision_t, 86400)
    if min(a,b,c,d)<2: return None
    x,y,z,w=m15[a],h1[b],h4[c],d1[d]
    if any(q.get("atr") is None or q.get("e50") is None for q in (x,y,z,w)): return None
    # Daily + 4H regime, 1H confirmed liquidity sweep/structure shift.
    bull=w["c"]>w["e50"] and z["c"]>z["e50"] and z["e50"]>z["e200"]
    bear=w["c"]<w["e50"] and z["c"]<z["e50"] and z["e50"]<z["e200"]
    if not (bull or bear): return None
    side="LONG" if bull else "SHORT"
    h1_window=h1[max(0,b-20):b]
    prior_hi=max(q["h"] for q in h1_window); prior_lo=min(q["l"] for q in h1_window)
    swept=(y["l"]<prior_lo and y["c"]>prior_lo) if side=="LONG" else (y["h"]>prior_hi and y["c"]<prior_hi)
    if not swept: return None
    # 1H close must shift through the previous local candle extreme (mechanical CHoCH proxy).
    if side=="LONG" and not (y["c"]>h1[b-1]["h"]): return None
    if side=="SHORT" and not (y["c"]<h1[b-1]["l"]): return None
    # 15m displacement FVG proxy and retest. FVG is defined from completed candles only.
    if a<2: return None
    p=m15[a-2]
    fvg_long=x["l"]>p["h"] and x["c"]>x["o"]
    fvg_short=x["h"]<p["l"] and x["c"]<x["o"]
    if side=="LONG" and not (fvg_long and x["c"]>x["e20"]): return None
    if side=="SHORT" and not (fvg_short and x["c"]<x["e20"]): return None
    # 5m candle must confirm after the setup candle has closed; entry is next bar open.
    prev=m5[i-1]; cur=m5[i]
    if side=="LONG" and not (cur["c"]>cur["o"] and cur["c"]>prev["h"]): return None
    if side=="SHORT" and not (cur["c"]<cur["o"] and cur["c"]<prev["l"]): return None
    return side, x, y, z, w

def simulate_trades(m5,m15,h1,h4,d1,mark,funding):
    trades=[]; last_exit=-1
    mark_by_t={x["t"]:x for x in mark}
    diagnostics={"signal_candidates":0,"simulated_trades":0,"risk_too_wide":0,
                 "invalid_stops":0,"mark_missing_trade_bars":0}
    for i in range(max(WARMUP,1),len(m5)-MAX_HOLD-2):
        if i<=last_exit: continue
        sig=signal_at(i,m5,m15,h1,h4,d1)
        if not sig: continue
        diagnostics["signal_candidates"] += 1
        side,x,_,_,_=sig
        entry_i=i+1; entry=m5[entry_i]["o"]; entry_t=m5[entry_i]["t"]
        completed_m15 = latest(m15, m5[i]["t"] + 300, 900)
        sw=m15[max(0,completed_m15-5):completed_m15+1]
        if not sw: continue
        stop=(min(q["l"] for q in sw)-0.10*x["atr"]) if side=="LONG" else (max(q["h"] for q in sw)+0.10*x["atr"])
        risk=entry-stop if side=="LONG" else stop-entry
        if risk <= 0:
            diagnostics["invalid_stops"] += 1
            continue
        if risk / entry > 0.012:
            diagnostics["risk_too_wide"] += 1
            continue
        target=entry+(RR*risk if side=="LONG" else -RR*risk)
        exit_i=min(entry_i+MAX_HOLD,len(m5)-1); exit_px=m5[exit_i]["c"]; reason="TIME_EXIT"
        for j in range(entry_i,exit_i+1):
            bar=m5[j]
            sl=bar["l"]<=stop if side=="LONG" else bar["h"]>=stop
            tp=bar["h"]>=target if side=="LONG" else bar["l"]<=target
            if sl:
                reason="STOP"; exit_px=stop; exit_i=j; break
            if tp:
                reason="TARGET"; exit_px=target; exit_i=j; break
        mark_slice=[mark_by_t.get(m5[j]["t"]) for j in range(entry_i,exit_i+1)]
        mark_slice=[x for x in mark_slice if x is not None]
        mark_low=min((x["l"] for x in mark_slice),default=None)
        mark_high=max((x["h"] for x in mark_slice),default=None)
        if not mark_slice:
            diagnostics["mark_missing_trade_bars"] += 1
        gross=(exit_px-entry)/entry*(1 if side=="LONG" else -1)
        fee_rate=TAKER_FEE*(1+GST_ON_FEE)
        fees=2*fee_rate + 2*SLIPPAGE_BPS/10000
        trades.append({"side":side,"entry_time":entry_t,"exit_time":m5[exit_i]["t"],
                       "entry":entry,"stop":stop,"target":target,"exit":exit_px,"reason":reason,
                       "gross_return":gross,"risk_pct":risk/entry,"fees_slippage_return":fees,
                       "mark_low":mark_low,"mark_high":mark_high,"mark_bars":len(mark_slice),
                       "funding_count":0,"funding_rate_cost_usd_per_usd":0.0})
        diagnostics["simulated_trades"] += 1
        last_exit=exit_i
    # Attach actual historical funding rates to each trade.
    for tr in trades:
        cost,count=funding_cost(funding,tr["entry_time"],tr["exit_time"],tr["side"],1.0)
        tr["funding_count"]=count
        tr["funding_rate_cost_usd_per_usd"]=cost
    return trades, diagnostics

def run_portfolio(trades, capital, leverage, mark, fx):
    equity=capital; peak=capital; maxdd=0; rows=[]; liquidations=0
    sizing={"candidate_trades":len(trades),"below_minimum_lot":0,
            "margin_exceeds_equity":0,"executed_trades":0,
            "mark_covered_trades":0,"uncovered_mark_trades":0}
    for tr in trades:
        # Risk sizing; leverage only caps buying power, never increases planned stop risk.
        stop_fraction=tr["risk_pct"]
        risk_cash=equity*RISK_PCT
        desired_notional=risk_cash/max(stop_fraction,1e-9)
        notional=min(desired_notional,equity*leverage)
        # Convert INR target notional to BTC quantity using entry price and FX.
        quantity_btc, notional = size_btc_to_inr_notional(notional, tr["entry"], fx, LOT_BTC)
        if quantity_btc <= 0 or notional <= 0:
            sizing["below_minimum_lot"] += 1
            continue
        margin=notional/leverage
        if margin>equity:
            sizing["margin_exceeds_equity"] += 1
            continue
        gross_inr=notional*tr["gross_return"]
        fees_inr=notional*tr["fees_slippage_return"]
        funding_inr=notional*tr["funding_rate_cost_usd_per_usd"]
        net=gross_inr-fees_inr-funding_inr
        # Conservative mark-price liquidation proxy using the full historical mark OHLC
        # range during the trade. Same-bar event ordering is ambiguous, so mark breach
        # is treated as liquidation even if traded-price OHLC also touched the stop.
        liq=False; liq_px=None; liquidation_adjustment=0.0
        notional_usd = notional / fx
        mmr = maintenance_margin_rate(notional_usd)
        liq_px = liquidation_price_proxy(tr["side"], tr["entry"], leverage, mmr)
        if tr.get("mark_low") is None or tr.get("mark_high") is None:
            sizing["uncovered_mark_trades"] += 1
        else:
            sizing["mark_covered_trades"] += 1
            if liq_px is not None:
                mark_breached = (tr["mark_low"] <= liq_px) if tr["side"]=="LONG" else (
                    tr["mark_high"] >= liq_px)
                if mark_breached:
                    liq=True; liquidations+=1
                    liquidation_adjustment = -margin - net
                    net=-margin
        exit_px=liq_px if liq else tr["exit"]
        equity+=net; peak=max(peak,equity)
        sizing["executed_trades"] += 1
        maxdd=max(maxdd,(peak-equity)/peak if peak>0 else 1)
        rows.append({"side":tr["side"],"entry_time_utc":datetime.fromtimestamp(tr["entry_time"],timezone.utc).isoformat(),
                     "exit_time_utc":datetime.fromtimestamp(tr["exit_time"],timezone.utc).isoformat(),
                     "entry":round(tr["entry"],2),"stop":round(tr["stop"],2),"target":round(tr["target"],2),
                     "exit":round(exit_px,2),"exit_reason":"LIQUIDATION_PROXY" if liq else tr["reason"],
                     "quantity_btc":round(quantity_btc,8),
                     "leverage":leverage,"margin_inr":round(margin,2),"notional_inr":round(notional,2),
                     "gross_pnl_inr":round(gross_inr,2),"fees_slippage_inr":round(fees_inr,2),
                     "funding_inr":round(funding_inr,2),
                     "liquidation_adjustment_inr":round(liquidation_adjustment,2),
                     "net_pnl_inr":round(net,2),
                     "equity_after_inr":round(equity,2),"liquidation_price_proxy":round(liq_px,2) if liq_px else None})
    wins=sum(max(0,x["net_pnl_inr"]) for x in rows); losses=abs(sum(min(0,x["net_pnl_inr"]) for x in rows))
    return {"starting_capital_inr":capital,"ending_equity_inr":round(equity,2),
            "net_pnl_inr":round(equity-capital,2),"return_pct":round((equity/capital-1)*100,2),
            "max_drawdown_pct":round(maxdd*100,2),"trades":len(rows),
            "profitable_trades":sum(x["net_pnl_inr"]>0 for x in rows),
            "profit_factor":round(wins/losses,3) if losses else None,
            "liquidation_proxies":liquidations,"sizing_diagnostics":sizing,
            "mark_coverage_pct":round(100*sizing["mark_covered_trades"]/sizing["executed_trades"],2) if sizing["executed_trades"] else 0.0,
            "trade_details":rows}

def main():
    end=int(time.time()); start=end-DAYS*86400
    m5=fetch_history(SYMBOL,"5m",start,end)
    mark=fetch_history("MARK:"+SYMBOL,"5m",start,end)
    fraw=fetch_history("FUNDING:"+SYMBOL,"1h",start,end)
    if len(m5)<5000: raise RuntimeError("Insufficient Delta BTCUSD 5m candles: "+str(len(m5)))
    # 1D/4H/1H/15m all derive from same Delta traded-price series; no Binance spot data.
    m15=add_indicators(aggregate(m5,900))
    h1=add_indicators(aggregate(m5,3600))
    h4=add_indicators(aggregate(m5,14400))
    d1=add_indicators(aggregate(m5,86400))
    trades, signal_diagnostics=simulate_trades(m5,m15,h1,h4,d1,mark,map_funding(fraw))
    results={}
    for cap in CAPITALS:
        for lev in LEVERAGES:
            results[f"capital_{int(cap)}_leverage_{lev}x"]=run_portfolio(trades,cap,lev,mark,USD_INR)
    out={"exchange":"Delta Exchange India","symbol":SYMBOL,"contract_type":"perpetual_futures",
         "period_days":DAYS,"candles_5m":len(m5),"mark_candles_5m":len(mark),"funding_observations":len(fraw),
         "first_candle_utc":datetime.fromtimestamp(m5[0]["t"],timezone.utc).isoformat(),
         "last_candle_utc":datetime.fromtimestamp(m5[-1]["t"],timezone.utc).isoformat(),
         "strategy":"Delta-specific Daily/4H EMA regime + 1H sweep/CHoCH proxy + 15m FVG + 5m breakout trigger; this is NOT the Guardeer SMC POI strategy.",
         "signal_diagnostics":signal_diagnostics,
         "assumptions":{"taker_fee_pct_per_side":TAKER_FEE*100,"gst_on_fees_pct":GST_ON_FEE*100,
          "slippage_bps_per_side":SLIPPAGE_BPS,"maintenance_margin_pct_assumption":MAINT_MARGIN*100,
          "usd_inr_assumption":USD_INR,"lot_btc":LOT_BTC,"risk_per_trade_pct_equity":RISK_PCT*100,
          "leverage_scenarios":LEVERAGES,"capital_scenarios_inr":CAPITALS,
          "funding":"Historical FUNDING:BTCUSD series; positive funding charged to longs and credited to shorts.",
          "liquidation":"Approximate isolated-margin threshold using historical mark-price OHLC and simplified published MMR scaling. Same-bar traded-stop versus mark-liquidation ordering is ambiguous; when both occur inside one 5m bar, this model conservatively assumes liquidation first. Not Delta's exact liquidation engine."},
         "warnings":["Research only. No private API keys, account access or order placement.",
          "Delta BTCUSD settlement is INR and USD_INR_ASSUMPTION is a configurable FX approximation, not historical USD/INR.",
          "Minimum 0.001 BTC lot can make small-account positions infeasible; size is rounded down after converting INR notional to BTC at entry price.",
          "Funding series timestamps and units are taken from Delta public history; inspect output counts before relying on funding P&L.",
          "Liquidation proxy is not exchange-certified; maintenance-margin scaling and product metadata may change."],
         "results":results}
    with open("delta_btc_futures_backtest.json","w") as f: json.dump(out,f,indent=2)
    with open("delta_btc_futures_trades.csv","w") as f:
        import csv
        fields=["capital_key","side","entry_time_utc","exit_time_utc","entry","stop","target","exit","exit_reason","quantity_btc","leverage","margin_inr","notional_inr","gross_pnl_inr","fees_slippage_inr","funding_inr","liquidation_adjustment_inr","net_pnl_inr","equity_after_inr","liquidation_price_proxy"]
        w=csv.DictWriter(f,fieldnames=fields); w.writeheader()
        for key,res in results.items():
            for row in res["trade_details"]: w.writerow({"capital_key":key,**row})
    print("DELTA_FUTURES_BACKTEST="+json.dumps({k:{a:b for a,b in v.items() if a!="trade_details"} for k,v in results.items()}))

if __name__=="__main__": main()
