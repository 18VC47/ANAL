"""HTML email alerts; credentials are read only from environment variables."""
import os, smtplib
from email.message import EmailMessage
from datetime import datetime
from config import IST


def send_signal(signal, backtest):
    sender=os.getenv('GMAIL_SENDER','').strip(); password=os.getenv('GMAIL_APP_PASSWORD','').replace(' ','').strip()
    recipient=os.getenv('REPORT_TO','').strip()
    if not sender or not password or not recipient: raise RuntimeError('Set GMAIL_SENDER, GMAIL_APP_PASSWORD and REPORT_TO before enabling email.')
    side=signal['side']; color='#15803d' if side=='LONG' else '#b91c1c'
    bt=f"{backtest.get('trades',0)} trades | win rate {backtest.get('win_rate_pct','n/a')}% | PF {backtest.get('net_profit_factor','n/a')} | max DD {backtest.get('max_drawdown_pct','n/a')}%"
    notes=''.join(f'<li>{x}</li>' for x in signal['notes'])
    html=f'''<!doctype html><html><body style="font-family:Arial;background:#f1f5f9;padding:20px"><div style="max-width:680px;margin:auto;background:white;padding:24px;border-radius:14px"><h2 style="margin-top:0">ChartLab BTC Trade Candidate</h2><div style="color:white;background:{color};padding:12px;border-radius:8px;font-weight:bold">{side} · {signal['timeframe']} · Score {signal['score']}/5</div><p><b>Entry reference:</b> ${signal['entry']:,.2f}</p><p><b>POI zone:</b> ${signal['entry_zone'][0]:,.2f} – ${signal['entry_zone'][1]:,.2f}</p><p><b>Stop loss:</b> ${signal['stop_loss']:,.2f}</p><p><b>Take profit:</b> ${signal['take_profit']:,.2f}</p><p><b>Estimated R:R:</b> 1:{signal['rr']}</p><p><b>Higher timeframe:</b> 1H {signal['htf_bias']['1h']} · 4H {signal['htf_bias']['4h']}</p><h3>Why it triggered</h3><ul>{notes}</ul><h3>Historical baseline check</h3><p>{bt}</p><p><b>Execution:</b> Wait for your own chart confirmation. If price has moved away from the entry zone or the setup invalidates, skip it. Do not chase.</p><hr><small>Research alert only; no orders are placed. SMC labels are algorithmic proxies, not verified institutional activity. Historical backtest is not a guarantee.</small></div></body></html>'''
    msg=EmailMessage(); msg['Subject']=f"ChartLab {side} BTCUSDT · {signal['timeframe']} · RR 1:{signal['rr']}"
    msg['From']=sender; msg['To']=recipient
    msg.set_content(f"{side} BTCUSDT | TF {signal['timeframe']} | Entry {signal['entry']} | SL {signal['stop_loss']} | TP {signal['take_profit']} | RR 1:{signal['rr']}\nResearch alert only.")
    msg.add_alternative(html,subtype='html')
    with smtplib.SMTP('smtp.gmail.com',587,timeout=30) as smtp:
        smtp.ehlo(); smtp.starttls(); smtp.login(sender,password); smtp.send_message(msg)
