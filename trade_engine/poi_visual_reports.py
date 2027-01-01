"""POI lifecycle exports and dependency-free trade-chart reports.

All chart levels use completed Binance OHLCV candles. Intrabar ordering is not
inferred; the backtester keeps conservative stop-first handling.
"""
from __future__ import annotations

import csv
import html
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path


def _iso_ms(value):
    if value in (None, ""):
        return ""
    return datetime.fromtimestamp(int(value) / 1000, timezone.utc).isoformat()


def summarise_poi_journal(rows):
    rows = list(rows or [])
    statuses = Counter(str(row.get("status", "UNKNOWN")) for row in rows)
    by_tf = defaultdict(Counter)
    by_kind = defaultdict(Counter)
    touched = 0
    eligible = 0
    fully_mitigated = 0
    reacted = 0
    signals = 0
    for row in rows:
        tf = str(row.get("source_tf", "UNKNOWN"))
        kind = str(row.get("kind", "UNKNOWN"))
        status = str(row.get("status", "UNKNOWN"))
        by_tf[tf][status] += 1
        by_kind[kind][status] += 1
        if status not in ("INSUFFICIENT_FORWARD_DATA", "UNTOUCHED_AT_DATA_END", "PENDING"):
            eligible += 1
        was_touched = row.get("first_touch_index") is not None
        touched += int(was_touched)
        fully_mitigated += int(bool(row.get("fully_mitigated_within_24h")))
        reacted += int(row.get("first_reaction_within_12h_index") is not None)
        signals += int(status == "TRADE_SIGNAL_CREATED")
    return {
        "total_pois": len(rows),
        "eligible_for_touch_observation": eligible,
        "first_touched": touched,
        "never_touched_or_not_observed": max(0, eligible - touched),
        "first_touch_rate_pct": round(100.0 * touched / eligible, 2) if eligible else None,
        "fully_mitigated_within_24h": fully_mitigated,
        "reaction_beyond_zone_within_12h": reacted,
        "trade_signals_created": signals,
        "status_counts": dict(sorted(statuses.items())),
        "by_source_timeframe": {k: dict(sorted(v.items())) for k, v in sorted(by_tf.items())},
        "by_poi_kind": {k: dict(sorted(v.items())) for k, v in sorted(by_kind.items())},
        "interpretation": (
            "Touch rates are historical descriptive frequencies over the observed sample, "
            "not calibrated probabilities that a currently open POI will be touched."
        ),
    }


def write_poi_lifecycle_csv(rows, path):
    rows = list(rows or [])
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    preferred = [
        "poi_id", "source_tf", "kind", "side", "created_index", "source_start_index",
        "available_close_t", "first_5m_index", "zone_low", "zone_high",
        "full_low", "full_high", "status", "invalidated_index",
        "first_touch_index", "first_touch_time", "first_touch_open",
        "first_touch_high", "first_touch_low", "first_touch_close",
        "bars_to_first_touch", "touch_rule", "touch_depth_pct",
        "effective_low", "effective_high", "four_hour_trend_at_touch",
        "four_hour_dealing_range_low", "four_hour_dealing_range_high",
        "premium_discount_aligned", "liquidity_sweep_seen_at_touch",
        "mss_15m_index", "mss_15m_swing_index", "mss_15m_level",
        "fvg_5m_index", "fvg_5m_low", "fvg_5m_high",
        "fvg_first_retest_index", "entry_zone", "planned_rr", "stop", "target",
        "post_touch_bars_observed", "post_touch_24h_max_favourable_pct",
        "post_touch_24h_max_adverse_pct", "first_reaction_within_12h_index",
        "full_mitigation_index", "close_invalidation_index",
        "fully_mitigated_within_24h", "close_invalidated_within_24h",
        "fvg_confluence", "bpr_confluence", "volume_imbalance_confluence",
    ]
    extras = sorted({key for row in rows for key in row} - set(preferred))
    fields = preferred + extras
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            output = {}
            for key, value in row.items():
                if isinstance(value, (dict, list, tuple)):
                    output[key] = json.dumps(value, ensure_ascii=False)
                else:
                    output[key] = value
            writer.writerow(output)
    return path


def _price_y(price, low, high, top, plot_h):
    span = max(high - low, 1e-9)
    return top + (high - float(price)) / span * plot_h


def _vertical_marker(index, start, step, left, top, plot_h, label, stroke):
    x = left + (int(index) - start + 0.5) * step
    return (
        f'<line x1="{x:.2f}" y1="{top}" x2="{x:.2f}" y2="{top + plot_h}" '
        f'stroke="{stroke}" stroke-width="1.5" stroke-dasharray="5 4">'
        f'<title>{html.escape(label)}</title></line>'
    )


def write_trade_charts_html(candles, trades, path, max_charts=18):
    """Create a self-contained SVG candlestick chart for each sampled test trade."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    trades = sorted(list(trades or []), key=lambda row: int(row.get("entry_i", 0)))
    if len(trades) > max_charts:
        # Evenly sample the whole test window rather than displaying only winners.
        positions = [
            round(i * (len(trades) - 1) / (max_charts - 1))
            for i in range(max_charts)
        ] if max_charts > 1 else [len(trades) - 1]
        trades = [trades[i] for i in sorted(set(positions))]

    sections = []
    width, height = 1120, 560
    left, right, top, bottom = 70, 24, 34, 54
    plot_w, plot_h = width - left - right, height - top - bottom

    for number, trade in enumerate(trades, 1):
        entry_i = int(trade.get("entry_i", 0))
        exit_i = int(trade.get("exit_i", entry_i))
        touch_i = trade.get("touch_index")
        anchor = int(touch_i) if touch_i is not None else entry_i
        first = max(0, min(anchor, entry_i) - 60)
        last = min(len(candles), max(exit_i + 49, entry_i + 2))
        sample = candles[first:last]
        if len(sample) < 2:
            continue
        values = [float(x[k]) for x in sample for k in ("h", "l")]
        for key in ("entry", "stop", "target"):
            if trade.get(key) is not None:
                values.append(float(trade[key]))
        for key in ("poi_zone", "entry_zone"):
            zone = trade.get(key)
            if isinstance(zone, (list, tuple)) and len(zone) == 2:
                values.extend(float(x) for x in zone)
        low, high = min(values), max(values)
        pad = max((high - low) * 0.06, high * 0.0003, 1e-6)
        low, high = low - pad, high + pad
        step = plot_w / len(sample)
        candle_w = max(1.0, min(7.0, step * 0.62))
        parts = [
            f'<svg viewBox="0 0 {width} {height}" role="img" '
            f'aria-label="BTCUSDT trade chart {number}" '
            f'style="width:100%;height:auto;background:#101827;border-radius:12px">'
        ]
        # Grid and price labels.
        for grid in range(5):
            price = high - (high - low) * grid / 4
            y = _price_y(price, low, high, top, plot_h)
            parts.append(
                f'<line x1="{left}" y1="{y:.2f}" x2="{width-right}" y2="{y:.2f}" '
                'stroke="#344256" stroke-width="1"/>'
            )
            parts.append(
                f'<text x="8" y="{y+4:.2f}" fill="#c4cfdd" font-size="12">'
                f'${price:,.0f}</text>'
            )
        # POI and execution FVG zones.
        for key, fill, opacity, label in (
            ("poi_zone", "#64748b", "0.27", "HTF POI"),
            ("entry_zone", "#0ea5e9", "0.25", "5M FVG entry zone"),
        ):
            zone = trade.get(key)
            if isinstance(zone, (list, tuple)) and len(zone) == 2:
                zlo, zhi = sorted((float(zone[0]), float(zone[1])))
                y1, y2 = _price_y(zhi, low, high, top, plot_h), _price_y(zlo, low, high, top, plot_h)
                parts.append(
                    f'<rect x="{left}" y="{y1:.2f}" width="{plot_w}" height="{max(1,y2-y1):.2f}" '
                    f'fill="{fill}" opacity="{opacity}"><title>{label}: {zlo:.2f}–{zhi:.2f}</title></rect>'
                )
        # Candles.
        for offset, candle in enumerate(sample):
            x = left + (offset + 0.5) * step
            yo = _price_y(candle["o"], low, high, top, plot_h)
            yc = _price_y(candle["c"], low, high, top, plot_h)
            yh = _price_y(candle["h"], low, high, top, plot_h)
            yl = _price_y(candle["l"], low, high, top, plot_h)
            bullish = float(candle["c"]) >= float(candle["o"])
            fill = "#22c55e" if bullish else "#ef4444"
            parts.append(
                f'<line x1="{x:.2f}" y1="{yh:.2f}" x2="{x:.2f}" y2="{yl:.2f}" '
                f'stroke="{fill}" stroke-width="1.1"/>'
            )
            body_y, body_h = min(yo, yc), max(1.2, abs(yc - yo))
            parts.append(
                f'<rect x="{x-candle_w/2:.2f}" y="{body_y:.2f}" '
                f'width="{candle_w:.2f}" height="{body_h:.2f}" fill="{fill}"/>'
            )
        # Entry, stop and target levels.
        for key, color, label in (
            ("entry", "#f8fafc", "Entry"),
            ("stop", "#fb7185", "Stop"),
            ("target", "#4ade80", "Target"),
        ):
            if trade.get(key) is None:
                continue
            y = _price_y(trade[key], low, high, top, plot_h)
            parts.append(
                f'<line x1="{left}" y1="{y:.2f}" x2="{width-right}" y2="{y:.2f}" '
                f'stroke="{color}" stroke-width="1.8" stroke-dasharray="7 4">'
                f'<title>{label}: {float(trade[key]):,.2f}</title></line>'
            )
            parts.append(
                f'<text x="{width-right-5}" y="{y-5:.2f}" text-anchor="end" '
                f'fill="{color}" font-size="12">{label}</text>'
            )
        # Lifecycle markers.
        for key, label, color in (
            ("touch_index", "POI first touch", "#c084fc"),
            ("fvg_5m_index", "5M FVG created", "#38bdf8"),
            ("signal_index", "Entry signal", "#facc15"),
            ("entry_i", "Filled entry", "#f8fafc"),
            ("exit_i", "Exit", "#fb7185"),
        ):
            idx = trade.get(key)
            if idx is not None and first <= int(idx) < last:
                parts.append(_vertical_marker(int(idx), first, step, left, top, plot_h, label, color))
        start_time = _iso_ms(sample[0]["t"])
        end_time = _iso_ms(sample[-1]["close_t"])
        parts.append(
            f'<text x="{left}" y="{height-18}" fill="#c4cfdd" font-size="12">{start_time}</text>'
            f'<text x="{width-right}" y="{height-18}" text-anchor="end" fill="#c4cfdd" '
            f'font-size="12">{end_time}</text>'
            '</svg>'
        )
        side = html.escape(str(trade.get("side", "")))
        poi_tf = html.escape(str(trade.get("poi_tf", "")))
        poi_kind = html.escape(str(trade.get("poi_module", "")))
        pnl = float(trade.get("net_pnl_10000", 0.0))
        risk_pnl = float(trade.get("net_pnl_for_100_inr_risk", 0.0))
        svg_markup = "".join(parts)
        sections.append(
            f'<section class="trade"><h2>Trade {number}: {side} · {poi_tf} {poi_kind}</h2>'
            f'<p>Outcome: <b>{html.escape(str(trade.get("outcome", "")))}</b> · '
            f'Net P&amp;L on fixed ₹10,000 notional: <b>₹{pnl:,.2f}</b> · '
            f'Illustrative P&amp;L at ₹100 planned stop-risk: <b>₹{risk_pnl:,.2f}</b></p>'
            f'<p>Entry {float(trade.get("entry", 0)):,.2f} · '
            f'Stop {float(trade.get("stop", 0)):,.2f} · '
            f'Target {float(trade.get("target", 0)):,.2f} · '
            f'Net R {float(trade.get("net_r", 0)):.3f}</p>{svg_markup}</section>'
        )
    body = ''.join(sections) if sections else (
        '<p>No completed Test-segment trades were available to chart. '
        'This is a valid research result; do not manufacture examples.</p>'
    )
    document = (
        '<!doctype html><html><head><meta charset="utf-8"><title>ChartLab POI trade charts</title>'
        '<style>body{background:#0b1220;color:#e5edf7;font:14px Arial,sans-serif;margin:0;padding:24px}'
        'main{max-width:1180px;margin:auto}.trade{background:#162235;border:1px solid #334155;'
        'border-radius:14px;padding:18px;margin:20px 0}.trade h2{margin:0 0 8px;font-size:19px}'
        '.trade p{color:#cbd5e1;line-height:1.55;margin:6px 0}</style></head><body><main>'
        '<h1>ChartLab · Guardeer POI Test-segment charts</h1>'
        '<p>Charts show only the selected untouched Test segment. POI/FVG boxes and entry/stop/target '
        'levels are reconstructed from the recorded signal; no future candles are used to create signals.</p>'
        + body + '</main></body></html>'
    )
    path.write_text(document, encoding="utf-8")
    return path
