"""Central configuration for ChartLab's research-only BTC alert engine."""
from datetime import timezone, timedelta
import os

IST = timezone(timedelta(hours=5, minutes=30))
SYMBOL = os.getenv('CHARTLAB_SYMBOL', 'BTCUSDT').upper()
BASE_URL = 'https://data-api.binance.vision/api/v3/klines'
SCAN_INTERVAL_SECONDS = int(os.getenv('SCAN_INTERVAL_SECONDS', '300'))
MAX_EMAILS_PER_DAY = min(4, max(1, int(os.getenv('MAX_EMAILS_PER_DAY', '4'))))
MIN_RR = float(os.getenv('MIN_RR', '2.0'))
PREFERRED_RR = float(os.getenv('PREFERRED_RR', '3.0'))
HISTORY_DAYS = max(60, int(os.getenv('HISTORY_DAYS', '300')))
STATE_DIR = os.getenv('CHARTLAB_STATE_DIR', 'state')
REPORT_DIR = os.getenv('CHARTLAB_REPORT_DIR', 'reports')
EXECUTION_TIMEFRAMES = ('5m', '15m', '30m', '45m', '1h', '2h', '4h')
ANALYSIS_TIMEFRAMES = ('5m', '15m', '30m', '45m', '1h', '2h', '4h', '1d')
