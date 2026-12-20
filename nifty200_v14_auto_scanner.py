#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MoneyFlow 3D Portal v22.4 — Final Audited Scanner Engine
Fixes in v22.4:
- Implemented AUTO Sentiment Mode (bull_pct >= 55% BUY only, <= 45% SELL only)
- Implemented Automated 3:30 PM IST Telegram EOD Summary (strictly once per trading day)
- Fixed 1D Swing same-day false fill bug (now evaluates 5 EMA entry & TP/SL strictly on trading days AFTER signal date)
- Fixed trade_journal.csv order flipping bug (always newest-first, never reverses existing history)
- Implemented real Near-Miss & Avg Max R computation in Level 1 AI Brain
Created by R.Modak, Chandrakona Town
"""

import os, sys, json, gzip, math, time, csv, base64, hashlib, argparse
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests
import numpy as np
import pandas as pd

try:
    from cryptography.fernet import Fernet
except Exception:
    Fernet = None

# ==================== CONSTANTS & PATHS ====================
IST = timezone(timedelta(hours=5, minutes=30))

TG_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TG_CHAT  = os.getenv("TELEGRAM_CHAT_ID", "").strip()
ENV_UPSTOX_TOKEN = os.getenv("UPSTOX_ACCESS_TOKEN", "").strip()

PORTAL_DATA_FILE  = "portal_data.json"
CONFIG_FILE       = "portal_config.json"
TOKEN_VAULT_FILE  = "upstox_token.enc"
JOURNAL_FILE      = "trade_journal.csv"
SWING_STATE_FILE  = "swing_active_trades.json"
OI_STATE_FILE     = "oi_intraday_state.json"

JOURNAL_COLUMNS = [
    "Signal_ID","Date_IST","Candle_Time_IST","Logged_At_IST","Timeframe","Type","Sector","Symbol","Side",
    "Setup_Score","Setup_Grade","Signal_Price","Entry_Status","Entry_Price_5EMA","Entry_Time_IST",
    "SL","TP1","TP2","Breakeven_SL","Max_Move_Pts","Dist_To_TP1_Before_SL","EOD_PnL_Pts",
    "R_Factor","ADX","Telegram_Sent","Trade_Tag","Alert_Note"
]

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

STOCK_TO_SECTOR = {sym: sec for sec, syms in SECTOR_STOCKS.items() for sym in syms}

MAJOR_INDICES = {
    "NIFTY 50":     {"ikey": "NSE_INDEX|Nifty 50",           "yf": "^NSEI",               "oc": True},
    "BANK NIFTY":   {"ikey": "NSE_INDEX|Nifty Bank",         "yf": "^NSEBANK",            "oc": True},
    "FIN NIFTY":    {"ikey": "NSE_INDEX|Nifty Fin Service",  "yf": "NIFTY_FIN_SERVICE.NS","oc": True},
    "MIDCAP NIFTY": {"ikey": "NSE_INDEX|NIFTY MID SELECT",   "yf": "NIFTY_MID_SELECT.NS", "oc": True},
    "SENSEX":       {"ikey": "BSE_INDEX|SENSEX",             "yf": "^BSESN",              "oc": True},
    "INDIA VIX":    {"ikey": "NSE_INDEX|India VIX",          "yf": "^INDIAVIX",           "oc": False},
    "NIFTY IT":     {"ikey": "NSE_INDEX|Nifty IT",           "yf": "^CNXIT",              "oc": False},
    "NIFTY PHARMA": {"ikey": "NSE_INDEX|Nifty Pharma",       "yf": "^CNXPHARMA",          "oc": False},
    "NIFTY AUTO":   {"ikey": "NSE_INDEX|Nifty Auto",         "yf": "^CNXAUTO",            "oc": False},
    "NIFTY METAL":  {"ikey": "NSE_INDEX|Nifty Metal",        "yf": "^CNXMETAL",           "oc": False},
    "NIFTY FMCG":   {"ikey": "NSE_INDEX|Nifty FMCG",         "yf": "^CNXFMCG",            "oc": False},
    "NIFTY ENERGY": {"ikey": "NSE_INDEX|Nifty Energy",       "yf": "^CNXENERGY",          "oc": False},
    "NIFTY PSU BANK":{"ikey":"NSE_INDEX|Nifty PSU Bank",     "yf": "^CNXPSUBANK",         "oc": False},
    "NIFTY REALTY": {"ikey": "NSE_INDEX|Nifty Realty",       "yf": "^CNXREALTY",          "oc": False},
}

MCX_TARGETS = [
    ("GOLD (MCX)",       "GOLD"),
    ("GOLDM (MCX)",      "GOLDM"),
    ("CRUDEOIL (MCX)",   "CRUDEOIL"),
    ("CRUDEOILM (MCX)",  "CRUDEOILM"),
    ("NATURALGAS (MCX)", "NATURALGAS"),
    ("NATGASMINI (MCX)", "NATGASMINI"),
]

DEFAULT_STRATEGIES = {
    "red_bar": {
        "enabled": True, "name": "Red Bar Strategy", "markets": "BOTH",
        "instruments": ["STOCK", "INDEX", "FUTURE", "OPTION", "COMMODITY"],
        "max_per_symbol": 1, "use_filters": False, "show_name_to_users": True,
        "be_rr": 1.0, "ema10_exit_after_be": True, "cutoff_ist": "12:30", "retest_bars": 8
    },
    "early_bird": {
        "enabled": True, "name": "Early Bird Strategy", "markets": "BOTH",
        "instruments": ["STOCK", "INDEX", "FUTURE", "OPTION", "COMMODITY"],
        "max_per_symbol": 1, "use_filters": False, "show_name_to_users": True,
        "be_rr": 1.0, "ema10_exit_after_be": True, "retest_bars": 8
    },
    "mid_day": {
        "enabled": True, "name": "Mid-Day Strategy", "markets": "NSE",
        "instruments": ["STOCK", "INDEX", "FUTURE", "OPTION"],
        "max_per_symbol": 1, "use_filters": False, "show_name_to_users": True,
        "be_rr": 1.0, "ema10_exit_after_be": True, "ref_start": "12:45", "ref_end": "13:15", "retest_bars": 8
    }
}

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "MoneyFlow-v22.4-Scanner"})

# ==================== TIME & FILE HELPERS ====================
def now_ist():
    return datetime.now(IST)

def fmt_ist_full(dt=None):
    dt = dt or now_ist()
    return dt.strftime("%d-%b-%Y %I:%M %p IST")

def fmt_ist_short(dt=None):
    dt = dt or now_ist()
    return dt.strftime("%d-%b %I:%M %p IST")

def fmt_candle_ist(ts):
    if hasattr(ts, "tzinfo") and ts.tzinfo is not None:
        ts = ts.astimezone(IST)
    return ts.strftime("%d-%b %H:%M")

def safe_load_json(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default

def safe_save_json(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False)

def load_portal_config():
    cfg = safe_load_json(CONFIG_FILE, {})
    if not isinstance(cfg, dict):
        cfg = {}
    strats = {}
    raw_s = cfg.get("strategies") if isinstance(cfg.get("strategies"), dict) else {}
    for k, d in DEFAULT_STRATEGIES.items():
        merged = dict(d)
        if isinstance(raw_s.get(k), dict):
            merged.update(raw_s[k])
        strats[k] = merged
    cfg["strategies"] = strats
    cfg.setdefault("sentiment_mode", "ALL")
    cfg.setdefault("top_sectors", 5)
    cfg.setdefault("min_rvol", 0.0)
    cfg.setdefault("nse_tp1_rr", float(cfg.get("tp1_rr", 2.0)))
    cfg.setdefault("nse_early_be_rr", float(cfg.get("early_be_rr", 1.0)))
    cfg.setdefault("mcx_tp1_rr", 1.5)
    cfg.setdefault("mcx_early_be_rr", 1.0)
    cfg.setdefault("link_sectors", True)
    cfg.setdefault("send_headsup_alerts", False)
    cfg.setdefault("send_status_alerts", True)
    cfg.setdefault("send_eod_summary", True)
    cfg.setdefault("data_source_pref", "AUTO")
    cfg.setdefault("ai_ml_enabled", True)
    cfg.setdefault("ai_ml_mode", "SHADOW")
    cfg.setdefault("ai_min_win_prob", 55)
    return cfg

def load_upstox_token():
    meta = {}
    if os.path.exists(TOKEN_VAULT_FILE) and TG_TOKEN and Fernet is not None:
        try:
            meta = safe_load_json(TOKEN_VAULT_FILE, {})
            enc = meta.get("enc")
            if enc:
                key = base64.urlsafe_b64encode(hashlib.sha256(TG_TOKEN.encode("utf-8")).digest())
                tok = Fernet(key).decrypt(enc.encode("utf-8")).decode("utf-8").strip()
                if tok:
                    return tok, meta
        except Exception as e:
            print(f"[Token Vault] Decrypt warning: {e}")
    if ENV_UPSTOX_TOKEN:
        return ENV_UPSTOX_TOKEN, {"updated_at_ist": "Env Secret", "validity_days": 30}
    return None, meta

def send_telegram(text):
    if not TG_TOKEN or not TG_CHAT or not text:
        return False
    url = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
    for i in range(0, len(text), 3800):
        chunk = text[i:i+3800]
        try:
            r = SESSION.post(url, json={"chat_id": TG_CHAT, "text": chunk, "parse_mode": "Markdown"}, timeout=12)
            if r.status_code == 400:
                SESSION.post(url, json={"chat_id": TG_CHAT, "text": chunk}, timeout=12)
        except Exception:
            pass
    return True

# ==================== UPSTOX MASTER & CANDLE FETCHERS ====================
def load_upstox_instruments(token):
    nse_eq, nse_fut, mcx_fut, fno_symbols, oc_expiries = {}, {}, {}, set(), {}
    if not token:
        return nse_eq, nse_fut, mcx_fut, fno_symbols, oc_expiries

    today_ms = int(now_ist().replace(hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000)

    def fetch_gz_json(url):
        try:
            r = SESSION.get(url, timeout=30)
            if r.status_code == 200:
                return json.loads(gzip.decompress(r.content).decode("utf-8"))
        except Exception as e:
            print(f"[Instruments] Failed {url}: {e}")
        return []

    nse_list = fetch_gz_json("https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz")
    bse_list = fetch_gz_json("https://assets.upstox.com/market-quote/instruments/exchange/BSE.json.gz")
    mcx_list = fetch_gz_json("https://assets.upstox.com/market-quote/instruments/exchange/MCX.json.gz")

    eq_map, fut_candidates, idx_exp = {}, {}, {}

    for row in nse_list:
        seg = row.get("segment", "")
        itype = row.get("instrument_type", "")
        tsym = str(row.get("trading_symbol", "")).upper()
        ikey = row.get("instrument_key", "")
        if seg == "NSE_EQ" and itype == "EQ":
            eq_map[tsym] = ikey
        elif seg == "NSE_FO" and itype == "FUT":
            usym = str(row.get("underlying_symbol", "")).upper()
            exp = int(row.get("expiry") or 0)
            if usym and exp >= today_ms:
                if usym not in ("NIFTY","BANKNIFTY","FINNIFTY","MIDCPNIFTY","NIFTYNXT50"):
                    fno_symbols.add(usym)
                fut_candidates.setdefault(usym, []).append((exp, ikey, tsym))
        elif seg == "NSE_FO" and itype in ("CE", "PE"):
            usym = str(row.get("underlying_symbol", "")).upper()
            exp = int(row.get("expiry") or 0)
            if usym in ("NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY") and exp >= today_ms:
                idx_exp.setdefault(usym, set()).add(exp)

    for row in bse_list:
        if row.get("segment") == "BSE_FO" and row.get("instrument_type") in ("CE", "PE"):
            usym = str(row.get("underlying_symbol", "")).upper()
            exp = int(row.get("expiry") or 0)
            if usym == "SENSEX" and exp >= today_ms:
                idx_exp.setdefault("SENSEX", set()).add(exp)

    for sym in fno_symbols:
        if sym in eq_map:
            nse_eq[sym] = eq_map[sym]

    idx_fut_map = {"NIFTY": "NIFTY FUT", "BANKNIFTY": "BANKNIFTY FUT", "FINNIFTY": "FINNIFTY FUT"}
    for usym, label in idx_fut_map.items():
        cands = sorted(fut_candidates.get(usym, []), key=lambda x: x[0])
        if cands:
            nse_fut[label] = cands[0][1]

    idx_name_map = {
        "NIFTY": "NIFTY 50", "BANKNIFTY": "BANK NIFTY",
        "FINNIFTY": "FIN NIFTY", "MIDCPNIFTY": "MIDCAP NIFTY", "SENSEX": "SENSEX"
    }
    for usym, disp in idx_name_map.items():
        exps = sorted(idx_exp.get(usym, set()))
        if exps:
            oc_expiries[disp] = datetime.fromtimestamp(exps[0] / 1000, IST).strftime("%Y-%m-%d")

    mcx_cands, mcx_opt_exp = {}, {}
    target_roots = {root for _, root in MCX_TARGETS}
    for row in mcx_list:
        if row.get("segment") != "MCX_FO":
            continue
        itype = row.get("instrument_type", "")
        usym = str(row.get("underlying_symbol") or row.get("name") or "").upper().strip()
        exp = int(row.get("expiry") or 0)
        if usym not in target_roots or exp < today_ms:
            continue
        if itype == "FUT":
            mcx_cands.setdefault(usym, []).append((exp, row.get("instrument_key", "")))
        elif itype in ("CE", "PE"):
            mcx_opt_exp.setdefault(usym, set()).add(exp)

    for disp, root in MCX_TARGETS:
        cands = sorted(mcx_cands.get(root, []), key=lambda x: x[0])
        if cands:
            mcx_fut[disp] = cands[0][1]
        exps = sorted(mcx_opt_exp.get(root, set()))
        if exps:
            oc_expiries[disp] = datetime.fromtimestamp(exps[0] / 1000, IST).strftime("%Y-%m-%d")

    return nse_eq, nse_fut, mcx_fut, fno_symbols, oc_expiries

def _candles_to_df(candles):
    if not candles:
        return pd.DataFrame()
    rows = []
    for c in candles:
        if len(c) < 6:
            continue
        rows.append((c[0], float(c[1]), float(c[2]), float(c[3]), float(c[4]), float(c[5])))
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows, columns=["Time", "Open", "High", "Low", "Close", "Volume"])
    df["Time"] = pd.to_datetime(df["Time"], utc=True).dt.tz_convert(IST)
    df = df.drop_duplicates(subset=["Time"]).sort_values("Time").set_index("Time")
    return df

def fetch_candles_upstox(ikey, token, interval="5m", days_back=6):
    if not token or not ikey:
        return pd.DataFrame()
    hdr = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
    today = now_ist().strftime("%Y-%m-%d")
    frm = (now_ist() - timedelta(days=days_back)).strftime("%Y-%m-%d")
    enc = requests.utils.quote(ikey, safe="")
    candles = []
    try:
        if interval == "5m":
            r1 = SESSION.get(f"https://api.upstox.com/v3/historical-candle/{enc}/minutes/5/{today}/{frm}", headers=hdr, timeout=12)
            if r1.ok:
                candles.extend((r1.json().get("data") or {}).get("candles") or [])
            r2 = SESSION.get(f"https://api.upstox.com/v3/historical-candle/intraday/{enc}/minutes/5", headers=hdr, timeout=12)
            if r2.ok:
                candles.extend((r2.json().get("data") or {}).get("candles") or [])
        elif interval == "1d":
            r1 = SESSION.get(f"https://api.upstox.com/v3/historical-candle/{enc}/days/1/{today}/{frm}", headers=hdr, timeout=14)
            if r1.ok:
                candles.extend((r1.json().get("data") or {}).get("candles") or [])
            r2 = SESSION.get(f"https://api.upstox.com/v3/historical-candle/intraday/{enc}/days/1", headers=hdr, timeout=10)
            if r2.ok:
                candles.extend((r2.json().get("data") or {}).get("candles") or [])
    except Exception:
        pass
    return _candles_to_df(candles)

def fetch_candles_yahoo(yf_sym, interval="5m", range_str="5d"):
    try:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{requests.utils.quote(yf_sym, safe='')}?range={range_str}&interval={interval}"
        r = SESSION.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=12)
        if not r.ok:
            return pd.DataFrame()
        res = (r.json().get("chart", {}).get("result") or [None])[0]
        if not res:
            return pd.DataFrame()
        ts = res.get("timestamp") or []
        q = (res.get("indicators", {}).get("quote") or [{}])[0]
        rows = []
        for i, t in enumerate(ts):
            o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
            v = q["volume"][i] if q.get("volume") and q["volume"][i] is not None else 0
            if None in (o, h, l, c):
                continue
            rows.append((datetime.fromtimestamp(t, IST), float(o), float(h), float(l), float(c), float(v)))
        if not rows:
            return pd.DataFrame()
        return pd.DataFrame(rows, columns=["Time","Open","High","Low","Close","Volume"]).drop_duplicates("Time").sort_values("Time").set_index("Time")
    except Exception:
        return pd.DataFrame()

def get_candles(symbol, ikey, token, pref="AUTO", interval="5m", days_back=6):
    df = pd.DataFrame()
    if pref != "YAHOO" and token and ikey:
        df = fetch_candles_upstox(ikey, token, interval=interval, days_back=days_back)
    if df.empty and pref != "UPSTOX" and "(MCX)" not in symbol and not any(x in symbol for x in (" CE", " PE", " FUT")):
        yf_sym = MAJOR_INDICES.get(symbol, {}).get("yf") or f"{symbol}.NS"
        df = fetch_candles_yahoo(yf_sym, interval=interval, range_str=("6mo" if interval == "1d" else "5d"))
    return df

# ==================== TECHNICAL INDICATORS ====================
def calc_ema(series, span):
    return series.ewm(span=span, adjust=False).mean()

def calc_atr(df, period=14):
    h, l, c = df["High"], df["Low"], df["Close"]
    pc = c.shift(1)
    tr = pd.concat([(h - l).abs(), (h - pc).abs(), (l - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1.0 / period, adjust=False).mean()

def calc_rsi(series, period=14):
    delta = series.diff()
    up = delta.clip(lower=0.0)
    dn = (-delta).clip(lower=0.0)
    rs = up.ewm(alpha=1.0 / period, adjust=False).mean() / dn.ewm(alpha=1.0 / period, adjust=False).mean().replace(0, np.nan)
    return (100.0 - (100.0 / (1.0 + rs))).fillna(50.0)

def calc_adx(df, period=14):
    h, l, c = df["High"], df["Low"], df["Close"]
    up_move = h.diff()
    dn_move = -l.diff()
    pdm = np.where((up_move > dn_move) & (up_move > 0), up_move, 0.0)
    ndm = np.where((dn_move > up_move) & (dn_move > 0), dn_move, 0.0)
    atr = calc_atr(df, period).replace(0, np.nan)
    pdi = 100.0 * pd.Series(pdm, index=df.index).ewm(alpha=1.0 / period, adjust=False).mean() / atr
    ndi = 100.0 * pd.Series(ndm, index=df.index).ewm(alpha=1.0 / period, adjust=False).mean() / atr
    dx = (100.0 * (pdi - ndi).abs() / (pdi + ndi).replace(0, np.nan)).fillna(0.0)
    return dx.ewm(alpha=1.0 / period, adjust=False).mean()

def calc_supertrend(df, period=10, mult=3.0):
    atr = calc_atr(df, period)
    hl2 = (df["High"] + df["Low"]) / 2.0
    ub = (hl2 + mult * atr).to_numpy(dtype=float)
    lb = (hl2 - mult * atr).to_numpy(dtype=float)
    cl = df["Close"].to_numpy(dtype=float)
    n = len(df)
    f_ub, f_lb, trend = np.copy(ub), np.copy(lb), np.ones(n, dtype=int)
    for i in range(1, n):
        f_ub[i] = ub[i] if (ub[i] < f_ub[i-1] or cl[i-1] > f_ub[i-1]) else f_ub[i-1]
        f_lb[i] = lb[i] if (lb[i] > f_lb[i-1] or cl[i-1] < f_lb[i-1]) else f_lb[i-1]
        if trend[i-1] == -1 and cl[i] > f_ub[i-1]:
            trend[i] = 1
        elif trend[i-1] == 1 and cl[i] < f_lb[i-1]:
            trend[i] = -1
        else:
            trend[i] = trend[i-1]
    return pd.Series(trend, index=df.index)
    # ==================== TRADE LIFECYCLE SIMULATOR (1:1 BE + POST-BE 10 EMA EXIT) ====================
def simulate_intraday_trade(df_after, side, entry_price, sl_price, tp1_rr, be_rr, ema10_exit_after_be):
    risk = abs(entry_price - sl_price)
    if risk <= 0:
        return None
    is_buy = (side == "BUY")
    tp1 = entry_price + tp1_rr * risk if is_buy else entry_price - tp1_rr * risk
    tp2 = entry_price + (tp1_rr + 1.0) * risk if is_buy else entry_price - (tp1_rr + 1.0) * risk
    be_trigger = entry_price + be_rr * risk if is_buy else entry_price - be_rr * risk

    status = "ENTERED"
    be_active = False
    tp1_hit = False
    tp2_hit = False
    active_sl = sl_price
    max_move = 0.0
    eod_pnl = ""
    dist_tp1_before_sl = ""

    for _, row in df_after.iterrows():
        hi, lo, cl, e10 = float(row["High"]), float(row["Low"]), float(row["Close"]), float(row["EMA10"])
        fav = (hi - entry_price) if is_buy else (entry_price - lo)
        if fav > max_move:
            max_move = fav

        if (is_buy and lo <= active_sl) or ((not is_buy) and hi >= active_sl):
            if be_active:
                status = "TP 2 HIT" if tp2_hit else ("TP 1 HIT" if tp1_hit else "BE EXIT")
                pnl = (active_sl - entry_price) if is_buy else (entry_price - active_sl)
                eod_pnl = round(pnl, 2)
            else:
                status = "SL HIT"
                gap = abs(tp1 - entry_price) - max_move
                dist_tp1_before_sl = round(max(0.0, gap), 2)
                eod_pnl = round(-risk, 2)
            break

        if not be_active:
            if (is_buy and hi >= be_trigger) or ((not is_buy) and lo <= be_trigger):
                be_active = True
                active_sl = entry_price

        if (is_buy and hi >= tp1) or ((not is_buy) and lo <= tp1):
            tp1_hit = True
            status = "TP 1 HIT"
        if (is_buy and hi >= tp2) or ((not is_buy) and lo <= tp2):
            tp2_hit = True
            status = "TP 2 HIT"

        if be_active:
            if is_buy and e10 > active_sl:
                active_sl = max(entry_price, round(e10, 2))
            elif (not is_buy) and e10 < active_sl:
                active_sl = min(entry_price, round(e10, 2))

            if ema10_exit_after_be:
                if (is_buy and cl < e10) or ((not is_buy) and cl > e10):
                    pnl = (cl - entry_price) if is_buy else (entry_price - cl)
                    eod_pnl = round(pnl, 2)
                    status = "TP 2 HIT" if tp2_hit else ("TP 1 HIT" if tp1_hit else ("EMA10 EXIT" if pnl > 0 else "BE EXIT"))
                    break

    if eod_pnl == "" and not df_after.empty:
        last_cl = float(df_after.iloc[-1]["Close"])
        eod_pnl = round((last_cl - entry_price) if is_buy else (entry_price - last_cl), 2)

    return {
        "Entry_Status": status,
        "SL": round(active_sl if be_active else sl_price, 2),
        "Initial_SL": round(sl_price, 2),
        "TP1": round(tp1, 2),
        "TP2": round(tp2, 2),
        "Breakeven_SL": "Yes" if be_active else "No",
        "Max_Move_Pts": round(max(0.0, max_move), 2),
        "Dist_To_TP1_Before_SL": dist_tp1_before_sl,
        "EOD_PnL_Pts": eod_pnl,
    }

# ==================== PURE 3-STRATEGY ENGINE (5-MINUTE) ====================
def _scan_breakout_retest_entries(today_df, start_pos, upper_lvl, lower_lvl, mid_lvl, strat_cfg, is_mcx, cfg, require_mid_hold=True):
    results = []
    max_sigs = int(strat_cfg.get("max_per_symbol", 1))
    retest_bars = int(strat_cfg.get("retest_bars", 8))
    be_rr = float(strat_cfg.get("be_rr", cfg.get("mcx_early_be_rr" if is_mcx else "nse_early_be_rr", 1.0)))
    tp1_rr = float(cfg.get("mcx_tp1_rr" if is_mcx else "nse_tp1_rr", 2.0))
    ema10_exit = bool(strat_cfg.get("ema10_exit_after_be", True))

    n = len(today_df)
    i = start_pos
    while i < n and len(results) < max_sigs:
        row = today_df.iloc[i]
        o, h, l, c = float(row["Open"]), float(row["High"]), float(row["Low"]), float(row["Close"])
        side = None
        if c > upper_lvl and c > o:
            side = "BUY"
        elif c < lower_lvl and c < o:
            side = "SELL"
        if not side:
            i += 1
            continue

        retest_idx = None
        for j in range(i + 1, min(n, i + 1 + retest_bars)):
            rj = today_df.iloc[j]
            jo, jh, jl, jc = float(rj["Open"]), float(rj["High"]), float(rj["Low"]), float(rj["Close"])
            je5, je10 = float(rj["EMA5"]), float(rj["EMA10"])
            if side == "BUY":
                touched = (jl <= upper_lvl * 1.0015) or (jl <= je5 * 1.001) or (jl <= je10 * 1.001)
                valid_hold = (jc >= mid_lvl) if require_mid_hold else (jc >= lower_lvl)
                if jc > jo and touched and valid_hold:
                    retest_idx = j
                    break
                if jc < lower_lvl:
                    break
            else:
                touched = (jh >= lower_lvl * 0.9985) or (jh >= je5 * 0.999) or (jh >= je10 * 0.999)
                valid_hold = (jc <= mid_lvl) if require_mid_hold else (jc <= upper_lvl)
                if jc < jo and touched and valid_hold:
                    retest_idx = j
                    break
                if jc > upper_lvl:
                    break

        if retest_idx is None:
            i += 1
            continue

        r_bar = today_df.iloc[retest_idx]
        entry_lvl = float(r_bar["High"]) if side == "BUY" else float(r_bar["Low"])
        sl_lvl = float(r_bar["Low"]) if side == "BUY" else float(r_bar["High"])
        risk = abs(entry_lvl - sl_lvl)
        if risk <= 0 or (entry_lvl > 0 and risk / entry_lvl > 0.045):
            i = retest_idx + 1
            continue

        trig_idx = None
        for k in range(retest_idx + 1, min(n, retest_idx + 5)):
            rk = today_df.iloc[k]
            kh, kl = float(rk["High"]), float(rk["Low"])
            if side == "BUY":
                if kl <= sl_lvl:
                    break
                if kh > entry_lvl:
                    trig_idx = k
                    break
            else:
                if kh >= sl_lvl:
                    break
                if kl < entry_lvl:
                    trig_idx = k
                    break

        if trig_idx is not None:
            trig_ts = today_df.index[trig_idx]
            sim = simulate_intraday_trade(today_df.iloc[trig_idx:], side, entry_lvl, sl_lvl, tp1_rr, be_rr, ema10_exit)
            if sim:
                results.append({
                    "Side": side,
                    "Candle_TS": trig_ts,
                    "Signal_Price": round(float(r_bar["Close"]), 2),
                    "Entry_Price_5EMA": round(entry_lvl, 2),
                    "Entry_Time_IST": fmt_candle_ist(trig_ts),
                    "ADX": round(float(today_df.iloc[trig_idx]["ADX"]), 1),
                    **sim
                })
            i = trig_idx + 2
        else:
            if retest_idx >= n - 2:
                r_ts = today_df.index[retest_idx]
                tp1 = entry_lvl + tp1_rr * risk if side == "BUY" else entry_lvl - tp1_rr * risk
                tp2 = entry_lvl + (tp1_rr + 1.0) * risk if side == "BUY" else entry_lvl - (tp1_rr + 1.0) * risk
                results.append({
                    "Side": side,
                    "Candle_TS": r_ts,
                    "Signal_Price": round(float(r_bar["Close"]), 2),
                    "Entry_Price_5EMA": round(entry_lvl, 2),
                    "Entry_Time_IST": "",
                    "Entry_Status": "PENDING_5EMA",
                    "SL": round(sl_lvl, 2),
                    "TP1": round(tp1, 2),
                    "TP2": round(tp2, 2),
                    "Breakeven_SL": "No",
                    "Max_Move_Pts": 0.0,
                    "Dist_To_TP1_Before_SL": "",
                    "EOD_PnL_Pts": "",
                    "ADX": round(float(r_bar["ADX"]), 1),
                })
            i = retest_idx + 1
    return results

def _build_30m_blocks(today_df, start_hhmm="09:15"):
    if today_df.empty:
        return []
    sh, sm = map(int, start_hhmm.split(":"))
    base = today_df.index[0].replace(hour=sh, minute=sm, second=0, microsecond=0)
    blocks = []
    cur = base
    end_limit = today_df.index[-1]
    while cur <= end_limit:
        nxt = cur + timedelta(minutes=30)
        sub = today_df[(today_df.index >= cur) & (today_df.index < nxt)]
        if len(sub) >= 4 and (today_df.index[-1] >= nxt or len(sub) >= 6):
            blocks.append({
                "start": cur, "end": nxt,
                "Open": float(sub.iloc[0]["Open"]),
                "High": float(sub["High"].max()),
                "Low": float(sub["Low"].min()),
                "Close": float(sub.iloc[-1]["Close"]),
            })
        cur = nxt
    return blocks

def run_three_strategies_on_df(df_5m, symbol, asset_type, sector, is_mcx, rvol_val, cfg, top_bull, top_bear, bull_pct=50.0):
    """Runs ONLY Red Bar, Early Bird & Mid-Day per Admin Strategy Manager configuration (including AUTO Sentiment Mode)."""
    if df_5m.empty or len(df_5m) < 20:
        return []

    df = df_5m.copy()
    df["EMA5"] = calc_ema(df["Close"], 5)
    df["EMA10"] = calc_ema(df["Close"], 10)
    df["ADX"] = calc_adx(df, 14)

    today_date = now_ist().date()
    today_df = df[df.index.date == today_date]
    if today_df.empty:
        last_date = df.index[-1].date()
        today_df = df[df.index.date == last_date]
    if len(today_df) < 4:
        return []

    ltp = round(float(today_df.iloc[-1]["Close"]), 2)
    strats = cfg.get("strategies", DEFAULT_STRATEGIES)
    mkt_tag = "MCX" if is_mcx else "NSE"
    out_signals = []

    def strat_allowed(scfg):
        if not scfg.get("enabled", True):
            return False
        m = str(scfg.get("markets", "BOTH")).upper()
        if m != "BOTH" and m != mkt_tag:
            return False
        insts = [str(x).upper() for x in (scfg.get("instruments") or [])]
        if asset_type.upper() not in insts:
            return False
        return True

    def passes_optional_filters(scfg, side):
        if not scfg.get("use_filters", False):
            return True
        min_rv = float(cfg.get("min_rvol", 0.0))
        if min_rv > 0 and asset_type == "STOCK" and rvol_val is not None and rvol_val < min_rv:
            return False
        smode = str(cfg.get("sentiment_mode", "ALL")).upper()
        if smode == "AUTO" and not is_mcx:
            if bull_pct >= 55.0 and side != "BUY":
                return False
            if bull_pct <= 45.0 and side != "SELL":
                return False
        elif smode == "BULLISH" and side != "BUY":
            return False
        elif smode == "BEARISH" and side != "SELL":
            return False
        if cfg.get("link_sectors", True) and asset_type == "STOCK" and not is_mcx:
            if side == "BUY" and top_bull and sector not in top_bull:
                return False
            if side == "SELL" and top_bear and sector not in top_bear:
                return False
        return True

    def emit(strat_key, scfg, hits, note_extra=""):
        for h in hits:
            if not passes_optional_filters(scfg, h["Side"]):
                continue
            cts = h["Candle_TS"]
            sig_id = f"{strat_key.upper()}|{symbol}|{h['Side']}|{cts.strftime('%Y%m%d_%H%M')}"
            adx_v = h.get("ADX", 0)
            score = min(99, int(72 + (10 if adx_v >= 22 else 0) + (8 if (rvol_val or 0) >= 1.5 else 0) + (6 if h["Entry_Status"] in ("ENTERED", "TP 1 HIT", "TP 2 HIT") else 0)))
            grade = "A+" if score >= 88 else ("A" if score >= 78 else "B")
            out_signals.append({
                "Signal_ID": sig_id,
                "Strategy_Key": strat_key,
                "Strategy": scfg.get("name", strat_key),
                "Source": scfg.get("name", strat_key),
                "Symbol": symbol,
                "Type": asset_type,
                "Option_Category": "MCX" if is_mcx else "NSE",
                "Sector": sector,
                "Side": h["Side"],
                "Timeframe": "5M",
                "LTP": ltp,
                "Signal_Price": h["Signal_Price"],
                "Entry_Price_5EMA": h["Entry_Price_5EMA"],
                "Entry_Time_IST": h["Entry_Time_IST"],
                "Entry_Status": h["Entry_Status"],
                "SL": h["SL"],
                "TP1": h["TP1"],
                "TP2": h["TP2"],
                "Breakeven_SL": h["Breakeven_SL"],
                "Max_Move_Pts": h["Max_Move_Pts"],
                "Dist_To_TP1_Before_SL": h["Dist_To_TP1_Before_SL"],
                "EOD_PnL_Pts": h["EOD_PnL_Pts"],
                "R_Factor": round(rvol_val, 2) if rvol_val is not None else "",
                "ADX": adx_v,
                "Setup_Score": score,
                "Setup_Grade": grade,
                "Candle_IST": fmt_candle_ist(cts),
                "Timestamp_IST": fmt_ist_short(cts),
                "Created_TS": int(cts.timestamp() * 1000),
                "Alert_Note": f"{scfg.get('name')} {note_extra}".strip()
            })

    # 1. RED BAR STRATEGY
    rb_cfg = strats["red_bar"]
    if strat_allowed(rb_cfg):
        cutoff_str = str(rb_cfg.get("cutoff_ist", "12:30"))
        blocks = _build_30m_blocks(today_df, start_hhmm=("09:00" if is_mcx else "09:15"))
        red_blk = next((b for b in blocks if b["start"].strftime("%H:%M") <= cutoff_str and b["Close"] < b["Open"]), None)
        if red_blk and red_blk["High"] > red_blk["Low"]:
            rng = red_blk["High"] - red_blk["Low"]
            fib56 = red_blk["Low"] + 0.56 * rng
            fib50 = red_blk["Low"] + 0.50 * rng
            fib44 = red_blk["Low"] + 0.44 * rng
            after_pos = int(today_df.index.searchsorted(red_blk["end"]))
            if after_pos < len(today_df):
                hits = _scan_breakout_retest_entries(today_df, after_pos, fib56, fib44, fib50, rb_cfg, is_mcx, cfg, require_mid_hold=True)
                emit("red_bar", rb_cfg, hits, f"(30m Red {red_blk['start'].strftime('%H:%M')} Fib {fib44:.1f}/{fib56:.1f})")

    # 2. EARLY BIRD STRATEGY
    eb_cfg = strats["early_bird"]
    if strat_allowed(eb_cfg) and len(today_df) >= 5:
        eb_idx = next((idx for idx in range(1, min(len(today_df) - 2, 24)) if float(today_df.iloc[idx]["Close"]) < float(today_df.iloc[idx]["Open"])), None)
        if eb_idx is not None:
            eb_row = today_df.iloc[eb_idx]
            eb_hi, eb_lo = float(eb_row["High"]), float(eb_row["Low"])
            if eb_hi > eb_lo:
                hits = _scan_breakout_retest_entries(today_df, eb_idx + 1, eb_hi, eb_lo, (eb_hi + eb_lo) / 2.0, eb_cfg, is_mcx, cfg, require_mid_hold=False)
                emit("early_bird", eb_cfg, hits, f"(5m Red {today_df.index[eb_idx].strftime('%H:%M')} {eb_lo:.1f}-{eb_hi:.1f})")

    # 3. MID-DAY STRATEGY
    md_cfg = strats["mid_day"]
    if strat_allowed(md_cfg):
        rs, re = str(md_cfg.get("ref_start", "12:45")), str(md_cfg.get("ref_end", "13:15"))
        sh, sm = map(int, rs.split(":"))
        eh, em = map(int, re.split(":"))
        t0 = today_df.index[0].replace(hour=sh, minute=sm, second=0, microsecond=0)
        t1 = today_df.index[0].replace(hour=eh, minute=em, second=0, microsecond=0)
        mid_sub = today_df[(today_df.index >= t0) & (today_df.index < t1)]
        if len(mid_sub) >= 4 and today_df.index[-1] >= t1:
            m_hi, m_lo = float(mid_sub["High"].max()), float(mid_sub["Low"].min())
            if m_hi > m_lo:
                rng = m_hi - m_lo
                fib56, fib50, fib44 = m_lo + 0.56 * rng, m_lo + 0.50 * rng, m_lo + 0.44 * rng
                after_pos = int(today_df.index.searchsorted(t1))
                if after_pos < len(today_df):
                    hits = _scan_breakout_retest_entries(today_df, after_pos, fib56, fib44, fib50, md_cfg, is_mcx, cfg, require_mid_hold=True)
                    emit("mid_day", md_cfg, hits, f"(Mid-Day {rs}-{re} Fib {fib44:.1f}/{fib56:.1f})")

    return out_signals

# ==================== 1D DAILY SWING ENGINE (MONEYFLOW PRO + 5 EMA ENTRY) ====================
def evaluate_daily_moneyflow_pro(df_1d):
    if df_1d.empty or len(df_1d) < 55:
        return None
    df = df_1d.copy()
    df["EMA5"]  = calc_ema(df["Close"], 5)
    df["EMA10"] = calc_ema(df["Close"], 10)
    df["EMA20"] = calc_ema(df["Close"], 20)
    df["EMA50"] = calc_ema(df["Close"], 50)
    df["ATR"]   = calc_atr(df, 14)
    df["ADX"]   = calc_adx(df, 14)
    df["RSI"]   = calc_rsi(df["Close"], 14)
    df["ST"]    = calc_supertrend(df, 10, 3.0)

    cur, prev = df.iloc[-1], df.iloc[-2]
    bull_now  = (cur["ST"] == 1) and (cur["Close"] > cur["EMA20"]) and (cur["EMA5"] > cur["EMA10"]) and (cur["ADX"] >= 15) and (cur["RSI"] >= 52)
    bull_prev = (prev["ST"] == 1) and (prev["Close"] > prev["EMA20"]) and (prev["EMA5"] > prev["EMA10"])
    bear_now  = (cur["ST"] == -1) and (cur["Close"] < cur["EMA20"]) and (cur["EMA5"] < cur["EMA10"]) and (cur["ADX"] >= 15) and (cur["RSI"] <= 48)
    bear_prev = (prev["ST"] == -1) and (prev["Close"] < prev["EMA20"]) and (prev["EMA5"] < prev["EMA10"])

    side = "BUY" if (bull_now and not bull_prev) else ("SELL" if (bear_now and not bear_prev) else None)
    if not side:
        return None

    sig_price = float(cur["Close"])
    ema5 = float(cur["EMA5"])
    atr = max(float(cur["ATR"]), sig_price * 0.005)
    if side == "BUY":
        raw_sl = float(cur["Low"])
        sl = max(raw_sl, ema5 - 1.5 * atr) if (ema5 - raw_sl) > 2.2 * atr else min(raw_sl, ema5 - 0.6 * atr)
    else:
        raw_sl = float(cur["High"])
        sl = min(raw_sl, ema5 + 1.5 * atr) if (raw_sl - ema5) > 2.2 * atr else max(raw_sl, ema5 + 0.6 * atr)

    risk = abs(ema5 - sl)
    if risk <= 0:
        return None

    score = min(98, int(74 + (8 if cur["ADX"] >= 22 else 0) + (8 if (side == "BUY" and cur["Close"] > cur["EMA50"]) or (side == "SELL" and cur["Close"] < cur["EMA50"]) else 0) + (6 if abs(cur["RSI"] - 50) >= 8 else 0)))
    return {
        "Side": side, "Signal_Price": round(sig_price, 2), "Entry_Price_5EMA": round(ema5, 2),
        "SL": round(sl, 2), "Risk": risk, "ADX": round(float(cur["ADX"]), 1), "RSI": round(float(cur["RSI"]), 1),
        "Setup_Score": score, "Setup_Grade": "A+" if score >= 88 else ("A" if score >= 78 else "B"),
        "Candle_Date": df.index[-1].strftime("%Y-%m-%d"), "Candle_IST": df.index[-1].strftime("%d-%b 1D"),
        "Timestamp_IST": fmt_ist_short(df.index[-1]), "Latest_Close": sig_price,
    }

def update_and_scan_daily_swing(universe, token, cfg, run_new_scan=False):
    """Evaluates 5 EMA entry & TP/SL strictly on trading days AFTER the signal candle date."""
    state = safe_load_json(SWING_STATE_FILE, [])
    if not isinstance(state, list):
        state = []
    today_iso = now_ist().strftime("%Y-%m-%d")
    pref = cfg.get("data_source_pref", "AUTO")
    open_syms = {(x["Symbol"], x["Side"]) for x in state if x.get("Entry_Status") in ("WAIT 5 EMA", "ENTERED", "TP 1 HIT")}

    if run_new_scan or not state:
        def _worker(item):
            sym, ikey, atype, sec, is_mcx = item
            df_1d = get_candles(sym, ikey, token, pref=pref, interval="1d", days_back=180)
            res = evaluate_daily_moneyflow_pro(df_1d)
            return (sym, atype, sec, is_mcx, res) if res else None

        with ThreadPoolExecutor(max_workers=10) as ex:
            for fut in as_completed([ex.submit(_worker, it) for it in universe]):
                try:
                    got = fut.result()
                    if not got:
                        continue
                    sym, atype, sec, is_mcx, res = got
                    if (sym, res["Side"]) in open_syms:
                        continue
                    tp1_rr = float(cfg.get("mcx_tp1_rr" if is_mcx else "nse_tp1_rr", 2.0))
                    ep, risk = res["Entry_Price_5EMA"], res["Risk"]
                    is_buy = (res["Side"] == "BUY")
                    tp1 = round(ep + tp1_rr * risk if is_buy else ep - tp1_rr * risk, 2)
                    tp2 = round(ep + (tp1_rr + 1.0) * risk if is_buy else ep - (tp1_rr + 1.0) * risk, 2)
                    state.insert(0, {
                        "Signal_ID": f"SWING1D|{sym}|{res['Side']}|{res['Candle_Date']}",
                        "Symbol": sym, "Type": atype, "Option_Category": "MCX" if is_mcx else "NSE",
                        "Sector": sec, "Side": res["Side"], "Timeframe": "1D",
                        "Strategy": "MoneyFlow Pro 1D", "Source": "MoneyFlow Pro 1D",
                        "LTP": res["Latest_Close"], "Signal_Price": res["Signal_Price"],
                        "Entry_Price_5EMA": ep, "Entry_Status": "WAIT 5 EMA", "Entry_Time_IST": "",
                        "SL": res["SL"], "Initial_SL": res["SL"], "TP1": tp1, "TP2": tp2,
                        "Breakeven_SL": "No", "Max_Move_Pts": 0.0, "Live_PnL_Pts": 0.0, "Live_PnL_Pct": 0.0,
                        "ADX": res["ADX"], "Setup_Score": res["Setup_Score"], "Setup_Grade": res["Setup_Grade"],
                        "Candle_Date": res["Candle_Date"], "Days_Waiting": 0,
                        "Candle_IST": res["Candle_IST"], "Timestamp_IST": res["Timestamp_IST"],
                        "Closed_Date": "", "Alert_Note": f"1D MoneyFlow Pro (RSI {res['RSI']})"
                    })
                    open_syms.add((sym, res["Side"]))
                except Exception:
                    pass

    ikey_lookup = {it[0]: it[1] for it in universe}
    kept = []
    for tr in state:
        st_prev = str(tr.get("Entry_Status", "WAIT 5 EMA")).upper()
        if st_prev in ("SL HIT", "TP 2 HIT", "BE EXIT", "EXPIRED"):
            cd = tr.get("Closed_Date") or today_iso
            try:
                if (datetime.strptime(today_iso, "%Y-%m-%d") - datetime.strptime(cd, "%Y-%m-%d")).days <= 3:
                    kept.append(tr)
            except Exception:
                kept.append(tr)
            continue

        df_1d = get_candles(tr["Symbol"], ikey_lookup.get(tr["Symbol"], ""), token, pref=pref, interval="1d", days_back=45)
        if not df_1d.empty:
            tr["LTP"] = round(float(df_1d.iloc[-1]["Close"]), 2)
            sig_dt = tr.get("Candle_Date", today_iso)
            bars_after = df_1d[df_1d.index.strftime("%Y-%m-%d") > sig_dt]

            # Strictly wait if no new trading day has started after the signal candle
            if not bars_after.empty:
                is_buy = (tr["Side"] == "BUY")
                ep = float(tr["Entry_Price_5EMA"])
                init_sl = float(tr.get("Initial_SL") or tr["SL"])
                tp1, tp2 = float(tr["TP1"]), float(tr["TP2"])

                cur_st = "WAIT 5 EMA"
                active_sl = init_sl
                be_flag = False
                max_mv = 0.0
                wait_days = 0
                entry_dt_lbl = tr.get("Entry_Time_IST", "")
                closed_dt = ""
                last_pnl = 0.0

                for bar_ts, bar in bars_after.iterrows():
                    hi, lo, cl = float(bar["High"]), float(bar["Low"]), float(bar["Close"])
                    b_iso = bar_ts.strftime("%Y-%m-%d")

                    if cur_st == "WAIT 5 EMA":
                        wait_days += 1
                        filled = (lo <= ep <= hi) or (is_buy and lo <= ep) or ((not is_buy) and hi >= ep)
                        if filled:
                            cur_st = "ENTERED"
                            if not entry_dt_lbl:
                                entry_dt_lbl = bar_ts.strftime("%d-%b 1D")
                            fav = (hi - ep) if is_buy else (ep - lo)
                            max_mv = max(max_mv, max(0.0, fav))
                            last_pnl = (cl - ep) if is_buy else (ep - cl)
                            if (is_buy and cl <= active_sl) or ((not is_buy) and cl >= active_sl):
                                cur_st = "SL HIT"
                                closed_dt = b_iso
                                last_pnl = -abs(ep - init_sl)
                                break
                        elif wait_days >= 3:
                            cur_st = "EXPIRED"
                            closed_dt = b_iso
                            break
                        continue

                    if cur_st in ("ENTERED", "TP 1 HIT"):
                        fav = (hi - ep) if is_buy else (ep - lo)
                        max_mv = max(max_mv, max(0.0, fav))
                        last_pnl = (cl - ep) if is_buy else (ep - cl)

                        if (is_buy and lo <= active_sl) or ((not is_buy) and hi >= active_sl):
                            cur_st = "BE EXIT" if be_flag else "SL HIT"
                            closed_dt = b_iso
                            last_pnl = 0.0 if be_flag else -abs(ep - init_sl)
                            break
                        if (is_buy and hi >= tp2) or ((not is_buy) and lo <= tp2):
                            cur_st = "TP 2 HIT"
                            be_flag = True
                            active_sl = ep
                            closed_dt = b_iso
                            last_pnl = abs(tp2 - ep)
                            break
                        if (is_buy and hi >= tp1) or ((not is_buy) and lo <= tp1):
                            cur_st = "TP 1 HIT"
                            be_flag = True
                            active_sl = ep

                tr["Entry_Status"] = cur_st
                tr["SL"] = round(active_sl, 2)
                tr["Breakeven_SL"] = "Yes" if be_flag else "No"
                tr["Days_Waiting"] = wait_days
                tr["Entry_Time_IST"] = entry_dt_lbl
                tr["Max_Move_Pts"] = round(max_mv, 2)
                tr["Live_PnL_Pts"] = round(last_pnl, 2)
                tr["Live_PnL_Pct"] = round((last_pnl / ep) * 100.0, 2) if ep > 0 else 0.0
                if closed_dt:
                    tr["Closed_Date"] = closed_dt

        kept.append(tr)

    kept = kept[:80]
    safe_save_json(SWING_STATE_FILE, kept)
    return kept

# ==================== OPTION CHAIN ENGINE (3-LAYER OI + DELTA & IV) ====================
def fetch_all_option_chains(token, oc_expiries, mcx_fut):
    if not token:
        return {}, {}
    today_iso = now_ist().strftime("%Y-%m-%d")
    oi_state = safe_load_json(OI_STATE_FILE, {"date": today_iso, "open": {}, "peak": {}})
    if oi_state.get("date") != today_iso:
        oi_state = {"date": today_iso, "open": {}, "peak": {}}

    hdr = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
    targets = []
    for name, info in MAJOR_INDICES.items():
        if info["oc"] and name in oc_expiries:
            targets.append((name, info["ikey"], oc_expiries[name], "NSE"))
    for disp, _ in MCX_TARGETS:
        if disp in mcx_fut and disp in oc_expiries:
            targets.append((disp, mcx_fut[disp], oc_expiries[disp], "MCX"))

    oc_map, opt_ikeys = {}, {}
    ts_short = fmt_ist_short()

    for sym, spot_ikey, exp_date, cat in targets:
        try:
            r = SESSION.get(
                "https://api.upstox.com/v2/option/chain",
                params={"instrument_key": spot_ikey, "expiry_date": exp_date},
                headers=hdr, timeout=14
            )
            if not r.ok:
                continue
            rows = r.json().get("data") or []
            if not rows:
                continue
            spot = float(rows[0].get("underlying_spot_price") or 0)
            rows.sort(key=lambda x: float(x.get("strike_price") or 0))
            atm_idx = min(range(len(rows)), key=lambda i: abs(float(rows[i]["strike_price"]) - spot))
            window = rows[max(0, atm_idx - 5): min(len(rows), atm_idx + 6)]

            strikes = []
            ce_tot = pe_tot = ce_chg_tot = pe_chg_tot = 0
            for w in window:
                st_p = float(w["strike_price"])
                st_num = int(st_p) if st_p.is_integer() else st_p
                co = w.get("call_options") or {}
                po = w.get("put_options") or {}
                cmd, pmd = co.get("market_data") or {}, po.get("market_data") or {}
                cgr, pgr = co.get("option_greeks") or {}, po.get("option_greeks") or {}

                ce_oi, ce_prev = int(cmd.get("oi") or 0), int(cmd.get("prev_oi") or 0)
                pe_oi, pe_prev = int(pmd.get("oi") or 0), int(pmd.get("prev_oi") or 0)
                ce_chg, pe_chg = ce_oi - ce_prev, pe_oi - pe_prev
                ce_tot += ce_oi; pe_tot += pe_oi; ce_chg_tot += ce_chg; pe_chg_tot += pe_chg

                ck, pk = f"{sym}|{st_num}|CE", f"{sym}|{st_num}|PE"
                ce_open = int(oi_state["open"].setdefault(ck, ce_oi))
                pe_open = int(oi_state["open"].setdefault(pk, pe_oi))
                ce_peak = max(int(oi_state["peak"].get(ck, 0)), ce_oi, ce_open)
                pe_peak = max(int(oi_state["peak"].get(pk, 0)), pe_oi, pe_open)
                oi_state["peak"][ck] = ce_peak; oi_state["peak"][pk] = pe_peak

                ce_fade = round(((ce_peak - ce_oi) / ce_peak) * 100.0, 1) if ce_peak > 0 else 0.0
                pe_fade = round(((pe_peak - pe_oi) / pe_peak) * 100.0, 1) if pe_peak > 0 else 0.0

                strikes.append({
                    "strike": st_num, "is_atm": (st_p == float(rows[atm_idx]["strike_price"])),
                    "ce_ikey": co.get("instrument_key", ""), "pe_ikey": po.get("instrument_key", ""),
                    "ce_ltp": round(float(cmd.get("ltp") or 0), 2), "pe_ltp": round(float(pmd.get("ltp") or 0), 2),
                    "ce_oi": ce_oi, "ce_prev_oi": ce_prev, "ce_chg": ce_chg,
                    "ce_open_oi": ce_open, "ce_peak_oi": ce_peak, "ce_fade_pct": ce_fade,
                    "ce_delta": round(float(cgr.get("delta")), 2) if cgr.get("delta") is not None else None,
                    "ce_iv": round(float(cgr.get("iv")), 1) if cgr.get("iv") is not None else None,
                    "pe_oi": pe_oi, "pe_prev_oi": pe_prev, "pe_chg": pe_chg,
                    "pe_open_oi": pe_open, "pe_peak_oi": pe_peak, "pe_fade_pct": pe_fade,
                    "pe_delta": round(float(pgr.get("delta")), 2) if pgr.get("delta") is not None else None,
                    "pe_iv": round(float(pgr.get("iv")), 1) if pgr.get("iv") is not None else None,
                })

            if not strikes:
                continue

            mp_strike = strikes[len(strikes)//2]["strike"]
            best_pain = float("inf")
            for cand in strikes:
                k_p = cand["strike"]
                pain = sum(max(0, k_p - s["strike"]) * s["ce_oi"] + max(0, s["strike"] - k_p) * s["pe_oi"] for s in strikes)
                if pain < best_pain:
                    best_pain = pain; mp_strike = k_p

            sup = max(strikes, key=lambda x: x["pe_oi"])
            res = max(strikes, key=lambda x: x["ce_oi"])
            sup_pk = max(strikes, key=lambda x: x["pe_peak_oi"])
            res_pk = max(strikes, key=lambda x: x["ce_peak_oi"])

            call_unw = res_pk["ce_peak_oi"] > 0 and res_pk["ce_fade_pct"] >= 15.0
            put_unw  = sup_pk["pe_peak_oi"] > 0 and sup_pk["pe_fade_pct"] >= 15.0
            trap_alert, trap_note = "", ""
            if call_unw and (not put_unw or res_pk["ce_fade_pct"] >= sup_pk["pe_fade_pct"]):
                trap_alert, trap_note = "CALL_UNWINDING", f"{res_pk['strike']} CE -{res_pk['ce_fade_pct']}% from Peak"
            elif put_unw:
                trap_alert, trap_note = "PUT_UNWINDING", f"{sup_pk['strike']} PE -{sup_pk['pe_fade_pct']}% from Peak"

            pcr = round(pe_tot / ce_tot, 2) if ce_tot > 0 else 0.0
            bias = "NEUTRAL"
            if (pcr >= 1.15 and pe_chg_tot >= ce_chg_tot) or (pe_chg_tot > ce_chg_tot * 1.25 and pcr >= 0.90):
                bias = "BULLISH"
            elif (pcr <= 0.85 and ce_chg_tot >= pe_chg_tot) or (ce_chg_tot > pe_chg_tot * 1.25 and pcr <= 1.10):
                bias = "BEARISH"

            atm_row = next((s for s in strikes if s["is_atm"]), strikes[len(strikes)//2])
            oc_map[sym] = {
                "category": cat, "spot_ikey": spot_ikey, "expiry": exp_date, "spot": round(spot, 2),
                "atm_strike": atm_row["strike"], "pcr": pcr, "max_pain": mp_strike, "bias": bias,
                "ce_oi_total": ce_tot, "pe_oi_total": pe_tot,
                "ce_oi_chg_total": ce_chg_tot, "pe_oi_chg_total": pe_chg_tot,
                "support_strike": sup["strike"], "support_oi": sup["pe_oi"], "support_open_oi": sup["pe_open_oi"],
                "support_peak_oi": sup["pe_peak_oi"], "support_fade_pct": sup["pe_fade_pct"],
                "resistance_strike": res["strike"], "resistance_oi": res["ce_oi"], "resistance_open_oi": res["ce_open_oi"],
                "resistance_peak_oi": res["ce_peak_oi"], "resistance_fade_pct": res["ce_fade_pct"],
                "call_unwinding": call_unw, "put_unwinding": put_unw, "trap_alert": trap_alert, "trap_note": trap_note,
                "timestamp_ist": ts_short, "strikes": strikes
            }
            if atm_row["ce_ikey"]:
                opt_ikeys[f"{sym} {atm_row['strike']} CE"] = (atm_row["ce_ikey"], cat, atm_row["ce_ltp"])
            if atm_row["pe_ikey"]:
                opt_ikeys[f"{sym} {atm_row['strike']} PE"] = (atm_row["pe_ikey"], cat, atm_row["pe_ltp"])
        except Exception as e:
            print(f"[OptionChain] {sym} skipped: {e}")

    safe_save_json(OI_STATE_FILE, oi_state)
    return oc_map, opt_ikeys

# ==================== LEVEL 1 STEALTH AI BRAIN, JOURNAL & EOD SUMMARY ====================
def train_ai_brain(cfg):
    rows = []
    if os.path.exists(JOURNAL_FILE):
        try:
            with open(JOURNAL_FILE, "r", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
        except Exception:
            rows = []
    closed = [r for r in rows if str(r.get("Entry_Status", "")).upper() in ("SL HIT", "TP 1 HIT", "TP 2 HIT", "BE EXIT", "EMA10 EXIT", "EOD CLOSED")]
    tp = [r for r in closed if "TP" in str(r.get("Entry_Status", "")).upper() or str(r.get("Entry_Status", "")).upper() == "EMA10 EXIT"]
    sl = [r for r in closed if str(r.get("Entry_Status", "")).upper() == "SL HIT"]
    base_wr = round((len(tp) / (len(tp) + len(sl))) * 100.0, 1) if (len(tp) + len(sl)) > 0 else 58.0

    # Compute real Near-Miss & Avg Max R on SL trades
    nm_cnt, sum_r, r_cnt = 0, 0.0, 0
    for r in sl:
        try:
            ep = float(r.get("Entry_Price_5EMA") or r.get("Signal_Price") or 0)
            sl_p = float(r.get("SL") or 0)
            mv = float(r.get("Max_Move_Pts") or 0)
            risk = abs(ep - sl_p)
            if risk > 0:
                ra = mv / risk
                sum_r += ra; r_cnt += 1
                if ra >= 1.0:
                    nm_cnt += 1
        except Exception:
            pass
    nm_pct = round((nm_cnt / len(sl)) * 100.0, 1) if sl else 0.0
    avg_max_r = round(sum_r / r_cnt, 2) if r_cnt else 0.0

    sec_map = {}
    for r in closed:
        sec = r.get("Sector") or "Others"
        sec_map.setdefault(sec, [0, 0])
        st = str(r.get("Entry_Status", "")).upper()
        if "TP" in st or st == "EMA10 EXIT":
            sec_map[sec][0] += 1
        elif st == "SL HIT":
            sec_map[sec][1] += 1

    sec_stats = [
        {"key": k, "wins": v[0], "losses": v[1], "win_rate": round(v[0] / (v[0] + v[1]) * 100.0, 1)}
        for k, v in sec_map.items() if (v[0] + v[1]) >= 2
    ]
    brain = {
        "enabled": bool(cfg.get("ai_ml_enabled", True)),
        "engine": "Empirical Bayesian v22.4",
        "mode": cfg.get("ai_ml_mode", "SHADOW"),
        "min_win_prob": int(cfg.get("ai_min_win_prob", 55)),
        "total_closed": len(closed), "tp_hits": len(tp), "sl_hits": len(sl),
        "overall_win_rate": base_wr, "near_miss_count": nm_cnt, "near_miss_pct": nm_pct,
        "avg_max_r_on_sl": avg_max_r, "suggested_tp1_rr": cfg.get("nse_tp1_rr", 2.0),
        "sl_prone_sectors": sorted([x for x in sec_stats if x["win_rate"] < 45], key=lambda x: x["win_rate"])[:4],
        "top_win_sectors": sorted([x for x in sec_stats if x["win_rate"] >= 60], key=lambda x: -x["win_rate"])[:4],
        "sl_prone_times": [], "updated_at_ist": fmt_ist_short()
    }
    return brain, sec_map

def score_signals_ai(signals, brain, sec_map, cfg):
    base = brain.get("overall_win_rate", 58.0)
    min_p = int(cfg.get("ai_min_win_prob", 55))
    mode = str(cfg.get("ai_ml_mode", "SHADOW")).upper()
    for s in signals:
        prob = base
        sec = s.get("Sector", "Others")
        if sec in sec_map and sum(sec_map[sec]) >= 3:
            w, l = sec_map[sec]
            prob = 0.55 * base + 0.45 * (w / (w + l) * 100.0)
        if float(s.get("ADX") or 0) >= 22:
            prob += 4.5
        if s.get("R_Factor") not in ("", None) and float(s["R_Factor"]) >= 1.5:
            prob += 4.0
        prob = round(min(94.0, max(25.0, prob)), 1)
        s["AI_Win_Prob"] = prob
        s["AI_Risk_Note"] = "High Edge" if prob >= 68 else ("Watch SL" if prob < min_p else "Normal")
        s["AI_Stealth_Block"] = bool(cfg.get("ai_ml_enabled") and mode == "STEALTH_FILTER" and prob < min_p)

def sync_journal_csv(signals_5m, signals_1d, cfg):
    """Preserves newest-first order without flipping the CSV on every scan."""
    existing = {}
    if os.path.exists(JOURNAL_FILE):
        try:
            with open(JOURNAL_FILE, "r", encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    if row.get("Signal_ID"):
                        existing[row["Signal_ID"]] = row
        except Exception:
            pass

    today_disp = now_ist().strftime("%d-%b-%Y")
    now_disp = fmt_ist_short()
    new_tg_alerts = []
    brand_new_rows = []

    for s in (signals_5m + signals_1d):
        sid = s["Signal_ID"]
        prev = existing.get(sid)
        prev_st = prev.get("Entry_Status") if prev else None
        cur_st = s.get("Entry_Status", "PENDING_5EMA")
        tg_sent = prev.get("Telegram_Sent", "No") if prev else "No"

        if not s.get("AI_Stealth_Block"):
            if cur_st == "ENTERED" and tg_sent != "Yes":
                new_tg_alerts.append(s)
                tg_sent = "Yes"
            elif cur_st == "PENDING_5EMA" and cfg.get("send_headsup_alerts") and prev is None:
                new_tg_alerts.append(s)
                tg_sent = "HeadsUp"
            elif cfg.get("send_status_alerts") and prev_st and prev_st != cur_st and cur_st in ("TP 1 HIT", "TP 2 HIT", "SL HIT", "BE EXIT", "EMA10 EXIT"):
                new_tg_alerts.append(s)

        row_obj = {
            "Signal_ID": sid,
            "Date_IST": prev["Date_IST"] if prev and prev.get("Date_IST") else today_disp,
            "Candle_Time_IST": s.get("Candle_IST", ""),
            "Logged_At_IST": prev["Logged_At_IST"] if prev and prev.get("Logged_At_IST") else now_disp,
            "Timeframe": s.get("Timeframe", "5M"),
            "Type": s.get("Type", "STOCK"),
            "Sector": s.get("Sector", ""),
            "Symbol": s.get("Symbol", ""),
            "Side": s.get("Side", ""),
            "Setup_Score": s.get("Setup_Score", ""),
            "Setup_Grade": s.get("Setup_Grade", ""),
            "Signal_Price": s.get("Signal_Price", ""),
            "Entry_Status": cur_st,
            "Entry_Price_5EMA": s.get("Entry_Price_5EMA", ""),
            "Entry_Time_IST": s.get("Entry_Time_IST", ""),
            "SL": s.get("SL", ""),
            "TP1": s.get("TP1", ""),
            "TP2": s.get("TP2", ""),
            "Breakeven_SL": s.get("Breakeven_SL", "No"),
            "Max_Move_Pts": s.get("Max_Move_Pts", ""),
            "Dist_To_TP1_Before_SL": s.get("Dist_To_TP1_Before_SL", ""),
            "EOD_PnL_Pts": s.get("EOD_PnL_Pts", s.get("Live_PnL_Pts", "")),
            "R_Factor": s.get("R_Factor", ""),
            "ADX": s.get("ADX", ""),
            "Telegram_Sent": tg_sent,
            "Trade_Tag": prev.get("Trade_Tag", "Paper") if prev else "Paper",
            "Alert_Note": s.get("Alert_Note", "")
        }
        if prev is None:
            brand_new_rows.append(row_obj)
        else:
            existing[sid] = row_obj

    final_rows = (brand_new_rows + list(existing.values()))[:1500]
    with open(JOURNAL_FILE, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=JOURNAL_COLUMNS)
        w.writeheader()
        for row in final_rows:
            w.writerow({k: row.get(k, "") for k in JOURNAL_COLUMNS})

    if new_tg_alerts:
        lines = [f"⚡ *MoneyFlow v22.4 Signal Update*", f"🕒 {fmt_ist_full()}", "━━━━━━━━━━━━━━━━━━━━"]
        for s in new_tg_alerts[:15]:
            emo = "🟢" if s["Side"] == "BUY" else "🔴"
            lines.append(
                f"{emo} *{s['Symbol']}* [{s['Timeframe']} • {s.get('Strategy','')}]\n"
                f"  Side: *{s['Side']}* | Status: `{s['Entry_Status']}` | Entry: `{s['Entry_Price_5EMA']}`\n"
                f"  SL: `{s['SL']}` | TP1: `{s['TP1']}` | TP2: `{s['TP2']}`"
            )
        send_telegram("\n".join(lines))
    return final_rows

def maybe_send_eod_summary(journal_rows, cfg, prev_sent_date):
    """Sends a clean EOD performance summary to Telegram strictly once per weekday after 15:30 IST."""
    now = now_ist()
    today_iso = now.strftime("%Y-%m-%d")
    if not cfg.get("send_eod_summary", True):
        return prev_sent_date
    if prev_sent_date == today_iso or now.weekday() >= 5:
        return prev_sent_date
    if now.hour < 15 or (now.hour == 15 and now.minute < 30):
        return prev_sent_date

    today_disp = now.strftime("%d-%b-%Y")
    today_rows = [r for r in journal_rows if r.get("Date_IST") == today_disp and r.get("Timeframe") == "5M"]
    if not today_rows:
        return today_iso

    tp_cnt = sl_cnt = be_cnt = ent_cnt = 0
    best_sym, best_pnl = "", -1e9
    for r in today_rows:
        st = str(r.get("Entry_Status", "")).upper()
        if st in ("ENTERED", "TP 1 HIT", "TP 2 HIT", "SL HIT", "BE EXIT", "EMA10 EXIT"):
            ent_cnt += 1
        if "TP" in st or st == "EMA10 EXIT":
            tp_cnt += 1
        elif st == "SL HIT":
            sl_cnt += 1
        elif st == "BE EXIT":
            be_cnt += 1
        try:
            pnl = float(r.get("EOD_PnL_Pts") or 0)
            if pnl > best_pnl:
                best_pnl = pnl; best_sym = f"{r.get('Symbol')} ({r.get('Side')})"
        except Exception:
            pass

    wr = round((tp_cnt / (tp_cnt + sl_cnt)) * 100.0, 1) if (tp_cnt + sl_cnt) > 0 else 0.0
    lines = [
        f"📊 *MoneyFlow v22.4 — EOD Performance Summary*",
        f"📅 {today_disp} | 🕒 {fmt_ist_short(now)}",
        "━━━━━━━━━━━━━━━━━━━━",
        f"• Total 5M Setups: *{len(today_rows)}* | Entered: *{ent_cnt}*",
        f"• 🟢 TP / 10EMA Wins: *{tp_cnt}* | 🔴 SL Hits: *{sl_cnt}* | ⚖️ Cost-to-Cost BE: *{be_cnt}*",
        f"• 🎯 Accuracy (Win Rate): *{wr}%*"
    ]
    if best_sym and best_pnl > 0:
        lines.append(f"• 🏆 Top Performer: *{best_sym}* (`+{best_pnl:.2f}` pts)")
    if send_telegram("\n".join(lines)):
        return today_iso
    return prev_sent_date

# ==================== MAIN ORCHESTRATOR ====================
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", default=os.getenv("SCAN_MODE", os.getenv("EVENT_TYPE", "5m")))
    args, _ = parser.parse_known_args()
    mode = str(args.mode or "5m").lower()
    run_swing_scan = ("1h" in mode) or ("1d" in mode) or ("swing" in mode) or (now_ist().hour == 15 and now_ist().minute >= 35)

    cfg = load_portal_config()
    token, tok_meta = load_upstox_token()
    prev_portal = safe_load_json(PORTAL_DATA_FILE, {})
    pref = cfg.get("data_source_pref", "AUTO")
    today_iso = now_ist().strftime("%Y-%m-%d")

    print(f"[MoneyFlow v22.4] Starting scan (mode={mode}, token={'YES' if token else 'NO'})...")
    nse_eq, nse_fut, mcx_fut, fno_symbols, oc_expiries = load_upstox_instruments(token)

    if not nse_eq:
        nse_eq = {sym: "" for sym in list(STOCK_TO_SECTOR.keys())[:90]}
        fno_symbols = set(nse_eq.keys())

    unmapped_others = sorted([s for s in fno_symbols if s not in STOCK_TO_SECTOR])

    # 1. Fetch 5m candles for NSE F&O Stocks -> Smart Money Flow & RVOL
    stock_flows, sec_agg, stock_dfs = [], {}, {}
    ts_short = fmt_ist_short()

    def _fetch_stock(sym):
        return sym, get_candles(sym, nse_eq.get(sym, ""), token, pref=pref, interval="5m", days_back=6)

    with ThreadPoolExecutor(max_workers=14) as ex:
        for fut in as_completed([ex.submit(_fetch_stock, s) for s in sorted(nse_eq.keys())]):
            try:
                sym, df = fut.result()
                if df.empty or len(df) < 10:
                    continue
                stock_dfs[sym] = df
                last_d = df.index[-1].date()
                tdf = df[df.index.date == last_d]
                prev_df = df[df.index.date < last_d]
                if tdf.empty:
                    continue
                ltp = float(tdf.iloc[-1]["Close"])
                prev_close = float(prev_df.iloc[-1]["Close"]) if not prev_df.empty else float(tdf.iloc[0]["Open"])
                chg_pct = ((ltp - prev_close) / prev_close) * 100.0 if prev_close > 0 else 0.0
                vol_today = float(tdf["Volume"].sum())
                turnover_cr = (ltp * vol_today) / 1e7
                signed_flow = turnover_cr * (1.0 if chg_pct >= 0 else -1.0) * min(2.0, abs(chg_pct) / 1.5 + 0.25)

                avg_v = float(df["Volume"].tail(80).mean()) or 1.0
                rvol = float(tdf["Volume"].tail(3).mean()) / avg_v
                sec = STOCK_TO_SECTOR.get(sym, "Others")

                stock_flows.append({
                    "Symbol": sym, "Sector": sec, "LTP": round(ltp, 2), "Chg_Pct": round(chg_pct, 2),
                    "RVOL": round(rvol, 2), "Turnover_Cr": round(turnover_cr, 2),
                    "Net_Flow_Cr": round(signed_flow, 2), "Volume": int(vol_today),
                    "Timestamp_IST": ts_short
                })
                sec_agg.setdefault(sec, []).append((signed_flow, chg_pct, rvol, sym, turnover_cr))
            except Exception:
                pass

    prev_snaps = prev_portal.get("sector_flow_snapshots") if prev_portal.get("date_iso") == today_iso else []
    if not isinstance(prev_snaps, list):
        prev_snaps = []
    cur_sec_map, sectors = {}, []
    for sec, vals in sec_agg.items():
        net_f = round(sum(v[0] for v in vals), 2)
        avg_c = round(sum(v[1] for v in vals) / len(vals), 2)
        avg_r = round(sum(v[2] for v in vals) / len(vals), 2)
        leader = max(vals, key=lambda v: abs(v[0]))[3]
        cur_sec_map[sec] = net_f
        fresh_15m = None
        if prev_snaps:
            ref_snap = prev_snaps[max(0, len(prev_snaps) - 3)]
            if isinstance(ref_snap, dict) and sec in ref_snap:
                fresh_15m = round(net_f - float(ref_snap[sec]), 2)
        sectors.append({
            "Sector": sec, "Net_Money_Flow_Cr": net_f, "Avg_Chg_Pct": avg_c,
            "Avg_RVOL": avg_r, "Top_Leader": leader, "Stock_Count": len(vals),
            "Fresh_15m_Cr": fresh_15m
        })
    sectors.sort(key=lambda x: x["Net_Money_Flow_Cr"], reverse=True)
    prev_snaps.append(cur_sec_map)
    prev_snaps = prev_snaps[-30:]

    top_n = int(cfg.get("top_sectors", 5))
    top_bull = [s["Sector"] for s in sectors if s["Net_Money_Flow_Cr"] > 0][:top_n]
    top_bear = [s["Sector"] for s in reversed(sectors) if s["Net_Money_Flow_Cr"] < 0][:top_n]
    top_rvol_movers = sorted(stock_flows, key=lambda x: x["RVOL"], reverse=True)[:10]

    mf_hist = prev_portal.get("moneyflow_history") if prev_portal.get("date_iso") == today_iso else []
    if not isinstance(mf_hist, list):
        mf_hist = []
    inflow = sum(s["Net_Money_Flow_Cr"] for s in sectors if s["Net_Money_Flow_Cr"] > 0)
    outflow = sum(abs(s["Net_Money_Flow_Cr"]) for s in sectors if s["Net_Money_Flow_Cr"] < 0)
    bull_pct = round((inflow / (inflow + outflow)) * 100.0, 1) if (inflow + outflow) > 0 else 50.0
    mf_hist.append({"time": now_ist().strftime("%H:%M"), "bull_pct": bull_pct})
    mf_hist = mf_hist[-80:]

    # 2. Option Chain (3-Layer OI + Live Delta & IV)
    oc_map, opt_ikeys = fetch_all_option_chains(token, oc_expiries, mcx_fut)

    # 3. 5-Minute Active Signals — EXCLUSIVELY Red Bar, Early Bird & Mid-Day
    rvol_lookup = {x["Symbol"]: x["RVOL"] for x in stock_flows}
    signals_5m = []

    for sym, df in stock_dfs.items():
        signals_5m.extend(run_three_strategies_on_df(
            df, sym, "STOCK", STOCK_TO_SECTOR.get(sym, "Others"), False, rvol_lookup.get(sym), cfg, set(top_bull), set(top_bear), bull_pct=bull_pct
        ))

    extra_targets = []
    for name, info in MAJOR_INDICES.items():
        if info["oc"]:
            extra_targets.append((name, info["ikey"], "INDEX", "Major Index", False))
    for flbl, fikey in nse_fut.items():
        extra_targets.append((flbl, fikey, "FUTURE", "Index Futures", False))
    for mlbl, mikey in mcx_fut.items():
        extra_targets.append((mlbl, mikey, "COMMODITY", "MCX Commodity", True))
    for osym, (oikey, ocat, _) in opt_ikeys.items():
        extra_targets.append((osym, oikey, "OPTION", "MCX Options" if ocat == "MCX" else "Index Options", ocat == "MCX"))

    def _run_extra(item):
        sym, ikey, atype, sec, is_mcx = item
        df = get_candles(sym, ikey, token, pref=pref, interval="5m", days_back=5)
        if df.empty:
            return []
        rv = round(float(df["Volume"].tail(3).mean()) / (float(df["Volume"].tail(60).mean()) or 1.0), 2) if df["Volume"].sum() > 0 else None
        return run_three_strategies_on_df(df, sym, atype, sec, is_mcx, rv, cfg, set(top_bull), set(top_bear), bull_pct=bull_pct)

    with ThreadPoolExecutor(max_workers=10) as ex:
        for fut in as_completed([ex.submit(_run_extra, it) for it in extra_targets]):
            try:
                signals_5m.extend(fut.result() or [])
            except Exception:
                pass

    signals_5m.sort(key=lambda x: x.get("Created_TS", 0), reverse=True)

    # 4. Daily (1D) Swing Signal
    swing_universe = [(s, nse_eq.get(s, ""), "STOCK", STOCK_TO_SECTOR.get(s, "Others"), False) for s in sorted(nse_eq.keys())]
    for name, info in MAJOR_INDICES.items():
        if info["oc"]:
            swing_universe.append((name, info["ikey"], "INDEX", "Major Index", False))
    for mlbl, mikey in mcx_fut.items():
        swing_universe.append((mlbl, mikey, "COMMODITY", "MCX Commodity", True))

    signals_1d = update_and_scan_daily_swing(swing_universe, token, cfg, run_new_scan=run_swing_scan)

    # 5. Stealth AI Scoring, Trade Journal Sync & Automated EOD Summary
    ai_brain, sec_map = train_ai_brain(cfg)
    score_signals_ai(signals_5m, ai_brain, sec_map, cfg)
    score_signals_ai(signals_1d, ai_brain, sec_map, cfg)
    journal_rows = sync_journal_csv(signals_5m, signals_1d, cfg)
    eod_sent_date = maybe_send_eod_summary(journal_rows, cfg, prev_portal.get("eod_summary_sent_date", ""))

    # 6. Instrument Keys Map
    instrument_keys = {name: info["ikey"] for name, info in MAJOR_INDICES.items()}
    instrument_keys.update(nse_eq)
    instrument_keys.update(nse_fut)
    instrument_keys.update(mcx_fut)
    for osym, (oikey, _, _) in opt_ikeys.items():
        instrument_keys[osym] = oikey

    portal_payload = {
        "version": "22.4",
        "date_iso": today_iso,
        "updated_at_ist": fmt_ist_full(),
        "eod_summary_sent_date": eod_sent_date,
        "sectors": sectors,
        "stock_flows": stock_flows,
        "top_bullish_sectors": top_bull,
        "top_bearish_sectors": top_bear,
        "top_rvol_movers": top_rvol_movers,
        "moneyflow_history": mf_hist,
        "sector_flow_snapshots": prev_snaps,
        "mcx_ticker_symbols": list(mcx_fut.keys()),
        "option_chain_bias": oc_map,
        "signals_5m": signals_5m,
        "signals_1h": signals_1d,
        "instrument_keys": instrument_keys,
        "unmapped_others": unmapped_others,
        "ai_brain": ai_brain,
        "token_status": {
            "active": bool(token),
            "updated_at_ist": tok_meta.get("updated_at_ist", ""),
            "updated_iso": tok_meta.get("updated_iso", ""),
            "validity_days": int(tok_meta.get("validity_days", 30))
        }
    }
    safe_save_json(PORTAL_DATA_FILE, portal_payload)
    print(f"[MoneyFlow v22.4] Done! Sectors={len(sectors)} | 5M={len(signals_5m)} | 1D={len(signals_1d)} | OC={len(oc_map)} | Bull%={bull_pct}")

if __name__ == "__main__":
    main()
