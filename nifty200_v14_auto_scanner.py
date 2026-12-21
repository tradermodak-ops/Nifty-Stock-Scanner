#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MoneyFlow 3D Portal v22.6 — Final Audited Scanner Engine
Includes:
- Version synced to v22.6 across Telegram Signal Alerts, EOD Summary & portal_data.json
- AUTO Sentiment Mode (bull_pct >= 55% BUY only, <= 45% SELL only)
- Automated 3:30 PM IST Telegram EOD Summary (strictly once per weekday)
- 1D Swing next-day 5 EMA fill & TP/SL tracking (zero same-day false fills)
- Newest-first trade_journal.csv sync (never reverses history)
- Real Near-Miss & Avg Max R computation in Level 1 AI Brain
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
SESSION.headers.update({"User-Agent": "MoneyFlow-v22.6-Scanner"})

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
        opens, highs, lows, closes = q.get("open") or [], q.get("high") or [], q.get("low") or [], q.get("close") or []
        vols = q.get("volume") or []
        if not ts or not opens:
            return pd.DataFrame()
        rows = []
        for i, t in enumerate(ts):
            if i >= len(opens) or i >= len(highs) or i >= len(lows) or i >= len(closes):
                continue
            o, h, l, c = opens[i], highs[i], lows[i], closes[i]
            v = vols[i] if i < len(vols) and vols[i] is not None else 0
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
    n = len(df)
    if n == 0:
        return pd.Series(dtype=int)
    atr = calc_atr(df, period)
    hl2 = (df["High"] + df["Low"]) / 2.0
    ub = (hl2 + mult * atr).to_numpy(dtype=float)
    lb = (hl2 - mult * atr).to_numpy(dtype=float)
    cl = df["Close"].to_numpy(dtype=float)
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
                    "Initial_SL": round(sl_lvl, 2),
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
    rb_cfg = strats.get("red_bar", DEFAULT_STRATEGIES["red_bar"])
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
    eb_cfg = strats.get("early_bird", DEFAULT_STRATEGIES["early_bird"])
    if strat_allowed(eb_cfg) and len(today_df) >= 5:
        eb_idx = next((idx for idx in range(1, min(len(today_df) - 2, 24)) if float(today_df.iloc[idx]["Close"]) < float(today_df.iloc[idx]["Open"])), None)
        if eb_idx is not None:
            eb_row = today_df.iloc[eb_idx]
            eb_hi, eb_lo = float(eb_row["High"]), float(eb_row["Low"])
            if eb_hi > eb_lo:
                hits = _scan_breakout_retest_entries(today_df, eb_idx + 1, eb_hi, eb_lo, (eb_hi + eb_lo) / 2.0, eb_cfg, is_mcx, cfg, require_mid_hold=False)
                emit("early_bird", eb_cfg, hits, f"(5m Red {today_df.index[eb_idx].strftime('%H:%M')} {eb_lo:.1f}-{eb_hi:.1f})")

    # 3. MID-DAY STRATEGY
    md_cfg = strats.get("mid_day", DEFAULT_STRATEGIES["mid_day"])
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
    seen_ids = {x.get("Signal_ID") for x in state if x.get("Signal_ID")}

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
                    sig_id = f"SWING1D|{sym}|{res['Side']}|{res['Candle_Date']}"
                    if (sym, res["Side"]) in open_syms or sig_id in seen_ids:
                        continue
                    tp1_rr = float(cfg.get("mcx_tp1_rr" if is_mcx else "nse_tp1_rr", 2.0))
                    ep, risk = res["Entry_Price_5EMA"], res["Risk"]
                    is_buy = (res["Side"] == "BUY")
                    tp1 = round(ep + tp1_rr * risk if is_buy else ep - tp1_rr * risk, 2)
                    tp2 = round(ep + (tp1_rr + 1.0) * risk if is_buy else ep - (tp1_rr + 1.0) * risk, 2)
                    state.insert(0, {
                        "Signal_ID": sig_id,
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
                    seen_ids.add(sig_id)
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
import re

# ==================== OPTION CHAIN (3-LAYER OI + TRAP ALERT + DELTA & IV) ====================
def calc_max_pain(strike_oi_list):
    """strike_oi_list: [(strike, ce_oi, pe_oi), ...]"""
    if not strike_oi_list:
        return 0
    best_strike, min_pain = strike_oi_list[0][0], None
    for cand, _, _ in strike_oi_list:
        pain = 0.0
        for k, ce_oi, pe_oi in strike_oi_list:
            if cand > k:
                pain += (cand - k) * ce_oi
            elif cand < k:
                pain += (k - cand) * pe_oi
        if min_pain is None or pain < min_pain:
            min_pain = pain
            best_strike = cand
    return best_strike

def fetch_option_chain_data(oc_targets, token, prev_oc_bias=None):
    """
    oc_targets: [(display_name, underlying_key, expiry_yyyy_mm_dd, is_mcx), ...]
    Returns: (oc_bias_dict, option_scan_targets)
    """
    if not token or not oc_targets:
        return (prev_oc_bias or {}), []

    hdr = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
    today_iso = now_ist().strftime("%Y-%m-%d")
    oi_state = safe_load_json(OI_STATE_FILE, {})
    if not isinstance(oi_state, dict) or oi_state.get("date") != today_iso:
        oi_state = {"date": today_iso, "data": {}}
    state_data = oi_state.setdefault("data", {})

    oc_out = dict(prev_oc_bias or {})
    opt_scan_targets = []
    ts_lbl = fmt_ist_short()

    for disp, ukey, exp, is_mcx in oc_targets:
        if not ukey or not exp:
            continue
        try:
            enc_key = requests.utils.quote(ukey, safe="")
            url = f"https://api.upstox.com/v2/option/chain?instrument_key={enc_key}&expiry_date={exp}"
            r = SESSION.get(url, headers=hdr, timeout=14)
            if not r.ok:
                continue
            rows = (r.json().get("data") or [])
            if not rows:
                continue

            spot = float(rows[0].get("underlying_spot_price") or 0.0)
            parsed = []
            strike_pain_in = []
            total_ce_oi, total_pe_oi = 0.0, 0.0
            total_ce_chg, total_pe_chg = 0.0, 0.0
            sym_state = state_data.setdefault(disp, {})

            for it in rows:
                strike = float(it.get("strike_price") or 0.0)
                if strike <= 0:
                    continue
                if spot <= 0 and it.get("underlying_spot_price"):
                    spot = float(it.get("underlying_spot_price"))

                co = it.get("call_options") or {}
                po = it.get("put_options") or {}
                cm, cg = (co.get("market_data") or {}), (co.get("option_greeks") or {})
                pm, pg = (po.get("market_data") or {}), (po.get("option_greeks") or {})

                ce_oi = float(cm.get("oi") or 0.0)
                pe_oi = float(pm.get("oi") or 0.0)
                ce_prev = float(cm.get("prev_oi") or ce_oi)
                pe_prev = float(pm.get("prev_oi") or pe_oi)
                ce_chg = int(round(ce_oi - ce_prev))
                pe_chg = int(round(pe_oi - pe_prev))
                ce_ltp = round(float(cm.get("ltp") or 0.0), 2)
                pe_ltp = round(float(pm.get("ltp") or 0.0), 2)

                ce_iv = round(float(cg["iv"]), 1) if cg.get("iv") not in (None, "") else None
                pe_iv = round(float(pg["iv"]), 1) if pg.get("iv") not in (None, "") else None
                ce_delta = round(float(cg["delta"]), 2) if cg.get("delta") not in (None, "") else None
                pe_delta = round(float(pg["delta"]), 2) if pg.get("delta") not in (None, "") else None

                sk = str(int(strike) if strike.is_integer() else strike)
                st_rec = sym_state.get(sk)
                if not isinstance(st_rec, dict):
                    st_rec = {
                        "ce_open_oi": ce_oi, "ce_peak_oi": ce_oi,
                        "pe_open_oi": pe_oi, "pe_peak_oi": pe_oi
                    }
                else:
                    if ce_oi > float(st_rec.get("ce_peak_oi") or 0.0):
                        st_rec["ce_peak_oi"] = ce_oi
                    if pe_oi > float(st_rec.get("pe_peak_oi") or 0.0):
                        st_rec["pe_peak_oi"] = pe_oi
                    if float(st_rec.get("ce_open_oi") or 0.0) <= 0 and ce_oi > 0:
                        st_rec["ce_open_oi"] = ce_oi
                    if float(st_rec.get("pe_open_oi") or 0.0) <= 0 and pe_oi > 0:
                        st_rec["pe_open_oi"] = pe_oi
                sym_state[sk] = st_rec

                ce_open, ce_peak = float(st_rec["ce_open_oi"]), max(float(st_rec["ce_peak_oi"]), ce_oi)
                pe_open, pe_peak = float(st_rec["pe_open_oi"]), max(float(st_rec["pe_peak_oi"]), pe_oi)
                ce_fade = round(((ce_peak - ce_oi) / ce_peak) * 100.0, 1) if ce_peak > 0 and ce_oi < ce_peak else 0.0
                pe_fade = round(((pe_peak - pe_oi) / pe_peak) * 100.0, 1) if pe_peak > 0 and pe_oi < pe_peak else 0.0

                total_ce_oi += ce_oi
                total_pe_oi += pe_oi
                total_ce_chg += ce_chg
                total_pe_chg += pe_chg
                strike_pain_in.append((strike, ce_oi, pe_oi))

                disp_strike = int(strike) if strike.is_integer() else round(strike, 2)
                parsed.append({
                    "strike": disp_strike,
                    "is_atm": False,
                    "ce_oi": int(round(ce_oi)), "ce_open_oi": int(round(ce_open)), "ce_peak_oi": int(round(ce_peak)),
                    "ce_fade_pct": ce_fade, "ce_chg": ce_chg, "ce_ltp": ce_ltp, "ce_iv": ce_iv, "ce_delta": ce_delta,
                    "pe_oi": int(round(pe_oi)), "pe_open_oi": int(round(pe_open)), "pe_peak_oi": int(round(pe_peak)),
                    "pe_fade_pct": pe_fade, "pe_chg": pe_chg, "pe_ltp": pe_ltp, "pe_iv": pe_iv, "pe_delta": pe_delta,
                    "_ce_ikey": co.get("instrument_key", ""), "_pe_ikey": po.get("instrument_key", ""),
                })

            if not parsed:
                continue
            parsed.sort(key=lambda x: x["strike"])

            atm_idx = min(range(len(parsed)), key=lambda i: abs(parsed[i]["strike"] - spot))
            parsed[atm_idx]["is_atm"] = True
            atm_strike = parsed[atm_idx]["strike"]

            win = parsed[max(0, atm_idx - 6): min(len(parsed), atm_idx + 7)]
            sr_win = parsed[max(0, atm_idx - 10): min(len(parsed), atm_idx + 11)]
            sup_row = max(sr_win, key=lambda x: x["pe_oi"])
            res_row = max(sr_win, key=lambda x: x["ce_oi"])

            pcr = round(total_pe_oi / total_ce_oi, 2) if total_ce_oi > 0 else 1.0
            max_pain = calc_max_pain(strike_pain_in)

            trap_alert, trap_note = "", ""
            if res_row["ce_fade_pct"] >= 15.0 and res_row["ce_fade_pct"] >= sup_row["pe_fade_pct"]:
                trap_alert = "CALL_UNWINDING"
                trap_note = f"{res_row['strike']} CE -{res_row['ce_fade_pct']}% from Peak"
            elif sup_row["pe_fade_pct"] >= 15.0:
                trap_alert = "PUT_UNWINDING"
                trap_note = f"{sup_row['strike']} PE -{sup_row['pe_fade_pct']}% from Peak"

            if pcr >= 1.15 or trap_alert == "CALL_UNWINDING":
                bias = "BULLISH"
            elif pcr <= 0.85 or trap_alert == "PUT_UNWINDING":
                bias = "BEARISH"
            else:
                bias = "NEUTRAL"

            # Save ATM option scan candidates for active 5M option signals
            atm_row = parsed[atm_idx]
            base_lbl = disp.replace(" (MCX)", "").replace(" 50", "")
            sfx = " (MCX)" if is_mcx else ""
            if atm_row["_ce_ikey"] and atm_row["ce_ltp"] > 0:
                opt_scan_targets.append((f"{base_lbl} {atm_row['strike']} CE{sfx}", atm_row["_ce_ikey"], "OPTION", disp, is_mcx))
            if atm_row["_pe_ikey"] and atm_row["pe_ltp"] > 0:
                opt_scan_targets.append((f"{base_lbl} {atm_row['strike']} PE{sfx}", atm_row["_pe_ikey"], "OPTION", disp, is_mcx))

            clean_win = [{k: v for k, v in r.items() if not k.startswith("_")} for r in win]
            oc_out[disp] = {
                "category": "MCX" if is_mcx else "NSE",
                "expiry": exp,
                "spot": round(spot, 2),
                "atm_strike": atm_strike,
                "pcr": pcr,
                "max_pain": max_pain,
                "bias": bias,
                "support_strike": sup_row["strike"],
                "support_oi": sup_row["pe_oi"],
                "support_open_oi": sup_row["pe_open_oi"],
                "support_peak_oi": sup_row["pe_peak_oi"],
                "support_fade_pct": sup_row["pe_fade_pct"],
                "resistance_strike": res_row["strike"],
                "resistance_oi": res_row["ce_oi"],
                "resistance_open_oi": res_row["ce_open_oi"],
                "resistance_peak_oi": res_row["ce_peak_oi"],
                "resistance_fade_pct": res_row["ce_fade_pct"],
                "ce_oi_chg_total": int(round(total_ce_chg)),
                "pe_oi_chg_total": int(round(total_pe_chg)),
                "trap_alert": trap_alert,
                "trap_note": trap_note,
                "timestamp_ist": ts_lbl,
                "strikes": clean_win,
            }
        except Exception as e:
            print(f"[OC] Error for {disp}: {e}")

    safe_save_json(OI_STATE_FILE, oi_state)
    return oc_out, opt_scan_targets

# ==================== SECTOR MONEY FLOW, RVOL & +15M FRESH FLOW ====================
def compute_sector_and_stock_flows(eq_df_map, fno_symbols, cfg, prev_portal):
    today_date = now_ist().date()
    today_iso = today_date.strftime("%Y-%m-%d")
    now_ms = int(now_ist().timestamp() * 1000)
    ts_short = fmt_ist_short()

    unmapped_others = sorted([s for s in fno_symbols if s not in STOCK_TO_SECTOR])
    stock_flows = []
    rvol_lookup = {}

    for sym, df in eq_df_map.items():
        if df.empty or len(df) < 3:
            continue
        last_dt = df.index[-1].date()
        t_df = df[df.index.date == (today_date if (df.index.date == today_date).any() else last_dt)]
        p_df = df[df.index.date < t_df.index[0].date()]
        if t_df.empty:
            continue

        ltp = float(t_df.iloc[-1]["Close"])
        prev_close = float(p_df.iloc[-1]["Close"]) if not p_df.empty else float(t_df.iloc[0]["Open"])
        chg_pct = ((ltp - prev_close) / prev_close * 100.0) if prev_close > 0 else 0.0
        vol_sum = float(t_df["Volume"].sum())
        turnover_cr = float((t_df["Close"] * t_df["Volume"]).sum()) / 1e7

        # Intraday directional money flow across 5m bars
        rng = (t_df["High"] - t_df["Low"]).replace(0, np.nan)
        dir_ratio = ((t_df["Close"] - t_df["Open"]) / rng).fillna(1.0 if chg_pct >= 0 else -1.0).clip(-1.0, 1.0)
        net_flow_cr = float((dir_ratio * t_df["Close"] * t_df["Volume"]).sum()) / 1e7

        # Relative volume (current bar avg vs prior sessions bar avg)
        avg_today_v = float(t_df["Volume"].mean())
        avg_prev_v = float(p_df["Volume"].mean()) if not p_df.empty else 0.0
        rvol = (avg_today_v / avg_prev_v) if avg_prev_v > 0 else 1.0
        rvol = max(0.05, min(20.0, rvol))
        rvol_lookup[sym] = round(rvol, 2)

        sec = STOCK_TO_SECTOR.get(sym, "Others")
        stock_flows.append({
            "Symbol": sym,
            "Sector": sec,
            "LTP": round(ltp, 2),
            "Chg_Pct": round(chg_pct, 2),
            "RVOL": round(rvol, 2),
            "Turnover_Cr": round(turnover_cr, 2),
            "Net_Flow_Cr": round(net_flow_cr, 2),
            "Volume": int(round(vol_sum)),
            "Timestamp_IST": ts_short,
        })

    stock_flows.sort(key=lambda x: x["Turnover_Cr"], reverse=True)
    top_rvol_movers = sorted(stock_flows, key=lambda x: x["RVOL"], reverse=True)[:10]

    # Aggregate sector metrics
    sec_buckets = {}
    for st in stock_flows:
        sec_buckets.setdefault(st["Sector"], []).append(st)

    # Fresh 15m flow snapshot history
    prev_date = prev_portal.get("date_iso", "")
    sec_flow_hist = list(prev_portal.get("sector_flow_history") or []) if prev_date == today_iso else []
    target_ts = now_ms - (15 * 60 * 1000)
    ref_snap = None
    if sec_flow_hist:
        older = [h for h in sec_flow_hist if int(h.get("ts") or 0) <= target_ts]
        ref_snap = older[-1] if older else sec_flow_hist[0]

    sectors = []
    cur_flow_map = {}
    inflow, outflow = 0.0, 0.0
    for sec, items in sec_buckets.items():
        if sec == "Others" and len(items) < 2:
            continue
        net_cr = round(sum(x["Net_Flow_Cr"] for x in items), 2)
        avg_chg = round(float(np.mean([x["Chg_Pct"] for x in items])), 2)
        avg_rv = round(float(np.mean([x["RVOL"] for x in items])), 2)
        leader = max(items, key=lambda x: (x["Chg_Pct"] if net_cr >= 0 else -x["Chg_Pct"]))["Symbol"]
        cur_flow_map[sec] = net_cr
        if net_cr >= 0:
            inflow += net_cr
        else:
            outflow += abs(net_cr)
        fresh_15m = None
        if isinstance(ref_snap, dict) and sec in (ref_snap.get("flows") or {}):
            fresh_15m = round(net_cr - float(ref_snap["flows"][sec]), 2)
        sectors.append({
            "Sector": sec,
            "Net_Money_Flow_Cr": net_cr,
            "Avg_Chg_Pct": avg_chg,
            "Avg_RVOL": avg_rv,
            "Top_Leader": leader,
            "Fresh_15m_Cr": fresh_15m,
        })

    sectors.sort(key=lambda x: x["Net_Money_Flow_Cr"], reverse=True)
    if not sec_flow_hist or (now_ms - int(sec_flow_hist[-1].get("ts") or 0)) >= 240000:
        sec_flow_hist.append({"ts": now_ms, "flows": cur_flow_map})
        sec_flow_hist = sec_flow_hist[-40:]

    top_n = int(cfg.get("top_sectors", 5))
    top_bull = [s["Sector"] for s in sectors if s["Net_Money_Flow_Cr"] > 0][:top_n]
    top_bear = [s["Sector"] for s in sorted(sectors, key=lambda x: x["Net_Money_Flow_Cr"]) if s["Net_Money_Flow_Cr"] < 0][:top_n]

    tot = inflow + outflow
    bull_pct = round((inflow / tot) * 100.0, 1) if tot > 0 else 50.0
    mf_hist = list(prev_portal.get("moneyflow_history") or []) if prev_date == today_iso else []
    cur_hhmm = now_ist().strftime("%H:%M")
    if not mf_hist or mf_hist[-1].get("time") != cur_hhmm:
        mf_hist.append({"time": cur_hhmm, "bull_pct": bull_pct})
        mf_hist = mf_hist[-120:]
    else:
        mf_hist[-1]["bull_pct"] = bull_pct

    return sectors, stock_flows, top_rvol_movers, top_bull, top_bear, bull_pct, unmapped_others, rvol_lookup, mf_hist, sec_flow_hist

# ==================== JOURNAL LOAD / SAVE (NEWEST-FIRST, NEVER REVERSES HISTORY) ====================
def load_journal_rows():
    if not os.path.exists(JOURNAL_FILE):
        return []
    try:
        with open(JOURNAL_FILE, "r", encoding="utf-8", newline="") as f:
            return [dict(row) for row in csv.DictReader(f)]
    except Exception as e:
        print(f"[Journal] Read error: {e}")
        return []

def save_journal_rows(rows):
    try:
        with open(JOURNAL_FILE, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=JOURNAL_COLUMNS, extrasaction="ignore")
            w.writeheader()
            for r in rows[:2500]:
                clean = {col: ("" if r.get(col) is None else r.get(col)) for col in JOURNAL_COLUMNS}
                w.writerow(clean)
    except Exception as e:
        print(f"[Journal] Write error: {e}")

def sync_trade_journal(existing_rows, signals_5m, signals_1h, cfg):
    """Updates existing Signal_IDs in place and prepends brand-new signals newest-first."""
    by_id = {r.get("Signal_ID"): r for r in existing_rows if r.get("Signal_ID")}
    today_date_ist = now_ist().strftime("%d-%b-%Y")
    logged_now = fmt_ist_short()
    new_rows = []
    tg_alerts = []

    send_hu = bool(cfg.get("send_headsup_alerts", False))
    send_st = bool(cfg.get("send_status_alerts", True))
    ai_on = bool(cfg.get("ai_ml_enabled", True))
    stealth_mode = (str(cfg.get("ai_ml_mode", "SHADOW")).upper() == "STEALTH_FILTER")
    strats_cfg = cfg.get("strategies") or {}

    def queue_tg_if_needed(sig, row, is_new):
        if ai_on and stealth_mode and sig.get("AI_Stealth_Block") is True:
            return
        st = str(sig.get("Entry_Status") or "PENDING_5EMA").upper()
        prev_sent = str(row.get("Telegram_Sent") or "")
        if is_new:
            should = (st == "ENTERED") or (send_hu and st in ("PENDING_5EMA", "WAIT 5 EMA"))
        else:
            should = False
            if st == "ENTERED" and "SENT:ENTERED" not in prev_sent:
                should = True
            elif send_st and st in ("TP 1 HIT", "TP 2 HIT", "SL HIT", "BE EXIT", "EMA10 EXIT") and f"SENT:{st}" not in prev_sent:
                should = True
        if not should:
            return
        sk = sig.get("Strategy_Key", "")
        scfg = strats_cfg.get(sk, {})
        strat_label = sig.get("Strategy", "Pro Setup") if scfg.get("show_name_to_users", True) else "Pro Setup"
        emoji = "🟢" if sig.get("Side") == "BUY" else "🔴"
        tg_alerts.append(
            f"{emoji} *{sig.get('Symbol')}* — *{sig.get('Side')}* ({sig.get('Timeframe','5M')})\n"
            f"Status: `{st}` | Grade: `{sig.get('Setup_Grade','B')} {sig.get('Setup_Score','')}`\n"
            f"Entry: `{sig.get('Entry_Price_5EMA','')}` | SL: `{sig.get('SL','')}` | TP1: `{sig.get('TP1','')}` | TP2: `{sig.get('TP2','')}`\n"
            f"Strategy: _{strat_label}_ | Sector: {sig.get('Sector','—')}"
        )
        row["Telegram_Sent"] = f"SENT:{st}"

    combined = list(signals_5m) + list(signals_1h)
    combined.sort(key=lambda s: int(s.get("Created_TS") or 0), reverse=True)

    for s in combined:
        sid = s.get("Signal_ID")
        if not sid:
            continue
        if sid in by_id:
            row = by_id[sid]
            for col in ("Entry_Status","Entry_Price_5EMA","Entry_Time_IST","SL","TP1","TP2","Breakeven_SL","Max_Move_Pts","Dist_To_TP1_Before_SL","EOD_PnL_Pts","Alert_Note"):
                val = s.get(col)
                if val is not None and val != "":
                    row[col] = val
            queue_tg_if_needed(s, row, is_new=False)
        else:
            row = {
                "Signal_ID": sid,
                "Date_IST": today_date_ist,
                "Candle_Time_IST": s.get("Candle_IST", ""),
                "Logged_At_IST": logged_now,
                "Timeframe": s.get("Timeframe", "5M"),
                "Type": s.get("Type", "STOCK"),
                "Sector": s.get("Sector", ""),
                "Symbol": s.get("Symbol", ""),
                "Side": s.get("Side", ""),
                "Setup_Score": s.get("Setup_Score", ""),
                "Setup_Grade": s.get("Setup_Grade", ""),
                "Signal_Price": s.get("Signal_Price", ""),
                "Entry_Status": s.get("Entry_Status", "PENDING_5EMA"),
                "Entry_Price_5EMA": s.get("Entry_Price_5EMA", ""),
                "Entry_Time_IST": s.get("Entry_Time_IST", ""),
                "SL": s.get("SL", ""),
                "TP1": s.get("TP1", ""),
                "TP2": s.get("TP2", ""),
                "Breakeven_SL": s.get("Breakeven_SL", "No"),
                "Max_Move_Pts": s.get("Max_Move_Pts", 0.0),
                "Dist_To_TP1_Before_SL": s.get("Dist_To_TP1_Before_SL", ""),
                "EOD_PnL_Pts": s.get("EOD_PnL_Pts", ""),
                "R_Factor": s.get("R_Factor", ""),
                "ADX": s.get("ADX", ""),
                "Telegram_Sent": "",
                "Trade_Tag": "Paper",
                "Alert_Note": s.get("Alert_Note", ""),
            }
            queue_tg_if_needed(s, row, is_new=True)
            new_rows.append(row)
            by_id[sid] = row

    merged = new_rows + existing_rows
    save_journal_rows(merged)
    return merged, tg_alerts

# ==================== LEVEL 1 STEALTH AI BRAIN (REAL NEAR-MISS & AVG MAX R) ====================
def _time_bucket(ct_str):
    m = re.search(r"(\d{1,2}):(\d{2})", str(ct_str or ""))
    if not m:
        return "Other"
    hhmm = int(m.group(1)) * 60 + int(m.group(2))
    if hhmm < 630:
        return "09:15-10:30"
    if hhmm < 720:
        return "10:30-12:00"
    if hhmm < 810:
        return "12:00-13:30"
    if hhmm <= 930:
        return "13:30-15:30"
    return "MCX Evening"

def build_ai_brain_and_score_signals(journal_rows, signals_5m, signals_1h, cfg):
    enabled = bool(cfg.get("ai_ml_enabled", True))
    mode = str(cfg.get("ai_ml_mode", "SHADOW")).upper()
    min_prob = int(cfg.get("ai_min_win_prob", 55))

    tp_hits, sl_hits, closed = 0, 0, 0
    near_miss_cnt = 0
    sl_max_rs = []
    sec_stats, time_stats = {}, {}

    for r in journal_rows:
        st = str(r.get("Entry_Status") or "").upper()
        if st not in ("TP 1 HIT", "TP 2 HIT", "SL HIT", "BE EXIT", "EMA10 EXIT", "EOD CLOSED"):
            continue
        closed += 1
        is_win = ("TP" in st) or (st == "EMA10 EXIT")
        is_loss = (st == "SL HIT")
        if is_win:
            tp_hits += 1
        elif is_loss:
            sl_hits += 1
            try:
                ep = float(r.get("Entry_Price_5EMA") or r.get("Signal_Price") or 0)
                sl = float(r.get("SL") or 0)
                mv = float(r.get("Max_Move_Pts") or 0)
                rk = abs(ep - sl)
                if rk > 0:
                    mr = mv / rk
                    sl_max_rs.append(mr)
                    if mr >= 0.75:
                        near_miss_cnt += 1
            except Exception:
                pass

        if is_win or is_loss:
            sec = r.get("Sector") or "Others"
            sec_d = sec_stats.setdefault(sec, {"w": 0, "l": 0})
            sec_d["w" if is_win else "l"] += 1

            tb = _time_bucket(r.get("Candle_Time_IST", ""))
            tb_d = time_stats.setdefault(tb, {"w": 0, "l": 0})
            tb_d["w" if is_win else "l"] += 1

    decided = tp_hits + sl_hits
    overall_wr = round((tp_hits / decided) * 100.0, 1) if decided > 0 else 0.0
    near_miss_pct = round((near_miss_cnt / sl_hits) * 100.0, 1) if sl_hits > 0 else 0.0
    avg_max_r_sl = round(float(np.mean(sl_max_rs)), 2) if sl_max_rs else 0.0
    suggested_tp1 = 1.5 if (sl_hits >= 3 and near_miss_pct >= 40.0) else 2.0

    def _rank_buckets(stats):
        out = []
        for k, d in stats.items():
            tot = d["w"] + d["l"]
            if tot >= 2:
                out.append({"key": k, "win_rate": round((d["w"] / tot) * 100.0, 1), "count": tot})
        return out

    sec_ranked = _rank_buckets(sec_stats)
    time_ranked = _rank_buckets(time_stats)
    top_win_sectors = sorted([x for x in sec_ranked if x["win_rate"] >= 55.0], key=lambda x: (-x["win_rate"], -x["count"]))[:4]
    sl_prone_sectors = sorted([x for x in sec_ranked if x["win_rate"] <= 45.0], key=lambda x: (x["win_rate"], -x["count"]))[:4]
    sl_prone_times = sorted([x for x in time_ranked if x["win_rate"] <= 45.0], key=lambda x: (x["win_rate"], -x["count"]))[:3]

    brain = {
        "enabled": enabled,
        "engine": "Local Quant Bayes v22.6",
        "mode": mode,
        "min_win_prob": min_prob,
        "total_closed": closed,
        "tp_hits": tp_hits,
        "sl_hits": sl_hits,
        "overall_win_rate": overall_wr,
        "near_miss_count": near_miss_cnt,
        "near_miss_pct": near_miss_pct,
        "avg_max_r_on_sl": avg_max_r_sl,
        "suggested_tp1_rr": suggested_tp1,
        "top_win_sectors": top_win_sectors,
        "sl_prone_sectors": sl_prone_sectors,
        "sl_prone_times": sl_prone_times,
        "updated_at_ist": fmt_ist_short(),
    }

    if enabled:
        sec_wr_map = {x["key"]: x["win_rate"] for x in sec_ranked}
        tb_wr_map = {x["key"]: x["win_rate"] for x in time_ranked}
        base_prior = overall_wr if decided >= 10 else 56.0
        for s in (signals_5m + signals_1h):
            sc = float(s.get("Setup_Score") or 75.0)
            prob = 48.0 + ((sc - 65.0) * 0.65)
            notes = []
            swr = sec_wr_map.get(s.get("Sector", ""))
            if swr is not None:
                prob += (swr - base_prior) * 0.25
                if swr <= 40.0:
                    notes.append(f"SL-prone sector ({swr}%)")
                elif swr >= 65.0:
                    notes.append(f"Strong sector ({swr}%)")
            twr = tb_wr_map.get(_time_bucket(s.get("Candle_IST", "")))
            if twr is not None:
                prob += (twr - base_prior) * 0.15
                if twr <= 40.0:
                    notes.append(f"Choppy window ({twr}%)")
            rv = float(s.get("R_Factor") or 0) if s.get("R_Factor") not in (None, "") else 0.0
            if rv >= 1.8:
                prob += 4.5
                notes.append(f"High RVOL {rv}x")
            prob_i = int(round(max(18.0, min(95.0, prob))))
            s["AI_Win_Prob"] = prob_i
            s["AI_Risk_Note"] = " • ".join(notes) if notes else "Balanced setup"
            s["AI_Stealth_Block"] = bool(mode == "STEALTH_FILTER" and prob_i < min_prob)

    return brain

# ==================== AUTOMATED 3:30 PM IST TELEGRAM EOD SUMMARY (v22.6) ====================
def maybe_send_eod_summary(journal_rows, sectors, bull_pct, cfg, prev_portal):
    now = now_ist()
    today_iso = now.strftime("%Y-%m-%d")
    if prev_portal.get("eod_summary_sent_date") == today_iso:
        return today_iso
    if not cfg.get("send_eod_summary", True):
        return prev_portal.get("eod_summary_sent_date", "")
    if now.weekday() >= 5 or now.strftime("%H:%M") < "15:30":
        return prev_portal.get("eod_summary_sent_date", "")

    today_lbl = now.strftime("%d-%b-%Y")
    t_rows = [r for r in journal_rows if r.get("Date_IST") == today_lbl]
    tp = sum(1 for r in t_rows if "TP" in str(r.get("Entry_Status", "")).upper() or str(r.get("Entry_Status", "")).upper() == "EMA10 EXIT")
    sl = sum(1 for r in t_rows if str(r.get("Entry_Status", "")).upper() == "SL HIT")
    be = sum(1 for r in t_rows if str(r.get("Entry_Status", "")).upper() == "BE EXIT")
    ent = sum(1 for r in t_rows if str(r.get("Entry_Status", "")).upper() in ("ENTERED", "TP 1 HIT", "TP 2 HIT", "SL HIT", "BE EXIT", "EMA10 EXIT", "EOD CLOSED"))
    wr = round((tp / (tp + sl)) * 100.0, 1) if (tp + sl) > 0 else 0.0
    net_cr = round(sum(s["Net_Money_Flow_Cr"] for s in sectors), 1)
    top_bu = ", ".join([s["Sector"] for s in sectors if s["Net_Money_Flow_Cr"] > 0][:3]) or "None"
    top_be = ", ".join([s["Sector"] for s in sorted(sectors, key=lambda x: x["Net_Money_Flow_Cr"]) if s["Net_Money_Flow_Cr"] < 0][:3]) or "None"

    msg = (
        f"📊 *MoneyFlow v22.6 — EOD Performance Summary*\n"
        f"📅 Date: `{today_lbl}`\n\n"
        f"• Total Signals: *{len(t_rows)}* | Entered: *{ent}*\n"
        f"• TP / EMA10 Exits: *{tp}* | SL Hits: *{sl}* | BE: *{be}*\n"
        f"• Win Rate: *{wr}%*\n\n"
        f"🧭 Market Flow: *{'BULLISH' if bull_pct >= 55 else ('BEARISH' if bull_pct <= 45 else 'NEUTRAL')} ({bull_pct}%)* | Net: `₹{net_cr:+} Cr`\n"
        f"🟢 Top Bullish: {top_bu}\n"
        f"🔴 Top Bearish: {top_be}"
    )
    if send_telegram(msg):
        return today_iso
    return prev_portal.get("eod_summary_sent_date", "")

# ==================== MAIN SCANNER ENTRY POINT ====================
def main():
    parser = argparse.ArgumentParser(description="MoneyFlow 3D v22.6 Scanner")
    parser.add_argument("--mode", default=os.getenv("SCAN_MODE", "scan_5m"), choices=["scan_5m", "scan_1h_nse"])
    args = parser.parse_args()

    t0 = time.time()
    cfg = load_portal_config()
    pref = cfg.get("data_source_pref", "AUTO")
    token, _tok_meta = load_upstox_token()
    prev_portal = safe_load_json(PORTAL_DATA_FILE, {})
    if not isinstance(prev_portal, dict):
        prev_portal = {}

    print(f"[MoneyFlow v22.6] Mode={args.mode} | SourcePref={pref} | Token={'ON' if token else 'OFF (Yahoo)'}")
    nse_eq, nse_fut, mcx_fut, fno_symbols, oc_expiries = load_upstox_instruments(token)
    if not fno_symbols:
        fno_symbols = set(STOCK_TO_SECTOR.keys())

    # 1. Option Chain (NSE Indices + MCX)
    oc_targets = []
    for disp, meta in MAJOR_INDICES.items():
        if meta.get("oc") and oc_expiries.get(disp):
            oc_targets.append((disp, meta["ikey"], oc_expiries[disp], False))
    for disp, _root in MCX_TARGETS:
        if mcx_fut.get(disp) and oc_expiries.get(disp):
            oc_targets.append((disp, mcx_fut[disp], oc_expiries[disp], True))

    oc_bias, opt_scan_targets = fetch_option_chain_data(oc_targets, token, prev_portal.get("option_chain_bias"))

    # 2. Instrument Key Registry (for 5s live quotes on frontend)
    instrument_keys = {disp: meta["ikey"] for disp, meta in MAJOR_INDICES.items()}
    instrument_keys.update(nse_eq)
    instrument_keys.update(nse_fut)
    instrument_keys.update(mcx_fut)
    for opt_sym, opt_ikey, *_ in opt_scan_targets:
        instrument_keys[opt_sym] = opt_ikey

    # 3. Swing Universe (F&O Stocks + Major Indices + MCX)
    swing_universe = []
    for sym in sorted(fno_symbols):
        swing_universe.append((sym, nse_eq.get(sym, ""), "STOCK", STOCK_TO_SECTOR.get(sym, "Others"), False))
    for disp in ("NIFTY 50", "BANK NIFTY", "FIN NIFTY", "SENSEX"):
        swing_universe.append((disp, MAJOR_INDICES[disp]["ikey"], "INDEX", "Index", False))
    for disp, ikey in mcx_fut.items():
        swing_universe.append((disp, ikey, "COMMODITY", "MCX Commodity", True))

    if args.mode == "scan_1h_nse":
        signals_1h = update_and_scan_daily_swing(swing_universe, token, cfg, run_new_scan=True)
        existing_j = load_journal_rows()
        signals_5m = prev_portal.get("signals_5m") or []
        journal_rows, tg_alerts = sync_trade_journal(existing_j, signals_5m, signals_1h, cfg)
        ai_brain = build_ai_brain_and_score_signals(journal_rows, signals_5m, signals_1h, cfg)
        if tg_alerts:
            lines = ["⚡ *MoneyFlow v22.6 Signal Update* (1D Swing)"] + tg_alerts[:12]
            send_telegram("\n\n".join(lines))
        payload = {
            **prev_portal,
            "version": "22.6",
            "ready": True,
            "updated_at_ist": fmt_ist_full(),
            "date_iso": now_ist().strftime("%Y-%m-%d"),
            "signals_1h": signals_1h,
            "option_chain_bias": oc_bias,
            "instrument_keys": instrument_keys,
            "mcx_ticker_symbols": [d for d, _ in MCX_TARGETS],
            "ai_brain": ai_brain,
        }
        safe_save_json(PORTAL_DATA_FILE, payload)
        print(f"[MoneyFlow v22.6] 1D Swing done in {time.time()-t0:.1f}s | Signals={len(signals_1h)}")
        return

    # 4. Full 5M Scan: Fetch equity 5m candles in parallel once (reused for flow + strategies)
    eq_df_map = {}
    def _fetch_eq(sym):
        df = get_candles(sym, nse_eq.get(sym, ""), token, pref=pref, interval="5m", days_back=6)
        return sym, df

    with ThreadPoolExecutor(max_workers=12) as ex:
        for fut in as_completed([ex.submit(_fetch_eq, s) for s in sorted(fno_symbols)]):
            try:
                sym, df = fut.result()
                if not df.empty:
                    eq_df_map[sym] = df
            except Exception:
                pass

    sectors, stock_flows, top_rvol_movers, top_bull, top_bear, bull_pct, unmapped_others, rvol_lookup, mf_hist, sec_flow_hist = (
        compute_sector_and_stock_flows(eq_df_map, fno_symbols, cfg, prev_portal)
    )

    # 5. Run 3 Exclusive 5M Strategies across Stocks, Indices, Futures, MCX & ATM Options
    signals_5m = []
    for sym, df in eq_df_map.items():
        signals_5m.extend(
            run_three_strategies_on_df(df, sym, "STOCK", STOCK_TO_SECTOR.get(sym, "Others"), False, rvol_lookup.get(sym), cfg, top_bull, top_bear, bull_pct)
        )

    extra_5m_targets = []
    for disp, meta in MAJOR_INDICES.items():
        if disp != "INDIA VIX":
            extra_5m_targets.append((disp, meta["ikey"], "INDEX", "Index", False))
    for disp, ikey in nse_fut.items():
        extra_5m_targets.append((disp, ikey, "FUTURE", "Index Future", False))
    for disp, ikey in mcx_fut.items():
        extra_5m_targets.append((disp, ikey, "COMMODITY", "MCX Commodity", True))
    extra_5m_targets.extend(opt_scan_targets)

    def _run_extra(item):
        sym, ikey, atype, sec, is_mcx = item
        df = get_candles(sym, ikey, token, pref=pref, interval="5m", days_back=6)
        if df.empty:
            return []
        return run_three_strategies_on_df(df, sym, atype, sec, is_mcx, None, cfg, top_bull, top_bear, bull_pct)

    with ThreadPoolExecutor(max_workers=10) as ex:
        for fut in as_completed([ex.submit(_run_extra, it) for it in extra_5m_targets]):
            try:
                signals_5m.extend(fut.result())
            except Exception:
                pass

    signals_5m.sort(key=lambda x: int(x.get("Created_TS") or 0), reverse=True)

    # 6. Refresh open 1D Swing statuses (without spawning new signals on 5m runs)
    signals_1h = update_and_scan_daily_swing(swing_universe, token, cfg, run_new_scan=False)

    # 7. AI Brain Scoring, Journal Sync, Telegram Alerts & 3:30 PM EOD Summary
    existing_j = load_journal_rows()
    ai_brain = build_ai_brain_and_score_signals(existing_j, signals_5m, signals_1h, cfg)
    journal_rows, tg_alerts = sync_trade_journal(existing_j, signals_5m, signals_1h, cfg)
    # Recompute AI brain after syncing latest outcomes
    ai_brain = build_ai_brain_and_score_signals(journal_rows, [], [], cfg)

    if tg_alerts:
        lines = ["⚡ *MoneyFlow v22.6 Signal Update*"] + tg_alerts[:12]
        send_telegram("\n\n".join(lines))

    eod_sent_dt = maybe_send_eod_summary(journal_rows, sectors, bull_pct, cfg, prev_portal)

    payload = {
        "version": "22.6",
        "ready": True,
        "updated_at_ist": fmt_ist_full(),
        "date_iso": now_ist().strftime("%Y-%m-%d"),
        "sectors": sectors,
        "top_bullish_sectors": top_bull,
        "top_bearish_sectors": top_bear,
        "moneyflow_history": mf_hist,
        "sector_flow_history": sec_flow_hist,
        "stock_flows": stock_flows,
        "top_rvol_movers": top_rvol_movers,
        "unmapped_others": unmapped_others,
        "signals_5m": signals_5m,
        "signals_1h": signals_1h,
        "option_chain_bias": oc_bias,
        "instrument_keys": instrument_keys,
        "mcx_ticker_symbols": [d for d, _ in MCX_TARGETS],
        "ai_brain": ai_brain,
        "gemini_connected": bool(os.getenv("GEMINI_API_KEY", "").strip() or prev_portal.get("gemini_connected")),
        "tv_signals": prev_portal.get("tv_signals") or [],
        "tv_ver": prev_portal.get("tv_ver", 1),
        "last_postmortem": prev_portal.get("last_postmortem"),
        "eod_summary_sent_date": eod_sent_dt,
    }
    safe_save_json(PORTAL_DATA_FILE, payload)
    print(f"[MoneyFlow v22.6] 5M Scan done in {time.time()-t0:.1f}s | Stocks={len(stock_flows)} | 5M Sigs={len(signals_5m)} | 1D Swing={len(signals_1h)} | OC={len(oc_bias)}")

if __name__ == "__main__":
    main()
