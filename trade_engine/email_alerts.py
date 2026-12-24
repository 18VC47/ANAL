"""Compact HTML/text email alerts."""
import os
import smtplib
from email.message import EmailMessage


def _connect_and_send(msg):
    sender = os.getenv('GMAIL_SENDER', '').strip()
    password = os.getenv('GMAIL_APP_PASSWORD', '').replace(' ', '').strip()
    recipient = os.getenv('REPORT_TO', '').strip()
    if not sender or not password or not recipient:
        raise RuntimeError('Set GMAIL_SENDER, GMAIL_APP_PASSWORD and REPORT_TO.')
    msg['From'] = sender
    msg['To'] = recipient
    with smtplib.SMTP('smtp.gmail.com', 587, timeout=30) as smtp:
        smtp.ehlo()
        smtp.starttls()
        smtp.login(sender, password)
        smtp.send_message(msg)


def send_signal(signal, backtest):
    side = signal['side']
    entry = signal['entry']
    sl = signal['stop_loss']
    tp = signal['take_profit']
    rr = signal['rr']
    notes = ', '.join(signal.get('confluences', signal.get('notes', [])))
    text = (f"TRADE SETUP | BTCUSDT {side} ({signal['timeframe']})\n"
            f"Entry: {entry:.2f} | Zone: {signal['entry_zone'][0]:.2f}-{signal['entry_zone'][1]:.2f}\n"
            f"SL: {sl:.2f} | TP: {tp:.2f} | RR: 1:{rr}\n"
            f"HTF: 1H {signal['htf_bias']['1h']} / 4H {signal['htf_bias']['4h']}\n"
            f"Confluences: {notes}\n"
            "Manual confirmation required. No orders are placed.")
    html = f"""<div style="font-family:Arial;max-width:560px;line-height:1.5">
    <h3>TRADE SETUP · BTCUSDT {side}</h3><p><b>{signal['timeframe']} | RR 1:{rr}</b></p>
    <p>Entry: <b>${entry:,.2f}</b> (zone ${signal['entry_zone'][0]:,.2f}–${signal['entry_zone'][1]:,.2f})<br>
    SL: <b>${sl:,.2f}</b><br>TP: <b>${tp:,.2f}</b></p>
    <p>HTF: 1H {signal['htf_bias']['1h']} / 4H {signal['htf_bias']['4h']}<br>
    Confluences: {notes}</p><small>Research alert only. Verify before entry; no orders are placed.</small></div>"""
    msg = EmailMessage()
    msg['Subject'] = f"ChartLab TRADE {side} BTC · {signal['timeframe']} · 1:{rr}"
    msg.set_content(text)
    msg.add_alternative(html, subtype='html')
    _connect_and_send(msg)


def send_watchlist(idea):
    side = idea['side']
    text = (f"WAIT / WATCHLIST | BTCUSDT {side} ({idea['timeframe']})\n"
            f"POI: {idea['entry_zone'][0]:.2f}-{idea['entry_zone'][1]:.2f}\n"
            f"Trigger: completed candle break of {idea['trigger']:.2f}\n"
            f"Invalidation: {idea['invalidation']:.2f}\n"
            f"HTF: 1H {idea['htf_bias']['1h']} / 4H {idea['htf_bias']['4h']} | "
            f"Premium/Discount: {idea['premium_discount']}\n"
            f"Zone: {idea['zone_kind']} | {idea['liquidity_context']}\n"
            f"Candles: {', '.join(idea['candle_tags'])}\n"
            f"Plan: {idea['reason']}\nNo entry until trigger + retest confirmation.")
    html = f"""<div style="font-family:Arial;max-width:560px;line-height:1.5">
    <h3>WAIT / WATCHLIST · BTCUSDT {side}</h3><p><b>{idea['timeframe']}</b> — not an entry signal</p>
    <p>POI: ${idea['entry_zone'][0]:,.2f}–${idea['entry_zone'][1]:,.2f}<br>
    Trigger: completed candle break of <b>${idea['trigger']:,.2f}</b><br>
    Invalidation: <b>${idea['invalidation']:,.2f}</b></p>
    <p>HTF: 1H {idea['htf_bias']['1h']} / 4H {idea['htf_bias']['4h']}<br>
    {idea['zone_kind']} · {idea['liquidity_context']}<br>
    Candle: {', '.join(idea['candle_tags'])}<br>
    Premium/Discount: {idea['premium_discount']}</p>
    <p><b>WAIT:</b> require trigger break and retest. No entry yet.</p></div>"""
    msg = EmailMessage()
    msg['Subject'] = f"ChartLab WATCH {side} BTC · {idea['timeframe']} · WAIT"
    msg.set_content(text)
    msg.add_alternative(html, subtype='html')
    _connect_and_send(msg)
