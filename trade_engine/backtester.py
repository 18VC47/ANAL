"""Chronological, fee-aware baseline backtest on historical 15m BTC candles."""
from market_structure import ema
from config import MIN_RR


def run_backtest(candles, fee_bps=5.0, slippage_bps=2.0):
    """Baseline trend-pullback/FVG strategy. No future candle is used for a signal.

    Entry is next candle open after a completed signal candle. SL/TP are fixed at
    signal time. If both are touched in one candle, conservatively count the stop first.
    """
    if len(candles)<300: return {'status':'insufficient_data','trades':0,'reason':'Need at least 300 completed 15m candles.'}
    closes=[x['c'] for x in candles]; e20,e50=ema(closes,20),ema(closes,50)
    trades=[]; i=60
    while i<len(candles)-2:
        c=candles[i]; prev=candles[i-1]; side=None
        if c['c']>e20[i]>e50[i] and c['l']<=e20[i] and c['c']>c['o'] and c['c']>prev['h']:
            side='LONG'
        elif c['c']<e20[i]<e50[i] and c['h']>=e20[i] and c['c']<c['o'] and c['c']<prev['l']:
            side='SHORT'
        if not side: i+=1; continue
        entry=candles[i+1]['o']
        risk=max(c['h']-c['l'],entry*.001)
        stop=entry-risk if side=='LONG' else entry+risk
        target=entry+risk*MIN_RR if side=='LONG' else entry-risk*MIN_RR
        outcome=None; exit_price=None; exit_i=None
        for j in range(i+1,min(i+1+96,len(candles))):
            bar=candles[j]
            stop_hit=bar['l']<=stop if side=='LONG' else bar['h']>=stop
            target_hit=bar['h']>=target if side=='LONG' else bar['l']<=target
            if stop_hit: outcome='loss'; exit_price=stop; exit_i=j; break
            if target_hit: outcome='win'; exit_price=target; exit_i=j; break
        if outcome is None:
            i+=1; continue
        gross=(exit_price-entry)*(1 if side=='LONG' else -1)/entry
        costs=2*(fee_bps+slippage_bps)/10000
        net=gross-costs
        trades.append({'side':side,'entry_time':candles[i+1]['t'],'exit_time':candles[exit_i]['t'],
                       'outcome':outcome,'gross_return_pct':gross*100,'net_return_pct':net*100,
                       'r_multiple':(2 if outcome=='win' else -1)-costs*entry/risk})
        i=exit_i+1
    wins=[t for t in trades if t['net_return_pct']>0]
    losses=[t for t in trades if t['net_return_pct']<=0]
    gross_profit=sum(t['net_return_pct'] for t in wins); gross_loss=abs(sum(t['net_return_pct'] for t in losses))
    equity=peak=1.0; max_dd=0
    for t in trades:
        equity*=1+t['net_return_pct']/100; peak=max(peak,equity); max_dd=max(max_dd,(peak-equity)/peak)
    return {'status':'complete','strategy':'15m EMA20/EMA50 pullback + completed-candle momentum confirmation',
      'trades':len(trades),'wins':len(wins),'losses':len(losses),'win_rate_pct':round(len(wins)/len(trades)*100,2) if trades else 0,
      'net_profit_factor':round(gross_profit/gross_loss,2) if gross_loss else None,
      'net_return_pct':round((equity-1)*100,2),'max_drawdown_pct':round(max_dd*100,2),
      'fees_bps_per_side':fee_bps,'slippage_bps_per_side':slippage_bps,
      'warning':'Historical simulation only; baseline is not proof of future edge. Conservative same-bar stop-first handling.'}
