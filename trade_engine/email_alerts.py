"""Professional, thesis-led BTC trade and watchlist emails."""
import html
import os
import smtplib
from datetime import datetime, timezone, timedelta
from email.message import EmailMessage

IST = timezone(timedelta(hours=5, minutes=30))


def price(v):
    return f"${float(v):,.2f}"


def when(v=None):
    if v is None:
        v = datetime.now(IST).timestamp()
    try:
        n = float(v)
        if n > 10_000_000_000:
            n /= 1000
        return datetime.fromtimestamp(n, timezone.utc).astimezone(IST).strftime("%d %b %Y, %I:%M %p IST")
    except (TypeError, ValueError, OSError):
        return str(v)


def _send(msg):
    sender = os.getenv("GMAIL_SENDER", "").strip()
    password = os.getenv("GMAIL_APP_PASSWORD", "").replace(" ", "").strip()
    recipient = os.getenv("REPORT_TO", "").strip()
    if not all((sender, password, recipient)):
        raise RuntimeError("Set GMAIL_SENDER, GMAIL_APP_PASSWORD and REPORT_TO.")
    msg["From"], msg["To"] = sender, recipient
    with smtplib.SMTP("smtp.gmail.com", 587, timeout=30) as smtp:
        smtp.ehlo()
        smtp.starttls()
        smtp.login(sender, password)
        smtp.send_message(msg)


def _list(items):
    return "\n".join("  • " + str(x) for x in items if x)


def build_trade_email(signal, backtest):
    side = signal["side"].upper()
    entry, stop, target = (float(signal[k]) for k in ("entry", "stop_loss", "take_profit"))
    rr = float(signal["rr"])
    zone = signal.get("entry_zone") or [entry, entry]
    t1 = entry + (1 if side == "LONG" else -1) * abs(entry - stop)
    htf, fib = signal.get("htf_bias") or {}, signal.get("fib") or {}
    conf = signal.get("confluences") or signal.get("notes") or []
    strategy_label = str(signal.get("strategy", "legacy_setup")).replace("_", " ").title()
    reasons = [f"Strategy engine: {strategy_label}",
               f"Market regime: {signal.get('regime', 'N/A')}",
               f"1H directional bias: {htf.get('1h', 'N/A')}",
               f"4H directional bias: {htf.get('4h', 'N/A')}",
               "POI / confluences: " + (", ".join(conf) if conf else "See levels")]
    if fib.get("location"):
        reasons.append("Premium/discount: " + fib["location"])
    if signal.get("candle_tags"):
        reasons.append("Candle read: " + ", ".join(signal["candle_tags"]))
    thesis = ("Buyers are expected to defend the marked demand/discount area and move toward opposing swing liquidity."
              if side == "LONG" else
              "Sellers are expected to defend the marked supply/premium area and move toward opposing swing liquidity.")
    plan = [f"Watch entry zone {price(zone[0])}–{price(zone[1])}; do not chase after an extended move.",
            f"Require completed-candle confirmation on {signal.get('timeframe', 'selected')} timeframe.",
            f"At +1R ({price(t1)}), follow the planned partial-profit / stop-management rule.",
            f"Final structural target: {price(target)}; planned R:R is 1:{rr:.2f}.",
            f"Thesis invalidation / stop: {price(stop)}. Exit according to the predefined risk limit."]
    stamp = when(signal.get("time") or signal.get("timestamp"))
    baseline = (f"Trades: {backtest.get('trades', 'N/A')} | Win rate: {backtest.get('win_rate_pct', 'N/A')}% | "
                f"Profit factor: {backtest.get('net_profit_factor', 'N/A')} | Return: {backtest.get('net_return_pct', 'N/A')}%")
    text = (f"CHARTLAB | BTCUSDT {side} TRADE PLAN\nGenerated: {stamp}\n\nMARKET VIEW\n{thesis}\n\n"
            f"TRADE LEVELS\nEntry zone: {price(zone[0])} – {price(zone[1])}\nReference entry: {price(entry)}\n"
            f"Stop-loss / invalidation: {price(stop)}\nTarget 1 (+1R): {price(t1)}\n"
            f"Target 2 (structure): {price(target)}\nPlanned R:R: 1:{rr:.2f}\nTimeframe: {signal.get('timeframe', 'N/A')}\n\n"
            f"WHY THIS SETUP\n{_list(reasons)}\n\nEXECUTION PLAN\n{_list(plan)}\n\n"
            "RISK MANAGEMENT\nA valid setup can still hit its stop. Keep position size within predefined account risk; "
            "slippage and fast markets can change realised exits. Analysis alert only; no order is placed.\n\n"
            f"MATCHING STRATEGY OUT-OF-SAMPLE VALIDATION\n{baseline}\n{backtest.get('sample', 'Historical results are context, not a prediction.')}")
    esc = lambda x: html.escape(str(x))
    reason_html = "".join(f"<li>{esc(x)}</li>" for x in reasons)
    plan_html = "".join(f"<li>{esc(x)}</li>" for x in plan)
    html_body = f"""<!doctype html><html><body style="margin:0;background:#f3f5f8;font-family:Arial;color:#172033">
<div style="max-width:680px;margin:22px auto;background:white;border:1px solid #e1e6ef;border-radius:14px;overflow:hidden">
<header style="padding:22px 26px;background:#14243a;color:white"><small style="letter-spacing:1.5px;color:#b8c8dd">CHARTLAB MARKET INTELLIGENCE</small>
<h1>BTCUSDT · {esc(side)} TRADE PLAN</h1><div>{esc(signal.get('timeframe','N/A'))} · {esc(stamp)}</div></header>
<main style="padding:22px 26px"><h2>Market thesis</h2><p style="line-height:1.6">{esc(thesis)}</p>
<h2>Trade levels</h2><table style="width:100%;border-collapse:collapse"><tr><td>Entry zone</td><td align="right"><b>{esc(price(zone[0]))} – {esc(price(zone[1]))}</b></td></tr>
<tr><td>Reference entry</td><td align="right">{esc(price(entry))}</td></tr><tr><td>Stop / invalidation</td><td align="right" style="color:#bd3434"><b>{esc(price(stop))}</b></td></tr>
<tr><td>Target 1 · +1R</td><td align="right">{esc(price(t1))}</td></tr><tr><td>Target 2 · structure</td><td align="right" style="color:#16804a"><b>{esc(price(target))}</b></td></tr>
<tr><td>Planned R:R</td><td align="right"><b>1:{rr:.2f}</b></td></tr></table>
<h2>Why this setup</h2><ul style="line-height:1.65">{reason_html}</ul><h2>Execution plan</h2><ol style="line-height:1.65">{plan_html}</ol>
<p style="padding:14px;background:#f5f7fa;border-radius:9px;font-size:13px;line-height:1.6"><b>Risk management:</b> A valid setup can still hit its stop. Keep size within predefined account risk; slippage can change realised exits. Analysis only — no order is placed.</p>
<small style="color:#64748b">Matching strategy holdout: {esc(baseline)}. {esc(backtest.get('sample', 'Historical stats are context, not a prediction.'))}</small></main></div></body></html>"""
    msg = EmailMessage()
    msg["Subject"] = f"ChartLab | BTCUSDT {side} plan | {signal.get('timeframe','N/A')} | R:R 1:{rr:.2f}"
    msg.set_content(text)
    msg.add_alternative(html_body, subtype="html")
    return msg


def build_watchlist_email(idea):
    side = idea["side"].upper()
    zone = idea["entry_zone"]
    trigger, invalid = float(idea["trigger"]), float(idea["invalidation"])
    direction = "above" if side == "LONG" else "below"
    htf = idea.get("htf_bias") or {}
    strategy = idea.get("strategy", "")
    is_breakout = strategy == "breakout_retest"
    if is_breakout:
        thesis = (f"The 1H 20-bar breakout is already confirmed. The trade is not active yet: wait for price to revisit the breakout level and a completed 15M candle to reject/hold that level in the breakout direction."
                  if side == "LONG" else
                  f"The 1H 20-bar breakdown is already confirmed. The trade is not active yet: wait for price to revisit the breakdown level and a completed 15M candle to reject/hold that level in the breakdown direction.")
        trigger_label = f"Retest hold level: {price(trigger)}"
        plan = [f"Watch for a pullback into the retest zone {price(zone[0])}–{price(zone[1])}.",
                f"Require a completed 15M candle to close {direction} {price(trigger)} after the retest.",
                "Do not chase the original breakout candle; wait for the retest and rejection.",
                f"Cancel the setup if price crosses the invalidation level {price(invalid)} first.",
                "Define the actual stop and target from the retest swing before any entry."]
    else:
        thesis = (f"Price is approaching potential demand. The long idea activates only after a completed {idea.get('timeframe')} candle closes above the trigger and holds its retest."
                  if side == "LONG" else
                  f"Price is approaching potential supply. The short idea activates only after a completed {idea.get('timeframe')} candle closes below the trigger and rejects its retest.")
        trigger_label = f"Trigger: close {direction} {price(trigger)}"
        plan = [f"Watch POI {price(zone[0])}–{price(zone[1])}.",
                f"Wait for a completed candle close {direction} {price(trigger)}.",
                "After the break, wait for a retest and a clear hold/rejection before considering entry.",
                f"Cancel the idea if price invalidates the zone at {price(invalid)} first.",
                "Set actual entry, stop and target from the retest structure; this alert does not invent those levels."]

    reasons = [f"Strategy engine: {str(strategy or 'legacy_setup').replace('_', ' ').title()}",
               f"Market regime: {idea.get('regime', 'N/A')}",
               f"1H bias: {htf.get('1h','N/A')}", f"4H bias: {htf.get('4h','N/A')}",
               f"Zone: {idea.get('zone_kind','POI')}", f"Liquidity: {idea.get('liquidity_context','N/A')}",
               f"Premium/discount: {idea.get('premium_discount','N/A')}",
               "Candle read: " + (", ".join(idea.get("candle_tags") or []) or "No standout pattern")]
    text = (f"CHARTLAB | BTCUSDT {side} WATCH PLAN\n\nMARKET THESIS\n{thesis}\n\n"
            f"POINT OF INTEREST\n{price(zone[0])} – {price(zone[1])}\n{trigger_label}\n"
            f"Invalidation: {price(invalid)}\n\nANALYSIS\n{_list(reasons)}\n\nEXECUTION PLAN\n{_list(plan)}\n\n"
            "Developing setup, not an entry yet. Wait for the stated confirmation and define risk before entry. No order is placed.")
    esc = lambda x: html.escape(str(x))
    reason_html = "".join(f"<li>{esc(x)}</li>" for x in reasons)
    plan_html = "".join(f"<li>{esc(x)}</li>" for x in plan)
    html_body = f"""<!doctype html><html><body style="margin:0;background:#f3f5f8;font-family:Arial;color:#172033">
<div style="max-width:680px;margin:22px auto;background:white;border:1px solid #e1e6ef;border-radius:14px;overflow:hidden">
<header style="padding:22px 26px;background:#14243a;color:white"><small style="letter-spacing:1.5px;color:#b8c8dd">CHARTLAB MARKET INTELLIGENCE</small>
<h1>BTCUSDT · {esc(side)} WATCH PLAN</h1><div>{esc(idea.get('timeframe','N/A'))} · CONDITIONAL SETUP</div></header>
<main style="padding:22px 26px"><h2>Market thesis</h2><p style="line-height:1.6">{esc(thesis)}</p>
<h2>Key levels</h2><p>POI: <b>{esc(price(zone[0]))} – {esc(price(zone[1]))}</b><br>{esc(trigger_label)}<br>Invalidation: <b>{esc(price(invalid))}</b></p>
<h2>Analysis</h2><ul style="line-height:1.65">{reason_html}</ul><h2>Execution plan</h2><ol style="line-height:1.65">{plan_html}</ol>
<p style="padding:14px;background:#f5f7fa;border-radius:9px;font-size:13px">Developing setup — not an entry yet. Wait for confirmation and define risk before entry. No order is placed.</p></main></div></body></html>"""
    msg = EmailMessage()
    msg["Subject"] = f"ChartLab | BTCUSDT {side} watch | {idea.get('timeframe','N/A')} | Conditional setup"
    msg.set_content(text)
    msg.add_alternative(html_body, subtype="html")
    return msg

def send_signal(signal, backtest):
    _send(build_trade_email(signal, backtest))


def send_watchlist(idea):
    _send(build_watchlist_email(idea))
