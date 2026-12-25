import importlib.util

spec = importlib.util.spec_from_file_location("email_alerts", "trade_engine/email_alerts.py")
email_alerts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(email_alerts)


def test_trade_email_has_complete_plan():
    signal = {
        "side": "LONG", "entry": 100, "stop_loss": 95, "take_profit": 112,
        "rr": 2.4, "timeframe": "15m", "entry_zone": [99, 101],
        "htf_bias": {"1h": "Bullish", "4h": "Bullish"},
        "confluences": ["FVG", "Sell-side liquidity sweep"],
        "fib": {"location": "Discount"}, "candle_tags": ["Bullish engulfing"],
    }
    msg = email_alerts.build_trade_email(signal, {
        "trades": 30, "win_rate_pct": 45, "net_profit_factor": 1.2, "net_return_pct": 4.5,
        "sample": "Untouched final test: PF 1.2, expectancy 0.1R. Prior validation: PF 1.3."
    })
    body = msg.get_body(preferencelist=("plain",)).get_content()
    assert "BTCUSDT" in msg["Subject"]
    for phrase in ("MARKET VIEW", "TRADE LEVELS", "Stop-loss / invalidation",
                   "Target 1", "Target 2", "WHY THIS SETUP", "EXECUTION PLAN",
                   "A valid setup can still hit its stop"):
        assert phrase in body
    assert "$105.00" in body
    assert "Untouched final test" in body
    html_body = msg.get_body(preferencelist=("html",)).get_content()
    assert "Untouched final test" in html_body


def test_watchlist_has_trigger_and_invalidation_but_no_fake_target():
    idea = {
        "side": "SHORT", "timeframe": "5m", "entry_zone": [105, 108],
        "trigger": 104, "invalidation": 109, "zone_kind": "FVG",
        "htf_bias": {"1h": "Bearish", "4h": "Bearish"},
        "liquidity_context": "Buy-side liquidity sweep",
        "premium_discount": "Premium", "candle_tags": ["Shooting-star"],
    }
    msg = email_alerts.build_watchlist_email(idea)
    body = msg.get_body(preferencelist=("plain",)).get_content()
    assert "close below $104.00" in body
    assert "Cancel the idea" in body
    assert "does not invent those levels" in body
    assert "Take-profit:" not in body


def test_breakout_watchlist_explains_breakout_is_already_confirmed():
    idea = {
        "side": "LONG", "timeframe": "15m", "entry_zone": [100, 101],
        "trigger": 100.5, "invalidation": 98.5,
        "strategy": "breakout_retest", "regime": "TRENDING",
        "zone_kind": "20-bar breakout retest",
        "htf_bias": {"1h": "Bullish", "4h": "Bullish"},
        "liquidity_context": "Completed 1H Donchian breakout",
    }
    msg = email_alerts.build_watchlist_email(idea)
    body = msg.get_body(preferencelist=("plain",)).get_content()
    assert "breakout is already confirmed" in body
    assert "pullback into the retest zone" in body
    assert "Do not chase the original breakout candle" in body
