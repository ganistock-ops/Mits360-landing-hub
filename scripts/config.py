"""
MITS 360 Market Intelligence - Configuration & Calculation Parameters
"""

# --- Data Source Endpoints ---
NSE_ARCHIVE_BASE = "https://nsearchives.nseindia.com"
NSE_ARCHIVE_FALLBACK = "https://archives.nseindia.com"
YAHOO_CHART_BASE = "https://query1.finance.yahoo.com/v8/finance/chart"

HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

# --- Universe Constituent CSVs ---
UNIVERSE_CSV_TARGETS = {
    "nifty50": f"{NSE_ARCHIVE_BASE}/content/indices/ind_nifty50list.csv",
    "banknifty": f"{NSE_ARCHIVE_BASE}/content/indices/ind_niftybanklist.csv",
    "nifty100": f"{NSE_ARCHIVE_BASE}/content/indices/ind_nifty100list.csv",
    "nifty500": f"{NSE_ARCHIVE_BASE}/content/indices/ind_nifty500list.csv",
    "nifty_midcap": f"{NSE_ARCHIVE_BASE}/content/indices/ind_niftymidcap150list.csv",
    "nifty_midcap_alt": f"{NSE_ARCHIVE_BASE}/content/indices/ind_niftymidcap100list.csv",
    "nifty_smallcap": f"{NSE_ARCHIVE_BASE}/content/indices/ind_niftysmallcap250list.csv",
    "nifty_smallcap_alt": f"{NSE_ARCHIVE_BASE}/content/indices/ind_niftysmallcap100list.csv",
    "fno": f"{NSE_ARCHIVE_BASE}/content/fo/fo_mktlots.csv",
}

BREADTH_UNIVERSE_SPECS = [
    ("nifty50", "Nifty 50", "Nifty 50", "in_nifty50"),
    ("banknifty", "Bank Nifty", "Nifty Bank", "in_banknifty"),
    ("nifty100", "Nifty 100", "Nifty 100", "in_nifty100"),
    ("nifty500", "Nifty 500", "Nifty 500", "in_nifty500"),
    ("nifty_midcap", "Nifty Midcap", "NIFTY Midcap 100", "in_nifty_midcap"),
    ("nifty_smallcap", "Nifty Smallcap", "NIFTY Smallcap 100", "in_nifty_smallcap"),
]

# --- Major Indices (NSE Name, Yahoo Symbol, Category, Core Overview Flag) ---
INDEX_DEFINITIONS = [
    {"key": "Nifty 50", "display": "Nifty 50", "yahoo": "^NSEI", "category": "benchmark", "overview": True},
    {"key": "Nifty Bank", "display": "Bank Nifty", "yahoo": "^NSEBANK", "category": "sectoral", "overview": True},
    {"key": "Sensex", "display": "Sensex", "yahoo": "^BSESN", "category": "benchmark", "overview": True},
    {"key": "Nifty Auto", "display": "Nifty Auto", "yahoo": "^CNXAUTO", "category": "sectoral", "overview": True},
    {"key": "Nifty IT", "display": "Nifty IT", "yahoo": "^CNXIT", "category": "sectoral", "overview": True},
    {"key": "Nifty Pharma", "display": "Nifty Pharma", "yahoo": "^CNXPHARMA", "category": "sectoral", "overview": True},
    {"key": "Nifty Metal", "display": "Nifty Metal", "yahoo": "^CNXMETAL", "category": "sectoral", "overview": True},
    {"key": "Nifty Realty", "display": "Nifty Realty", "yahoo": "^CNXREALTY", "category": "sectoral", "overview": True},
    {"key": "Nifty FMCG", "display": "Nifty FMCG", "yahoo": "^CNXFMCG", "category": "sectoral", "overview": True},
    {"key": "Nifty Energy", "display": "Nifty Energy", "yahoo": "^CNXENERGY", "category": "sectoral", "overview": True},
    {"key": "Nifty Financial Services", "display": "Nifty Fin Services", "yahoo": "NIFTY_FIN_SERVICE.NS", "category": "sectoral", "overview": True},
    {"key": "Nifty Infrastructure", "display": "Nifty Infra", "yahoo": "^CNXINFRA", "category": "sectoral", "overview": True},
    {"key": "Nifty Next 50", "display": "Nifty Next 50", "yahoo": "^NN50", "category": "broad", "overview": True},
    {"key": "Nifty 100", "display": "Nifty 100", "yahoo": "^CNX100", "category": "broad", "overview": True},
    {"key": "Nifty 200", "display": "Nifty 200", "yahoo": "^CNX200", "category": "broad", "overview": True},
    {"key": "Nifty 500", "display": "Nifty 500", "yahoo": "^CRSLDX", "category": "broad", "overview": True},
    {"key": "Nifty Midcap 50", "display": "Nifty Midcap 50", "yahoo": "^NSEMDCP50", "category": "broad", "overview": True},
    {"key": "NIFTY Midcap 100", "display": "Nifty Midcap 100", "yahoo": "NIFTY_MIDCAP_100.NS", "category": "broad", "overview": True},
    {"key": "NIFTY Smallcap 100", "display": "Nifty Smallcap 100", "yahoo": "^CNXSC", "category": "broad", "overview": True},
    {"key": "India VIX", "display": "India VIX", "yahoo": "^INDIAVIX", "category": "volatility", "overview": True},
]

# --- Historical Store & Analytical Thresholds ---
HISTORY_MAX_SESSIONS = 300
HISTORY_MIN_REQUIRED_FOR_BOOTSTRAP = 260
HISTORY_FILENAME = "eod_history.json.gz"

# 52-Week High / Low Intelligence
LOOKBACK_52W_SESSIONS = 252
NEAR_HIGH_THRESHOLD_PCT = 5.0   # Within 5.0% below 52W High
NEAR_LOW_THRESHOLD_PCT = 5.0    # Within 5.0% above 52W Low

# Intraday Recovery / Fall
MIN_RECOVERY_FROM_LOW_PCT = 2.0
MIN_RECOVERY_RANGE_POS_PCT = 60.0
MIN_FALL_FROM_HIGH_PCT = 2.0
MAX_FALL_RANGE_POS_PCT = 40.0

# Volume & Turnover
AVG_VOLUME_WINDOW = 20
VOLUME_SURGE_MIN_RATIO = 1.5
CONSECUTIVE_VOL_RISE_DAYS = 3

# Relative Strength & Beta
RS_LOOKBACK_SESSIONS = 252
RS_DATE_TOLERANCE_DAYS = 5
BETA_LOOKBACK_SESSIONS = 252
BETA_MIN_OBSERVATIONS = 120

# Technical Indicators
RSI_PERIOD = 14
SMA_PERIODS = (20, 50, 100, 200)
EMA_PERIODS = (20, 50)
MACD_FAST = 12
MACD_SLOW = 26
MACD_SIGNAL = 9
ATR_PERIOD = 14
BB_PERIOD = 20
BB_STD_DEV = 2.0

# Bullish / Bearish Technical Strength Rules
BULLISH_RSI_MIN = 55.0
BULLISH_RSI_MAX = 80.0
BEARISH_RSI_MIN = 20.0
BEARISH_RSI_MAX = 45.0

# Display Limits
CARD_INITIAL_LIMIT = 5
CARD_VIEW_ALL_LIMIT = 20
