#!/usr/bin/env python3
"""Evidence-first BTC market report. Heuristic analysis, not financial advice."""
import os, json, time, math, re, html, smtplib, urllib.request, urllib.parse, urllib.error
from datetime import datetime, timezone, timedelta
from email.message import EmailMessage
from xml.etree import ElementTree as ET

IST = timezone(timedelta(hours=5, minutes=30))
BINANCE = 'https://data-api.binance.vision/api/v3/klines'
COINALYZE = 'https://api.coinalyze.net/v1'
SYMBOL = 'BTCUSDT'
TIMEFRAMES = [('1M','1 month'),('1w','1 week'),('1d','1 day'),('1h','1 hour'),('30m','30 minutes')]


def get_json(url, headers=None, timeout=25):
    req = urllib.request.Request(url, headers=headers or {'User-Agent':'ChartLab-DailyResearch/1.0'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode('utf-8'))


def get_text(url, timeout=20):
    req=urllib.request.Request(url,headers={'User-Agent':'ChartLab-DailyResearch/1.0'})
    with urllib.request.urlopen(req,timeout=timeout) as r: return r.read().decode('utf-8','replace')


def fetch_klines(interval, limit=600):
    q=urllib.parse.urlencode({'symbol':SYMBOL,'interval':interval,'limit':limit})
    raw=get_json(BINANCE+'?'+q)
    rows=[]
    for x in raw:
        rows.append({'t':int(x[0]),'o':float(x[1]),'h':float(x[2]),'l':float(x[3]),'c':float(x[4]),'v':float(x[5]),'close_t':int(x[6])})
    # Exclude the still-forming candle to avoid presenting live/incomplete values as confirmed.
    now=int(time.time()*1000)
    if rows and rows[-1]['close_t'] > now: rows.pop()
    return rows


def pivots(candles, left=3, right=3):
    highs=[]; lows=[]
    for i in range(left, len(candles)-right):
        h=candles[i]['h']; l=candles[i]['l']
        if all(h>candles[j]['h'] for j in range(i-left,i)) and all(h>=candles[j]['h'] for j in range(i+1,i+right+1)):
            highs.append((i,h))
        if all(l<candles[j]['l'] for j in range(i-left,i)) and all(l<=candles[j]['l'] for j in range(i+1,i+right+1)):
            lows.append((i,l))
    return highs,lows


def structure(c):
    highs,lows=pivots(c)
    last=c[-1]['c']
    sh=highs[-1][1] if highs else None; sl=lows[-1][1] if lows else None
    prevh=highs[-2][1] if len(highs)>1 else None; prevl=lows[-2][1] if len(lows)>1 else None
    bias='Neutral'; notes=[]
    if len(highs)>=2 and len(lows)>=2:
        if sh>prevh and sl>prevl: bias='Bullish'; notes.append('Recent confirmed swing highs and lows are rising (HH + HL).')
        elif sh<prevh and sl<prevl: bias='Bearish'; notes.append('Recent confirmed swing highs and lows are falling (LH + LL).')
        else: notes.append('Swing structure is mixed; no clean HH/HL or LH/LL sequence.')
    broke_up=bool(sh and last>sh); broke_dn=bool(sl and last<sl)
    event='No confirmed close-break of latest swing level'
    if broke_up: event='Bullish BOS candidate: latest completed candle closed above confirmed swing high'
    elif broke_dn: event='Bearish BOS candidate: latest completed candle closed below confirmed swing low'
    return {'bias':bias,'swing_high':sh,'swing_low':sl,'event':event,'highs':highs,'lows':lows,'notes':notes}


def find_fvg(c):
    found=[]
    for i in range(2,len(c)):
        a,b=c[i-2],c[i]
        if b['l']>a['h']: found.append({'type':'Bullish FVG','low':a['h'],'high':b['l'],'index':i})
        if b['h']<a['l']: found.append({'type':'Bearish FVG','low':b['h'],'high':a['l'],'index':i})
    return found[-8:]


def find_order_blocks(c):
    # Transparent proxy: last opposite candle before a strong displacement candle.
    out=[]
    for i in range(2,len(c)):
        x=c[i]; prev=c[i-1]
        rng=max(x['h']-x['l'],1e-9); body=abs(x['c']-x['o'])
        if body/rng < .68: continue
        if x['c']>x['o'] and prev['c']<prev['o'] and x['c']>c[i-2]['h']:
            out.append({'type':'Bullish OB proxy','low':prev['l'],'high':prev['h'],'index':i-1})
        elif x['c']<x['o'] and prev['c']>prev['o'] and x['c']<c[i-2]['l']:
            out.append({'type':'Bearish OB proxy','low':prev['l'],'high':prev['h'],'index':i-1})
    return out[-6:]


def equal_levels(values, tolerance_pct=0.0015):
    clusters=[]
    for _,v in values[-12:]:
        hit=next((x for x in clusters if abs(v-x['mean'])/max(x['mean'],1e-9)<=tolerance_pct),None)
        if hit: hit['vals'].append(v); hit['mean']=sum(hit['vals'])/len(hit['vals'])
        else: clusters.append({'mean':v,'vals':[v]})
    return [round(x['mean'],2) for x in clusters if len(x['vals'])>=2]


def fib_levels(c):
    hi=max(x['h'] for x in c[-120:]); lo=min(x['l'] for x in c[-120:]); d=hi-lo
    return {'swing_low':lo,'swing_high':hi,'levels':{str(k):round(hi-d*k,2) for k in [0,.236,.382,.5,.618,.786,1]},'premium_discount':'Discount' if c[-1]['c']<(hi+lo)/2 else 'Premium'}


def analyse_tf(c):
    s=structure(c); f=find_fvg(c); ob=find_order_blocks(c); fib=fib_levels(c)
    price=c[-1]['c']
    effective_bias=s['bias']
    if s['event'].startswith('Bullish BOS candidate'): effective_bias='Bullish'
    elif s['event'].startswith('Bearish BOS candidate'): effective_bias='Bearish'
    return {'price':price,'bias':effective_bias,'swing_trend':s['bias'],'structure':s,'fvg':f,'order_blocks':ob,'fib':fib,'eqh':equal_levels(s['highs']),'eql':equal_levels(s['lows']),'last_candle_utc':datetime.fromtimestamp(c[-1]['close_t']/1000,timezone.utc).isoformat()}


def coinalyze_data():
    key=os.getenv('COINALYZE_API_KEY','').strip()
    if not key: return {'status':'Not configured','note':'COINALYZE_API_KEY not set; OI/funding/liquidation metrics omitted.'}
    headers={'api_key':key,'User-Agent':'ChartLab-DailyResearch/1.0'}
    try:
        markets=get_json(COINALYZE+'/future-markets',headers)
        m=next((x for x in markets if x.get('symbol_on_exchange','').upper() in ('BTCUSDT','BTCUSDT.P') and x.get('is_perpetual')),None)
        if not m: m=next((x for x in markets if x.get('base_asset')=='BTC' and x.get('quote_asset')=='USDT' and x.get('is_perpetual')),None)
        if not m: return {'status':'Unavailable','note':'No BTC/USDT perpetual market mapping returned by Coinalyze.'}
        sym=m['symbol']; result={'status':'Available','symbol':sym,'source':'Coinalyze API'}
        for endpoint,label in [('open-interest','open_interest'),('funding-rate','funding_rate'),('predicted-funding-rate','predicted_funding_rate')]:
            try: result[label]=get_json(COINALYZE+'/'+endpoint+'?'+urllib.parse.urlencode({'symbols':sym}),headers)
            except Exception as e: result[label]={'error':str(e)}
        now=int(time.time()); start=now-24*3600
        for endpoint,label in [('liquidation-history','liquidations_24h'),('long-short-ratio-history','long_short_ratio')]:
            try:
                q={'symbols':sym,'interval':'1hour','from':start,'to':now}
                result[label]=get_json(COINALYZE+'/'+endpoint+'?'+urllib.parse.urlencode(q),headers)
            except Exception as e: result[label]={'error':str(e)}
        return result
    except Exception as e: return {'status':'Error','note':str(e)}


def news_headlines():
    # Public RSS headline metadata only; each item links to its original publisher.
    feeds=[('CoinDesk','https://www.coindesk.com/arc/outboundfeeds/rss/')]
    items=[]
    for name,url in feeds:
        try:
            root=ET.fromstring(get_text(url))
            for item in root.findall('.//item')[:8]:
                title=(item.findtext('title') or '').strip(); link=(item.findtext('link') or '').strip(); pub=(item.findtext('pubDate') or '').strip()
                if title and link: items.append({'publisher':name,'title':title,'url':link,'published':pub})
        except Exception as e: items.append({'publisher':name,'error':str(e)})
    return items[:8]


def session_summary(candles):
    # Session windows are expressed in IST. DST means London/NY local clock windows shift seasonally;
    # these are fixed IST reference windows and are labelled approximate in the report.
    windows={'Asia':(5*60+30,14*60+30),'London':(12*60+30,21*60+30),'New York':(18*60+30,3*60+30)}
    out={}
    for name,(start,end) in windows.items():
        grouped={}
        for x in candles:
            dt=datetime.fromtimestamp(x['t']/1000,timezone.utc).astimezone(IST); minute=dt.hour*60+dt.minute
            if start<end:
                inside=start<=minute<end; key=dt.date().isoformat()
            else:
                inside=(minute>=start or minute<end)
                key=(dt.date() if minute>=start else (dt.date()-timedelta(days=1))).isoformat()
            if inside: grouped.setdefault(key,[]).append(x)
        keys=sorted(grouped)
        if keys:
            current=grouped[keys[-1]]
            prev=grouped[keys[-2]] if len(keys)>1 else []
            item={'current_date':keys[-1],'current_high':max(x['h'] for x in current),'current_low':min(x['l'] for x in current),'current_close':current[-1]['c'],'bars':len(current)}
            if prev:
                ph=max(x['h'] for x in prev); pl=min(x['l'] for x in prev)
                item.update({'previous_date':keys[-2],'previous_high':ph,'previous_low':pl,
                             'sweep_high_reclaim':max(x['h'] for x in current)>ph and current[-1]['c']<ph,
                             'sweep_low_reclaim':min(x['l'] for x in current)<pl and current[-1]['c']>pl})
            out[name]=item
        else: out[name]={'note':'No candles in the requested window'}
    return out


def price_fmt(x): return f'${x:,.2f}' if isinstance(x,(int,float)) else 'n/a'


def build_report(data, derivatives, news):
    now=datetime.now(IST); current=data['30m']['price']; lines=[]
    lines.append(f"# ChartLab BTC Daily Report — {now:%d %b %Y, %I:%M %p IST}")
    lines.append(f"**Reference price:** {price_fmt(current)} (Binance BTCUSDT; latest completed 30m candle).")
    lines.append('**Method:** deterministic rule-based market-structure scan. BOS/FVG/OB labels are algorithmic candidates, not proof of institutional orders. No trade is guaranteed.')
    lines.append('## 1) Top-down timeframe map')
    for tf,_ in TIMEFRAMES:
        x=data[tf]; st=x['structure']
        extra=f" Swing-trend pattern: {x.get('swing_trend',x['bias'])}." if x.get('swing_trend',x['bias'])!=x['bias'] else ''
        lines.append(f"- **{tf}: {x['bias']}** — Latest event: {st['event']}.{extra} Latest completed candle: {x['last_candle_utc']} UTC. Swing high {price_fmt(st['swing_high'])}; swing low {price_fmt(st['swing_low'])}.")
    biases=[data[t]['bias'] for t in ['1M','1w','1d','1h']]
    alignment='Bullish' if all(x=='Bullish' for x in biases) else 'Bearish' if all(x=='Bearish' for x in biases) else 'Mixed'
    lines.append(f"\n**Higher-timeframe alignment (1M/1W/1D/1H): {alignment}.**")
    lines.append('## 2) Structure, liquidity and zones')
    for tf in ['1d','1h','30m']:
        x=data[tf]; st=x['structure']; lines.append(f"### {tf}")
        lines.append(f"- Effective structure bias: **{x['bias']}**. Swing-trend pattern: {x.get('swing_trend',x['bias'])}. Latest event: {st['event']}.")
        for key,label in [('eqh','Equal-high pivot clusters'),('eql','Equal-low pivot clusters')]:
            vals=x[key]
            if vals:
                details=[]
                for v in vals:
                    side='above' if v>current else 'below' if v<current else 'at'
                    dist=abs(v-current)/current*100 if current else 0
                    details.append(f"{price_fmt(v)} ({side} current price, {dist:.2f}% away)")
                lines.append(f"- {label}: "+'; '.join(details)+'. Historical pivot clusters only; not confirmed resting orders.')
            else: lines.append(f"- {label}: None detected.")
        lines.append('- FVG candidates: '+('; '.join(f"{z['type']} {price_fmt(z['low'])}–{price_fmt(z['high'])}" for z in x['fvg'][-4:]) or 'None detected')+'.')
        lines.append('- Order-block proxies: '+('; '.join(f"{z['type']} {price_fmt(z['low'])}–{price_fmt(z['high'])}" for z in x['order_blocks'][-3:]) or 'None detected')+'.')
        fib=x['fib']; lines.append(f"- 120-candle range: {price_fmt(fib['swing_low'])}–{price_fmt(fib['swing_high'])}; midpoint {price_fmt(fib['levels']['0.5'])}; current location: {fib['premium_discount']}.")
    d=data['_raw']['1d']; w=data['_raw']['1w']
    if len(d)>1:
        pd=d[-1]; day=datetime.fromtimestamp(pd['t']/1000,timezone.utc).date().isoformat()
        pos='below previous-day low' if current<pd['l'] else 'above previous-day high' if current>pd['h'] else 'inside previous-day range'
        lines.append(f"- **Previous UTC day ({day}) high/low:** {price_fmt(pd['h'])} / {price_fmt(pd['l'])}. Current price is {pos}. Binance daily candles use UTC boundaries.")
    if len(w)>1:
        pw=w[-1]; week=datetime.fromtimestamp(pw['t']/1000,timezone.utc).date().isoformat()
        pos='below previous-week low' if current<pw['l'] else 'above previous-week high' if current>pw['h'] else 'inside previous-week range'
        lines.append(f"- **Previous UTC week (week opening {week}) high/low:** {price_fmt(pw['h'])} / {price_fmt(pw['l'])}. Current price is {pos}. Binance weekly candles use UTC boundaries.")
    lines.append('## 3) Derivatives positioning')
    if derivatives.get('status')=='Available':
        lines.append(f"- Coinalyze market: `{derivatives.get('symbol')}`. Raw metrics attached below; interpret changes over time rather than a single reading.")
        for k in ['open_interest','funding_rate','predicted_funding_rate','liquidations_24h','long_short_ratio']:
            lines.append(f"- {k.replace('_',' ').title()}: `{json.dumps(derivatives.get(k),ensure_ascii=False)[:900]}`")
    else: lines.append(f"- **Not available:** {derivatives.get('note','No derivatives feed configured')}")
    lines.append('## 4) Session context (IST)')
    lines.append('- Reference windows: Asia 05:30–14:30; London 12:30–21:30; New York 18:30–03:30. Fixed IST reference windows; local London/New York times shift with daylight saving time.')
    for name,ss in session_summary(data['_raw']['30m']).items():
        if 'current_high' in ss:
            line=f"- **{name}** ({ss['current_date']}): observed range {price_fmt(ss['current_low'])}–{price_fmt(ss['current_high'])} from {ss['bars']} completed 30m candles."
            if 'previous_high' in ss:
                line+=f" Previous session high/low: {price_fmt(ss['previous_high'])}/{price_fmt(ss['previous_low'])}."
                if ss.get('sweep_high_reclaim'): line+=' Possible buy-side sweep and close back below prior high (heuristic).'
                if ss.get('sweep_low_reclaim'): line+=' Possible sell-side sweep and close back above prior low (heuristic).'
            else: line+=' Previous completed session unavailable.'
            lines.append(line)
        else: lines.append(f"- **{name}:** {ss.get('note')}")
    lines.append('- Sweep labels are candle-range heuristics; they do not prove stop hunting or institutional intent.')
    lines.append('## 5) Trade scenarios — conditional, not predictions')
    h=data['1h']; m=data['30m']; bull=h['bias']=='Bullish' and m['bias']=='Bullish'; bear=h['bias']=='Bearish' and m['bias']=='Bearish'
    if bull:
        zone=next((z for z in reversed(m['fvg']) if z['type']=='Bullish FVG' and z['low']<=current),None)
        if zone:
            entry=(zone['low']+zone['high'])/2; stop=min(zone['low'],m['structure']['swing_low'] or zone['low'])*.999
            risk=max(entry-stop,1); target=max(h['structure']['swing_high'] or current,current+2*risk); rr=(target-entry)/risk
            lines.append(f"- **Long watch (not an entry now):** 1H and 30m effective biases bullish; bullish FVG {price_fmt(zone['low'])}–{price_fmt(zone['high'])}. Wait for revisit and bullish reaction/close. Illustrative midpoint {price_fmt(entry)}, invalidation {price_fmt(stop)}, objective {price_fmt(target)}, estimated R:R {rr:.2f}:1.")
        else: lines.append('- **Long:** no actionable long zone with a defensible entry/stop was identified. Wait for fresh pullback and bullish confirmation.')
    elif bear:
        zone=next((z for z in reversed(m['fvg']) if z['type']=='Bearish FVG' and z['high']>=current),None)
        if zone:
            entry=(zone['low']+zone['high'])/2; stop=max(zone['high'],m['structure']['swing_high'] or zone['high'])*1.001
            risk=max(stop-entry,1); target=min(h['structure']['swing_low'] or current,current-2*risk); rr=(entry-target)/risk
            lines.append(f"- **Short watch (not an entry now):** 1H and 30m effective biases bearish; bearish FVG {price_fmt(zone['low'])}–{price_fmt(zone['high'])}. Wait for retest and bearish rejection/close. Illustrative midpoint {price_fmt(entry)}, invalidation {price_fmt(stop)}, objective {price_fmt(target)}, estimated R:R {rr:.2f}:1.")
        else: lines.append('- **Short:** no actionable short zone with a defensible entry/stop was identified. Wait for fresh rally and bearish confirmation.')
    else: lines.append(f"- **No trade / insufficient confirmation:** 1H effective bias is {h['bias']} and 30m effective bias is {m['bias']}; they are not aligned. Wait for confirmed close-break, retest and rejection/acceptance.")
    lines.append('- Any entry/stop/target is illustrative, not an execution instruction. Position sizing, fees and slippage are not included.')
    lines.append('## 6) News headlines (context only)')
    if news:
        for n in news:
            if n.get('url'): lines.append(f"- [{n['title']}]({n['url']}) — {n['publisher']} ({n.get('published','publication time not supplied')}). Headline only; no causal claim inferred.")
    else: lines.append('- RSS headlines unavailable during this run; no news-based conclusion made.')
    lines.append('## 7) Sources and limitations')
    lines.append(f"- Binance public market-data API: {BINANCE} — BTCUSDT OHLCV; completed candles only; daily/weekly boundaries UTC.")
    lines.append('- Coinalyze API documentation/data: https://api.coinalyze.net/v1/doc/ — derivatives only when API key is configured and endpoint responds.')
    lines.append('- CoinDesk RSS: https://www.coindesk.com/arc/outboundfeeds/rss/ — headline metadata and original article links only.')
    lines.append('- Pivots, BOS, FVG, OB proxies and equal-level clusters are mechanical heuristics, not proof of institutional activity. Verify chart context manually. No financial advice.')
    return '\n'.join(lines)


def render_html_email(markdown_text):
    """Convert report markdown into a responsive, colourful email; keep plain-text fallback."""
    def inline(value):
        value=html.escape(value,quote=True)
        value=re.sub(r'\[([^\]]+)\]\((https?://[^\s)]+)\)', r'<a href="\2" style="color:#2563eb;font-weight:700;text-decoration:none">\1 ↗</a>', value)
        value=re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', value)
        value=re.sub(r'`([^`]+)`', r'<code style="background:#eef2ff;padding:2px 5px;border-radius:4px">\1</code>', value)
        return value
    blocks=[]; items=[]
    def flush():
        nonlocal items
        if items:
            blocks.append('<ul style="margin:8px 0;padding-left:22px;color:#263247">'+''.join('<li style="margin:0 0 10px;line-height:1.65">'+x+'</li>' for x in items)+'</ul>'); items=[]
    for raw in markdown_text.splitlines():
        line=raw.strip()
        if not line: flush(); continue
        if line.startswith('# '):
            flush(); blocks.append('<div style="background:linear-gradient(120deg,#111827,#1d4ed8);padding:25px 23px;border-radius:15px;color:#fff;margin-bottom:18px"><div style="font-size:11px;letter-spacing:1.6px;text-transform:uppercase;color:#bfdbfe;font-weight:700">MARKET INTELLIGENCE</div><div style="font-size:25px;font-weight:800;line-height:1.3;margin-top:8px">'+inline(line[2:])+'</div><div style="font-size:12px;color:#dbeafe;margin-top:10px">BTCUSDT · Daily research brief</div></div>')
        elif line.startswith('## '):
            flush(); blocks.append('<h2 style="font-size:17px;color:#14213d;margin:24px 0 10px;padding:10px 13px;border-left:4px solid #3b82f6;background:#eff6ff;border-radius:0 9px 9px 0">'+inline(line[3:])+'</h2>')
        elif line.startswith('### '):
            flush(); blocks.append('<h3 style="font-size:15px;color:#0f766e;margin:17px 0 7px">'+inline(line[4:])+'</h3>')
        elif line.startswith('- '): items.append(inline(line[2:]))
        else: flush(); blocks.append('<p style="margin:8px 0;line-height:1.65;color:#334155">'+inline(line)+'</p>')
    flush()
    return ('<!doctype html><html><body style="margin:0;background:#f1f5f9;font-family:Arial,Helvetica,sans-serif;color:#1e293b">'
      '<div style="max-width:820px;margin:0 auto;padding:22px 12px"><div style="background:#fff;border:1px solid #e2e8f0;border-radius:18px;padding:22px;box-shadow:0 5px 20px rgba(15,23,42,.06)">'
      +''.join(blocks)+ '<div style="margin-top:24px;padding:14px 16px;background:#fff7ed;border:1px solid #fed7aa;border-radius:10px;color:#9a3412;font-size:12px;line-height:1.6"><strong>Risk note:</strong> Automated research, not financial advice. Verify technical levels on your chart. No setup is guaranteed.</div></div><div style="text-align:center;color:#64748b;font-size:11px;padding:14px">ChartLab · Automated BTC market research</div></div></body></html>')


def send_email(subject, body):
    sender=os.getenv('GMAIL_SENDER','').strip(); password=os.getenv('GMAIL_APP_PASSWORD','').replace(' ','').strip(); recipient=os.getenv('REPORT_TO','voicechanger127@gmail.com').strip()
    if not sender or not password:
        print('Email not sent: configure GMAIL_SENDER and GMAIL_APP_PASSWORD secrets. Report printed to artifact/log.')
        return False
    msg=EmailMessage(); msg['Subject']=subject; msg['From']=sender; msg['To']=recipient
    msg.set_content(body)
    msg.add_alternative(render_html_email(body),subtype='html')
    with smtplib.SMTP('smtp.gmail.com',587,timeout=30) as s:
        s.ehlo(); s.starttls(); s.login(sender,password); s.send_message(msg)
    print('Email sent to',recipient); return True


def main():
    raw={}; analysed={}
    for tf,_ in TIMEFRAMES:
        raw[tf]=fetch_klines(tf)
        if len(raw[tf])<80: raise RuntimeError(f'Not enough completed candles for {tf}: {len(raw[tf])}')
        analysed[tf]=analyse_tf(raw[tf])
    analysed['_raw']=raw
    derivatives=coinalyze_data(); news=news_headlines()
    report=build_report(analysed,derivatives,news)
    os.makedirs('reports',exist_ok=True)
    stamp=datetime.now(IST).strftime('%Y%m%d_%H%M_IST')
    path=f'reports/btc_daily_report_{stamp}.md'
    with open(path,'w',encoding='utf-8') as f: f.write(report)
    with open('reports/latest_data.json','w',encoding='utf-8') as f: json.dump({'generated_ist':datetime.now(IST).isoformat(),'derivatives':derivatives,'news':news,'timeframes':{k:{'price':v['price'],'bias':v['bias'],'structure_event':v['structure']['event'],'fvg':v['fvg'],'order_blocks':v['order_blocks'],'fib':v['fib']} for k,v in analysed.items() if k!='_raw'}},f,indent=2)
    send_email(f"ChartLab BTC Daily Report — {datetime.now(IST):%d %b %Y}",report)
    print(report)

if __name__=='__main__':
    main()
