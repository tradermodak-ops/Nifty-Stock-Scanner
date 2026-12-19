# MoneyFlow Portal Auto Scanner v19.0 — Stealth Self-Learning AI + Dynamic Risk Engine
# Indicator: MoneyFlow Pro (v16) — 100% Exact Match with User Indicator Settings
#   (ATR 5, ST 3.5, Renko 10 Auto, EMA 5, MTF Macro 30m 10 EMA ON, VWAP ON, ADX 15,
#    S&R 10/0.5/0.5, TSL 1.5, Pyramid Max 3 ON, Sweep 0.35, Delta ON, Exh 2.2x 72/28,
#    Hull 55 EB, Adv Vol 15 & 30m 200 EMA on Div, OBV 10, RVOL=0 Send All)
# v19.0 Upgrades:
#   - Auto-Force Execution on GitHub Actions repository_dispatch / workflow_dispatch (Works on Weekends/Closed Market)
#   - Dynamic Admin-Controlled TP1 R:R & Early Breakeven R:R (Reduces Near-Miss SLs)
#   - Exports unmapped_others List for Admin Panel Visibility
#   - Preserves all v18.0/v17.0 features: Level 1 Stealth AI Brain, 3-Layer OI, 1m OI Keys, 15m Fresh Flow, Intraday Trend
# Created by R.Modak, Chandrakona Town

import os, re, csv, gzip, json, math, time, base64, hashlib, argparse
from urllib.parse import quote
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone, timedelta
import requests, numpy as np, pandas as pd, yfinance as yf

try:
    from cryptography.fernet import Fernet
    HAS_CRYPTO = True
except ImportError:
    HAS_CRYPTO = False

try:
    from sklearn.ensemble import RandomForestClassifier
    HAS_SKLEARN = True
except ImportError:
    HAS_SKLEARN = False

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "YOUR_TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID   = os.getenv("TELEGRAM_CHAT_ID", "YOUR_TELEGRAM_CHAT_ID")
TOKEN_VAULT_FILE   = "upstox_token.enc"
PORTAL_DATA_FILE   = "portal_data.json"
PENDING_5EMA_FILE  = "pending_5ema.json"
JOURNAL_FILE       = "trade_journal.csv"
AVG_VOL_CACHE_FILE = "avg_vol_20d.json"
MCX_OI_CACHE_FILE  = "mcx_oi_cache.json"
EOD_STATE_FILE     = "eod_state.json"
CONFIG_FILE        = "portal_config.json"

JOURNAL_COLUMNS = [
    "Signal_ID","Date_IST","Candle_Time_IST","Logged_At_IST","Timeframe","Type","Sector","Symbol","Side",
    "Setup_Score","Setup_Grade","Signal_Price","Entry_Status","Entry_Price_5EMA","Entry_Time_IST",
    "SL","TP1","TP2","Breakeven_SL","Max_Move_Pts","Dist_To_TP1_Before_SL","EOD_PnL_Pts",
    "R_Factor","ADX","Telegram_Sent","Trade_Tag","Alert_Note"
]

DEFAULT_CONFIG = {
    "sentiment_mode": "ALL",
    "top_sectors": 5,
    "min_rvol": 0.0,
    "risk_per_trade": 1000,
    "tp1_rr": 2.0,
    "early_be_rr": 0.0,
    "link_sectors": True,
    "nse_open": "09:15",
    "nse_close": "15:30",
    "mcx_open": "09:00",
    "mcx_close": "23:55",
    "send_headsup_alerts": False,
    "send_status_alerts": True,
    "send_eod_summary": True,
    "data_source_pref": "AUTO",
    # Admin-Only Stealth AI Settings
    "ai_ml_enabled": True,
    "ai_ml_mode": "SHADOW",
    "ai_min_win_prob": 55,
    "ai_postmortem_enabled": True,
    "ai_postmortem_lang": "BN"
}

# === EXACT MONEYFLOW PRO (v16) USER INDICATOR PARAMETERS ===
BATCH_SIZE, MAX_SIGNAL_AGE_MINUTES = 40, 12.0
RFACTOR_MA_LEN, MIN_1H_BODY_RATIO  = 20, 0.50
EMA_FAST_60M_LEN, EMA_SLOW_30M_LEN, CROSS_LOOKBACK_1H = 30, 200, 1
OPTION_STRIKE_DEPTH = 2  # 2 ITM strikes (BUY) & ATM + 2 OTM strikes (SELL)

ATR_PERIOD           = 5
SUPERTREND_MULT      = 3.5
RENKO_ATR_MULT       = 10.0
RENKO_SENS           = 1.0
EMA_SIG_PERIOD       = 5
USE_MTF_MACRO        = True   # MTF Macro Filter ON (30m 10 EMA)
MTF_MACRO_EMA_LEN    = 10
ADX_THRESHOLD        = 15.0   # Exact user Choppy ADX Threshold = 15
PIVOT_BARS           = 10
SR_ZONE_WIDTH        = 0.5
SR_BUFFER_MULT       = 0.5
MIN_BODY_RATIO       = 0.35
EXH_MULTIPLIER       = 2.2
EXH_RSI_HIGH         = 72.0
EXH_RSI_LOW          = 28.0
VOL_MA_LEN           = 15     # Advanced Volume Filter MA (Divergence only)
VOL_EXH_MA_LEN       = 20     # Exhaustion & RVOL Base MA
OBV_SMA_LEN          = 10
HULL_LEN             = 55
RSI_DIV_LEN          = 14
RSI_PIV_LEFT         = 5
RSI_PIV_RIGHT        = 5
DIV_WAIT_BARS        = 30
TSL_ATR_MULT         = 1.5
TP1_RR               = 2.0
TP2_RR               = 4.0
MAX_PYRAMID          = 3
SEND_PYRAMID_SIGNALS = True   # Also send Pyramid (+BUY/+SELL) signals
DISABLE_RVOL_BLOCK   = True   # Exact match with Min RVOL = 0 (Send All); RVOL still shown

IST = timezone(timedelta(hours=5, minutes=30))
INDEX_EXCLUDE = {"NIFTY","BANKNIFTY","FINNIFTY","MIDCPNIFTY","NIFTYNXT50","SENSEX","BANKEX","SYMBOL","UNDERLYING"}

# === MAJOR INDICES ===
MAJOR_INDICES = {
    "NIFTY 50": "^NSEI",
    "BANK NIFTY": "^NSEBANK",
    "FIN NIFTY": "NIFTY_FIN_SERVICE.NS",
    "MIDCAP NIFTY": "NIFTY_MID_SELECT.NS",
    "SENSEX": "^BSESN"
}
UPSTOX_INDEX_KEYS = {
    "NIFTY 50": "NSE_INDEX|Nifty 50",
    "BANK NIFTY": "NSE_INDEX|Nifty Bank",
    "FIN NIFTY": "NSE_INDEX|Nifty Fin Service",
    "MIDCAP NIFTY": "NSE_INDEX|NIFTY MID SELECT",
    "SENSEX": "BSE_INDEX|SENSEX"
}
INDEX_SHORT_NAMES = {
    "NIFTY 50": "NIFTY",
    "BANK NIFTY": "BANKNIFTY",
    "FIN NIFTY": "FINNIFTY",
    "MIDCAP NIFTY": "MIDCPNIFTY",
    "SENSEX": "SENSEX"
}
ALL_TICKER_INDEX_KEYS = {
    "NIFTY 50": "NSE_INDEX|Nifty 50",
    "BANK NIFTY": "NSE_INDEX|Nifty Bank",
    "FIN NIFTY": "NSE_INDEX|Nifty Fin Service",
    "MIDCAP NIFTY": "NSE_INDEX|NIFTY MID SELECT",
    "SENSEX": "BSE_INDEX|SENSEX",
    "INDIA VIX": "NSE_INDEX|India VIX",
    "NIFTY IT": "NSE_INDEX|Nifty IT",
    "NIFTY PHARMA": "NSE_INDEX|Nifty Pharma",
    "NIFTY AUTO": "NSE_INDEX|Nifty Auto",
    "NIFTY METAL": "NSE_INDEX|Nifty Metal",
    "NIFTY FMCG": "NSE_INDEX|Nifty FMCG",
    "NIFTY ENERGY": "NSE_INDEX|Nifty Energy",
    "NIFTY PSU BANK": "NSE_INDEX|Nifty PSU Bank",
    "NIFTY REALTY": "NSE_INDEX|Nifty Realty"
}

# === STRICTLY ONLY GOLD/GOLDM, CRUDEOIL/CRUDEOILM, NATURALGAS/NATGASMINI ===
ALLOWED_MCX_ROOTS = ("GOLD", "GOLDM", "CRUDEOIL", "CRUDEOILM", "NATURALGAS", "NATGASMINI")
ALLOWED_MCX_LABELS = {f"{r} (MCX)" for r in ALLOWED_MCX_ROOTS}
COMMODITY_FUTURES_YF = {
    "GOLD (COMEX)": "GC=F",
    "CRUDEOIL (NYMEX)": "CL=F",
    "NATURALGAS (NYMEX)": "NG=F"
}

# === CLEAN, NON-OVERLAPPING NSE SECTORS (COMPLETE F&O COVERAGE + UPDATED TICKERS) ===
SECTOR_STOCKS = {
    "Private Bank": [
        "HDFCBANK","ICICIBANK","KOTAKBANK","AXISBANK","INDUSINDBK","AUBANK",
        "BANDHANBNK","FEDERALBNK","IDFCFIRSTB","RBLBANK","YESBANK","CUB",
        "KARURVYSYA","DCBBANK","J&KBANK","IDBI","UJJIVANSFB"
    ],
    "PSU Bank": [
        "SBIN","BANKBARODA","PNB","CANBK","UNIONBANK","INDIANB","BANKINDIA",
        "MAHABANK","IOB","UCOBANK","CENTRALBK","PSB"
    ],
    "Financial Services": [
        "BAJFINANCE","BAJAJFINSV","BAJAJHLDNG","JIOFIN","SHRIRAMFIN","CHOLAFIN","PFC","RECLTD",
        "SBILIFE","HDFCLIFE","ICICIPRULI","ICICILIFE","ICICIGI","LICI","SBICARD","HDFCAMC",
        "MUTHOOTFIN","MANAPPURAM","M&MFIN","LTF","ABCAPITAL","LICHSGFIN","PNBHOUSING",
        "POONAWALLA","MFSL","BSE","CDSL","CAMS","ANGELONE","MCX","KFINTECH","IIFL",
        "PEL","360ONE","HUDCO","IREDA","IRFC","PAYTM","POLICYBZR","NUVAMA","ANANDRATHI",
        "SAMMAANCAP","SUNDARMFIN","BAJAJHFL","MOTILALOFS","CANFINHOME","NAM-INDIA",
        "ABSLAMC","UTIAMC","STARHEALTH","NIACL","GICRE","CREDITACC","APTUS",
        "AADHARHFC","CHOLAHLDNG","IDFC","JMFINANCIL","FIVESTAR","HOMEFIRST",
        "CHOICEIN","NSDL","CRISIL","ICRA","GODIGIT","NIVABUPA","TATAINVEST","TATACAP"
    ],
    "IT": [
        "TCS","INFY","HCLTECH","WIPRO","TECHM","LTIM","LTM","COFORGE","PERSISTENT",
        "MPHASIS","KPITTECH","OFSS","TATAELXSI","TATATECH","CYIENT","BSOFT",
        "LTTS","SONATSOFTW","ZENSARTECH","FSL","INTELLECT","HAPPSTMNDS","NEWGEN",
        "AFFLE","ROUTE","TANLA","LATENTVIEW","NETWEB","HEXAWARE","SAGILITY",
        "MASTEK","ECLERX","BIRLASOFT"
    ],
    "Auto": [
        "MARUTI","M&M","TATAMOTORS","TMPV","TMCV","BAJAJ-AUTO","EICHERMOT",
        "HEROMOTOCO","TVSMOTOR","ASHOKLEY","BHARATFORG","BOSCHLTD","ESCORTS",
        "EXIDEIND","BALKRISIND","MOTHERSON","SONACOMS","TIINDIA","UNOMINDA",
        "APOLLOTYRE","MRF","CEATLTD","JKTYRE","AMARAJABAT","ARE&M","SCHAEFFLER",
        "ENDURANCE","SUNDRMFAST","MSUMI","OLECTRA","OLAELEC","FORCEMOT",
        "HYUNDAI","ATHERENERG","CRAFTSMAN","SANSERA","VARROC","GABRIEL"
    ],
    "Pharma & Health": [
        "SUNPHARMA","CIPLA","DRREDDY","DIVISLAB","APOLLOHOSP","LUPIN","AUROPHARMA",
        "ALKEM","TORNTPHARM","ZYDUSLIFE","BIOCON","GLENMARK","GRANULES","LAURUSLABS",
        "SYNGENE","MANKIND","MAXHEALTH","FORTIS","PPLPHARMA","GLAND","IPCALAB",
        "AJANTPHARM","ABBOTINDIA","NATCOPHARM","JBCHEPHARM","LALPATHLAB","METROPOLIS",
        "NH","KIMS","ASTERDM","MEDANTA","GLOBALHLTH","RAINBOW","PFIZER","SANOFI",
        "SUVENPHAR","COHANCE","WOCKPHARMA","CONCORDBIO","EMCURE","ERIS","NEULANDLAB",
        "ALEMBICLTD","APLLTD","JUBLPHARMA","VIJAYA","YATHARTH","POLYMED"
    ],
    "Metal & Mining": [
        "TATASTEEL","HINDALCO","JSWSTEEL","VEDL","JINDALSTEL","NMDC","NATIONALUM",
        "SAIL","HINDCOPPER","HINDZINC","JSL","APLAPOLLO","COALINDIA","LLOYDSME",
        "WELCORP","RATNAMANI","GRAVITA","JINDALSAW","MOIL","GMDC","NSLNISP",
        "GMDCLTD","SHYAMMETL","GPIL","USHA","USHAMART","SARDAEN"
    ],
    "FMCG": [
        "HINDUNILVR","ITC","NESTLEIND","BRITANNIA","TATACONSUM","GODREJCP","DABUR",
        "MARICO","COLPAL","VBL","UNITDSPR","PATANJALI","UBL","RADICO","EMAMILTD",
        "PGHH","GILLETTE","JYOTHYLAB","BIKAJI","AWL","ADANIWILMAR","CCL","DOMS",
        "HONASA","GODFRYPHLP","ZYDUSWELL","RENUKA","BALRAMCHIN","TRIVENI",
        "LTFOODS","KRBL","GOKULAGRO","BECTORFOOD","HATSUN"
    ],
    "Energy & Power": [
        "NTPC","POWERGRID","TATAPOWER","ADANIPOWER","ADANIGREEN","ADANIENSOL","JSWENERGY",
        "TORNTPOWER","NHPC","SJVN","CESC","IEX","INOXWIND","SUZLON","PREMIERENE",
        "WAAREEENER","NTPCGREEN","ACMESOLAR","NLCINDIA","JPPOWER","RPOWER",
        "SWSOLAR","KPI","KPIGREEN","RELINFRA","RTNPOWER","GVT&D","GEPIL","PTC"
    ],
    "Oil & Gas": [
        "RELIANCE","ONGC","IOC","BPCL","HINDPETRO","GAIL","OIL","PETRONET",
        "IGL","MGL","ATGL","GUJGASLTD","GSPL","MRPL","CHENNPETRO","CASTROLIND",
        "AEGISLOG","AEGISVOPAK","GULFOILLUB","CONFIPET"
    ],
    "Infra & Capital Goods": [
        "LT","HAL","BEL","SIEMENS","SIEMENSENE","ENRIN","ABB","CGPOWER","CUMMINSIND",
        "BHEL","ADANIPORTS","ADANIENT","BDL","MAZDOCK","RVNL","NBCC","NCC","IRB",
        "GMRAIRPORT","GMRINFRA","CONCOR","TITAGARH","POLYCAB","KEI","ASTRAL",
        "SUPREMEIND","SOLARINDS","POWERINDIA","THERMAX","COCHINSHIP","GRSE",
        "DATAPATTNS","PARAS","BEML","IRCON","RITES","JSWINFRA","KEC","KPIL",
        "APARINDS","TRITURBINE","INOXINDIA","AIAENG","CARBORUNIV","TIMKEN",
        "SKFINDIA","ELGIEQUIP","GRINDWELL","HONAUT","FINCABLES","FINPIPE",
        "KNRCON","PNCINFRA","GESHIP","SCI","DELHIVERY","BLUEDART","TCIEXP",
        "ACE","JYOTICNC","KIRLOSBROS","KIRLOSENG","ELECON","TECHNOE","TRIL",
        "TARIL","VOLTAMP","HITACHI","SCHNEIDER","ZEN","ZENTEC","ASTRAZEN",
        "ASTRAMICRO","MTARTECH","KALYANIFRG","JWL","TEXRAIL","RKFORGE"
    ],
    "Cement": [
        "ULTRACEMCO","GRASIM","AMBUJACEM","SHREECEM","ACC","DALBHARAT","JKCEMENT",
        "RAMCOCEM","JKLAKSHMI","INDIACEM","NUVOCO","BIRLACORPN","STARCEMENT",
        "PRSMJOHNSN","HEIDELBERG","ORIENTCEM","SAGCEM","MANGALAM"
    ],
    "Consumer Durables": [
        "TITAN","DIXON","HAVELLS","VOLTAS","BLUESTARCO","CROMPTON","KAYNES",
        "AMBER","PGEL","KALYANKJIL","BATAINDIA","WHIRLPOOL","VGUARD","SYRMA",
        "CENTURYPLY","KAJARIACER","CERA","METROBRAND","RELAXO","TTKPRESTIG",
        "BAJAJELEC","ORIENTELEC","SYMPHONY","EUREKAFORB","SENCO","PNGJL",
        "ASIANPAINT","BERGEPAINT","KANSAINER","AKZOINDIA","INDIGOPNTS",
        "CAMPUS","SAFARI","VIPIND","GREENPANEL"
    ],
    "Telecom": [
        "BHARTIARTL","INDUSTOWER","IDEA","TATACOMM","HFCL","TEJASNET",
        "BHARTIHEXA","ITI","MTNL","TTML","RAILTEL","STLTECH","ONMOBILE","TATATELE"
    ],
    "Realty": [
        "DLF","GODREJPROP","LODHA","OBEROIRLTY","PRESTIGE","PHOENIXLTD",
        "BRIGADE","SOBHA","MAHLIFE","SUNTECK","ANANTRAJ","SIGNATURE",
        "IBREALEST","EMBASSY","MINDSPACE","BIRET","NXST","VALOR"
    ],
    "Chemicals": [
        "PIDILITIND","SRF","PIIND","UPL","DEEPAKNTR","AARTIIND","TATACHEM","ACUTAAS",
        "CHAMBLFERT","NAVINFLUOR","COROMANDEL","ATUL","FLUOROCHEM","GNFC","GSFC",
        "FACT","RCF","SUMICHEM","CLEAN","FINEORG","VINATIORGA","ALKYLAMINE",
        "BALAMINES","PCBL","HSCL","LINDEINDIA","DEEPAKFERT","BAYERCROP","RALLIS",
        "ANURAS","EPIGRAL","JUBLINGREA","LXCHEM","ROSSARI","NOCIL","SUDARSCHEM",
        "GUJALKALI","GHCL","AETHER","TATVA","NEOGEN","PARADEEP","NFL","MADRASFERT"
    ],
    "Consumer & Retail": [
        "TRENT","DMART","ZOMATO","ETERNAL","SWIGGY","INDIGO","IRCTC","INDHOTEL",
        "ITCHOTELS","JUBLFOOD","NYKAA","NAUKRI","ABFRL","ABLBL","PAGEIND",
        "DEVYANI","WESTLIFE","SAPPHIRE","CHALET","EIHOTEL","LEMONTREE","MANYAVAR",
        "RAYMOND","RAYMONDLSL","PVRINOX","SUNTV","ZEEL","NAZARA","SAREGAMA",
        "NETWORK18","TV18BRDCST","DISHTV","TIPSMUSIC","FIRSTCRY","BRAINBEES",
        "VMM","IXIGO","EASEMYTRIP","THOMASCOOK","TBOTEK","KPRMILL","TRIDENT",
        "WELSPUNLIV","ARVIND","SHOPERSTOP","VMART","JUSTDIAL","INDIAMART",
        "CARTRADE","MAPMYINDIA","ZAGGLE","MEDPLUS"
    ]
}
STOCK_SECTOR_MAP = {}
for _sec, _syms in SECTOR_STOCKS.items():
    for _s in _syms:
        _u = _s.strip().upper()
        if _u and _u not in STOCK_SECTOR_MAP:
            STOCK_SECTOR_MAP[_u] = _sec
FALLBACK_FNO_STOCKS = sorted(STOCK_SECTOR_MAP.keys())

def get_stock_sector(sym, asset_type="STOCK"):
    if asset_type == "INDEX": return "Major Index"
    if asset_type == "COMMODITY": return "MCX Commodity"
    if asset_type == "OPTION": return "MCX Options" if "(MCX)" in str(sym).upper() else "Index Options"
    return STOCK_SECTOR_MAP.get(str(sym).strip().upper(), "Others")

def now_ist_short():
    return datetime.now(IST).strftime("%d-%b %I:%M %p IST")

def _fmt_strike(sp):
    return str(int(sp)) if float(sp).is_integer() else f"{float(sp):.2f}".rstrip("0").rstrip(".")

def _clean_cell(v):
    if v is None: return ""
    if isinstance(v, str): return "" if v.strip().lower() in ("nan", "none", "null") else v
    if isinstance(v, (np.bool_, bool)): return v
    if isinstance(v, np.integer): return int(v)
    if isinstance(v, (np.floating, float)):
        fv = float(v)
        return "" if (math.isnan(fv) or math.isinf(fv)) else fv
    try:
        if pd.isna(v): return ""
    except Exception: pass
    return v

def _fnum(v, default=None):
    try:
        cv = _clean_cell(v)
        return default if cv == "" else float(cv)
    except Exception:
        return default

def _fmt_num_safe(v, fmt="+.2f"):
    try:
        cv = _clean_cell(v)
        return "" if cv == "" else format(float(cv), fmt)
    except Exception: return ""

def _read_json(path, default):
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as fp: return json.load(fp)
        except Exception: pass
    return default

def _sanitize_json(obj):
    if isinstance(obj, dict): return {str(k): _sanitize_json(v) for k, v in obj.items()}
    if isinstance(obj, list): return [_sanitize_json(v) for v in obj]
    if isinstance(obj, (np.bool_, bool)): return bool(obj)
    if isinstance(obj, np.integer): return int(obj)
    if isinstance(obj, (np.floating, float)):
        v = float(obj)
        return None if (math.isnan(v) or math.isinf(v)) else v
    return obj

def _write_json(path, data, indent=None):
    with open(path, "w", encoding="utf-8") as fp:
        json.dump(_sanitize_json(data), fp, ensure_ascii=False, allow_nan=False, indent=indent)

def load_portal_config():
    raw = _read_json(CONFIG_FILE, {})
    cfg = dict(DEFAULT_CONFIG)
    if isinstance(raw, dict): cfg.update(raw)
    cfg["top_sectors"] = max(1, min(10, int(cfg.get("top_sectors", 5))))
    cfg["min_rvol"] = max(0.0, float(cfg.get("min_rvol", 0.0)))
    cfg["tp1_rr"] = round(max(1.0, min(4.0, float(cfg.get("tp1_rr", TP1_RR)))), 2)
    cfg["early_be_rr"] = round(max(0.0, min(3.0, float(cfg.get("early_be_rr", 0.0)))), 2)
    cfg["sentiment_mode"] = str(cfg.get("sentiment_mode", "ALL")).strip().upper()
    cfg["data_source_pref"] = str(cfg.get("data_source_pref", "AUTO")).strip().upper()
    cfg["link_sectors"] = bool(cfg.get("link_sectors", True))
    cfg["send_headsup_alerts"] = bool(cfg.get("send_headsup_alerts", False))
    cfg["send_status_alerts"] = bool(cfg.get("send_status_alerts", True))
    cfg["send_eod_summary"] = bool(cfg.get("send_eod_summary", True))
    # Admin-only AI toggles
    cfg["ai_ml_enabled"] = bool(cfg.get("ai_ml_enabled", True))
    mode_in = str(cfg.get("ai_ml_mode", "SHADOW")).strip().upper()
    cfg["ai_ml_mode"] = mode_in if mode_in in ("SHADOW", "STEALTH_FILTER") else "SHADOW"
    cfg["ai_min_win_prob"] = max(20, min(90, int(float(cfg.get("ai_min_win_prob", 55)))))
    cfg["ai_postmortem_enabled"] = bool(cfg.get("ai_postmortem_enabled", True))
    cfg["ai_postmortem_lang"] = str(cfg.get("ai_postmortem_lang", "BN")).strip().upper()
    return cfg

# === LEVEL 1: SELF-LEARNING QUANTITATIVE & ML AI ENGINE ===
def _ai_time_bucket(candle_str):
    m = re.search(r"(\d{1,2}):(\d{2})", str(candle_str or ""))
    if not m: return "Unknown", 11
    hh = int(m.group(1))
    if hh < 10: return "09:15-10:00", hh
    if hh < 12: return "10:00-12:00", hh
    if hh < 14: return "12:00-14:00", hh
    if hh < 16: return "14:00-15:30", hh
    return "16:00-23:55", hh

def _ai_adx_bucket(adx_val):
    a = _fnum(adx_val)
    if a is None: return "N/A"
    if a < 20.0: return "ADX<20"
    if a < 28.0: return "ADX20-28"
    return "ADX28+"

def _ai_rvol_bucket(rvol_val):
    rv = _fnum(rvol_val)
    if rv is None or rv <= 0: return "N/A"
    if rv < 1.0: return "RVOL<1x"
    if rv < 1.8: return "RVOL1-1.8x"
    return "RVOL1.8x+"

def _ai_type_code(t):
    return {"STOCK": 0, "INDEX": 1, "COMMODITY": 2, "OPTION": 3, "FUTURE": 4}.get(str(t or "STOCK").upper(), 0)

def train_ai_brain(cfg):
    """Trains Level-1 Self-Learning Brain from closed SL/TP/Near-Miss trades in trade_journal.csv."""
    now_str = datetime.now(IST).strftime("%d-%b-%Y %I:%M %p IST")
    cur_tp1_rr = float(cfg.get("tp1_rr", TP1_RR))
    if not cfg.get("ai_ml_enabled", True):
        return {
            "summary": {
                "enabled": False, "mode": cfg.get("ai_ml_mode", "SHADOW"),
                "min_win_prob": cfg.get("ai_min_win_prob", 55), "engine": "OFF (Disabled by Admin)",
                "updated_at_ist": now_str, "total_closed": 0, "tp_hits": 0, "sl_hits": 0,
                "overall_win_rate": 0.0, "near_miss_count": 0, "near_miss_pct": 0.0,
                "avg_max_r_on_sl": 0.0, "suggested_tp1_rr": cur_tp1_rr,
                "sl_prone_sectors": [], "sl_prone_times": [], "top_win_sectors": []
            },
            "model": None, "buckets": {}, "base_wr": 0.55, "sec_near_miss": {}
        }

    jdf = load_local_journal()
    buckets = {k: {} for k in ("sector", "time", "adx", "rvol", "type", "side", "grade")}
    sec_nm = {}
    tp_hits = sl_hits = nm_cnt = total_closed = 0
    sl_r_vals = []
    train_rows = []

    if not jdf.empty:
        for _, r in jdf.iterrows():
            st = str(r.get("Entry_Status", "")).strip().upper()
            if st not in ("TP 1 HIT", "TP 2 HIT", "SL HIT", "BE EXIT", "EOD CLOSED"):
                continue
            total_closed += 1
            ep = _fnum(r.get("Entry_Price_5EMA")) or _fnum(r.get("Signal_Price")) or 0.0
            sl = _fnum(r.get("SL"))
            mv = _fnum(r.get("Max_Move_Pts"))
            pnl = _fnum(r.get("EOD_PnL_Pts"))
            risk = abs(ep - sl) if (ep > 0 and sl is not None) else 0.0
            max_r = (mv / risk) if (risk > 0 and mv is not None) else None

            label = None
            if st in ("TP 1 HIT", "TP 2 HIT"):
                tp_hits += 1; label = 1
            elif st == "SL HIT":
                sl_hits += 1; label = 0
                if max_r is not None:
                    sl_r_vals.append(max_r)
                    sec_k = str(r.get("Sector") or "Others")
                    sn = sec_nm.setdefault(sec_k, [0, 0])
                    sn[1] += 1
                    if max_r >= 1.0:
                        nm_cnt += 1
                        sn[0] += 1
            elif st == "EOD CLOSED" and pnl is not None and risk > 0:
                if pnl >= 0.5 * risk: label = 1
                elif pnl <= -0.5 * risk: label = 0

            if label is None:
                continue

            sec = str(r.get("Sector") or "Others")
            tb, hh = _ai_time_bucket(r.get("Candle_Time_IST"))
            ab = _ai_adx_bucket(r.get("ADX"))
            rb = _ai_rvol_bucket(r.get("R_Factor"))
            tp_c = str(r.get("Type") or "STOCK").upper()
            sd = str(r.get("Side") or "BUY").upper()
            gr = str(r.get("Setup_Grade") or "B").upper()

            for bk_name, bk_key in (("sector", sec), ("time", tb), ("adx", ab), ("rvol", rb), ("type", tp_c), ("side", sd), ("grade", gr)):
                rec = buckets[bk_name].setdefault(bk_key, [0, 0])
                rec[0] += label
                rec[1] += 1

            train_rows.append({
                "y": label, "sec": sec, "tb": tb, "hh": hh,
                "adx": _fnum(r.get("ADX"), 20.0),
                "rvol": _fnum(r.get("R_Factor"), 1.2),
                "score": _fnum(r.get("Setup_Score"), 60.0),
                "is_buy": 1 if sd == "BUY" else 0,
                "tcode": _ai_type_code(tp_c)
            })

    decided = tp_hits + sl_hits
    base_wr = (tp_hits + 3.0 * 0.55) / (decided + 3.0) if decided > 0 else 0.55
    raw_wr = round((tp_hits / decided) * 100.0, 1) if decided > 0 else 0.0
    avg_max_r = round(float(np.mean(sl_r_vals)), 2) if sl_r_vals else 0.0
    nm_pct = round((nm_cnt / sl_hits) * 100.0, 1) if sl_hits > 0 else 0.0
    sug_tp1 = 1.5 if (sl_hits >= 5 and nm_pct >= 20.0) else (1.75 if (sl_hits >= 5 and nm_pct >= 12.0) else cur_tp1_rr)

    def _smoothed(bk_name, bk_key, alpha=3.0):
        w, n = buckets[bk_name].get(bk_key, [0, 0])
        return (w + alpha * base_wr) / (n + alpha)

    rf_model = None
    engine_name = "Cold-Start Heuristic" if decided < 5 else "Bayesian Self-Learner"
    if HAS_SKLEARN and len(train_rows) >= 40:
        ys = [x["y"] for x in train_rows]
        if ys.count(1) >= 8 and ys.count(0) >= 8:
            try:
                X = np.array([
                    [x["adx"], x["rvol"], x["score"], x["hh"], x["is_buy"], x["tcode"],
                     _smoothed("sector", x["sec"]), _smoothed("time", x["tb"])]
                    for x in train_rows
                ], dtype=float)
                rf_model = RandomForestClassifier(
                    n_estimators=60, max_depth=4, min_samples_leaf=4,
                    class_weight="balanced", random_state=42
                )
                rf_model.fit(X, np.array(ys, dtype=int))
                engine_name = "RandomForest ML + Bayesian"
            except Exception as err:
                print(f"AI RF train warning: {err}")
                rf_model = None

    def _rank_bk(bk_name, min_n=3):
        items = []
        for k, (w, n) in buckets[bk_name].items():
            if n >= min_n:
                items.append({"key": k, "wins": w, "losses": n - w, "total": n, "win_rate": round(w / n * 100.0, 1)})
        return items

    sec_ranked = _rank_bk("sector", 2)
    time_ranked = _rank_bk("time", 2)
    sl_prone_sec = [x for x in sorted(sec_ranked, key=lambda d: (d["win_rate"], -d["losses"])) if x["win_rate"] < 48.0][:4]
    top_win_sec  = [x for x in sorted(sec_ranked, key=lambda d: (-d["win_rate"], -d["wins"])) if x["win_rate"] >= 55.0][:4]
    sl_prone_tm  = [x for x in sorted(time_ranked, key=lambda d: (d["win_rate"], -d["losses"])) if x["win_rate"] < 48.0][:3]

    summary = {
        "enabled": True,
        "mode": cfg.get("ai_ml_mode", "SHADOW"),
        "min_win_prob": cfg.get("ai_min_win_prob", 55),
        "engine": engine_name,
        "sklearn_available": HAS_SKLEARN,
        "updated_at_ist": now_str,
        "total_closed": total_closed,
        "decided_trades": decided,
        "tp_hits": tp_hits,
        "sl_hits": sl_hits,
        "overall_win_rate": raw_wr,
        "near_miss_count": nm_cnt,
        "near_miss_pct": nm_pct,
        "avg_max_r_on_sl": avg_max_r,
        "suggested_tp1_rr": sug_tp1,
        "sl_prone_sectors": sl_prone_sec,
        "sl_prone_times": sl_prone_tm,
        "top_win_sectors": top_win_sec
    }
    return {"summary": summary, "model": rf_model, "buckets": buckets, "base_wr": base_wr, "sec_near_miss": sec_nm}

def score_signal_with_ai(sig, brain, cfg):
    """Scores a signal using learned SL/TP patterns and attaches Admin-only AI_* fields."""
    if not cfg.get("ai_ml_enabled", True) or not brain or not brain["summary"].get("enabled"):
        sig.pop("AI_Win_Prob", None)
        sig.pop("AI_Risk_Note", None)
        sig["AI_Stealth_Block"] = False
        return sig

    buckets = brain["buckets"]
    base_wr = brain["base_wr"]
    decided = brain["summary"].get("decided_trades", 0)
    sec = str(sig.get("Sector") or "Others")
    tb, hh = _ai_time_bucket(sig.get("Candle_IST"))
    ab = _ai_adx_bucket(sig.get("ADX"))
    rb = _ai_rvol_bucket(sig.get("R_Factor"))
    tp_c = str(sig.get("Type") or "STOCK").upper()
    sd = str(sig.get("Side") or "BUY").upper()
    gr = str(sig.get("Setup_Grade") or "B").upper()
    sc_val = _fnum(sig.get("Setup_Score"), 60.0)

    def _sm(bk_name, bk_key, alpha=3.5):
        w, n = buckets.get(bk_name, {}).get(bk_key, [0, 0])
        return (w + alpha * base_wr) / (n + alpha), w, n

    p_sec, w_sec, n_sec = _sm("sector", sec)
    p_tm,  w_tm,  n_tm  = _sm("time", tb)
    p_adx, w_adx, n_adx = _sm("adx", ab)
    p_rv,  w_rv,  n_rv  = _sm("rvol", rb)
    p_typ, _,     _     = _sm("type", tp_c)
    p_grd, _,     _     = _sm("grade", gr)

    heur_p = min(0.84, max(0.32, 0.30 + (sc_val / 100.0) * 0.52))
    bayes_p = (0.28 * p_sec) + (0.22 * p_tm) + (0.18 * p_adx) + (0.16 * p_rv) + (0.08 * p_typ) + (0.08 * p_grd)
    hist_weight = min(0.82, decided / 35.0)
    prob = (hist_weight * bayes_p) + ((1.0 - hist_weight) * heur_p)

    if brain.get("model") is not None:
        try:
            vec = np.array([[
                _fnum(sig.get("ADX"), 20.0), _fnum(sig.get("R_Factor"), 1.2), sc_val,
                hh, (1 if sd == "BUY" else 0), _ai_type_code(tp_c), p_sec, p_tm
            ]], dtype=float)
            ml_p = float(brain["model"].predict_proba(vec)[0][1])
            prob = 0.58 * ml_p + 0.42 * prob
        except Exception:
            pass

    reasons = []
    if n_sec >= 2 and (w_sec / n_sec) < 0.42:
        reasons.append(f"SL-Prone Sector ({round(w_sec/n_sec*100)}%)")
    if n_tm >= 2 and (w_tm / n_tm) < 0.42:
        reasons.append(f"Weak Session {tb}")
    if n_adx >= 2 and (w_adx / n_adx) < 0.42:
        reasons.append(f"Weak {ab}")
    if n_rv >= 2 and (w_rv / n_rv) < 0.42:
        reasons.append(f"Weak {rb}")

    nm_pair = brain.get("sec_near_miss", {}).get(sec)
    if nm_pair and nm_pair[1] >= 3 and (nm_pair[0] / nm_pair[1]) >= 0.45:
        prob -= 0.04
        reasons.append(f"Near-Miss SL ({sec}: Book Early)")

    if not reasons:
        if n_sec >= 2 and (w_sec / n_sec) >= 0.65:
            reasons.append(f"Hot Sector ({round(w_sec/n_sec*100)}% WR)")
        elif sc_val >= 75:
            reasons.append("High Confluence")
        elif decided < 5:
            reasons.append("Learning Baseline")
        else:
            reasons.append("Balanced Setup")

    win_prob = int(round(max(15.0, min(92.0, prob * 100.0))))
    min_req = int(cfg.get("ai_min_win_prob", 55))
    is_block = (cfg.get("ai_ml_mode") == "STEALTH_FILTER") and (win_prob < min_req)

    sig["AI_Win_Prob"] = win_prob
    sig["AI_Risk_Note"] = " • ".join(reasons[:2])
    sig["AI_Stealth_Block"] = bool(is_block)
    sig["AI_Engine"] = brain["summary"].get("engine", "Bayesian")
    return sig

def is_stealth_blocked(item, cfg):
    """Dynamically checks if a trade should be silently withheld from Telegram/Viewers."""
    if not cfg.get("ai_ml_enabled", True) or cfg.get("ai_ml_mode") != "STEALTH_FILTER":
        return False
    p = _fnum(item.get("AI_Win_Prob"))
    if p is not None and p < int(cfg.get("ai_min_win_prob", 55)):
        return True
    return bool(item.get("AI_Stealth_Block", False))

# === ENCRYPTED VAULT & UPSTOX API ===
def _derive_fernet_key(secret):
    return base64.urlsafe_b64encode(hashlib.sha256(secret.encode("utf-8")).digest())

def decrypt_upstox_vault(vault_str, secret):
    try:
        meta = json.loads(vault_str); enc = meta.get("enc", "")
        if not enc or not HAS_CRYPTO or not secret or "YOUR_TELEGRAM" in secret: return None, meta
        return Fernet(_derive_fernet_key(secret)).decrypt(enc.encode("utf-8")).decode("utf-8").strip(), meta
    except Exception: return None, {}

def load_active_upstox_token(secret=None):
    secret = secret or TELEGRAM_BOT_TOKEN
    if os.path.exists(TOKEN_VAULT_FILE):
        try:
            with open(TOKEN_VAULT_FILE, "r", encoding="utf-8") as fp:
                tok, meta = decrypt_upstox_vault(fp.read(), secret)
            if tok: return tok, meta
        except Exception: pass
    env_tok = os.getenv("UPSTOX_ACCESS_TOKEN", "").strip()
    return (env_tok, {"updated_at_ist": "Env Secret", "validity_days": 30}) if env_tok else (None, {})

def upstox_headers(tok):
    return {"Accept": "application/json", "Authorization": f"Bearer {tok.strip()}"}

def validate_upstox_token(tok):
    if not tok or len(tok.strip()) < 20: return False, "Invalid token."
    try:
        t, p = datetime.now(IST).strftime("%Y-%m-%d"), (datetime.now(IST) - timedelta(days=7)).strftime("%Y-%m-%d")
        r = requests.get(f"https://api.upstox.com/v3/historical-candle/{quote('NSE_INDEX|Nifty 50', safe='')}/days/1/{t}/{p}", headers=upstox_headers(tok), timeout=10)
        return (True, "Verified") if (r.status_code == 200 and r.json().get("status") == "success") else (False, f"HTTP {r.status_code}")
    except Exception as e: return False, str(e)

_UPSTOX_CACHE = None
def load_upstox_instrument_maps():
    global _UPSTOX_CACHE
    if _UPSTOX_CACHE is not None: return _UPSTOX_CACHE
    nse_eq, fno_u, mcx_fut, mcx_opts = {}, set(), {}, {}
    try:
        r = requests.get("https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz", timeout=25)
        if r.status_code == 200:
            eq_lk = {}
            for row in json.loads(gzip.decompress(r.content).decode("utf-8")):
                seg, it = row.get("segment"), row.get("instrument_type")
                if seg == "NSE_FO" and it == "FUT":
                    u = str(row.get("underlying_symbol") or row.get("asset_symbol") or "").strip().upper()
                    if u and u not in INDEX_EXCLUDE and " " not in u: fno_u.add(u)
                elif seg == "NSE_EQ" and it == "EQ":
                    ts, ik = str(row.get("trading_symbol") or "").strip().upper(), row.get("instrument_key")
                    if ts and ik: eq_lk[ts] = ik
            for s in sorted(fno_u):
                if s in eq_lk: nse_eq[s] = eq_lk[s]
    except Exception: pass

    try:
        r = requests.get("https://assets.upstox.com/market-quote/instruments/exchange/MCX.json.gz", timeout=25)
        if r.status_code == 200:
            now_ms, fut_cands, opt_cands = int(time.time() * 1000), {}, {}
            for row in json.loads(gzip.decompress(r.content).decode("utf-8")):
                if row.get("segment") != "MCX_FO": continue
                exp = int(row.get("expiry") or 0)
                if exp < now_ms: continue
                it = str(row.get("instrument_type") or "").upper()
                ts = str(row.get("trading_symbol") or "").strip().upper()
                root = str(row.get("asset_symbol") or row.get("underlying_symbol") or (ts.split()[0] if ts else "")).strip().upper()
                ik = row.get("instrument_key")
                if not root or not ik or root not in ALLOWED_MCX_ROOTS:
                    continue
                if it in ("FUT", "FUTCOM"):
                    fut_cands.setdefault(root, []).append((exp, ik))
                elif it in ("CE", "PE", "OPTCOM", "OPTFUT"):
                    opt_type = it if it in ("CE", "PE") else str(row.get("option_type") or "").upper()
                    strike = float(row.get("strike_price") or 0.0)
                    if opt_type in ("CE", "PE") and strike > 0:
                        opt_cands.setdefault(root, []).append({
                            "exp": exp,
                            "exp_iso": datetime.fromtimestamp(exp / 1000.0, tz=IST).strftime("%Y-%m-%d"),
                            "strike": strike,
                            "opt_type": opt_type,
                            "ikey": ik
                        })
            for root in ALLOWED_MCX_ROOTS:
                if root in fut_cands:
                    fut_cands[root].sort(key=lambda x: x[0])
                    mcx_fut[f"{root} (MCX)"] = fut_cands[root][0][1]
                if root in opt_cands:
                    exps = sorted({x["exp"] for x in opt_cands[root]})
                    if exps:
                        nearest = exps[0]
                        mcx_opts[f"{root} (MCX)"] = [x for x in opt_cands[root] if x["exp"] == nearest]
    except Exception: pass

    _UPSTOX_CACHE = (
        nse_eq,
        mcx_fut,
        sorted(nse_eq.keys()) if len(nse_eq) >= 150 else sorted(FALLBACK_FNO_STOCKS),
        mcx_opts
    )
    return _UPSTOX_CACHE

def upstox_batch_quotes(keys, tok):
    out, ks = {}, [k for k in keys if k]
    if not ks or not tok: return out
    hdr = upstox_headers(tok)
    for i in range(0, len(ks), 200):
        try:
            r = requests.get("https://api.upstox.com/v2/market-quote/quotes", headers=hdr, params={"instrument_key": ",".join(ks[i:i+200])}, timeout=15)
            if r.status_code == 200:
                for item in (r.json().get("data") or {}).values():
                    if item.get("instrument_token"): out[item["instrument_token"]] = item
        except Exception: pass
    return out

def _candles_to_df(candles):
    if not candles: return pd.DataFrame()
    df = pd.DataFrame(candles)
    if df.shape[1] < 6: return pd.DataFrame()
    df = df.iloc[:, :6].copy()
    df.columns = ["Timestamp", "Open", "High", "Low", "Close", "Volume"]
    df["Timestamp"] = pd.to_datetime(df["Timestamp"], utc=True).dt.tz_convert(IST)
    df = df.set_index("Timestamp").sort_index()
    for c in ["Open", "High", "Low", "Close", "Volume"]: df[c] = pd.to_numeric(df[c], errors="coerce")
    return df.dropna(subset=["Open", "High", "Low", "Close"])

def upstox_fetch_intraday(ikey, unit, iv, tok):
    try:
        r = requests.get(f"https://api.upstox.com/v3/historical-candle/intraday/{quote(ikey, safe='')}/{unit}/{iv}", headers=upstox_headers(tok), timeout=10)
        if r.status_code == 200: return _candles_to_df(r.json().get("data", {}).get("candles", []))
    except Exception: pass
    return pd.DataFrame()

def upstox_fetch_hist(ikey, unit, iv, days, tok):
    try:
        n = datetime.now(IST)
        r = requests.get(f"https://api.upstox.com/v3/historical-candle/{quote(ikey, safe='')}/{unit}/{iv}/{n.strftime('%Y-%m-%d')}/{(n - timedelta(days=days)).strftime('%Y-%m-%d')}", headers=upstox_headers(tok), timeout=12)
        if r.status_code == 200: return _candles_to_df(r.json().get("data", {}).get("candles", []))
    except Exception: pass
    return pd.DataFrame()

def upstox_fetch_combined(ikey, unit, iv, days, tok):
    parts = [d for d in (upstox_fetch_hist(ikey, unit, iv, days, tok), upstox_fetch_intraday(ikey, unit, iv, tok)) if d is not None and not d.empty]
    if not parts: return pd.DataFrame()
    df = pd.concat(parts).sort_index()
    return df[~df.index.duplicated(keep="last")].copy()

# === 3-LAYER OPTION CHAIN ENGINE (OPEN OI, INTRADAY PEAK OI, % FADE, WRITER TRAP) ===
def _load_daily_oi_tracker(today_iso):
    cache = _read_json(MCX_OI_CACHE_FILE, {})
    if not isinstance(cache, dict) or cache.get("date_ist") != today_iso:
        cache = {"date_ist": today_iso, "base_oi": {}, "open_oi": {}, "peak_oi": {}}
    open_oi = cache.setdefault("open_oi", {})
    peak_oi = cache.setdefault("peak_oi", {})
    cache.setdefault("base_oi", {})

    pd_ex = _read_json(PORTAL_DATA_FILE, {})
    today_tag = datetime.now(IST).strftime("%d-%b")
    if isinstance(pd_ex, dict) and isinstance(pd_ex.get("option_chain_bias"), dict):
        for sym, oc in pd_ex["option_chain_bias"].items():
            if not isinstance(oc, dict) or not str(oc.get("timestamp_ist", "")).startswith(today_tag):
                continue
            for st in (oc.get("strikes") or []):
                sp = _fmt_strike(st.get("strike", 0))
                k_ce, k_pe = f"{sym}|{sp}|CE", f"{sym}|{sp}|PE"
                if k_ce not in open_oi and st.get("ce_open_oi") is not None:
                    open_oi[k_ce] = float(st["ce_open_oi"])
                if k_pe not in open_oi and st.get("pe_open_oi") is not None:
                    open_oi[k_pe] = float(st["pe_open_oi"])
                if st.get("ce_peak_oi") is not None:
                    peak_oi[k_ce] = max(float(peak_oi.get(k_ce, 0.0)), float(st["ce_peak_oi"]))
                if st.get("pe_peak_oi") is not None:
                    peak_oi[k_pe] = max(float(peak_oi.get(k_pe, 0.0)), float(st["pe_peak_oi"]))
    return cache

def _summarize_option_window(label, category, expiry, spot, strikes_all, ts_ist, spot_ikey="", oi_tracker=None):
    if not strikes_all: return None, []
    strikes_all = sorted(strikes_all, key=lambda x: x["strike"])
    atm_idx = min(range(len(strikes_all)), key=lambda i: abs(strikes_all[i]["strike"] - spot)) if spot > 0 else len(strikes_all) // 2
    lo_i = max(0, atm_idx - 5)
    hi_i = min(len(strikes_all), atm_idx + 6)
    window = strikes_all[lo_i:hi_i]
    if not window: return None, []

    open_map = oi_tracker.get("open_oi", {}) if isinstance(oi_tracker, dict) else {}
    peak_map = oi_tracker.get("peak_oi", {}) if isinstance(oi_tracker, dict) else {}

    atm_strike = strikes_all[atm_idx]["strike"]
    ce_oi_5 = sum(x["ce_oi"] for x in window)
    pe_oi_5 = sum(x["pe_oi"] for x in window)
    ce_chg_5 = sum(x["ce_chg"] for x in window)
    pe_chg_5 = sum(x["pe_chg"] for x in window)
    pcr_5 = round(pe_oi_5 / ce_oi_5, 2) if ce_oi_5 > 0 else 0.0

    best_mp, min_loss = atm_strike, float("inf")
    for cand in strikes_all:
        p = cand["strike"]
        loss = sum(x["ce_oi"] * max(0.0, p - x["strike"]) + x["pe_oi"] * max(0.0, x["strike"] - p) for x in strikes_all)
        if loss < min_loss: min_loss, best_mp = loss, p

    if (pcr_5 >= 1.15 and pe_chg_5 >= ce_chg_5) or (pe_chg_5 > ce_chg_5 * 1.25 and pcr_5 >= 0.90):
        bias = "BULLISH"
    elif (pcr_5 <= 0.85 and ce_chg_5 >= pe_chg_5) or (ce_chg_5 > pe_chg_5 * 1.25 and pcr_5 <= 1.10):
        bias = "BEARISH"
    else:
        bias = "NEUTRAL"

    clean_rows = []
    for x in window:
        sp_txt = _fmt_strike(x["strike"])
        k_ce, k_pe = f"{label}|{sp_txt}|CE", f"{label}|{sp_txt}|PE"
        ce_oi_v, pe_oi_v = float(x["ce_oi"]), float(x["pe_oi"])
        ce_chg_v, pe_chg_v = float(x["ce_chg"]), float(x["pe_chg"])
        ce_prev_v = float(x.get("ce_prev_oi", ce_oi_v - ce_chg_v))
        pe_prev_v = float(x.get("pe_prev_oi", pe_oi_v - pe_chg_v))

        if k_ce not in open_map and ce_oi_v > 0: open_map[k_ce] = ce_oi_v
        if k_pe not in open_map and pe_oi_v > 0: open_map[k_pe] = pe_oi_v
        ce_open_v = float(open_map.get(k_ce, ce_oi_v))
        pe_open_v = float(open_map.get(k_pe, pe_oi_v))

        ce_peak_v = max(float(peak_map.get(k_ce, 0.0)), ce_open_v, ce_oi_v, float(x.get("ce_oi_high", 0.0)))
        pe_peak_v = max(float(peak_map.get(k_pe, 0.0)), pe_open_v, pe_oi_v, float(x.get("pe_oi_high", 0.0)))
        peak_map[k_ce] = ce_peak_v
        peak_map[k_pe] = pe_peak_v

        ce_fade = round(((ce_peak_v - ce_oi_v) / ce_peak_v) * 100.0, 1) if ce_peak_v > 0 else 0.0
        pe_fade = round(((pe_peak_v - pe_oi_v) / pe_peak_v) * 100.0, 1) if pe_peak_v > 0 else 0.0

        clean_rows.append({
            "strike": x["strike"], "is_atm": x["strike"] == atm_strike,
            "ce_ikey": x.get("ce_ikey") or "", "ce_ltp": round(x.get("ce_ltp", 0.0), 2),
            "ce_oi": int(round(ce_oi_v)), "ce_chg": int(round(ce_chg_v)), "ce_prev_oi": int(round(ce_prev_v)),
            "ce_open_oi": int(round(ce_open_v)), "ce_peak_oi": int(round(ce_peak_v)), "ce_fade_pct": ce_fade,
            "pe_ikey": x.get("pe_ikey") or "", "pe_ltp": round(x.get("pe_ltp", 0.0), 2),
            "pe_oi": int(round(pe_oi_v)), "pe_chg": int(round(pe_chg_v)), "pe_prev_oi": int(round(pe_prev_v)),
            "pe_open_oi": int(round(pe_open_v)), "pe_peak_oi": int(round(pe_peak_v)), "pe_fade_pct": pe_fade
        })

    sup_row = max(clean_rows, key=lambda r: r["pe_oi"])
    res_row = max(clean_rows, key=lambda r: r["ce_oi"])
    sup_pk_row = max(clean_rows, key=lambda r: r["pe_peak_oi"])
    res_pk_row = max(clean_rows, key=lambda r: r["ce_peak_oi"])

    call_unwind = bool(res_pk_row["ce_peak_oi"] > 0 and res_pk_row["ce_fade_pct"] >= 15.0)
    put_unwind  = bool(sup_pk_row["pe_peak_oi"] > 0 and sup_pk_row["pe_fade_pct"] >= 15.0)
    trap_alert, trap_note = "", ""
    if call_unwind and (not put_unwind or res_pk_row["ce_fade_pct"] >= sup_pk_row["pe_fade_pct"]):
        trap_alert = "CALL_UNWINDING"
        trap_note = f"{_fmt_strike(res_pk_row['strike'])} CE -{res_pk_row['ce_fade_pct']}% from Peak"
    elif put_unwind:
        trap_alert = "PUT_UNWINDING"
        trap_note = f"{_fmt_strike(sup_pk_row['strike'])} PE -{sup_pk_row['pe_fade_pct']}% from Peak"

    short_u = INDEX_SHORT_NAMES.get(label, label)
    is_mcx = (category == "MCX")
    scan_targets = []
    scan_lo = max(0, atm_idx - OPTION_STRIKE_DEPTH)
    scan_hi = min(len(strikes_all), atm_idx + OPTION_STRIKE_DEPTH + 1)
    for idx in range(scan_lo, scan_hi):
        row = strikes_all[idx]
        sp_txt = _fmt_strike(row["strike"])
        diff = idx - atm_idx

        ce_ik = row.get("ce_ikey")
        if ce_ik:
            if diff < 0: mon, allow_side = "ITM", "BUY"
            elif diff == 0: mon, allow_side = "ATM", "SELL"
            else: mon, allow_side = "OTM", "SELL"
            scan_targets.append({
                "symbol": f"{short_u} {sp_txt} CE", "ikey": ce_ik, "underlying": label,
                "category": category, "is_mcx": is_mcx, "expiry": expiry,
                "strike": row["strike"], "opt_type": "CE", "moneyness": mon, "allowed_side": allow_side
            })

        pe_ik = row.get("pe_ikey")
        if pe_ik:
            if diff > 0: mon, allow_side = "ITM", "BUY"
            elif diff == 0: mon, allow_side = "ATM", "SELL"
            else: mon, allow_side = "OTM", "SELL"
            scan_targets.append({
                "symbol": f"{short_u} {sp_txt} PE", "ikey": pe_ik, "underlying": label,
                "category": category, "is_mcx": is_mcx, "expiry": expiry,
                "strike": row["strike"], "opt_type": "PE", "moneyness": mon, "allowed_side": allow_side
            })

    summary = {
        "symbol": label, "spot_ikey": spot_ikey, "category": category, "expiry": expiry,
        "spot": round(spot, 2), "atm_strike": atm_strike, "strikes_analyzed": len(window),
        "pcr": pcr_5, "max_pain": best_mp,
        "ce_oi_total": int(ce_oi_5), "pe_oi_total": int(pe_oi_5),
        "ce_oi_chg_total": int(ce_chg_5), "pe_oi_chg_total": int(pe_chg_5), "bias": bias,
        "support_strike": sup_row["strike"], "support_oi": sup_row["pe_oi"],
        "support_open_oi": sup_row["pe_open_oi"], "support_peak_oi": sup_row["pe_peak_oi"], "support_fade_pct": sup_row["pe_fade_pct"],
        "resistance_strike": res_row["strike"], "resistance_oi": res_row["ce_oi"],
        "resistance_open_oi": res_row["ce_open_oi"], "resistance_peak_oi": res_row["ce_peak_oi"], "resistance_fade_pct": res_row["ce_fade_pct"],
        "call_unwinding": call_unwind, "put_unwinding": put_unwind,
        "trap_alert": trap_alert, "trap_note": trap_note,
        "timestamp_ist": ts_ist, "strikes": clean_rows
    }
    return summary, scan_targets

def _fetch_upstox_v2_chain(label, category, ikey, tok, today_iso, ts_ist, oi_tracker):
    hdr = upstox_headers(tok)
    try:
        rc = requests.get("https://api.upstox.com/v2/option/contract", headers=hdr, params={"instrument_key": ikey}, timeout=10)
        if rc.status_code != 200: return None, []
        exps = sorted({str(x.get("expiry", "")) for x in (rc.json().get("data") or []) if str(x.get("expiry", "")) >= today_iso})
        if not exps: return None, []
        exp = exps[0]
        ro = requests.get("https://api.upstox.com/v2/option/chain", headers=hdr, params={"instrument_key": ikey, "expiry_date": exp}, timeout=12)
        if ro.status_code != 200: return None, []
        rows = ro.json().get("data") or []
        if not rows: return None, []
        spot = float(rows[0].get("underlying_spot_price") or 0.0)
        strikes = []
        for rw in rows:
            sp = float(rw.get("strike_price") or 0.0)
            if sp <= 0: continue
            co = rw.get("call_options") or {}
            po = rw.get("put_options") or {}
            cm = co.get("market_data") or {}
            pm = po.get("market_data") or {}
            coi, poi = float(cm.get("oi") or 0.0), float(pm.get("oi") or 0.0)
            cpv, ppv = float(cm.get("prev_oi") or coi), float(pm.get("prev_oi") or poi)
            strikes.append({
                "strike": sp, "ce_ikey": co.get("instrument_key") or "", "pe_ikey": po.get("instrument_key") or "",
                "ce_ltp": float(cm.get("ltp") or 0.0), "ce_oi": coi, "ce_chg": coi - cpv, "ce_prev_oi": cpv, "ce_oi_high": float(cm.get("oi_day_high") or 0.0),
                "pe_ltp": float(pm.get("ltp") or 0.0), "pe_oi": poi, "pe_chg": poi - ppv, "pe_prev_oi": ppv, "pe_oi_high": float(pm.get("oi_day_high") or 0.0)
            })
        return _summarize_option_window(label, category, exp, spot, strikes, ts_ist, spot_ikey=ikey, oi_tracker=oi_tracker)
    except Exception:
        return None, []

def fetch_all_option_chains(tok, rnse=True, rcomm=True):
    if not tok: return {}, []
    out, all_targets = {}, []
    today_iso = datetime.now(IST).strftime("%Y-%m-%d")
    ts_ist = now_ist_short()
    _, mcx_fut, _, mcx_opts = load_upstox_instrument_maps()
    oi_tracker = _load_daily_oi_tracker(today_iso)
    base_oi = oi_tracker.setdefault("base_oi", {})

    if rnse:
        for label, ikey in UPSTOX_INDEX_KEYS.items():
            res, targets = _fetch_upstox_v2_chain(label, "INDEX", ikey, tok, today_iso, ts_ist, oi_tracker)
            if res:
                out[label] = res
                all_targets.extend(targets)

    if rcomm:
        mcx_spot_quotes = upstox_batch_quotes(list(mcx_fut.values()), tok) if mcx_fut else {}
        for label, fut_ikey in mcx_fut.items():
            res, targets = _fetch_upstox_v2_chain(label, "MCX", fut_ikey, tok, today_iso, ts_ist, oi_tracker)
            if res:
                out[label] = res
                all_targets.extend(targets)
                continue
            opt_list = mcx_opts.get(label, [])
            if not opt_list: continue
            sq = mcx_spot_quotes.get(fut_ikey) or {}
            spot = float(sq.get("last_price") or 0.0)
            if spot <= 0: continue
            unique_strikes = sorted({x["strike"] for x in opt_list})
            if not unique_strikes: continue
            atm_idx = min(range(len(unique_strikes)), key=lambda i: abs(unique_strikes[i] - spot))
            sel_strikes = set(unique_strikes[max(0, atm_idx - 5):min(len(unique_strikes), atm_idx + 6)])
            sel_opts = [x for x in opt_list if x["strike"] in sel_strikes]
            qmap = upstox_batch_quotes([x["ikey"] for x in sel_opts], tok)
            by_strike = {}
            exp_iso = sel_opts[0]["exp_iso"] if sel_opts else ""
            for x in sel_opts:
                q = qmap.get(x["ikey"]) or {}
                oi_val, oi_hi, ltp_val = float(q.get("oi") or 0.0), float(q.get("oi_day_high") or 0.0), float(q.get("last_price") or 0.0)
                if x["ikey"] not in base_oi and oi_val > 0: base_oi[x["ikey"]] = oi_val
                prev_val = float(base_oi.get(x["ikey"], oi_val))
                rec = by_strike.setdefault(x["strike"], {
                    "strike": x["strike"], "ce_ikey": "", "pe_ikey": "",
                    "ce_ltp": 0.0, "ce_oi": 0.0, "ce_chg": 0.0, "ce_prev_oi": 0.0, "ce_oi_high": 0.0,
                    "pe_ltp": 0.0, "pe_oi": 0.0, "pe_chg": 0.0, "pe_prev_oi": 0.0, "pe_oi_high": 0.0
                })
                if x["opt_type"] == "CE":
                    rec["ce_ikey"], rec["ce_ltp"], rec["ce_oi"], rec["ce_chg"], rec["ce_prev_oi"], rec["ce_oi_high"] = x["ikey"], ltp_val, oi_val, oi_val - prev_val, prev_val, oi_hi
                else:
                    rec["pe_ikey"], rec["pe_ltp"], rec["pe_oi"], rec["pe_chg"], rec["pe_prev_oi"], rec["pe_oi_high"] = x["ikey"], ltp_val, oi_val, oi_val - prev_val, prev_val, oi_hi
            res_fb, targets_fb = _summarize_option_window(label, "MCX", exp_iso, spot, list(by_strike.values()), ts_ist, spot_ikey=fut_ikey, oi_tracker=oi_tracker)
            if res_fb:
                out[label] = res_fb
                all_targets.extend(targets_fb)

    _write_json(MCX_OI_CACHE_FILE, oi_tracker)
    return out, all_targets

# === DAILY CACHED 20D AVG VOLUME + SECTOR MONEY FLOW + 15M FRESH FLOW + INTRADAY HISTORY ===
def _get_20d_avg_volumes_cached(fno_symbols):
    today = datetime.now(IST).strftime("%Y-%m-%d")
    cache = _read_json(AVG_VOL_CACHE_FILE, {})
    if isinstance(cache, dict) and cache.get("date_ist") == today and len(cache.get("vols", {})) >= 100:
        return cache["vols"]
    avg_map = {}
    for i in range(0, len(fno_symbols), 50):
        batch = fno_symbols[i:i+50]
        try:
            bdf = yf.download([f"{s}.NS" for s in batch], period="1mo", interval="1d", group_by="ticker", auto_adjust=False, threads=True, progress=False)
            for sym in batch:
                sub = extract_ticker_df(bdf, f"{sym}.NS")
                if len(sub) >= 3:
                    hv = sub["Volume"].iloc[:-1].tail(20); pv = hv[hv > 0]
                    if len(pv): avg_map[sym] = round(float(pv.mean()), 2)
        except Exception: pass
    if avg_map: _write_json(AVG_VOL_CACHE_FILE, {"date_ist": today, "vols": avg_map})
    return avg_map or (cache.get("vols", {}) if isinstance(cache, dict) else {})

def compute_sector_money_flow(fno_symbols, upstox_token=None, top_n=5):
    stock_rows, source = [], ("Upstox API V3" if upstox_token else "Yahoo Finance")
    avg_vol_map = _get_20d_avg_volumes_cached(fno_symbols)
    now_ist = datetime.now(IST)
    today_iso = now_ist.strftime("%Y-%m-%d")
    ts_ist = now_ist_short()
    elapsed = (now_ist - now_ist.replace(hour=9, minute=15, second=0, microsecond=0)).total_seconds() / 60.0
    tf = 1.0 if (now_ist.weekday() >= 5 or elapsed <= 0 or elapsed >= 375) else (max(5.0, elapsed) / 375.0)
    def _rv(sym, vol):
        av = float(avg_vol_map.get(sym, 0.0) or 0.0)
        return round(vol / max(1.0, av * tf), 2) if (av > 0 and vol > 0) else 0.0

    if upstox_token:
        nse_eq, _, _, _ = load_upstox_instrument_maps()
        pairs = [(s, nse_eq[s]) for s in fno_symbols if s in nse_eq]
        quotes = upstox_batch_quotes([ik for _, ik in pairs], upstox_token)
        for sym, ikey in pairs:
            q = quotes.get(ikey)
            if not q: continue
            ltp, vol = float(q.get("last_price") or 0.0), float(q.get("volume") or 0.0)
            ohlc, nc = q.get("ohlc") or {}, q.get("net_change")
            pc = (ltp - float(nc)) if (nc is not None and ltp > 0) else float(ohlc.get("close") or ohlc.get("open") or ltp)
            if ltp <= 0 or pc <= 0: continue
            chg, to_cr = ((ltp - pc) / pc) * 100.0, (ltp * vol) / 1e7
            stock_rows.append({"Symbol": sym, "Sector": get_stock_sector(sym), "LTP": round(ltp, 2), "Chg_Pct": round(chg, 2), "Volume": int(vol), "RVOL": _rv(sym, vol), "Turnover_Cr": round(to_cr, 2), "Net_Flow_Cr": round(to_cr if chg > 0 else (-to_cr if chg < 0 else 0.0), 2), "Timestamp_IST": ts_ist})

    if not stock_rows:
        source = "Yahoo Finance"
        for i in range(0, len(fno_symbols), BATCH_SIZE):
            batch = fno_symbols[i:i+BATCH_SIZE]
            try:
                bdf = yf.download([f"{s}.NS" for s in batch], period="5d", interval="1d", group_by="ticker", auto_adjust=False, threads=True, progress=False)
                for sym in batch:
                    sub = extract_ticker_df(bdf, f"{sym}.NS")
                    if len(sub) < 2: continue
                    ltp, pc, vol = float(sub["Close"].iloc[-1]), float(sub["Close"].iloc[-2]), float(sub["Volume"].iloc[-1] or 0.0)
                    if ltp <= 0 or pc <= 0: continue
                    chg, to_cr = ((ltp - pc) / pc) * 100.0, (ltp * vol) / 1e7
                    stock_rows.append({"Symbol": sym, "Sector": get_stock_sector(sym), "LTP": round(ltp, 2), "Chg_Pct": round(chg, 2), "Volume": int(vol), "RVOL": _rv(sym, vol), "Turnover_Cr": round(to_cr, 2), "Net_Flow_Cr": round(to_cr if chg > 0 else (-to_cr if chg < 0 else 0.0), 2), "Timestamp_IST": ts_ist})
            except Exception: pass

    if not stock_rows:
        return pd.DataFrame(), pd.DataFrame(), {"top_bullish_sectors": [], "top_bearish_sectors": [], "sector_ranks": {}, "top_rvol_movers": [], "unmapped_others": []}

    sdf = pd.DataFrame(stock_rows)
    unmapped = sorted(sdf[sdf["Sector"] == "Others"]["Symbol"].tolist())
    if unmapped:
        print(f"Unmapped(Others) [{len(unmapped)}]: {', '.join(unmapped)}")

    ex_p = _read_json(PORTAL_DATA_FILE, {})
    prev_snaps = []
    if isinstance(ex_p, dict) and ex_p.get("flow_history_date") == today_iso:
        raw_snaps = ex_p.get("sector_flow_snapshots", [])
        if isinstance(raw_snaps, list):
            prev_snaps = [x for x in raw_snaps if isinstance(x, dict) and "ts" in x and "flows" in x]

    now_ts = int(time.time())
    ref_flows = {}
    if prev_snaps:
        older = [x for x in prev_snaps if (now_ts - int(x["ts"])) >= 600]
        target_ts = now_ts - 900
        ref_snap = min(older, key=lambda x: abs(int(x["ts"]) - target_ts)) if older else prev_snaps[0]
        ref_flows = ref_snap.get("flows") or {}

    cur_flows_map = {}
    sec_recs = []
    for sec, grp in sdf.groupby("Sector"):
        nf, ac = float(grp["Net_Flow_Cr"].sum()), float(grp["Chg_Pct"].mean())
        cur_flows_map[sec] = round(nf, 2)
        fresh_15m = round(nf - float(ref_flows.get(sec, nf)), 2) if ref_flows else 0.0
        lr = grp.sort_values(by=["Net_Flow_Cr", "Chg_Pct"], ascending=(nf < 0)).iloc[0]
        sec_recs.append({
            "Sector": sec, "Stocks": len(grp),
            "Adv": int((grp["Chg_Pct"] > 0).sum()), "Dec": int((grp["Chg_Pct"] < 0).sum()),
            "Avg_Chg_Pct": round(ac, 2), "Avg_RVOL": round(float(grp["RVOL"].mean()), 2),
            "Total_Turnover_Cr": round(float(grp["Turnover_Cr"].sum()), 2),
            "Net_Money_Flow_Cr": round(nf, 2), "Fresh_15m_Cr": fresh_15m,
            "Top_Leader": f"{lr['Symbol']} ({lr['Chg_Pct']:+.2f}%)", "Timestamp_IST": ts_ist
        })

    if not prev_snaps or (now_ts - int(prev_snaps[-1]["ts"])) >= 180:
        prev_snaps.append({"ts": now_ts, "flows": cur_flows_map})
    else:
        prev_snaps[-1] = {"ts": now_ts, "flows": cur_flows_map}
    next_snaps = prev_snaps[-12:]

    inflow_tot = sum(v for v in cur_flows_map.values() if v > 0)
    outflow_tot = sum(abs(v) for v in cur_flows_map.values() if v < 0)
    flow_tot = inflow_tot + outflow_tot
    bull_pct = round((inflow_tot / flow_tot) * 100.0, 1) if flow_tot > 0 else 50.0
    bear_pct = round(100.0 - bull_pct, 1)

    mf_hist = []
    if isinstance(ex_p, dict) and ex_p.get("flow_history_date") == today_iso:
        raw_hist = ex_p.get("moneyflow_history", [])
        if isinstance(raw_hist, list):
            mf_hist = [x for x in raw_hist if isinstance(x, dict) and "time" in x]

    hhmm_lbl = now_ist.strftime("%H:%M")
    pt = {
        "time": hhmm_lbl, "time_ist": now_ist.strftime("%I:%M %p"),
        "bull_pct": bull_pct, "bear_pct": bear_pct,
        "inflow_cr": round(inflow_tot, 1), "outflow_cr": round(outflow_tot, 1), "net_cr": round(inflow_tot - outflow_tot, 1)
    }
    if mf_hist and mf_hist[-1].get("time") == hhmm_lbl: mf_hist[-1] = pt
    else: mf_hist.append(pt)
    mf_hist = mf_hist[-95:]

    sec_df = pd.DataFrame(sec_recs).sort_values(by="Net_Money_Flow_Cr", ascending=False).reset_index(drop=True)
    named = sec_df[sec_df["Sector"] != "Others"]
    base_pool = named if not named.empty else sec_df
    bull = base_pool[base_pool["Net_Money_Flow_Cr"] > 0].sort_values(by=["Net_Money_Flow_Cr", "Avg_Chg_Pct"], ascending=False)
    if len(bull) < top_n: bull = base_pool.sort_values(by=["Net_Money_Flow_Cr", "Avg_Chg_Pct"], ascending=False)
    bear = base_pool[base_pool["Net_Money_Flow_Cr"] < 0].sort_values(by=["Net_Money_Flow_Cr", "Avg_Chg_Pct"], ascending=True)
    if len(bear) < top_n: bear = base_pool.sort_values(by=["Net_Money_Flow_Cr", "Avg_Chg_Pct"], ascending=True)

    sec_ranks = {f"BUY|{s}": i + 1 for i, s in enumerate(bull["Sector"].tolist())}
    sec_ranks.update({f"SELL|{s}": i + 1 for i, s in enumerate(bear["Sector"].tolist())})
    top_rvol = json.loads(sdf.sort_values(by=["RVOL", "Turnover_Cr"], ascending=[False, False]).head(10).to_json(orient="records"))
    return sec_df, sdf, {
        "top_bullish_sectors": bull["Sector"].head(top_n).tolist(),
        "top_bearish_sectors": bear["Sector"].head(top_n).tolist(),
        "sector_ranks": sec_ranks, "top_rvol_movers": top_rvol, "source": source,
        "flow_history_date": today_iso, "sector_flow_snapshots": next_snaps,
        "moneyflow_history": mf_hist, "unmapped_others": unmapped
    }

def compute_setup_grade(sig, sec_ranks, h1_match_set):
    score, atype, side, sec = 0, sig.get("Type", "STOCK"), sig.get("Side", "BUY"), sig.get("Sector", "")
    if atype == "STOCK":
        rk = sec_ranks.get(f"{side}|{sec}", 99)
        score += 22 if rk <= 2 else (16 if rk == 3 else (10 if rk <= 5 else 4))
    else: score += 14
    try:
        rf = float(sig.get("R_Factor")) if sig.get("R_Factor") not in (None, "") else None
        if rf is not None and math.isnan(rf): rf = None
    except Exception: rf = None
    score += (22 if rf >= 3.0 else (16 if rf >= 2.0 else (10 if rf >= 1.5 else 4))) if rf is not None else 10
    try: adx = float(sig.get("ADX") or 0.0)
    except Exception: adx = 0.0
    score += 18 if adx >= 30 else (14 if adx >= 25 else (9 if adx >= ADX_THRESHOLD else 4))
    cw, piv, ltp = sig.get("CPR_Width_Pct"), sig.get("CPR_Pivot"), float(sig.get("LTP") or 0.0)
    if cw is not None:
        score += 12 if cw < 0.35 else (7 if cw < 0.70 else 3)
        if piv and ((side == "BUY" and ltp >= piv) or (side == "SELL" and ltp <= piv)): score += 6
    else: score += 9
    vd = sig.get("VWAP_Dist_Pct")
    score += (10 if 0.0 <= vd <= 1.5 else (5 if abs(vd) <= 2.5 else 2)) if vd is not None else 5
    if f"{sig.get('Symbol')}|{side}" in h1_match_set: score += 10
    score = min(100, max(0, int(score)))
    return score, ("A+" if score >= 80 else ("A" if score >= 65 else ("B" if score >= 50 else "C")))

def classify_signals_for_telegram(signals, sentiment_mode, top_bull, top_bear, top_n=5, apply_sec=True):
    mode, tb, tr = str(sentiment_mode).strip().upper(), set(top_bull[:top_n]), set(top_bear[:top_n])
    all_t, tg_e = [], []
    for orig in signals:
        s = dict(orig)
        at, side, sym = s.get("Type", "STOCK"), s.get("Side", ""), str(s.get("Symbol", ""))
        sec = s.get("Sector") or get_stock_sector(sym, at)
        s["Sector"] = sec
        base_note = s.get("Alert_Note", "")
        ok, note = False, base_note
        if at == "COMMODITY":
            ok, note = True, (base_note or "MCX Commodity Alert")
        elif at == "OPTION":
            mon = s.get("Option_Moneyness", "")
            ot = s.get("Option_Type", "CE" if sym.endswith("CE") else "PE")
            is_mcx_opt = "(MCX)" in sym.upper() or s.get("Option_Category") == "MCX"
            opt_view = "BULLISH" if ((ot == "CE" and side == "BUY") or (ot == "PE" and side == "SELL")) else "BEARISH"
            if is_mcx_opt or mode == "ALL":
                ok = True; note = base_note or f"{mon} {side} Option ({opt_view})"
            elif mode == opt_view:
                ok = True; note = f"{mon} {side} Option • {mode} Aligned"
            else:
                ok = False; note = f"Skipped: {mon} {side} ({opt_view}) vs {mode} Market"
        elif mode == "BULLISH":
            if side != "BUY": note = "Skipped: Market Bullish (SELL)"
            elif at == "INDEX": ok, note = True, (base_note or "Bullish Index")
            elif apply_sec and tb and sec not in tb: note = f"Skipped: {sec} outside Top {top_n}"
            else: ok, note = True, (base_note or f"Top {top_n} Bullish ({sec})")
        elif mode == "BEARISH":
            if side != "SELL": note = "Skipped: Market Bearish (BUY)"
            elif at == "INDEX": ok, note = True, (base_note or "Bearish Index")
            elif apply_sec and tr and sec not in tr: note = f"Skipped: {sec} outside Top {top_n}"
            else: ok, note = True, (base_note or f"Top {top_n} Bearish ({sec})")
        else:
            if at == "STOCK" and apply_sec:
                if side == "BUY" and tb and sec not in tb: note = f"Skipped: {sec} outside Top {top_n} Bull"
                elif side == "SELL" and tr and sec not in tr: note = f"Skipped: {sec} outside Top {top_n} Bear"
                else: ok, note = True, (base_note or f"All Mode Top {top_n} ({sec})")
            else: ok, note = True, (base_note or "All Mode")
        s["Telegram_Sent"], s["Alert_Note"] = ("Yes" if ok else "No"), note
        all_t.append(s)
        if ok: tg_e.append(s)
    return all_t, tg_e

# === PURE CSV JOURNAL ===
def load_local_journal():
    if os.path.exists(JOURNAL_FILE):
        try:
            with open(JOURNAL_FILE, "r", encoding="utf-8-sig", newline="") as fp:
                rows = list(csv.DictReader(fp))
            if rows:
                norm = []
                for rr in rows:
                    row = {c: str(_clean_cell(rr.get(c, ""))) for c in JOURNAL_COLUMNS}
                    if not row["Telegram_Sent"]: row["Telegram_Sent"] = "Yes"
                    if not row["Trade_Tag"]: row["Trade_Tag"] = "Paper"
                    if not row["Entry_Status"]: row["Entry_Status"] = "DIRECT"
                    if not row["Breakeven_SL"]: row["Breakeven_SL"] = "No"
                    norm.append(row)
                return pd.DataFrame(norm, columns=JOURNAL_COLUMNS, dtype=object)
        except Exception as e: print(f"Journal load warning: {e}")
    return pd.DataFrame(columns=JOURNAL_COLUMNS, dtype=object)

def append_signals_to_local_journal(signals, tf_label):
    if not signals: return 0
    existing_rows = []
    if os.path.exists(JOURNAL_FILE):
        try:
            with open(JOURNAL_FILE, "r", encoding="utf-8-sig", newline="") as fp:
                for rr in csv.DictReader(fp):
                    row = {c: str(_clean_cell(rr.get(c, ""))) for c in JOURNAL_COLUMNS}
                    if not row["Telegram_Sent"]: row["Telegram_Sent"] = "Yes"
                    if not row["Trade_Tag"]: row["Trade_Tag"] = "Paper"
                    if not row["Entry_Status"]: row["Entry_Status"] = "DIRECT"
                    if not row["Breakeven_SL"]: row["Breakeven_SL"] = "No"
                    existing_rows.append(row)
        except Exception: pass
    ex_idx = {row.get("Signal_ID", "").strip(): idx for idx, row in enumerate(existing_rows) if row.get("Signal_ID", "").strip()}
    now = datetime.now(IST)
    d_str, l_str = now.strftime("%d-%b-%Y"), now.strftime("%d-%b-%Y %I:%M %p")
    new_rows, upd = [], 0
    for s in signals:
        sid = str(s.get("Signal_ID") or f"{tf_label}|{s['Symbol']}|{s['Side']}|{s['Candle_IST']}").strip()
        tg_st = str(_clean_cell(s.get("Telegram_Sent", "No")) or "No")
        if sid in ex_idx and ex_idx[sid] >= 0:
            row, chg = existing_rows[ex_idx[sid]], False
            if row.get("Telegram_Sent", "").strip().upper() != "YES" and tg_st.upper() == "YES":
                row["Telegram_Sent"], chg = "Yes", True
            for col in ("Setup_Score","Setup_Grade","Entry_Status","Entry_Price_5EMA","Entry_Time_IST","SL","TP1","TP2","Breakeven_SL","Max_Move_Pts","Dist_To_TP1_Before_SL","EOD_PnL_Pts","Alert_Note"):
                v = _clean_cell(s.get(col))
                if v != "" and row.get(col, "") != str(v):
                    row[col], chg = str(v), True
            if chg: upd += 1
            continue
        ex_idx[sid] = -1
        new_rows.append({
            "Signal_ID": sid, "Date_IST": d_str, "Candle_Time_IST": str(_clean_cell(s.get("Candle_IST"))), "Logged_At_IST": l_str,
            "Timeframe": tf_label, "Type": str(_clean_cell(s.get("Type"))),
            "Sector": str(_clean_cell(s.get("Sector") or get_stock_sector(s.get("Symbol", ""), s.get("Type", "STOCK")))),
            "Symbol": str(_clean_cell(s.get("Symbol"))), "Side": str(_clean_cell(s.get("Side"))),
            "Setup_Score": str(_clean_cell(s.get("Setup_Score"))), "Setup_Grade": str(_clean_cell(s.get("Setup_Grade"))),
            "Signal_Price": str(_clean_cell(s.get("Signal_Price", s.get("LTP")))),
            "Entry_Status": str(_clean_cell(s.get("Entry_Status") or ("PENDING_5EMA" if tf_label == "5M" else "DIRECT"))),
            "Entry_Price_5EMA": str(_clean_cell(s.get("Entry_Price_5EMA"))), "Entry_Time_IST": str(_clean_cell(s.get("Entry_Time_IST"))),
            "SL": str(_clean_cell(s.get("SL"))), "TP1": str(_clean_cell(s.get("TP1"))), "TP2": str(_clean_cell(s.get("TP2"))),
            "Breakeven_SL": str(_clean_cell(s.get("Breakeven_SL") or "No")),
            "Max_Move_Pts": str(_clean_cell(s.get("Max_Move_Pts"))), "Dist_To_TP1_Before_SL": str(_clean_cell(s.get("Dist_To_TP1_Before_SL"))),
            "EOD_PnL_Pts": str(_clean_cell(s.get("EOD_PnL_Pts"))), "R_Factor": str(_clean_cell(s.get("R_Factor"))),
            "ADX": str(_clean_cell(s.get("ADX"))), "Telegram_Sent": tg_st,
            "Trade_Tag": str(_clean_cell(s.get("Trade_Tag") or "Paper")), "Alert_Note": str(_clean_cell(s.get("Alert_Note")))
        })
    if not new_rows and not upd: return 0
    with open(JOURNAL_FILE, "w", encoding="utf-8", newline="") as fp:
        w = csv.DictWriter(fp, fieldnames=JOURNAL_COLUMNS); w.writeheader(); w.writerows(new_rows + existing_rows)
    return len(new_rows) + upd

# === MARKET HOURS & TECHNICAL INDICATORS ===
def get_only_fno_symbols():
    _, _, u, _ = load_upstox_instrument_maps()
    return u if len(u) >= 150 else sorted(FALLBACK_FNO_STOCKS)

def is_nse_market_open(n, cfg): return n.weekday() < 5 and (cfg.get("nse_open", "09:15") <= n.strftime("%H:%M") <= "15:35")
def is_mcx_market_open(n, cfg): return n.weekday() < 5 and (cfg.get("mcx_open", "09:00") <= n.strftime("%H:%M") <= "23:58")

def extract_ticker_df(bdf, tk):
    if bdf is None or bdf.empty: return pd.DataFrame()
    if isinstance(bdf.columns, pd.MultiIndex):
        if tk in bdf.columns.get_level_values(0): df = bdf[tk].copy()
        elif tk in bdf.columns.get_level_values(1): df = bdf.xs(tk, axis=1, level=1).copy()
        else: return pd.DataFrame()
    else: df = bdf.copy()
    if not all(c in df.columns for c in ["Open", "High", "Low", "Close"]): return pd.DataFrame()
    if "Volume" not in df.columns: df["Volume"] = 0.0
    return df[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Open", "High", "Low", "Close"]).copy()

def normalize_ist(df, nse):
    out = df.copy()
    out.index = out.index.tz_localize("UTC").tz_convert(IST) if out.index.tz is None else out.index.tz_convert(IST)
    out = out[~out.index.duplicated(keep="last")].sort_index()
    return (out.between_time("09:15", "15:29") if nse else out).copy()

def drop_unclosed_bar(df, iv): return df.iloc[:-1].copy() if (len(df) >= 2 and datetime.now(IST) < df.index[-1] + timedelta(minutes=iv)) else df.copy()
def is_candle_fresh(ts, iv, mx): return 0.0 <= ((datetime.now(IST) - (ts + timedelta(minutes=iv))).total_seconds() / 60.0) <= mx
def resample_ohlcv(df, rule, nse): return df.resample(rule, origin="start_day", offset=("15min" if nse else "0min")).agg({"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}).dropna(subset=["Open", "High", "Low", "Close"])
def pine_rma(s, n): return s.ewm(alpha=1.0 / n, adjust=False).mean()
def pine_ema(s, n): return s.ewm(span=n, adjust=False).mean()
def pine_wma(s, n):
    n = max(1, int(round(n)))
    w = np.arange(1, n + 1, dtype=float)
    ws = w.sum()
    return s.rolling(n).apply(lambda x: float(np.dot(x, w) / ws), raw=True)
def pine_hma(s, n=55):
    half = max(1, int(n // 2))
    sq = max(1, int(round(math.sqrt(n))))
    return pine_wma(2.0 * pine_wma(s, half) - pine_wma(s, n), sq)
def compute_rsi(c, n=14):
    d = c.diff()
    return 100.0 - (100.0 / (1.0 + pine_rma(d.clip(lower=0.0), n) / pine_rma((-d).clip(lower=0.0), n).replace(0, np.nan)))
def compute_adx(h, l, tr, n=14):
    up, dn = h.diff(), -l.diff(); trur = pine_rma(tr, n).replace(0, np.nan)
    pl = 100.0 * pine_rma(pd.Series(np.where((up > dn) & (up > 0), up, 0.0), index=h.index), n) / trur
    mn = 100.0 * pine_rma(pd.Series(np.where((dn > up) & (dn > 0), dn, 0.0), index=h.index), n) / trur
    return pine_rma(100.0 * (pl - mn).abs() / (pl + mn).replace(0, 1.0), n)
def compute_vwap(df):
    tp, dt = (df["High"] + df["Low"] + df["Close"]) / 3.0, df.index.date
    return (tp * df["Volume"]).groupby(dt).cumsum() / df["Volume"].groupby(dt).cumsum().replace(0, np.nan)
def compute_prev_day_cpr(df_ist):
    try:
        ld = df_ist.index[-1].date(); pb = df_ist[df_ist.index.date < ld]
        if pb.empty: return None, None
        pd_bars = pb[pb.index.date == pb.index[-1].date()]
        h, l, c = float(pd_bars["High"].max()), float(pd_bars["Low"].min()), float(pd_bars["Close"].iloc[-1])
        p = (h + l + c) / 3.0; bc = (h + l) / 2.0; tc = (p - bc) + p
        return round(p, 2), (round(abs(tc - bc) / p * 100.0, 3) if p > 0 else None)
    except Exception: return None, None

def evaluate_nifty_market_sentiment(tok=None):
    src, df = "Upstox API V3", pd.DataFrame()
    if tok: df = upstox_fetch_combined(UPSTOX_INDEX_KEYS["NIFTY 50"], "minutes", 5, 10, tok)
    if df is None or df.empty:
        src = "Yahoo Finance"
        try: df = extract_ticker_df(yf.download("^NSEI", period="10d", interval="5m", auto_adjust=False, progress=False), "^NSEI")
        except Exception: df = pd.DataFrame()
    if df is None or df.empty or len(df) < 25:
        return {"sentiment": "NEUTRAL", "ltp": 0.0, "ema20": 0.0, "day_open": 0.0, "chg_pct": 0.0, "candle_ist": "N/A", "source": src}
    df = drop_unclosed_bar(normalize_ist(df, True), 5)
    if len(df) < 25: return {"sentiment": "NEUTRAL", "ltp": 0.0, "ema20": 0.0, "day_open": 0.0, "chg_pct": 0.0, "candle_ist": "N/A", "source": src}
    lc, e20 = float(df["Close"].iloc[-1]), float(pine_ema(df["Close"], 20).iloc[-1])
    ld = df.index[-1].date(); tb, pb = df[df.index.date == ld], df[df.index.date < ld]
    do, pc = (float(tb["Open"].iloc[0]) if not tb.empty else lc), (float(pb["Close"].iloc[-1]) if not pb.empty else lc)
    diff_pct = ((lc - e20) / e20 * 100.0) if e20 > 0 else 0.0
    sent = "BULLISH" if diff_pct >= 0.03 else ("BEARISH" if diff_pct <= -0.03 else "NEUTRAL")
    return {"sentiment": sent, "ltp": round(lc, 2), "ema20": round(e20, 2), "day_open": round(do, 2), "chg_pct": round(((lc - pc) / pc * 100.0) if pc else 0.0, 2), "candle_ist": df.index[-1].strftime("%d-%b %I:%M %p"), "source": src}

# === 5M ACTIVE SIGNAL ENGINE (EXACT MONEYFLOW PRO v16 + DYNAMIC TP1 R:R) ===
def evaluate_5m_v14(sym, df_raw, atype="STOCK", enforce_age=True, min_rvol=0.0, is_mcx_asset=False, allowed_side=None, extra_meta=None, tp1_rr=TP1_RR):
    try:
        tp1_r = max(1.0, min(4.0, float(tp1_rr or TP1_RR)))
        tp2_r = max(TP2_RR, round(tp1_r + 1.0, 2))
        is_idx = (atype == "INDEX")
        is_opt = (atype == "OPTION")
        is_nse = (atype in ("INDEX", "STOCK")) or (is_opt and not is_mcx_asset)
        df = drop_unclosed_bar(normalize_ist(df_raw, is_nse), 5)
        min_bars = 45 if is_opt else 120
        if len(df) < min_bars or (enforce_age and not is_candle_fresh(df.index[-1], 5, MAX_SIGNAL_AGE_MINUTES)):
            return None

        vol, rf_now = df["Volume"].fillna(0.0), None
        if not is_idx:
            if vol.tail(25).sum() > 0:
                rf = vol / vol.rolling(RFACTOR_MA_LEN).mean().replace(0, np.nan)
                rv_val = float(rf.iloc[-1])
                if not np.isnan(rv_val):
                    rf_now = rv_val
                if (not DISABLE_RVOL_BLOCK) and min_rvol > 0 and atype in ("STOCK", "COMMODITY"):
                    if rf_now is None or not (rf_now > min_rvol):
                        return None
            elif (not DISABLE_RVOL_BLOCK) and min_rvol > 0 and atype == "STOCK":
                return None

        cpr_piv, cpr_w = compute_prev_day_cpr(df)
        d30 = resample_ohlcv(df, "30min", is_nse)
        if not d30.empty:
            d30["e10_macro"] = pine_ema(d30["Close"], MTF_MACRO_EMA_LEN).shift(1) if len(d30) >= MTF_MACRO_EMA_LEN + 2 else np.nan
            d30["e200"] = pine_ema(d30["Close"], EMA_SLOW_30M_LEN).shift(1) if len(d30) >= EMA_SLOW_30M_LEN + 2 else np.nan
            df = pd.merge_asof(df.sort_index(), d30[["e10_macro", "e200"]].sort_index(), left_index=True, right_index=True, direction="backward")
        else:
            df["e10_macro"] = np.nan
            df["e200"] = np.nan

        pc = df["Close"].shift(1).fillna(df["Close"])
        tr = pd.concat([df["High"] - df["Low"], (df["High"] - pc).abs(), (df["Low"] - pc).abs()], axis=1).max(axis=1)
        atrs = tr.ewm(alpha=1.0 / ATR_PERIOD, min_periods=ATR_PERIOD, adjust=False).mean().to_numpy()
        rsis = compute_rsi(df["Close"], RSI_DIV_LEN).to_numpy()
        adxs = compute_adx(df["High"], df["Low"], tr, 14).to_numpy()
        vwaps = compute_vwap(df).to_numpy()
        ema5s = pine_ema(df["Close"], EMA_SIG_PERIOD).to_numpy()
        e10ms = df["e10_macro"].to_numpy()
        e200s = df["e200"].to_numpy()

        mhull = pine_hma(df["Close"], HULL_LEN)
        hull_up_arr = (mhull > mhull.shift(2)).fillna(False).to_numpy()
        hull_dn_arr = (mhull < mhull.shift(2)).fillna(False).to_numpy()

        vma15 = vol.rolling(VOL_MA_LEN).mean().to_numpy()
        vma20 = vol.rolling(VOL_EXH_MA_LEN).mean().to_numpy()
        obv = (np.sign(df["Close"].diff()).fillna(0.0) * vol).cumsum()
        obvs, obvms = obv.to_numpy(), obv.rolling(OBV_SMA_LEN).mean().to_numpy()

        mt = 0.001 if atype == "COMMODITY" else 0.05
        cr = (df["High"] - df["Low"]).clip(lower=mt)
        bsz_s = (df["Close"] - df["Open"]).abs()
        adelt_s = vol * ((2.0 * (df["Close"] - df["Low"]) - cr) / cr)
        uwick = (df["High"] - np.maximum(df["Open"], df["Close"])).to_numpy()
        lwick = (np.minimum(df["Open"], df["Close"]) - df["Low"]).to_numpy()
        bsz, brat = bsz_s.to_numpy(), (bsz_s / cr).to_numpy()
        adelt, dema = adelt_s.to_numpy(), pine_ema(adelt_s, 5).to_numpy()
        cl, op, hi, lo, vols = df["Close"].to_numpy(), df["Open"].to_numpy(), df["High"].to_numpy(), df["Low"].to_numpy(), vol.to_numpy()
        dates, n = df.index.date, len(df)

        rc, ro, rdir, lb, ub, trend, prc = cl[0], op[0], 0, np.nan, np.nan, 1, cl[0]
        r_top = r_bot = s_top = s_bot = th = tl = plp = plr = php = phr = adh = adl = np.nan
        ent_p = msl = tp1_p = tp2_p = np.nan
        f5 = ts = eb_b = eb_s = wdb = wds = tp1_h = tp2_h = False
        dbb = dsb = -1
        ds = mst = mpyr = 0
        out = None

        for i in range(n):
            ai = atrs[i]
            if not np.isnan(ai):
                bx = max(mt, ai * (RENKO_ATR_MULT / 10.0) * RENKO_SENS)
                if cl[i] >= rc + bx:
                    nb = int(np.floor((cl[i] - rc) / bx))
                    ro, rc, rdir = rc + (nb - 1) * bx, rc + nb * bx, 1
                elif cl[i] <= rc - bx:
                    nb = int(np.floor((rc - cl[i]) / bx))
                    ro, rc, rdir = rc - (nb - 1) * bx, rc - nb * bx, -1

                rm = (ro + rc) / 2.0
                bup, blo = rm + SUPERTREND_MULT * ai, rm - SUPERTREND_MULT * ai
                if np.isnan(lb):
                    lb, ub = blo, bup
                else:
                    lb = max(blo, lb) if prc > lb else blo
                    ub = min(bup, ub) if prc < ub else bup
                if trend == 1 and rc < lb: trend = -1
                elif trend == -1 and rc > ub: trend = 1
            prc = rc

            if i >= PIVOT_BARS * 2:
                pv = i - PIVOT_BARS
                if not np.isnan(atrs[pv]):
                    if hi[pv] == np.max(hi[pv - PIVOT_BARS:pv + PIVOT_BARS + 1]):
                        r_top, r_bot = hi[pv], hi[pv] - atrs[pv] * SR_ZONE_WIDTH
                    if lo[pv] == np.min(lo[pv - PIVOT_BARS:pv + PIVOT_BARS + 1]):
                        s_bot, s_top = lo[pv], lo[pv] + atrs[pv] * SR_ZONE_WIDTH

            if i == 0 or dates[i] != dates[i - 1]:
                ds = i
                f5 = ts = eb_b = eb_s = wdb = wds = False
                th = tl = adh = adl = np.nan
            else:
                if not f5: f5 = True
                elif not ts and cl[i - 1] < op[i - 1]:
                    ts, th, tl = True, hi[i - 1], lo[i - 1]

            b_eb = ts and not np.isnan(th) and cl[i] > th and not eb_b
            s_eb = ts and not np.isnan(tl) and cl[i] < tl and not eb_s
            if b_eb: eb_b = True
            if s_eb: eb_s = True

            if i >= RSI_PIV_LEFT + RSI_PIV_RIGHT:
                rp = i - RSI_PIV_RIGHT
                if lo[rp] == np.min(lo[rp - RSI_PIV_LEFT:rp + RSI_PIV_RIGHT + 1]):
                    if not np.isnan(plp) and lo[rp] < plp and rsis[rp] > plr and rp > ds:
                        wdb, adh, dbb = True, hi[rp], i
                    plp, plr = lo[rp], rsis[rp]
                if hi[rp] == np.max(hi[rp - RSI_PIV_LEFT:rp + RSI_PIV_RIGHT + 1]):
                    if not np.isnan(php) and hi[rp] > php and rsis[rp] < phr and rp > ds:
                        wds, adl, dsb = True, lo[rp], i
                    php, phr = hi[rp], rsis[rp]

            if wdb and i - dbb > DIV_WAIT_BARS: wdb = False
            if wds and i - dsb > DIV_WAIT_BARS: wds = False

            dbk = wdb and not np.isnan(adh) and cl[i] > adh
            dsk = wds and not np.isnan(adl) and cl[i] < adl
            if dbk: wdb = False
            if dsk: wds = False

            hv = (not is_idx) and (not np.isnan(vma20[i])) and vma20[i] > 0
            aok = (not np.isnan(adxs[i])) and adxs[i] >= ADX_THRESHOLD
            htf_b = (not USE_MTF_MACRO) or np.isnan(e10ms[i]) or cl[i] > e10ms[i]
            htf_s = (not USE_MTF_MACRO) or np.isnan(e10ms[i]) or cl[i] < e10ms[i]
            vb = (not hv) or np.isnan(vwaps[i]) or cl[i] > vwaps[i]
            vs = (not hv) or np.isnan(vwaps[i]) or cl[i] < vwaps[i]
            hb_adv = np.isnan(e200s[i]) or cl[i] > e200s[i]
            hs_adv = np.isnan(e200s[i]) or cl[i] < e200s[i]
            vo_adv = (not hv) or ((not np.isnan(vma15[i])) and vols[i] > vma15[i])
            ob = (not hv) or ((not np.isnan(obvms[i])) and obvs[i] > obvms[i])
            os_ = (not hv) or ((not np.isnan(obvms[i])) and obvs[i] < obvms[i])

            sb = ai * SR_BUFFER_MULT if not np.isnan(ai) else 0.0
            nr = (not np.isnan(ai)) and (not np.isnan(r_top)) and cl[i] >= r_bot - sb and cl[i] <= r_top
            ns = (not np.isnan(ai)) and (not np.isnan(s_top)) and cl[i] <= s_top + sb and cl[i] >= s_bot
            bt = uwick[i] > bsz[i] * 1.4 or (not np.isnan(r_top) and hi[i] > r_top and cl[i] < r_top) or (brat[i] < MIN_BODY_RATIO and cl[i] <= op[i])
            brt = lwick[i] > bsz[i] * 1.4 or (not np.isnan(s_bot) and lo[i] < s_bot and cl[i] > s_bot) or (brat[i] < MIN_BODY_RATIO and cl[i] >= op[i])
            db = (not hv) or (adelt[i] > 0 and dema[i] > 0)
            ds_ = (not hv) or (adelt[i] < 0 and dema[i] < 0)
            xb = hv and vols[i] > vma20[i] * EXH_MULTIPLIER and (rsis[i] > EXH_RSI_HIGH or uwick[i] > bsz[i] or adelt[i] < 0)
            xs = hv and vols[i] > vma20[i] * EXH_MULTIPLIER and (rsis[i] < EXH_RSI_LOW or lwick[i] > bsz[i] or adelt[i] > 0)

            fire_div_b = dbk and vb and vo_adv and hb_adv and ob
            fire_div_s = dsk and vs and vo_adv and hs_adv and os_

            core_b = (trend == 1 and cl[i] > ema5s[i] and rdir == 1) or fire_div_b or (b_eb and hull_up_arr[i])
            core_s = (trend == -1 and cl[i] < ema5s[i] and rdir == -1) or fire_div_s or (s_eb and hull_dn_arr[i])

            mb = core_b and aok and not nr and vb and htf_b and ob and not bt and db and not xb
            ms = core_s and aok and not ns and vs and htf_s and os_ and not brt and ds_ and not xs

            pyr_b_trig = (i > 0) and (cl[i] > ema5s[i]) and (cl[i - 1] <= ema5s[i - 1])
            pyr_s_trig = (i > 0) and (cl[i] < ema5s[i]) and (cl[i - 1] >= ema5s[i - 1])
            pyr_b = (mst == 1) and (rdir == 1) and pyr_b_trig and (mpyr < MAX_PYRAMID) and aok and not nr and vb and htf_b and not bt and db and not xb and not mb
            pyr_s = (mst == -1) and (rdir == -1) and pyr_s_trig and (mpyr < MAX_PYRAMID) and aok and not ns and vs and htf_s and not brt and ds_ and not xs and not ms

            pst = mst
            if not np.isnan(ai):
                if mb and mst != 1:
                    mst, ent_p, mpyr, tp1_h, tp2_h = 1, cl[i], 0, False, False
                    rk = TSL_ATR_MULT * ai
                    msl, tp1_p, tp2_p = cl[i] - rk, cl[i] + tp1_r * rk, cl[i] + tp2_r * rk
                elif ms and mst != -1:
                    mst, ent_p, mpyr, tp1_h, tp2_h = -1, cl[i], 0, False, False
                    rk = TSL_ATR_MULT * ai
                    msl, tp1_p, tp2_p = cl[i] + rk, cl[i] - tp1_r * rk, cl[i] - tp2_r * rk
                elif pyr_b:
                    mpyr += 1
                    new_sl = cl[i] - TSL_ATR_MULT * ai
                    msl = new_sl if np.isnan(msl) else max(msl, new_sl)
                elif pyr_s:
                    mpyr += 1
                    new_sl = cl[i] + TSL_ATR_MULT * ai
                    msl = new_sl if np.isnan(msl) else min(msl, new_sl)

                if mst == 1:
                    if not tp1_h and not np.isnan(tp1_p) and hi[i] >= tp1_p:
                        tp1_h = True
                        msl = ent_p if np.isnan(msl) else max(msl, ent_p)
                    if tp1_h and not tp2_h and not np.isnan(tp2_p) and hi[i] >= tp2_p:
                        tp2_h = True
                        msl = tp1_p if np.isnan(msl) else max(msl, tp1_p)
                    trl = cl[i] - TSL_ATR_MULT * ai
                    dyn = max(lb, trl) if not np.isnan(lb) else trl
                    msl = dyn if np.isnan(msl) else max(msl, dyn)
                    if cl[i] < msl:
                        mst, msl, ent_p, tp1_p, tp2_p = 0, np.nan, np.nan, np.nan, np.nan
                elif mst == -1:
                    if not tp1_h and not np.isnan(tp1_p) and lo[i] <= tp1_p:
                        tp1_h = True
                        msl = ent_p if np.isnan(msl) else min(msl, ent_p)
                    if tp1_h and not tp2_h and not np.isnan(tp2_p) and lo[i] <= tp2_p:
                        tp2_h = True
                        msl = tp1_p if np.isnan(msl) else min(msl, tp1_p)
                    trl = cl[i] + TSL_ATR_MULT * ai
                    dyn = min(ub, trl) if not np.isnan(ub) else trl
                    msl = dyn if np.isnan(msl) else min(msl, dyn)
                    if cl[i] > msl:
                        mst, msl, ent_p, tp1_p, tp2_p = 0, np.nan, np.nan, np.nan, np.nan

            is_master_buy  = (mb and mst == 1 and pst != 1)
            is_master_sell = (ms and mst == -1 and pst != -1)
            is_pyr_buy     = SEND_PYRAMID_SIGNALS and pyr_b
            is_pyr_sell    = SEND_PYRAMID_SIGNALS and pyr_s

            if i == n - 1 and not np.isnan(ai) and (is_master_buy or is_master_sell or is_pyr_buy or is_pyr_sell):
                is_pyr = not (is_master_buy or is_master_sell)
                side = "BUY" if (is_master_buy or is_pyr_buy) else "SELL"
                if allowed_side and side != allowed_side:
                    return None
                dec = 3 if (atype == "COMMODITY" and cl[i] < 15) else 2
                risk = TSL_ATR_MULT * ai
                sl_v  = (msl if (is_pyr and not np.isnan(msl)) else (cl[i] - risk if side == "BUY" else cl[i] + risk))
                tp1_v = (tp1_p if (is_pyr and not np.isnan(tp1_p)) else (cl[i] + tp1_r * risk if side == "BUY" else cl[i] - tp1_r * risk))
                tp2_v = (tp2_p if (is_pyr and not np.isnan(tp2_p)) else (cl[i] + tp2_r * risk if side == "BUY" else cl[i] - tp2_r * risk))
                if side == "BUY":
                    sl_v = max(0.05, float(sl_v))
                else:
                    tp1_v = max(0.05, float(tp1_v))
                    tp2_v = max(0.05, float(tp2_v))
                vw = vwaps[i]
                vd = round(((cl[i] - vw) / vw * 100.0) if side == "BUY" else ((vw - cl[i]) / vw * 100.0), 2) if (not np.isnan(vw) and vw > 0) else None
                pyr_tag = f" (+{side})" if is_pyr else ""
                out = {
                    "Type": atype, "Sector": get_stock_sector(sym, atype), "Symbol": sym, "Side": side,
                    "Candle_IST": df.index[i].strftime("%d-%b %H:%M"),
                    "Timestamp_IST": df.index[i].strftime("%d-%b %I:%M %p IST"),
                    "Created_TS": int(time.time() * 1000),
                    "LTP": round(float(cl[i]), dec), "Signal_Price": round(float(cl[i]), dec),
                    "R_Factor": None if rf_now is None else round(rf_now, 2),
                    "ADX": round(float(adxs[i]), 1), "CPR_Pivot": cpr_piv, "CPR_Width_Pct": cpr_w, "VWAP_Dist_Pct": vd,
                    "SL": round(float(sl_v), dec), "TP1": round(float(tp1_v), dec), "TP2": round(float(tp2_v), dec),
                    "Source": f"Scanner 5M{pyr_tag}",
                    "Alert_Note": f"Pyramid Add-on (+{side})" if is_pyr else ""
                }
                if extra_meta:
                    em = dict(extra_meta)
                    if is_pyr:
                        if em.get("Source"): em["Source"] = f"{em['Source']}{pyr_tag}"
                        if em.get("Alert_Note"): em["Alert_Note"] = f"{em['Alert_Note']} • Pyramid (+{side})"
                    out.update(em)
        return out
    except Exception:
        return None

# === 1H SWING SIGNAL ENGINE ===
def evaluate_1h_crossover(sym, df_raw, atype="STOCK", enforce_age=True, tp1_rr=TP1_RR):
    try:
        tp1_r = max(1.0, min(4.0, float(tp1_rr or TP1_RR)))
        tp2_r = max(TP2_RR, round(tp1_r + 1.0, 2))
        is_nse = atype in ("INDEX", "STOCK"); dfb = normalize_ist(df_raw, is_nse)
        d30, d1h = drop_unclosed_bar(resample_ohlcv(dfb, "30min", is_nse), 30), drop_unclosed_bar(resample_ohlcv(dfb, "60min", is_nse), 60)
        if len(d30) < EMA_SLOW_30M_LEN + 5 or len(d1h) < 50 or (enforce_age and not is_candle_fresh(d1h.index[-1], 60, MAX_SIGNAL_AGE_MINUTES)): return None
        d30["e200"], d1h["e30"] = pine_ema(d30["Close"], EMA_SLOW_30M_LEN), pine_ema(d1h["Close"], EMA_FAST_60M_LEN)
        d1h = pd.merge_asof(d1h.sort_index(), d30[["e200"]].sort_index(), left_index=True, right_index=True, direction="backward")
        c, f, s = float(d1h["Close"].iloc[-1]), float(d1h["e30"].iloc[-1]), float(d1h["e200"].iloc[-1])
        if np.isnan(f) or np.isnan(s): return None
        bull = bear = False
        for k in range(CROSS_LOOKBACK_1H):
            p = -1 - k
            if abs(p - 1) <= len(d1h):
                fc, sc, fp, sp = float(d1h["e30"].iloc[p]), float(d1h["e200"].iloc[p]), float(d1h["e30"].iloc[p-1]), float(d1h["e200"].iloc[p-1])
                if c > s and fp <= sp and fc > sc and f > s: bull = True; break
                if c < s and fp >= sp and fc < sc and f < s: bear = True; break
        if not (bull or bear): return None
        pc = d1h["Close"].shift(1).fillna(d1h["Close"])
        tr = pd.concat([d1h["High"] - d1h["Low"], (d1h["High"] - pc).abs(), (d1h["Low"] - pc).abs()], axis=1).max(axis=1)
        an, adx, se = float(pine_rma(tr, ATR_PERIOD).iloc[-1]), float(compute_adx(d1h["High"], d1h["Low"], tr, 14).iloc[-1]), float(pine_ema(d1h["Close"], EMA_SIG_PERIOD).iloc[-1])
        mt = 0.001 if atype == "COMMODITY" else 0.05
        br = float(((d1h["Close"] - d1h["Open"]).abs() / (d1h["High"] - d1h["Low"]).clip(lower=mt)).iloc[-1])
        if np.isnan(adx) or adx < ADX_THRESHOLD or br < MIN_1H_BODY_RATIO: return None
        dec, risk, o = (3 if (atype == "COMMODITY" and c < 15) else 2), TSL_ATR_MULT * an, float(d1h["Open"].iloc[-1])
        cpr_piv, cpr_w = compute_prev_day_cpr(dfb)
        if (bull and c > o and c > se) or (bear and c < o and c < se):
            side = "BUY" if bull else "SELL"
            return {
                "Type": atype, "Sector": get_stock_sector(sym, atype), "Symbol": sym, "Side": side,
                "Candle_IST": d1h.index[-1].strftime("%d-%b %H:%M"),
                "Timestamp_IST": d1h.index[-1].strftime("%d-%b %I:%M %p IST"),
                "LTP": round(c, dec), "EMA30_60m": round(f, dec), "EMA200_30m": round(s, dec),
                "ADX": round(adx, 1), "CPR_Pivot": cpr_piv, "CPR_Width_Pct": cpr_w,
                "SL": round(c - risk if bull else c + risk, dec),
                "TP1": round(c + tp1_r * risk if bull else c - tp1_r * risk, dec),
                "TP2": round(c + tp2_r * risk if bull else c - tp2_r * risk, dec)
            }
        return None
    except Exception: return None

def _scan_one_up5(sym, ik, at, tok, e_age, min_rvol, tp1_rr):
    di = upstox_fetch_intraday(ik, "minutes", 5, tok)
    if (not DISABLE_RVOL_BLOCK) and min_rvol > 0 and at == "STOCK" and di is not None and not di.empty:
        dc = drop_unclosed_bar(normalize_ist(di, True), 5)
        if len(dc) >= RFACTOR_MA_LEN + 2:
            v = dc["Volume"].fillna(0.0); vm = v.rolling(RFACTOR_MA_LEN).mean().iloc[-1]
            if pd.notna(vm) and vm > 0 and not (float(v.iloc[-1] / vm) > min_rvol): return None
    parts = [d for d in (upstox_fetch_hist(ik, "minutes", 5, 28, tok), di) if d is not None and not d.empty]
    if not parts: return None
    df = pd.concat(parts).sort_index()
    return evaluate_5m_v14(sym, df[~df.index.duplicated(keep="last")].copy(), at, e_age, min_rvol, is_mcx_asset=(at == "COMMODITY"), tp1_rr=tp1_rr)

def _scan_one_option5(opt, tok, e_age, min_rvol, tp1_rr):
    df = upstox_fetch_combined(opt["ikey"], "minutes", 5, 10, tok)
    if df is None or df.empty: return None
    mon, side = opt["moneyness"], opt["allowed_side"]
    meta = {
        "Sector": f"{opt['underlying']} ({mon})", "Source": f"Option {mon} {side}",
        "Instrument_Key": opt["ikey"], "Option_Moneyness": mon, "Option_Type": opt["opt_type"],
        "Option_Category": opt["category"], "Underlying": opt["underlying"], "Expiry": opt["expiry"],
        "Alert_Note": f"{mon} {side} Option ({opt['expiry']})"
    }
    return evaluate_5m_v14(
        opt["symbol"], df, atype="OPTION", enforce_age=e_age, min_rvol=min_rvol,
        is_mcx_asset=opt["is_mcx"], allowed_side=side, extra_meta=meta, tp1_rr=tp1_rr
    )

def _scan_one_up1h(sym, ik, at, tok, e_age, tp1_rr):
    df = upstox_fetch_combined(ik, "minutes", 30, 65, tok)
    return None if (df is None or df.empty) else evaluate_1h_crossover(sym, df, at, e_age, tp1_rr=tp1_rr)

def scan_5m_engine(fno, rnse, rcomm, e_age, tok=None, min_rvol=0.0, opt_targets=None, tp1_rr=TP1_RR):
    res, src = [], ("Upstox API V3" if tok else "Yahoo Finance")
    opt_ikey_map = {}
    if tok:
        neq, mcx, _, _ = load_upstox_instrument_maps()
        jobs = ([(n, ik, "COMMODITY") for n, ik in mcx.items()] if rcomm else []) + (([(n, ik, "INDEX") for n, ik in UPSTOX_INDEX_KEYS.items()] + [(s, neq[s], "STOCK") for s in fno if s in neq]) if rnse else [])

        liquid_opts = []
        if opt_targets:
            oq = upstox_batch_quotes([o["ikey"] for o in opt_targets], tok)
            for o in opt_targets:
                opt_ikey_map[o["symbol"]] = o["ikey"]
                q = oq.get(o["ikey"]) or {}
                if float(q.get("last_price") or 0.0) > 0 and float(q.get("volume") or 0.0) > 0:
                    liquid_opts.append(o)

        with ThreadPoolExecutor(max_workers=8) as ex:
            futs = [ex.submit(_scan_one_up5, s, ik, at, tok, e_age, min_rvol, tp1_rr) for s, ik, at in jobs]
            futs += [ex.submit(_scan_one_option5, o, tok, e_age, min_rvol, tp1_rr) for o in liquid_opts]
            for f in as_completed(futs):
                try:
                    r = f.result()
                    if r: res.append(r)
                except Exception as err: print(f"5M worker error: {err}")
        return res, src, opt_ikey_map

    if rcomm:
        try:
            cd = yf.download(list(COMMODITY_FUTURES_YF.values()), period="30d", interval="5m", group_by="ticker", auto_adjust=False, threads=True, progress=False)
            for n, tk in COMMODITY_FUTURES_YF.items():
                r = evaluate_5m_v14(n, extract_ticker_df(cd, tk), "COMMODITY", e_age, min_rvol, is_mcx_asset=True, tp1_rr=tp1_rr)
                if r: res.append(r)
        except Exception: pass
    if rnse:
        try:
            idd = yf.download(list(MAJOR_INDICES.values()), period="30d", interval="5m", group_by="ticker", auto_adjust=False, threads=True, progress=False)
            for n, tk in MAJOR_INDICES.items():
                r = evaluate_5m_v14(n, extract_ticker_df(idd, tk), "INDEX", e_age, min_rvol, tp1_rr=tp1_rr)
                if r: res.append(r)
        except Exception: pass
        for i in range(0, len(fno), BATCH_SIZE):
            b = fno[i:i+BATCH_SIZE]
            try:
                bd = yf.download([f"{s}.NS" for s in b], period="30d", interval="5m", group_by="ticker", auto_adjust=False, threads=True, progress=False)
                for s in b:
                    r = evaluate_5m_v14(s, extract_ticker_df(bd, f"{s}.NS"), "STOCK", e_age, min_rvol, tp1_rr=tp1_rr)
                    if r: res.append(r)
            except Exception: pass
    return res, src, opt_ikey_map

def scan_1h_engine(fno, rnse, rcomm, e_age, tok=None, tp1_rr=TP1_RR):
    res, src = [], ("Upstox API V3" if tok else "Yahoo Finance")
    if tok:
        neq, mcx, _, _ = load_upstox_instrument_maps()
        jobs = ([(n, ik, "COMMODITY") for n, ik in mcx.items()] if rcomm else []) + (([(n, ik, "INDEX") for n, ik in UPSTOX_INDEX_KEYS.items()] + [(s, neq[s], "STOCK") for s in fno if s in neq]) if rnse else [])
        with ThreadPoolExecutor(max_workers=8) as ex:
            for f in as_completed([ex.submit(_scan_one_up1h, s, ik, at, tok, e_age, tp1_rr) for s, ik, at in jobs]):
                try:
                    r = f.result()
                    if r: res.append(r)
                except Exception as err: print(f"1H worker error: {err}")
        return res, src
    if rnse:
        for i in range(0, len(fno), BATCH_SIZE):
            b = fno[i:i+BATCH_SIZE]
            try:
                bd = yf.download([f"{s}.NS" for s in b], period="60d", interval="15m", group_by="ticker", auto_adjust=False, threads=True, progress=False)
                for s in b:
                    r = evaluate_1h_crossover(s, extract_ticker_df(bd, f"{s}.NS"), "STOCK", e_age, tp1_rr=tp1_rr)
                    if r: res.append(r)
            except Exception: pass
    return res, src

# === 5 EMA ENTRY, DYNAMIC EARLY BREAKEVEN TSL & EOD ===
def _cur_sym(sym, at):
    return "" if at == "INDEX" else ("₹" if ("(MCX)" in sym or at in ("STOCK", "OPTION")) else "$")

def send_telegram_text(txt):
    print(txt)
    if not TELEGRAM_BOT_TOKEN or "YOUR_TELEGRAM" in TELEGRAM_BOT_TOKEN: return
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    for i in range(0, len(txt), 3800):
        chunk = txt[i:i+3800]
        try:
            r = requests.post(url, json={"chat_id": TELEGRAM_CHAT_ID, "text": chunk, "parse_mode": "Markdown"}, timeout=15)
            if r.status_code == 400: requests.post(url, json={"chat_id": TELEGRAM_CHAT_ID, "text": chunk}, timeout=15)
        except Exception as e: print(f"Telegram send error: {e}")
        time.sleep(0.25)

def _check_one_5ema(it, neq, mcx, tok, now_ist, tp1_rr=TP1_RR, early_be_rr=0.0):
    status_now = it.get("Entry_Status", "PENDING_5EMA")
    if status_now in ("EXPIRED", "SL HIT", "TP 2 HIT", "BE EXIT", "EOD CLOSED"): return None
    sym, at = it.get("Symbol", ""), it.get("Type", "STOCK")
    if not sym: return None
    try: sig_price = float(_clean_cell(it.get("Signal_Price") if it.get("Signal_Price") not in (None, "") else it.get("LTP")))
    except Exception: return None
    dec = 3 if (at == "COMMODITY" and sig_price < 15) else 2
    tp1_r = max(1.0, min(4.0, float(tp1_rr or TP1_RR)))
    tp2_r = max(TP2_RR, round(tp1_r + 1.0, 2))
    ebe_r = max(0.0, float(early_be_rr or 0.0))

    is_mcx_item = (at == "COMMODITY") or ("(MCX)" in sym.upper()) or (it.get("Option_Category") == "MCX")
    df = pd.DataFrame()
    if tok:
        ik = it.get("Instrument_Key") or (UPSTOX_INDEX_KEYS.get(sym) if at == "INDEX" else (mcx.get(sym) if at == "COMMODITY" else neq.get(sym)))
        if ik: df = upstox_fetch_combined(ik, "minutes", 5, 3, tok)
    if (df is None or df.empty) and at != "OPTION":
        tk = MAJOR_INDICES.get(sym) if at == "INDEX" else (COMMODITY_FUTURES_YF.get(sym) if at == "COMMODITY" else f"{sym}.NS")
        if tk:
            try: df = extract_ticker_df(yf.download(tk, period="3d", interval="5m", auto_adjust=False, progress=False), tk)
            except Exception: df = pd.DataFrame()
    if df is None or df.empty or len(df) < 10: return None
    df = normalize_ist(df, not is_mcx_item); df["ema5"] = pine_ema(df["Close"], 5)
    lb = df.iloc[-1]; bar_tag = df.index[-1].strftime("%d-%b %H:%M")
    hi, lo, cl, ema5 = float(lb["High"]), float(lb["Low"]), float(lb["Close"]), float(lb["ema5"])
    hhmm = now_ist.strftime("%H:%M")
    is_eod = now_ist.weekday() < 5 and ((not is_mcx_item and hhmm >= "15:20") or (is_mcx_item and hhmm >= "23:40"))

    if status_now == "PENDING_5EMA":
        if is_eod: it["Entry_Status"], it["Alert_Note"] = "EXPIRED", "EOD before 5 EMA touch"; return None
        if bar_tag == it.get("Candle_IST", ""): return None
        if bar_tag != it.get("Last_Checked_Bar", ""):
            it["Last_Checked_Bar"] = bar_tag; it["Candles_Checked"] = int(it.get("Candles_Checked") or 0) + 1
        if (lo <= ema5) if it.get("Side") == "BUY" else (hi >= ema5):
            ep = round(ema5, dec)
            rr, sr = _clean_cell(it.get("Risk")), _clean_cell(it.get("SL"))
            risk = float(rr) if rr != "" else (abs(sig_price - float(sr)) if sr != "" else 0.0)
            if risk <= 0: return None
            if it.get("Side") == "BUY": sl, t1, t2 = round(max(0.05, ep - risk), dec), round(ep + tp1_r * risk, dec), round(ep + tp2_r * risk, dec)
            else: sl, t1, t2 = round(ep + risk, dec), round(max(0.05, ep - tp1_r * risk), dec), round(max(0.05, ep - tp2_r * risk), dec)
            it.update({"Entry_Status": "ENTERED", "Entry_Price_5EMA": ep, "Entry_Time_IST": now_ist.strftime("%d-%b %I:%M %p"), "SL": sl, "TP1": t1, "TP2": t2, "Breakeven_SL": "No", "Peak_Fav_Price": ep, "Max_Move_Pts": 0.0, "Telegram_Sent": "Yes", "Alert_Note": f"5 EMA Entry ({it['Candles_Checked']}/5 bar)"})
            return ("ENTERED", it)
        elif int(it.get("Candles_Checked") or 0) >= 5:
            it["Entry_Status"], it["Alert_Note"] = "EXPIRED", "5 EMA not touched in 5 bars"
        return None

    elif status_now in ("ENTERED", "TP 1 HIT"):
        ep_raw = _clean_cell(it.get("Entry_Price_5EMA"))
        if ep_raw == "": return None
        ep = float(ep_raw); pk_raw = _clean_cell(it.get("Peak_Fav_Price")); pk = float(pk_raw) if pk_raw != "" else ep
        sl_f, tp1_f, tp2_f = float(it["SL"]), float(it["TP1"]), float(it["TP2"])
        risk_f = _fnum(it.get("Risk")) or abs(ep - sl_f)
        if it.get("Side") == "BUY":
            pk = max(pk, hi); it["Peak_Fav_Price"], it["Max_Move_Pts"] = round(pk, dec), round(max(0.0, pk - ep), dec)
            # Dynamic Early Breakeven (optional, controlled from Admin Panel)
            if ebe_r > 0 and risk_f > 0 and it.get("Breakeven_SL") != "Yes" and hi >= ep + ebe_r * risk_f:
                sl_f = round(ep, dec)
                it["SL"], it["Breakeven_SL"], it["Alert_Note"] = sl_f, "Yes", f"Early BE ({ebe_r}R) • SL moved to Cost"
            if hi >= tp2_f: it["Entry_Status"], it["EOD_PnL_Pts"] = "TP 2 HIT", round(tp2_f - ep, dec); return ("TP 2 HIT", it)
            elif status_now == "ENTERED" and hi >= tp1_f: it["Entry_Status"], it["SL"], it["Breakeven_SL"], it["Alert_Note"] = "TP 1 HIT", round(ep, dec), "Yes", "TP1 Hit • SL moved to Cost"; return ("TP 1 HIT", it)
            elif lo <= sl_f:
                if status_now == "TP 1 HIT" or it.get("Breakeven_SL") == "Yes":
                    it["Entry_Status"], it["EOD_PnL_Pts"], it["Alert_Note"] = "BE EXIT", 0.0, "Closed at Breakeven"; return ("BE EXIT", it)
                it["Entry_Status"], it["Dist_To_TP1_Before_SL"], it["EOD_PnL_Pts"] = "SL HIT", round(max(0.0, tp1_f - pk), dec), round(sl_f - ep, dec); return ("SL HIT", it)
        else:
            pk = min(pk, lo); it["Peak_Fav_Price"], it["Max_Move_Pts"] = round(pk, dec), round(max(0.0, ep - pk), dec)
            if ebe_r > 0 and risk_f > 0 and it.get("Breakeven_SL") != "Yes" and lo <= ep - ebe_r * risk_f:
                sl_f = round(ep, dec)
                it["SL"], it["Breakeven_SL"], it["Alert_Note"] = sl_f, "Yes", f"Early BE ({ebe_r}R) • SL moved to Cost"
            if lo <= tp2_f: it["Entry_Status"], it["EOD_PnL_Pts"] = "TP 2 HIT", round(ep - tp2_f, dec); return ("TP 2 HIT", it)
            elif status_now == "ENTERED" and lo <= tp1_f: it["Entry_Status"], it["SL"], it["Breakeven_SL"], it["Alert_Note"] = "TP 1 HIT", round(ep, dec), "Yes", "TP1 Hit • SL moved to Cost"; return ("TP 1 HIT", it)
            elif hi >= sl_f:
                if status_now == "TP 1 HIT" or it.get("Breakeven_SL") == "Yes":
                    it["Entry_Status"], it["EOD_PnL_Pts"], it["Alert_Note"] = "BE EXIT", 0.0, "Closed at Breakeven"; return ("BE EXIT", it)
                it["Entry_Status"], it["Dist_To_TP1_Before_SL"], it["EOD_PnL_Pts"] = "SL HIT", round(max(0.0, pk - tp1_f), dec), round(ep - sl_f, dec); return ("SL HIT", it)
        if is_eod:
            it["Entry_Status"], it["EOD_PnL_Pts"], it["Alert_Note"] = "EOD CLOSED", round((cl - ep) if it.get("Side") == "BUY" else (ep - cl), dec), f"Auto EOD Close @ {round(cl, dec)}"
            return ("EOD CLOSED", it)
    return None

def process_5ema_entries_and_tracking(new_sigs, tok, now_str, sent_label, active_top_sec, cfg, brain):
    raw_items = _read_json(PENDING_5EMA_FILE, [])
    items = raw_items if isinstance(raw_items, list) else []
    now_ist = datetime.now(IST); today_tag = now_ist.strftime("%d-%b")
    items = [x for x in items if isinstance(x, dict) and str(x.get("Candle_IST", "")).startswith(today_tag)]
    ex_ids = {x.get("Signal_ID") for x in items}
    new_headsup = []
    for s in new_sigs:
        sid = f"5M|{s['Symbol']}|{s['Side']}|{s['Candle_IST']}"
        if sid in ex_ids: continue
        ex_ids.add(sid)
        rec = {
            "Signal_ID": sid, "Symbol": s["Symbol"], "Type": s["Type"], "Sector": s.get("Sector", ""), "Side": s["Side"],
            "Candle_IST": s["Candle_IST"], "Timestamp_IST": s.get("Timestamp_IST", now_ist_short()),
            "Created_TS": s.get("Created_TS", int(time.time() * 1000)),
            "LTP": float(s["LTP"]), "Signal_Price": float(s["LTP"]), "Risk": round(abs(float(s["LTP"]) - float(s["SL"])), 3),
            "Setup_Score": s.get("Setup_Score", 0), "Setup_Grade": s.get("Setup_Grade", "B"),
            "Entry_Status": "PENDING_5EMA", "Entry_Price_5EMA": None, "Entry_Time_IST": "",
            "Candles_Checked": 0, "Last_Checked_Bar": s["Candle_IST"],
            "SL": float(s["SL"]), "TP1": float(s["TP1"]), "TP2": float(s["TP2"]),
            "Breakeven_SL": "No", "Peak_Fav_Price": None, "Max_Move_Pts": 0.0,
            "Dist_To_TP1_Before_SL": None, "EOD_PnL_Pts": None,
            "R_Factor": s.get("R_Factor"), "ADX": s.get("ADX"),
            "Telegram_Sent": "No", "Source": s.get("Source", "Scanner 5M"),
            "Instrument_Key": s.get("Instrument_Key", ""),
            "Option_Moneyness": s.get("Option_Moneyness", ""),
            "Option_Type": s.get("Option_Type", ""),
            "Option_Category": s.get("Option_Category", ""),
            "Alert_Note": s.get("Alert_Note", "Waiting 5 EMA touch"),
            "AI_Win_Prob": s.get("AI_Win_Prob"),
            "AI_Risk_Note": s.get("AI_Risk_Note", ""),
            "AI_Stealth_Block": bool(s.get("AI_Stealth_Block", False)),
            "AI_Engine": s.get("AI_Engine", "")
        }
        items.append(rec)
        if cfg["send_headsup_alerts"] and s.get("Telegram_Sent") == "Yes" and not is_stealth_blocked(rec, cfg):
            new_headsup.append(rec)

    for it in items:
        score_signal_with_ai(it, brain, cfg)

    if not items: _write_json(PENDING_5EMA_FILE, [], indent=2); return []
    neq, mcx, _, _ = load_upstox_instrument_maps()
    events = []
    tp1_rr_val = float(cfg.get("tp1_rr", TP1_RR))
    ebe_rr_val = float(cfg.get("early_be_rr", 0.0))
    with ThreadPoolExecutor(max_workers=8) as ex:
        for f in as_completed([ex.submit(_check_one_5ema, it, neq, mcx, tok, now_ist, tp1_rr_val, ebe_rr_val) for it in items]):
            try:
                r = f.result()
                if r: events.append(r)
            except Exception as err: print(f"5EMA check error: {err}")
    _write_json(PENDING_5EMA_FILE, items, indent=2)
    append_signals_to_local_journal(items, "5M")

    if new_headsup:
        hl = ["👀 *MoneyFlow Active Signal Heads-Up (Wait 5 EMA)*", f"🕒 {now_str}", "━━━━━━━━━━━━━━━━━━━━"]
        for x in new_headsup:
            c = _cur_sym(x["Symbol"], x["Type"])
            tag_ext = f" ({x['Option_Moneyness']} {x['Side']})" if x.get("Type") == "OPTION" and x.get("Option_Moneyness") else ""
            hl.append(f"{'🟢' if x['Side']=='BUY' else '🔴'} *{x['Symbol']}*{tag_ext} [`{x.get('Setup_Grade','-')} {x.get('Setup_Score','')}`] — *{x['Side']}* @ `{c}{x.get('Signal_Price','')}` | RVOL: `{x.get('R_Factor') or 'N/A'}`")
        send_telegram_text("\n".join(hl))

    entered = [x for ev, x in events if ev == "ENTERED" and not is_stealth_blocked(x, cfg)]
    updates = [(ev, x) for ev, x in events if ev != "ENTERED" and not is_stealth_blocked(x, cfg)]
    if entered:
        top_txt = ", ".join(active_top_sec) if active_top_sec else "All"
        lines = ["🎯 *MoneyFlow Active Signal — 5 EMA Entry Confirmed*", f"🕒 {now_str}", f"🧭 Mode: `{sent_label}` | Top: `{top_txt}`", "━━━━━━━━━━━━━━━━━━━━"]
        for x in entered:
            c = _cur_sym(x["Symbol"], x["Type"])
            tag_ext = f" [{x['Option_Moneyness']}]" if x.get("Type") == "OPTION" and x.get("Option_Moneyness") else ""
            lines.append(f"{'🟢' if x['Side']=='BUY' else '🔴'} *{x['Symbol']}*{tag_ext} [`{x.get('Setup_Grade','-')} {x.get('Setup_Score','')}`] — *{x['Side']} ENTERED*\n  Signal: `{c}{x.get('Signal_Price','')}` → *5 EMA Entry:* `{c}{x.get('Entry_Price_5EMA','')}`\n  SL: `{c}{x.get('SL','')}` | TP1: `{c}{x.get('TP1','')}` | TP2: `{c}{x.get('TP2','')}`")
        lines.append("━━━━━━━━━━━━━━━━━━━━\n_MoneyFlow — Created by R.Modak_")
        send_telegram_text("\n".join(lines))
    if updates and cfg["send_status_alerts"]:
        ul = ["📢 *MoneyFlow — Trade Status Update*", f"🕒 {now_str}", "━━━━━━━━━━━━━━━━━━━━"]
        for ev, x in updates:
            c = _cur_sym(x["Symbol"], x["Type"])
            icon = "🎯" if "TP" in ev else ("🛑" if ev == "SL HIT" else ("⚖️" if ev == "BE EXIT" else "🔔"))
            gap_fmt = _fmt_num_safe(x.get("Dist_To_TP1_Before_SL"), ".2f")
            extra = f" | *SL→BE:* `{c}{x.get('SL','')}`" if ev == "TP 1 HIT" else (f" | *TP1 Gap:* `{c}{gap_fmt}`" if ev == "SL HIT" and gap_fmt != "" else "")
            pnl_fmt = _fmt_num_safe(x.get("EOD_PnL_Pts"), "+.2f")
            ul.append(f"{icon} *{x['Symbol']}* ({x['Side']}) — *{ev}*\n  Entry: `{c}{x.get('Entry_Price_5EMA','')}` | Max Move: `+{x.get('Max_Move_Pts', 0)}`{extra}" + (f" | *PnL:* `{c}{pnl_fmt}`" if pnl_fmt != "" else ""))
        send_telegram_text("\n".join(ul))
    return items

def maybe_send_eod_summary(market_kind, cfg):
    if not cfg.get("send_eod_summary", True): return
    now = datetime.now(IST)
    if now.weekday() >= 5: return
    today_iso, today_disp, hhmm = now.strftime("%Y-%m-%d"), now.strftime("%d-%b-%Y"), now.strftime("%H:%M")
    state = _read_json(EOD_STATE_FILE, {})
    if not isinstance(state, dict): state = {}
    if market_kind == "NSE":
        if not ("15:30" <= hhmm <= "16:20") or state.get("nse_date") == today_iso: return
    else:
        if not ("23:48" <= hhmm <= "23:59") or state.get("mcx_date") == today_iso: return
    df = load_local_journal()
    if df.empty: return
    sub = df[df["Date_IST"].astype(str).str.strip() == today_disp]
    is_mcx_row = (sub["Type"] == "COMMODITY") | sub["Symbol"].astype(str).str.contains(r"\(MCX\)", regex=True)
    sub = sub[~is_mcx_row] if market_kind == "NSE" else sub[is_mcx_row]
    if sub.empty: return
    sub5 = sub[sub["Timeframe"] == "5M"]; tot = len(sub5)
    ent = sub5[sub5["Entry_Status"].isin(["ENTERED", "TP 1 HIT", "TP 2 HIT", "SL HIT", "BE EXIT", "EOD CLOSED"])]
    n_ent, tp_c, sl_c = len(ent), int(ent["Entry_Status"].isin(["TP 1 HIT", "TP 2 HIT"]).sum()), int((ent["Entry_Status"] == "SL HIT").sum())
    be_c, ec_c = int((ent["Entry_Status"] == "BE EXIT").sum()), int((ent["Entry_Status"] == "EOD CLOSED").sum())
    mv_v = pd.to_numeric(ent["Max_Move_Pts"], errors="coerce").dropna()
    pnl_v = pd.to_numeric(ent["EOD_PnL_Pts"], errors="coerce").dropna()
    best_sec = "N/A"
    if not ent.empty:
        ev_s = ent.copy(); ev_s["mv"] = pd.to_numeric(ev_s["Max_Move_Pts"], errors="coerce").fillna(0.0)
        gm = ev_s.groupby("Sector")["mv"].mean()
        if not gm.empty: best_sec = str(gm.idxmax())
    msg = "\n".join([
        f"📊 *MoneyFlow EOD Summary — {market_kind}*", f"📅 {today_disp} ({hhmm} IST)", "━━━━━━━━━━━━━━━━━━━━",
        f"• Total Active: `{tot}` | Entered: `{n_ent}` (`{(n_ent/tot*100.0 if tot else 0):.1f}%` Fill)",
        f"• TP1/TP2: `{tp_c}` | SL: `{sl_c}` | BE: `{be_c}` | EOD: `{ec_c}`",
        f"• Win Rate: `{(tp_c/(tp_c+sl_c)*100.0 if (tp_c+sl_c) else 0):.1f}%`",
        f"• Avg Max Move: `+{round(float(mv_v.mean()),2) if len(mv_v) else 0}` | Net PnL: `{round(float(pnl_v.sum()),2) if len(pnl_v) else 0:+.2f}`",
        f"• Best Sector: `{best_sec}`", "━━━━━━━━━━━━━━━━━━━━\n_MoneyFlow — Created by R.Modak_"
    ])
    send_telegram_text(msg)
    state["nse_date" if market_kind == "NSE" else "mcx_date"] = today_iso
    _write_json(EOD_STATE_FILE, state, indent=2)

def _merge_same_day(ex_l, nw_l, tag):
    m = {}
    for s in (ex_l if isinstance(ex_l, list) else []):
        if isinstance(s, dict) and str(s.get("Candle_IST", "")).startswith(tag): m[f"{s.get('Symbol')}|{s.get('Side')}|{s.get('Candle_IST')}"] = s
    for s in (nw_l if isinstance(nw_l, list) else []):
        if isinstance(s, dict): m[f"{s.get('Symbol')}|{s.get('Side')}|{s.get('Candle_IST')}"] = s
    out = list(m.values()); out.sort(key=lambda x: str(x.get("Candle_IST", "")), reverse=True)
    return out

def export_portal_json(now_str, src, sent_info, sec_df=None, stk_df=None, top_info=None, sigs_5m=None, sigs_1h=None, opt_bias=None, tok_meta=None, opt_ikeys=None, ai_brain_summary=None):
    ex = _read_json(PORTAL_DATA_FILE, {})
    if not isinstance(ex, dict): ex = {}
    neq, mcx, _, _ = load_upstox_instrument_maps(); tag = datetime.now(IST).strftime("%d-%b")

    merged_sigs_5m = _merge_same_day(ex.get("signals_5m", []), sigs_5m, tag) if sigs_5m is not None else ex.get("signals_5m", [])
    active_opt_keys = {s["Symbol"]: s["Instrument_Key"] for s in merged_sigs_5m if isinstance(s, dict) and s.get("Instrument_Key")}
    all_ikeys = {**ALL_TICKER_INDEX_KEYS, **mcx, **neq, **(opt_ikeys or {}), **active_opt_keys}

    ex.update({
        "updated_at_ist": now_str,
        "data_source": src,
        "sentiment": sent_info,
        "instrument_keys": all_ikeys,
        "mcx_ticker_symbols": list(mcx.keys())
    })
    if ai_brain_summary is not None:
        ex["ai_brain"] = ai_brain_summary
    if tok_meta is not None:
        ex["token_status"] = {"active": bool(tok_meta), "updated_at_ist": tok_meta.get("updated_at_ist", ""), "updated_iso": tok_meta.get("updated_iso", ""), "validity_days": int(tok_meta.get("validity_days", 30))}
    if sec_df is not None and not sec_df.empty: ex["sectors"] = json.loads(sec_df.to_json(orient="records"))
    if stk_df is not None and not stk_df.empty: ex["stock_flows"] = json.loads(stk_df.to_json(orient="records"))
    if top_info:
        for k in ("top_bullish_sectors", "top_bearish_sectors", "top_rvol_movers", "flow_history_date", "sector_flow_snapshots", "moneyflow_history", "unmapped_others"):
            if top_info.get(k) is not None and (k == "unmapped_others" or top_info.get(k) != []):
                ex[k] = top_info[k]
    if opt_bias:
        prev_oc = ex.get("option_chain_bias", {}) if isinstance(ex.get("option_chain_bias"), dict) else {}
        cleaned_prev = {k: v for k, v in prev_oc.items() if k in UPSTOX_INDEX_KEYS or k in ALLOWED_MCX_LABELS}
        cleaned_prev.update(opt_bias)
        ex["option_chain_bias"] = cleaned_prev
    if sigs_5m is not None: ex["signals_5m"] = merged_sigs_5m
    if sigs_1h is not None: ex["signals_1h"] = _merge_same_day(ex.get("signals_1h", []), sigs_1h, tag)
    _write_json(PORTAL_DATA_FILE, ex)

def run_5m_scan(fno, rnse, rcomm, e_age, tok, tok_meta, cfg):
    now_str = datetime.now(IST).strftime("%d-%b-%Y %I:%M %p IST")
    tp1_rr_val = float(cfg.get("tp1_rr", TP1_RR))
    brain = train_ai_brain(cfg)
    sent = evaluate_nifty_market_sentiment(tok)
    eff_sent = sent["sentiment"] if cfg["sentiment_mode"] == "AUTO" else cfg["sentiment_mode"]
    top_n, min_rv, link_sec = cfg["top_sectors"], cfg["min_rvol"], cfg["link_sectors"]
    sec_df, stk_df, top_info = compute_sector_money_flow(fno, tok, top_n) if rnse else (pd.DataFrame(), pd.DataFrame(), {"top_bullish_sectors": [], "top_bearish_sectors": [], "sector_ranks": {}, "unmapped_others": []})
    opt_bias, opt_targets = fetch_all_option_chains(tok, rnse=rnse, rcomm=rcomm) if tok else ({}, [])
    ex_p = _read_json(PORTAL_DATA_FILE, {})
    ex_1h = ex_p.get("signals_1h", []) if isinstance(ex_p, dict) else []
    tag = datetime.now(IST).strftime("%d-%b")
    h1_set = {f"{x.get('Symbol')}|{x.get('Side')}" for x in (ex_1h if isinstance(ex_1h, list) else []) if isinstance(x, dict) and str(x.get("Candle_IST", "")).startswith(tag)}
    active_top = top_info["top_bullish_sectors"] if eff_sent == "BULLISH" else (top_info["top_bearish_sectors"] if eff_sent == "BEARISH" else [])

    raw, src, opt_ikeys = scan_5m_engine(fno, rnse, rcomm, e_age, tok, min_rv, opt_targets=opt_targets, tp1_rr=tp1_rr_val)
    tagged, _ = classify_signals_for_telegram(raw, eff_sent, top_info.get("top_bullish_sectors", []), top_info.get("top_bearish_sectors", []), top_n, link_sec) if raw else ([], [])
    for s in tagged:
        s["Setup_Score"], s["Setup_Grade"] = compute_setup_grade(s, top_info.get("sector_ranks", {}), h1_set)
        score_signal_with_ai(s, brain, cfg)

    tracked = process_5ema_entries_and_tracking(tagged, tok, now_str, eff_sent, active_top, cfg, brain)
    export_portal_json(now_str, src, sent, sec_df, stk_df, top_info, sigs_5m=tracked, opt_bias=opt_bias, tok_meta=tok_meta, opt_ikeys=opt_ikeys, ai_brain_summary=brain["summary"])
    maybe_send_eod_summary("NSE", cfg); maybe_send_eod_summary("MCX", cfg)
    n_opt_sig = sum(1 for x in tagged if x.get("Type") == "OPTION")
    n_traps = sum(1 for v in opt_bias.values() if isinstance(v, dict) and v.get("trap_alert"))
    n_blk = sum(1 for x in tracked if is_stealth_blocked(x, cfg))
    n_secs = len(sec_df) if sec_df is not None and not sec_df.empty else 0
    print(f"[{now_str}] v19.0 OK | Sectors={n_secs} | TP1={tp1_rr_val}R | EarlyBE={cfg.get('early_be_rr', 0)}R | AI={brain['summary']['engine']}({cfg['ai_ml_mode']}) | StealthBlocked={n_blk} | Tracked={len(tracked)} | OptSigs={n_opt_sig} | Traps={n_traps}")

def run_1h_scan(fno, rnse, rcomm, e_age, tok, tok_meta, cfg):
    now_str = datetime.now(IST).strftime("%d-%b-%Y %I:%M %p IST")
    tp1_rr_val = float(cfg.get("tp1_rr", TP1_RR))
    brain = train_ai_brain(cfg)
    sent = evaluate_nifty_market_sentiment(tok)
    eff_sent = sent["sentiment"] if cfg["sentiment_mode"] == "AUTO" else cfg["sentiment_mode"]
    raw, src = scan_1h_engine(fno, rnse, rcomm, e_age, tok, tp1_rr=tp1_rr_val)
    if not raw:
        export_portal_json(now_str, src, sent, sigs_1h=[], tok_meta=tok_meta, ai_brain_summary=brain["summary"])
        return
    tagged, matched = classify_signals_for_telegram(raw, eff_sent, [], [], cfg["top_sectors"], False)
    for s in tagged:
        s["Setup_Score"], s["Setup_Grade"] = compute_setup_grade(s, {}, set())
        score_signal_with_ai(s, brain, cfg)
    matched = [s for s in matched if not is_stealth_blocked(s, cfg)]
    export_portal_json(now_str, src, sent, sigs_1h=tagged, tok_meta=tok_meta, ai_brain_summary=brain["summary"])
    append_signals_to_local_journal(tagged, "1H")
    if matched:
        lines = ["🚀 *MoneyFlow Swing Signal (1H Crossover)*", f"🕒 {now_str}", "━━━━━━━━━━━━━━━━━━━━"]
        for s in matched:
            c = _cur_sym(s["Symbol"], s["Type"])
            lines.append(f"{'🟢' if s['Side']=='BUY' else '🔴'} *{s['Symbol']}* [`{s.get('Setup_Grade','-')} {s.get('Setup_Score','')}`] — *{s['Side']}* @ `{c}{s['LTP']}`\n  SL: `{c}{s['SL']}` | TP1: `{c}{s['TP1']}` | TP2: `{c}{s['TP2']}`")
        send_telegram_text("\n".join(lines))

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["5m", "1h", "both"], default="both")
    ap.add_argument("--market", choices=["all", "nse", "comm"], default="all")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    # Auto-force when triggered manually from Portal (repository_dispatch) or GitHub UI (workflow_dispatch)
    gh_event = os.getenv("GITHUB_EVENT_NAME", "").strip().lower()
    effective_force = bool(args.force or gh_event in ("repository_dispatch", "workflow_dispatch"))

    cfg = load_portal_config()
    now_ist = datetime.now(IST)
    rnse = (args.market in ("all", "nse")) and (effective_force or is_nse_market_open(now_ist, cfg))
    rcomm = (args.market in ("all", "comm")) and (effective_force or is_mcx_market_open(now_ist, cfg))
    if not rnse and not rcomm:
        maybe_send_eod_summary("NSE", cfg); maybe_send_eod_summary("MCX", cfg)
        print(f"[{now_ist.strftime('%H:%M IST')}] Markets closed.")
    else:
        tok, tmeta = (None, {}) if cfg["data_source_pref"] == "YAHOO" else load_active_upstox_token(TELEGRAM_BOT_TOKEN)
        if tok and not validate_upstox_token(tok)[0]: tok, tmeta = None, {}
        fno = get_only_fno_symbols() if rnse else []
        if args.mode in ("5m", "both"): run_5m_scan(fno, rnse, rcomm, not effective_force, tok, tmeta, cfg)
        if args.mode in ("1h", "both"): run_1h_scan(fno, rnse, rcomm, not effective_force, tok, tmeta, cfg)
