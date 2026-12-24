#!/usr/bin/env python3
"""Research-only 120-day multi-timeframe ICT-style BTCUSDT backtest.
Uses only completed candles. ICT labels are OHLCV proxies, not proof of institutional orders.
"""
import json, time, urllib.parse, urllib.request
from datetime import datetime, timezone

BASE = "https://data-api.binance.vision/api/v3/klines"
DAYS, FEE_BPS, SLIP_BPS, MIN_RR, MAX_HOLD = 120, 5.0, 2.0, 2.0, 48

def get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "ChartLab-ICT-Backtest/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())

def fetch_5m():
    end = int(time.time() * 1000); start = end - DAYS * 86400000
    cursor, rows = start, []
    while cursor < end:
        q = urllib.parse.urlencode({"symbol":"BTCUSDT", "interval":"5m", "startTime":cursor, "endTime":end, "limit":1000})
        batch = get_json(BASE + "?" + q)
        if not batch: break
        rows.extend(batch); nxt = int(batch[-1][6]) + 1
        if nxt <= cursor: break
        cursor = nxt
        if len(batch) < 1000: break
        time.sleep(.08)
    now = int(time.time() * 1000); out = {}
    for r in rows:
        if int(r[6]) <= now:
            out[int(r[0])] = {"t":int(r[0]), "o":float(r[1]), "h":float(r[2]), "l":float(r[3]), "c":float(r[4]), "v":float(r[5]), "ct":int(r[6])}
    return [out[k] for k in sorted(out)]

def aggregate(src, minutes):
    width = minutes * 60000; buckets = {}
    for c in src:
        key = (c["t"] // width) * width; b = buckets.get(key)
        if b is None: buckets[key] = {"t":key,"o":c["o"],"h":c["h"],"l":c["l"],"c":c["c"],"v":c["v"],"ct":key+width-1}
        else:
            b["h"] = max(b["h"], c["h"]); b["l"] = min(b["l"], c["l"]); b["c"] = c["c"]; b["v"] += c["v"]
    now = int(time.time() * 1000)
    return [buckets[k] for k in sorted(buckets) if buckets[k]["ct"] <= now]

def pivots(c, left=3, right=3):
    hs, ls = [], []
    for i in range(left, len(c)-right):
        if all(c[i]["h"] > c[j]["h"] for j in range(i-left,i)) and all(c[i]["h"] >= c[j]["h"] for j in range(i+1,i+right+1)): hs.append((i,c[i]["h"]))
        if all(c[i]["l"] < c[j]["l"] for j in range(i-left,i)) and all(c[i]["l"] <= c[j]["l"] for j in range(i+1,i+right+1)): ls.append((i,c[i]["l"]))
    return hs, ls

def bias(c):
    if len(c) < 35: return "Neutral"
    hs, ls = pivots(c[-120:])
    if len(hs)<2 or len(ls)<2: return "Neutral"
    if hs[-1][1]>hs[-2][1] and ls[-1][1]>ls[-2][1]: return "Bullish"
    if hs[-1][1]<hs[-2][1] and ls[-1][1]<ls[-2][1]: return "Bearish"
    return "Neutral"

def latest_sweep(c, lookback=20):
    if len(c)<lookback+2: return None
    prior, x = c[-lookback-1:-1], c[-1]
    lo=min(z["l"] for z in prior); hi=max(z["h"] for z in prior)
    if x["l"]<lo and x["c"]>lo: return {"side":"LONG","extreme":x["l"],"kind":"sell-side liquidity sweep"}
    if x["h"]>hi and x["c"]<hi: return {"side":"SHORT","extreme":x["h"],"kind":"buy-side liquidity sweep"}
    return None

def setup_zone(c, side):
    found=[]
    for i in range(max(2,len(c)-24),len(c)):
        a,x=c[i-2],c[i]; rng=max(x["h"]-x["l"],1e-12); body=abs(x["c"]-x["o"])/rng
        if side=="LONG" and x["l"]>a["h"] and x["c"]>x["o"] and body>=.55:
            ob=None
            for j in range(i-1,max(-1,i-5),-1):
                if c[j]["c"]<c[j]["o"]: ob=(c[j]["l"],c[j]["h"]); break
            found.append({"lo":a["h"],"hi":x["l"],"ob":ob,"kind":"Bullish displacement FVG"})
        elif side=="SHORT" and x["h"]<a["l"] and x["c"]<x["o"] and body>=.55:
            ob=None
            for j in range(i-1,max(-1,i-5),-1):
                if c[j]["c"]>c[j]["o"]: ob=(c[j]["l"],c[j]["h"]); break
            found.append({"lo":x["h"],"hi":a["l"],"ob":ob,"kind":"Bearish displacement FVG"})
    return found[-1] if found else None

def candle_confirm(prev, cur, side):
    rng=max(cur["h"]-cur["l"],1e-12); body=abs(cur["c"]-cur["o"])
    if side=="LONG":
        engulf=cur["c"]>cur["o"] and prev["c"]<prev["o"] and cur["c"]>=prev["o"] and cur["o"]<=prev["c"]
        reject=(min(cur["o"],cur["c"])-cur["l"])/rng>=.45 and cur["c"]>cur["o"]
        return engulf or reject or (cur["c"]>cur["o"] and body/rng>=.65)
    engulf=cur["c"]<cur["o"] and prev["c"]>prev["o"] and cur["c"]<=prev["o"] and cur["o"]>=prev["c"]
    reject=(cur["h"]-max(cur["o"],cur["c"]))/rng>=.45 and cur["c"]<cur["o"]
    return engulf or reject or (cur["c"]<cur["o"] and body/rng>=.65)

def main():
    m5=fetch_5m()
    if len(m5)<5000: raise RuntimeError(f"Only {len(m5)} completed 5m candles fetched; refusing unreliable test")
    frames={5:m5,15:aggregate(m5,15),30:aggregate(m5,30),60:aggregate(m5,60),240:aggregate(m5,240),1440:aggregate(m5,1440)}
    cursors={tf:0 for tf in frames}; trades=[]
    skipped={"htf_disagreement":0,"no_30m_sweep":0,"no_15m_fvg":0,"no_5m_retest_confirmation":0}
    i=600
    while i < len(m5)-MAX_HOLD-1:
        now=m5[i]["ct"]; vis={}
        for tf, arr in frames.items():
            k=cursors[tf]
            while k<len(arr) and arr[k]["ct"]<=now: k+=1
            cursors[tf]=k; vis[tf]=arr[:k]
        d1,d4,h1,m30,m15=vis[1440],vis[240],vis[60],vis[30],vis[15]
        if min(len(d1),len(d4),len(h1),len(m30),len(m15)) < 35: i+=1; continue
        bD,b4,b1=bias(d1),bias(d4),bias(h1)
        if bD not in ("Bullish","Bearish") or b4!=bD or b1!=bD:
            skipped["htf_disagreement"]+=1; i+=1; continue
        side="LONG" if bD=="Bullish" else "SHORT"
        sweep=latest_sweep(m30[-80:])
        if not sweep or sweep["side"]!=side:
            skipped["no_30m_sweep"]+=1; i+=1; continue
        z=setup_zone(m15[-100:],side)
        if not z:
            skipped["no_15m_fvg"]+=1; i+=1; continue
        lo,hi=z["lo"],z["hi"]
        if z["ob"]:
            overlap_lo=max(lo,z["ob"][0]); overlap_hi=min(hi,z["ob"][1])
            if overlap_lo<overlap_hi: lo,hi=overlap_lo,overlap_hi
        cur,prev=m5[i],m5[i-1]
        if not (cur["l"]<=hi and cur["h"]>=lo and candle_confirm(prev,cur,side)):
            skipped["no_5m_retest_confirmation"]+=1; i+=1; continue
        entry=m5[i+1]["o"]
        stop=min(sweep["extreme"],lo)-entry*.0003 if side=="LONG" else max(sweep["extreme"],hi)+entry*.0003
        risk=entry-stop if side=="LONG" else stop-entry
        if risk<=0 or risk/entry>.012: i+=1; continue
        target=entry+MIN_RR*risk if side=="LONG" else entry-MIN_RR*risk
        outcome="TIME"; exit_price=m5[min(i+MAX_HOLD,len(m5)-1)]["c"]; exit_i=min(i+MAX_HOLD,len(m5)-1)
        for j in range(i+1,min(i+MAX_HOLD+1,len(m5))):
            q=m5[j]; sl=q["l"]<=stop if side=="LONG" else q["h"]>=stop; tp=q["h"]>=target if side=="LONG" else q["l"]<=target
            if sl: outcome="LOSS"; exit_price=stop; exit_i=j; break
            if tp: outcome="WIN"; exit_price=target; exit_i=j; break
        gross=(exit_price-entry)*(1 if side=="LONG" else -1)/entry
        net=gross-2*(FEE_BPS+SLIP_BPS)/10000; net_r=net*entry/risk
        trades.append({"side":side,"entry_time_utc":datetime.fromtimestamp(m5[i+1]["t"]/1000,timezone.utc).isoformat(),"entry":round(entry,2),"sl":round(stop,2),"tp":round(target,2),"exit":round(exit_price,2),"outcome":outcome,"net_R":round(net_r,3),"net_pct":round(net*100,4)})
        i=exit_i+1
    wins=[t for t in trades if t["net_R"]>0]; losses=[t for t in trades if t["net_R"]<=0]
    gp=sum(t["net_R"] for t in wins); gl=abs(sum(t["net_R"] for t in losses))
    equity=peak=1.0; maxdd=0.0
    for t in trades:
        equity*=1+t["net_pct"]/100; peak=max(peak,equity); maxdd=max(maxdd,(peak-equity)/peak)
    result={"symbol":"BTCUSDT","period_days":DAYS,"first_candle_utc":datetime.fromtimestamp(m5[0]["t"]/1000,timezone.utc).isoformat(),"last_candle_utc":datetime.fromtimestamp(m5[-1]["t"]/1000,timezone.utc).isoformat(),"completed_5m_candles":len(m5),"timeframes":["1D","4H","1H","30m","15m","5m"],"rules":"1D=4H=1H swing structure alignment; 30m liquidity sweep; 15m displacement FVG with OB overlap where present; 5m retest plus rejection/engulfing/displacement confirmation; next 5m open entry; sweep/POI structural stop; fixed 2R target; stop-first same-bar; no overlapping trades; 4h max hold.","trades":len(trades),"wins":len(wins),"losses":len(losses),"timeouts":sum(t["outcome"]=="TIME" for t in trades),"win_rate_pct":round(100*len(wins)/len(trades),2) if trades else 0,"net_profit_factor":round(gp/gl,3) if gl else None,"net_R":round(sum(t["net_R"] for t in trades),3),"net_return_pct":round((equity-1)*100,2),"max_drawdown_pct":round(maxdd*100,2),"fees_bps_per_side":FEE_BPS,"slippage_bps_per_side":SLIP_BPS,"skipped_counts":skipped,"trades_detail":trades}
    with open("ict_mtf_backtest_120d.json","w") as f: json.dump(result,f,indent=2)
    print("ICT_MTF_BACKTEST_RESULT="+json.dumps({k:v for k,v in result.items() if k!="trades_detail"}))

if __name__=="__main__": main()
