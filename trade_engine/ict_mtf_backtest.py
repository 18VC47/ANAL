#!/usr/bin/env python3
"""ChartLab BTCUSDT 120-day MTF trend-pullback backtest (research only).

Strategy v2:
- 4H trend regime: EMA50/EMA200 alignment and close on trend side of EMA50.
- 1H confirmation: EMA20/EMA50 alignment.
- 15m pullback: retrace near EMA20/EMA50, then close back through EMA20
  with RSI confirmation and a close beyond the prior candle's high/low.
- 5m execution: first completed 5m candle after the 15m setup must confirm
  by breaking the previous 5m candle extreme in the trade direction.
- Entry at the following 5m open; ATR/swing structural stop; 2R target.
- No overlapping positions; stop-first if stop and target are touched in one bar.
- Fees and slippage included. No live orders are placed.
"""
import json, time, urllib.parse, urllib.request
from datetime import datetime, timezone

BASE = "https://data-api.binance.vision/api/v3/klines"
DAYS = 120
FEE_BPS = 5.0
SLIP_BPS = 2.0
RR = 2.0
MAX_HOLD_5M = 48
MAX_RISK_PCT = 0.015

def fetch_5m():
    end = int(time.time() * 1000)
    cursor = end - DAYS * 86400000
    rows = []
    while cursor < end:
        q = urllib.parse.urlencode({"symbol":"BTCUSDT","interval":"5m","startTime":cursor,"endTime":end,"limit":1000})
        req = urllib.request.Request(BASE + "?" + q, headers={"User-Agent":"ChartLab-Backtest/2.0"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            batch = json.loads(resp.read().decode())
        if not batch:
            break
        rows.extend(batch)
        nxt = int(batch[-1][6]) + 1
        if nxt <= cursor:
            break
        cursor = nxt
        if len(batch) < 1000:
            break
        time.sleep(.06)
    now = int(time.time() * 1000)
    out = {}
    for r in rows:
        if int(r[6]) <= now:
            out[int(r[0])] = {"t":int(r[0]),"o":float(r[1]),"h":float(r[2]),"l":float(r[3]),"c":float(r[4]),"v":float(r[5]),"ct":int(r[6])}
    return [out[k] for k in sorted(out)]

def aggregate(src, minutes):
    width = minutes * 60000
    buckets = {}
    for c in src:
        key = (c["t"] // width) * width
        b = buckets.get(key)
        if b is None:
            buckets[key] = {"t":key,"o":c["o"],"h":c["h"],"l":c["l"],"c":c["c"],"v":c["v"],"ct":key+width-1}
        else:
            b["h"] = max(b["h"],c["h"]); b["l"] = min(b["l"],c["l"])
            b["c"] = c["c"]; b["v"] += c["v"]
    now = int(time.time() * 1000)
    return [buckets[k] for k in sorted(buckets) if buckets[k]["ct"] <= now]

def ema(values, period):
    out = [None] * len(values)
    if len(values) < period:
        return out
    alpha = 2.0 / (period + 1)
    value = sum(values[:period]) / period
    out[period-1] = value
    for i in range(period,len(values)):
        value = values[i] * alpha + value * (1-alpha)
        out[i] = value
    return out

def rsi(values, period=14):
    out = [None] * len(values)
    if len(values) <= period:
        return out
    gains=[]; losses=[]
    for i in range(1,period+1):
        d=values[i]-values[i-1]; gains.append(max(d,0)); losses.append(max(-d,0))
    ag=sum(gains)/period; al=sum(losses)/period
    out[period] = 100 if al == 0 else 100 - 100/(1+ag/al)
    for i in range(period+1,len(values)):
        d=values[i]-values[i-1]
        ag=(ag*(period-1)+max(d,0))/period
        al=(al*(period-1)+max(-d,0))/period
        out[i]=100 if al==0 else 100-100/(1+ag/al)
    return out

def atr(candles, period=14):
    tr=[None]*len(candles)
    for i in range(1,len(candles)):
        x=candles[i]; p=candles[i-1]
        tr[i]=max(x["h"]-x["l"],abs(x["h"]-p["c"]),abs(x["l"]-p["c"]))
    out=[None]*len(candles)
    if len(candles)<=period: return out
    value=sum(tr[1:period+1])/period; out[period]=value
    for i in range(period+1,len(candles)):
        value=(value*(period-1)+tr[i])/period; out[i]=value
    return out

def enrich(candles):
    closes=[x["c"] for x in candles]
    e20=ema(closes,20); e50=ema(closes,50); e200=ema(closes,200)
    rs=rsi(closes); at=atr(candles)
    for i,x in enumerate(candles):
        x.update({"e20":e20[i],"e50":e50[i],"e200":e200[i],"rsi":rs[i],"atr":at[i]})
    return candles

def latest_index(arr, cursor, timestamp):
    while cursor < len(arr) and arr[cursor]["ct"] <= timestamp:
        cursor += 1
    return cursor-1, cursor

def main():
    m5=fetch_5m()
    if len(m5)<5000:
        raise RuntimeError(f"Only {len(m5)} completed 5m candles fetched")
    m15=enrich(aggregate(m5,15))
    h1=enrich(aggregate(m5,60))
    h4=enrich(aggregate(m5,240))
    c15=c1=c4=0
    trades=[]
    skip={"no_htf_trend":0,"no_15m_pullback_setup":0,"no_5m_trigger":0,"risk_too_wide":0}
    last_setup_ct=None
    i=1000
    while i < len(m5)-MAX_HOLD_5M-2:
        now=m5[i]["ct"]
        j15,c15=latest_index(m15,c15,now)
        j1,c1=latest_index(h1,c1,now)
        j4,c4=latest_index(h4,c4,now)
        if min(j15,j1,j4)<1:
            i+=1; continue
        a,b,d=m15[j15],h1[j1],h4[j4]
        if a["atr"] is None or a["e20"] is None or b["e50"] is None or d["e200"] is None:
            i+=1; continue
        # Process only the first 5m candle after a newly completed 15m candle.
        if a["ct"]==last_setup_ct:
            i+=1; continue
        last_setup_ct=a["ct"]
        long_trend=d["e50"] is not None and d["c"]>d["e50"] and d["e50"]>d["e200"] and b["e20"] is not None and b["e20"]>b["e50"]
        short_trend=d["e50"] is not None and d["c"]<d["e50"] and d["e50"]<d["e200"] and b["e20"] is not None and b["e20"]<b["e50"]
        side=None
        if long_trend: side="LONG"
        elif short_trend: side="SHORT"
        if side is None:
            skip["no_htf_trend"]+=1; i+=1; continue
        prev15=m15[j15-1]
        near_ema = min(abs(a["l"]-a["e20"]),abs(a["l"]-a["e50"])) <= 0.45*a["atr"] if side=="LONG" else min(abs(a["h"]-a["e20"]),abs(a["h"]-a["e50"])) <= 0.45*a["atr"]
        if side=="LONG":
            setup=near_ema and a["c"]>a["e20"] and a["c"]>prev15["h"] and 45<=a["rsi"]<=70 and a["c"]>a["o"]
        else:
            setup=near_ema and a["c"]<a["e20"] and a["c"]<prev15["l"] and 30<=a["rsi"]<=55 and a["c"]<a["o"]
        if not setup:
            skip["no_15m_pullback_setup"]+=1; i+=1; continue
        # Entry confirmation on the first completed 5m candle after the 15m close.
        k=i
        if m5[k]["t"] <= a["ct"]:
            k+=1
        if k+1>=len(m5):
            break
        trigger=m5[k]
        if side=="LONG":
            confirmed=trigger["c"]>trigger["o"] and trigger["c"]>m5[k-1]["h"]
        else:
            confirmed=trigger["c"]<trigger["o"] and trigger["c"]<m5[k-1]["l"]
        if not confirmed:
            skip["no_5m_trigger"]+=1; i=max(i+1,k+1); continue
        entry=m5[k+1]["o"]
        swing=m15[max(0,j15-5):j15+1]
        if side=="LONG":
            stop=min(x["l"] for x in swing)-0.12*a["atr"]
            risk=entry-stop
        else:
            stop=max(x["h"] for x in swing)+0.12*a["atr"]
            risk=stop-entry
        if risk<=0 or risk/entry>MAX_RISK_PCT:
            skip["risk_too_wide"]+=1; i=k+1; continue
        target=entry+RR*risk if side=="LONG" else entry-RR*risk
        exit_i=min(k+1+MAX_HOLD_5M,len(m5)-1)
        exit_price=m5[exit_i]["c"]; outcome="TIME"
        for n in range(k+1,exit_i+1):
            q=m5[n]
            sl=q["l"]<=stop if side=="LONG" else q["h"]>=stop
            tp=q["h"]>=target if side=="LONG" else q["l"]<=target
            if sl:
                outcome="LOSS"; exit_price=stop; exit_i=n; break
            if tp:
                outcome="WIN"; exit_price=target; exit_i=n; break
        gross=(exit_price-entry)*(1 if side=="LONG" else -1)/entry
        net=gross-2*(FEE_BPS+SLIP_BPS)/10000
        net_r=net*entry/risk
        trades.append({"side":side,"entry_time_utc":datetime.fromtimestamp(m5[k+1]["t"]/1000,timezone.utc).isoformat(),"entry":round(entry,2),"sl":round(stop,2),"tp":round(target,2),"exit":round(exit_price,2),"outcome":outcome,"net_R":round(net_r,3),"net_pct":round(net*100,4)})
        i=exit_i+1
    wins=[t for t in trades if t["net_R"]>0]
    losses=[t for t in trades if t["net_R"]<=0]
    gp=sum(t["net_R"] for t in wins); gl=abs(sum(t["net_R"] for t in losses))
    eq=peak=1.0; maxdd=0.0
    for t in trades:
        eq*=1+t["net_pct"]/100; peak=max(peak,eq); maxdd=max(maxdd,(peak-eq)/peak)
    result={"strategy":"MTF Trend Pullback v2","symbol":"BTCUSDT","period_days":DAYS,"first_candle_utc":datetime.fromtimestamp(m5[0]["t"]/1000,timezone.utc).isoformat(),"last_candle_utc":datetime.fromtimestamp(m5[-1]["t"]/1000,timezone.utc).isoformat(),"completed_5m_candles":len(m5),"timeframes":["4H","1H","15m","5m"],"rules":"4H EMA50/200 regime; 1H EMA20/50 confirmation; 15m EMA20/50 pullback and reclaim with RSI + prior candle breakout; first post-setup 5m break confirmation; next 5m open entry; 6-bar 15m swing stop plus 0.12 ATR; fixed 2R; 4h time stop; fees/slippage included; no overlapping positions.","trades":len(trades),"wins":len(wins),"losses":len(losses),"timeouts":sum(t["outcome"]=="TIME" for t in trades),"win_rate_pct":round(100*len(wins)/len(trades),2) if trades else 0,"net_profit_factor":round(gp/gl,3) if gl else None,"net_R":round(sum(t["net_R"] for t in trades),3),"net_return_pct":round((eq-1)*100,2),"max_drawdown_pct":round(maxdd*100,2),"fees_bps_per_side":FEE_BPS,"slippage_bps_per_side":SLIP_BPS,"skipped_counts":skip,"trades_detail":trades}
    with open("ict_mtf_backtest_120d.json","w") as f: json.dump(result,f,indent=2)
    print("ICT_MTF_BACKTEST_RESULT="+json.dumps({k:v for k,v in result.items() if k!="trades_detail"}))

if __name__=="__main__":
    main()
