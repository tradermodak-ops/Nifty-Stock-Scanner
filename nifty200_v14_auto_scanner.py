# MoneyFlow Portal Auto Scanner v15.1 — Error-Free Cyber 3D Edition
# Created by R.Modak, Chandrakona Town
import os, csv, gzip, json, math, time, base64, hashlib, argparse
from urllib.parse import quote
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone, timedelta
import requests, numpy as np, pandas as pd, yfinance as yf

try:
    from cryptography.fernet import Fernet
    HAS_CRYPTO = True
except ImportError:
    HAS_CRYPTO = False

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "YOUR_TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID   = os.getenv("TELEGRAM_CHAT_ID", "YOUR_TELEGRAM_CHAT_ID")
TOKEN_VAULT_FILE   = "upstox_token.enc"
PORTAL_DATA_FILE   = "portal_data.json"
PENDING_5EMA_FILE  = "pending_5ema.json"
JOURNAL_FILE       = "trade_journal.csv"
AVG_VOL_CACHE_FILE = "avg_vol_20d.json"
EOD_STATE_FILE     = "eod_state.json"
CONFIG_FILE        = "portal_config.json"

JOURNAL_COLUMNS = [
    "Signal_ID","Date_IST","Candle_Time_IST","Logged_At_IST","Timeframe","Type","Sector","Symbol","Side",
    "Setup_Score","Setup_Grade","Signal_Price","Entry_Status","Entry_Price_5EMA","Entry_Time_IST",
    "SL","TP1","TP2","Breakeven_SL","Max_Move_Pts","Dist_To_TP1_Before_SL","EOD_PnL_Pts",
    "R_Factor","ADX","Telegram_Sent","Trade_Tag","Alert_Note"
]

BATCH_SIZE, TOP_SECTORS_COUNT, MAX_SIGNAL_AGE_MINUTES = 40, 5, 12.0
RFACTOR_MA_LEN, MIN_RFACTOR_THRESHOLD, MIN_1H_BODY_RATIO = 20, 1.50, 0.50
EMA_FAST_60M_LEN, EMA_SLOW_30M_LEN, CROSS_LOOKBACK_1H = 30, 200, 1
ATR_PERIOD, SUPERTREND_MULT, RENKO_ATR_MULT, RENKO_SENS = 5, 3.5, 10.0, 1.0
EMA_SIG_PERIOD, ADX_THRESHOLD, PIVOT_BARS = 5, 20.0, 10
SR_ZONE_WIDTH, SR_BUFFER_MULT, MIN_BODY_RATIO, EXH_MULTIPLIER = 0.5, 0.5, 0.35, 2.2
VOL_MA_LEN, OBV_SMA_LEN, RSI_DIV_LEN, RSI_PIV_LEFT, RSI_PIV_RIGHT, DIV_WAIT_BARS = 15, 10, 14, 5, 5, 30
TSL_ATR_MULT, TP1_RR, TP2_RR = 1.5, 2.0, 4.0
IST = timezone(timedelta(hours=5, minutes=30))
INDEX_EXCLUDE = {"NIFTY","BANKNIFTY","FINNIFTY","MIDCPNIFTY","NIFTYNXT50","SENSEX","BANKEX","SYMBOL","UNDERLYING"}

MAJOR_INDICES = {
    "NIFTY 50":"^NSEI","BANK NIFTY":"^NSEBANK",
    "FIN NIFTY":"NIFTY_FIN_SERVICE.NS","MIDCAP NIFTY":"NIFTY_MID_SELECT.NS"
}
UPSTOX_INDEX_KEYS = {
    "NIFTY 50":"NSE_INDEX|Nifty 50","BANK NIFTY":"NSE_INDEX|Nifty Bank",
    "FIN NIFTY":"NSE_INDEX|Nifty Fin Service","MIDCAP NIFTY":"NSE_INDEX|NIFTY MID SELECT"
}
ALL_TICKER_INDEX_KEYS = {
    "NIFTY 50":"NSE_INDEX|Nifty 50","BANK NIFTY":"NSE_INDEX|Nifty Bank","FIN NIFTY":"NSE_INDEX|Nifty Fin Service",
    "MIDCAP NIFTY":"NSE_INDEX|NIFTY MID SELECT","SENSEX":"BSE_INDEX|SENSEX","INDIA VIX":"NSE_INDEX|India VIX",
    "NIFTY IT":"NSE_INDEX|Nifty IT","NIFTY PHARMA":"NSE_INDEX|Nifty Pharma","NIFTY AUTO":"NSE_INDEX|Nifty Auto",
    "NIFTY METAL":"NSE_INDEX|Nifty Metal","NIFTY FMCG":"NSE_INDEX|Nifty FMCG","NIFTY ENERGY":"NSE_INDEX|Nifty Energy",
    "NIFTY PSU BANK":"NSE_INDEX|Nifty PSU Bank","NIFTY REALTY":"NSE_INDEX|Nifty Realty"
}
COMMODITY_FUTURES = {
    "GOLD (COMEX)":"GC=F","SILVER (COMEX)":"SI=F",
    "CRUDEOIL (NYMEX)":"CL=F","NATURALGAS (NYMEX)":"NG=F","COPPER (COMEX)":"HG=F"
}
MCX_PRIORITY_ORDER = [
    "GOLD","GOLDM","GOLDGUINEA","GOLDPETAL","GOLDTEN","SILVER","SILVERM","SILVERMIC",
    "CRUDEOIL","CRUDEOILM","NATURALGAS","NATGASMINI","COPPER","ZINC","ZINCMINI",
    "ALUMINIUM","ALUMINI","LEAD","LEADMINI","NICKEL","MENTHAOIL","COTTONCNDY","MCXBULLDEX"
]

SECTOR_STOCKS = {
    "Banking":["HDFCBANK","ICICIBANK","KOTAKBANK","AXISBANK","INDUSINDBK","AUBANK","BANDHANBNK","FEDERALBNK","IDFCFIRSTB","RBLBANK","YESBANK"],
    "PSU Bank":["SBIN","BANKBARODA","PNB","CANBK","UNIONBANK","INDIANB","BANKINDIA"],
    "Financial Services":["BAJFINANCE","BAJAJFINSV","JIOFIN","SHRIRAMFIN","CHOLAFIN","PFC","RECLTD","SBILIFE","HDFCLIFE","ICICIPRULI","ICICIGI","LICI","SBICARD","HDFCAMC","MUTHOOTFIN","MANAPPURAM","M&MFIN","LTF","ABCAPITAL","LICHSGFIN","PNBHOUSING","POONAWALLA","MFSL","BSE","CDSL","CAMS","ANGELONE","MCX","KFINTECH","IIFL","PEL","360ONE","HUDCO","IREDA","IRFC","PAYTM","POLICYBZR"],
    "IT":["TCS","INFY","HCLTECH","WIPRO","TECHM","LTIM","COFORGE","PERSISTENT","MPHASIS","KPITTECH","OFSS","TATAELXSI","TATATECH","CYIENT","BSOFT","LTTS","NAUKRI","SONATSOFTW"],
    "Auto":["MARUTI","M&M","TATAMOTORS","BAJAJ-AUTO","EICHERMOT","HEROMOTOCO","TVSMOTOR","ASHOKLEY","BHARATFORG","BOSCHLTD","ESCORTS","EXIDEIND","BALKRISIND","MOTHERSON","SONACOMS","TIINDIA","UNOMINDA","APOLLOTYRE","MRF","AMARAJABAT"],
    "Pharma & Health":["SUNPHARMA","CIPLA","DRREDDY","DIVISLAB","APOLLOHOSP","LUPIN","AUROPHARMA","ALKEM","TORNTPHARM","ZYDUSLIFE","BIOCON","GLENMARK","GRANULES","LAURUSLABS","SYNGENE","MANKIND","MAXHEALTH","FORTIS","PPLPHARMA","GLAND","IPCALAB"],
    "Metal & Mining":["TATASTEEL","HINDALCO","JSWSTEEL","VEDL","JINDALSTEL","NMDC","NATIONALUM","SAIL","HINDCOPPER","HINDZINC","JSL","APLAPOLLO","COALINDIA"],
    "FMCG":["HINDUNILVR","ITC","NESTLEIND","BRITANNIA","TATACONSUM","GODREJCP","DABUR","MARICO","COLPAL","VBL","UNITDSPR","PATANJALI","UBL","RADICO"],
    "Energy & Power":["NTPC","POWERGRID","TATAPOWER","ADANIGREEN","ADANIENSOL","JSWENERGY","TORNTPOWER","NHPC","SJVN","CESC","IEX","INOXWIND","SUZLON"],
    "Oil & Gas":["RELIANCE","ONGC","IOC","BPCL","HINDPETRO","GAIL","OIL","PETRONET","IGL","MGL","ATGL","GUJGASLTD"],
    "Infra & Capital Goods":["LT","HAL","BEL","SIEMENS","ABB","CGPOWER","CUMMINSIND","BHEL","ADANIPORTS","ADANIENT","BDL","MAZDOCK","RVNL","NBCC","NCC","IRB","GMRAIRPORT","CONCOR","TITAGARH","POLYCAB","KEI","HAVELLS","CROMPTON","VOLTAS","BLUESTARCO","DIXON","KAYNES","AMBER","PGEL","ASTRAL","SUPREMEIND","SOLARINDS","ULTRACEMCO","GRASIM","AMBUJACEM","SHREECEM","ACC","DALBHARAT","JKCEMENT","RAMCOCEM"],
    "Realty":["DLF","GODREJPROP","LODHA","OBEROIRLTY","PRESTIGE","PHOENIXLTD","BRIGADE"],
    "Chemicals":["PIDILITIND","SRF","PIIND","UPL","DEEPAKNTR","AARTIIND","TATACHEM","CHAMBLFERT","ASIANPAINT","BERGEPAINT","NAVINFLUOR","COROMANDEL"],
    "Consumer & Telecom":["BHARTIARTL","INDUSTOWER","IDEA","TATACOMM","HFCL","TITAN","TRENT","DMART","ZOMATO","ETERNAL","INDIGO","IRCTC","INDHOTEL","JUBLFOOD","NYKAA","DELHIVERY","KALYANKJIL","ABFRL","PAGEIND","BATAINDIA"]
}
STOCK_SECTOR_MAP = {s.upper(): sec for sec, syms in SECTOR_STOCKS.items() for s in syms}
FALLBACK_FNO_STOCKS = sorted(STOCK_SECTOR_MAP.keys())

def get_stock_sector(sym, asset_type="STOCK"):
    return "Major Index" if asset_type == "INDEX" else ("MCX Commodity" if asset_type == "COMMODITY" else STOCK_SECTOR_MAP.get(str(sym).strip().upper(), "Others"))

def _clean_cell(v):
    if v is None:
        return ""
    if isinstance(v, str):
        return "" if v.strip().lower() in ("nan", "none", "null") else v
    if isinstance(v, (np.bool_, bool)):
        return v
    if isinstance(v, np.integer):
        return int(v)
    if isinstance(v, (np.floating, float)):
        fv = float(v)
        return "" if (math.isnan(fv) or math.isinf(fv)) else fv
    try:
        if pd.isna(v):
            return ""
    except Exception:
        pass
    return v

def _fmt_num_safe(v, fmt="+.2f"):
    try:
        cv = _clean_cell(v)
        if cv == "":
            return ""
        return format(float(cv), fmt)
    except Exception:
        return ""

def _read_json(path, default):
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as fp:
                return json.load(fp)
        except Exception:
            pass
    return default

def _sanitize_json(obj):
    if isinstance(obj, dict):
        return {str(k): _sanitize_json(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize_json(v) for v in obj]
    if isinstance(obj, (np.bool_, bool)):
        return bool(obj)
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, (np.floating, float)):
        v = float(obj)
        return None if (math.isnan(v) or math.isinf(v)) else v
    return obj

def _write_json(path, data, indent=None):
    with open(path, "w", encoding="utf-8") as fp:
        json.dump(_sanitize_json(data), fp, ensure_ascii=False, allow_nan=False, indent=indent)

def load_portal_config():
    cfg = _read_json(CONFIG_FILE, {})
    if not isinstance(cfg, dict):
        cfg = {}
    env_hu = os.getenv("SEND_HEADSUP_ALERTS", "").strip().lower() in ("1", "true", "yes")
    return {"send_headsup_alerts": bool(cfg.get("send_headsup_alerts", env_hu))}

# --- ENCRYPTED VAULT & UPSTOX API ---
def _derive_fernet_key(secret):
    return base64.urlsafe_b64encode(hashlib.sha256(secret.encode("utf-8")).digest())

def decrypt_upstox_vault(vault_str, secret):
    try:
        meta = json.loads(vault_str)
        enc = meta.get("enc", "")
        if not enc or not HAS_CRYPTO or not secret or "YOUR_TELEGRAM" in secret:
            return None, meta
        return Fernet(_derive_fernet_key(secret)).decrypt(enc.encode("utf-8")).decode("utf-8").strip(), meta
    except Exception:
        return None, {}

def load_active_upstox_token(secret=None):
    secret = secret or TELEGRAM_BOT_TOKEN
    if os.path.exists(TOKEN_VAULT_FILE):
        try:
            with open(TOKEN_VAULT_FILE, "r", encoding="utf-8") as fp:
                tok, meta = decrypt_upstox_vault(fp.read(), secret)
            if tok:
                return tok, meta
        except Exception:
            pass
    env_tok = os.getenv("UPSTOX_ACCESS_TOKEN", "").strip()
    return (env_tok, {"updated_at_ist": "Env Secret", "validity_days": 30}) if env_tok else (None, {})

def upstox_headers(tok):
    return {"Accept": "application/json", "Authorization": f"Bearer {tok.strip()}"}

def validate_upstox_token(tok):
    if not tok or len(tok.strip()) < 20:
        return False, "Invalid token."
    try:
        t = datetime.now(IST).strftime("%Y-%m-%d")
        p = (datetime.now(IST) - timedelta(days=7)).strftime("%Y-%m-%d")
        r = requests.get(
            f"https://api.upstox.com/v3/historical-candle/{quote('NSE_INDEX|Nifty 50', safe='')}/days/1/{t}/{p}",
            headers=upstox_headers(tok), timeout=10
        )
        return (True, "Verified") if (r.status_code == 200 and r.json().get("status") == "success") else (False, f"HTTP {r.status_code}")
    except Exception as e:
        return False, str(e)

_UPSTOX_CACHE = None
def load_upstox_instrument_maps():
    global _UPSTOX_CACHE
    if _UPSTOX_CACHE is not None:
        return _UPSTOX_CACHE
    nse_eq, fno_u, mcx_fut = {}, set(), {}
    try:
        r = requests.get("https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz", timeout=25)
        if r.status_code == 200:
            eq_lk = {}
            for row in json.loads(gzip.decompress(r.content).decode("utf-8")):
                seg, it = row.get("segment"), row.get("instrument_type")
                if seg == "NSE_FO" and it == "FUT":
                    u = str(row.get("underlying_symbol") or row.get("asset_symbol") or "").strip().upper()
                    if u and u not in INDEX_EXCLUDE and " " not in u:
                        fno_u.add(u)
                elif seg == "NSE_EQ" and it == "EQ":
                    ts = str(row.get("trading_symbol") or "").strip().upper()
                    ik = row.get("instrument_key")
                    if ts and ik:
                        eq_lk[ts] = ik
            for s in sorted(fno_u):
                if s in eq_lk:
                    nse_eq[s] = eq_lk[s]
    except Exception:
        pass
    try:
        r = requests.get("https://assets.upstox.com/market-quote/instruments/exchange/MCX.json.gz", timeout=25)
        if r.status_code == 200:
            now_ms, cands = int(time.time() * 1000), {}
            for row in json.loads(gzip.decompress(r.content).decode("utf-8")):
                if row.get("segment") != "MCX_FO" or str(row.get("instrument_type") or "").upper() not in ("FUT", "FUTCOM", "FUTIDX"):
                    continue
                exp = int(row.get("expiry") or 0)
                if exp < now_ms:
                    continue
                ts = str(row.get("trading_symbol") or "").strip().upper()
                root = str(row.get("asset_symbol") or row.get("underlying_symbol") or (ts.split()[0] if ts else "")).strip().upper()
                ik = row.get("instrument_key")
                if root and ik and " " not in root:
                    cands.setdefault(root, []).append((exp, ik))
            prio = {k: i for i, k in enumerate(MCX_PRIORITY_ORDER)}
            for root in sorted(cands.keys(), key=lambda x: (prio.get(x, 999), x)):
                cands[root].sort(key=lambda x: x[0])
                mcx_fut[f"{root} (MCX)"] = cands[root][0][1]
    except Exception:
        pass
    _UPSTOX_CACHE = (nse_eq, mcx_fut, sorted(nse_eq.keys()) if len(nse_eq) >= 150 else sorted(FALLBACK_FNO_STOCKS))
    return _UPSTOX_CACHE

def upstox_batch_quotes(keys, tok):
    out, ks = {}, [k for k in keys if k]
    if not ks or not tok:
        return out
    hdr = upstox_headers(tok)
    for i in range(0, len(ks), 200):
        try:
            r = requests.get(
                "https://api.upstox.com/v2/market-quote/quotes",
                headers=hdr, params={"instrument_key": ",".join(ks[i:i+200])}, timeout=15
            )
            if r.status_code == 200:
                for item in (r.json().get("data") or {}).values():
                    if item.get("instrument_token"):
                        out[item["instrument_token"]] = item
        except Exception:
            pass
    return out

def _candles_to_df(candles):
    if not candles:
        return pd.DataFrame()
    df = pd.DataFrame(candles)
    if df.shape[1] < 6:
        return pd.DataFrame()
    df = df.iloc[:, :6].copy()
    df.columns = ["Timestamp", "Open", "High", "Low", "Close", "Volume"]
    df["Timestamp"] = pd.to_datetime(df["Timestamp"], utc=True).dt.tz_convert(IST)
    df = df.set_index("Timestamp").sort_index()
    for c in ["Open", "High", "Low", "Close", "Volume"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    return df.dropna(subset=["Open", "High", "Low", "Close"])

def upstox_fetch_intraday(ikey, unit, iv, tok):
    try:
        r = requests.get(
            f"https://api.upstox.com/v3/historical-candle/intraday/{quote(ikey, safe='')}/{unit}/{iv}",
            headers=upstox_headers(tok), timeout=10
        )
        if r.status_code == 200:
            return _candles_to_df(r.json().get("data", {}).get("candles", []))
    except Exception:
        pass
    return pd.DataFrame()

def upstox_fetch_hist(ikey, unit, iv, days, tok):
    try:
        n = datetime.now(IST)
        r = requests.get(
            f"https://api.upstox.com/v3/historical-candle/{quote(ikey, safe='')}/{unit}/{iv}/{n.strftime('%Y-%m-%d')}/{(n - timedelta(days=days)).strftime('%Y-%m-%d')}",
            headers=upstox_headers(tok), timeout=12
        )
        if r.status_code == 200:
            return _candles_to_df(r.json().get("data", {}).get("candles", []))
    except Exception:
        pass
    return pd.DataFrame()

def upstox_fetch_combined(ikey, unit, iv, days, tok):
    parts = [d for d in (upstox_fetch_hist(ikey, unit, iv, days, tok), upstox_fetch_intraday(ikey, unit, iv, tok)) if d is not None and not d.empty]
    if not parts:
        return pd.DataFrame()
    df = pd.concat(parts).sort_index()
    return df[~df.index.duplicated(keep="last")].copy()

# --- OPTION CHAIN BIAS (NIFTY 50 & BANK NIFTY) ---
def fetch_option_chain_bias(tok):
    if not tok:
        return {}
    out, today_iso, hdr = {}, datetime.now(IST).strftime("%Y-%m-%d"), upstox_headers(tok)
    for label, ikey in (("NIFTY 50", "NSE_INDEX|Nifty 50"), ("BANK NIFTY", "NSE_INDEX|Nifty Bank")):
        try:
            rc = requests.get("https://api.upstox.com/v2/option/contract", headers=hdr, params={"instrument_key": ikey}, timeout=10)
            if rc.status_code != 200:
                continue
            exps = sorted({str(x.get("expiry", "")) for x in (rc.json().get("data") or []) if str(x.get("expiry", "")) >= today_iso})
            if not exps:
                continue
            exp = exps[0]
            ro = requests.get("https://api.upstox.com/v2/option/chain", headers=hdr, params={"instrument_key": ikey, "expiry_date": exp}, timeout=12)
            if ro.status_code != 200:
                continue
            rows = ro.json().get("data") or []
            if not rows:
                continue
            spot = float(rows[0].get("underlying_spot_price") or 0.0)
            strikes, ce_oi_tot, pe_oi_tot = [], 0.0, 0.0
            for rw in rows:
                sp = float(rw.get("strike_price") or 0.0)
                cm = (rw.get("call_options") or {}).get("market_data") or {}
                pm = (rw.get("put_options") or {}).get("market_data") or {}
                cg = (rw.get("call_options") or {}).get("option_greeks") or {}
                pg = (rw.get("put_options") or {}).get("option_greeks") or {}
                coi, poi = float(cm.get("oi") or 0.0), float(pm.get("oi") or 0.0)
                cpv, ppv = float(cm.get("prev_oi") or coi), float(pm.get("prev_oi") or poi)
                ce_oi_tot += coi
                pe_oi_tot += poi
                strikes.append({
                    "strike": sp, "ce_oi": coi, "pe_oi": poi,
                    "ce_chg": coi - cpv, "pe_chg": poi - ppv,
                    "ce_delta": float(cg.get("delta") or 0.0), "pe_delta": float(pg.get("delta") or 0.0)
                })
            pcr = round(pe_oi_tot / ce_oi_tot, 2) if ce_oi_tot > 0 else 0.0
            best_mp, min_loss = 0.0, float("inf")
            for cand in strikes:
                p = cand["strike"]
                loss = sum(x["ce_oi"] * max(0.0, p - x["strike"]) + x["pe_oi"] * max(0.0, x["strike"] - p) for x in strikes)
                if loss < min_loss:
                    min_loss, best_mp = loss, p
            atm = min(strikes, key=lambda x: abs(x["strike"] - spot)) if spot > 0 else strikes[len(strikes) // 2]
            if pcr >= 1.15 or (pcr >= 0.98 and atm["pe_chg"] > atm["ce_chg"]):
                bias = "BULLISH"
            elif pcr <= 0.85 or (pcr <= 1.02 and atm["ce_chg"] > atm["pe_chg"]):
                bias = "BEARISH"
            else:
                bias = "NEUTRAL"
            out[label] = {
                "expiry": exp, "spot": round(spot, 2), "pcr": pcr, "max_pain": best_mp, "atm_strike": atm["strike"],
                "atm_ce_oi_chg": int(atm["ce_chg"]), "atm_pe_oi_chg": int(atm["pe_chg"]),
                "atm_ce_delta": round(atm["ce_delta"], 3), "atm_pe_delta": round(atm["pe_delta"], 3), "bias": bias
            }
        except Exception:
            continue
    return out

# --- DAILY CACHED 20D AVG VOLUME + SECTOR MONEY FLOW + TOP 10 RVOL MOVERS ---
def _get_20d_avg_volumes_cached(fno_symbols):
    today = datetime.now(IST).strftime("%Y-%m-%d")
    cache = _read_json(AVG_VOL_CACHE_FILE, {})
    if isinstance(cache, dict) and cache.get("date_ist") == today and len(cache.get("vols", {})) >= 100:
        return cache["vols"]
    avg_map = {}
    for i in range(0, len(fno_symbols), 50):
        batch = fno_symbols[i:i+50]
        try:
            bdf = yf.download(
                [f"{s}.NS" for s in batch], period="1mo", interval="1d",
                group_by="ticker", auto_adjust=False, threads=True, progress=False
            )
            for sym in batch:
                sub = extract_ticker_df(bdf, f"{sym}.NS")
                if len(sub) >= 3:
                    hv = sub["Volume"].iloc[:-1].tail(20)
                    pv = hv[hv > 0]
                    if len(pv):
                        avg_map[sym] = round(float(pv.mean()), 2)
        except Exception:
            pass
    if avg_map:
        _write_json(AVG_VOL_CACHE_FILE, {"date_ist": today, "vols": avg_map})
    return avg_map or (cache.get("vols", {}) if isinstance(cache, dict) else {})

def compute_sector_money_flow(fno_symbols, upstox_token=None, top_n=TOP_SECTORS_COUNT):
    stock_rows, source = [], ("Upstox API V3" if upstox_token else "Yahoo Finance")
    avg_vol_map = _get_20d_avg_volumes_cached(fno_symbols)
    now_ist = datetime.now(IST)
    elapsed = (now_ist - now_ist.replace(hour=9, minute=15, second=0, microsecond=0)).total_seconds() / 60.0
    tf = 1.0 if (now_ist.weekday() >= 5 or elapsed <= 0 or elapsed >= 375) else (max(5.0, elapsed) / 375.0)

    def _rv(sym, vol):
        av = float(avg_vol_map.get(sym, 0.0) or 0.0)
        return round(vol / max(1.0, av * tf), 2) if (av > 0 and vol > 0) else 0.0

    if upstox_token:
        nse_eq, _, _ = load_upstox_instrument_maps()
        pairs = [(s, nse_eq[s]) for s in fno_symbols if s in nse_eq]
        quotes = upstox_batch_quotes([ik for _, ik in pairs], upstox_token)
        for sym, ikey in pairs:
            q = quotes.get(ikey)
            if not q:
                continue
            ltp, vol = float(q.get("last_price") or 0.0), float(q.get("volume") or 0.0)
            ohlc, nc = q.get("ohlc") or {}, q.get("net_change")
            pc = (ltp - float(nc)) if (nc is not None and ltp > 0) else float(ohlc.get("close") or ohlc.get("open") or ltp)
            if ltp <= 0 or pc <= 0:
                continue
            chg, to_cr = ((ltp - pc) / pc) * 100.0, (ltp * vol) / 1e7
            stock_rows.append({
                "Symbol": sym, "Sector": get_stock_sector(sym), "LTP": round(ltp, 2),
                "Chg_Pct": round(chg, 2), "Volume": int(vol), "RVOL": _rv(sym, vol),
                "Turnover_Cr": round(to_cr, 2), "Net_Flow_Cr": round(to_cr if chg > 0 else (-to_cr if chg < 0 else 0.0), 2)
            })

    if not stock_rows:
        source = "Yahoo Finance"
        for i in range(0, len(fno_symbols), BATCH_SIZE):
            batch = fno_symbols[i:i+BATCH_SIZE]
            try:
                bdf = yf.download(
                    [f"{s}.NS" for s in batch], period="5d", interval="1d",
                    group_by="ticker", auto_adjust=False, threads=True, progress=False
                )
                for sym in batch:
                    sub = extract_ticker_df(bdf, f"{sym}.NS")
                    if len(sub) < 2:
                        continue
                    ltp, pc, vol = float(sub["Close"].iloc[-1]), float(sub["Close"].iloc[-2]), float(sub["Volume"].iloc[-1] or 0.0)
                    if ltp <= 0 or pc <= 0:
                        continue
                    chg, to_cr = ((ltp - pc) / pc) * 100.0, (ltp * vol) / 1e7
                    stock_rows.append({
                        "Symbol": sym, "Sector": get_stock_sector(sym), "LTP": round(ltp, 2),
                        "Chg_Pct": round(chg, 2), "Volume": int(vol), "RVOL": _rv(sym, vol),
                        "Turnover_Cr": round(to_cr, 2), "Net_Flow_Cr": round(to_cr if chg > 0 else (-to_cr if chg < 0 else 0.0), 2)
                    })
            except Exception:
                pass

    if not stock_rows:
        return pd.DataFrame(), pd.DataFrame(), {"top_bullish_sectors": [], "top_bearish_sectors": [], "sector_ranks": {}, "top_rvol_movers": []}

    sdf = pd.DataFrame(stock_rows)
    sec_recs = []
    for sec, grp in sdf.groupby("Sector"):
        nf, ac = float(grp["Net_Flow_Cr"].sum()), float(grp["Chg_Pct"].mean())
        lr = grp.sort_values(by=["Net_Flow_Cr", "Chg_Pct"], ascending=(nf < 0)).iloc[0]
        sec_recs.append({
            "Sector": sec, "Stocks": len(grp),
            "Adv": int((grp["Chg_Pct"] > 0).sum()), "Dec": int((grp["Chg_Pct"] < 0).sum()),
            "Avg_Chg_Pct": round(ac, 2), "Avg_RVOL": round(float(grp["RVOL"].mean()), 2),
            "Total_Turnover_Cr": round(float(grp["Turnover_Cr"].sum()), 2),
            "Net_Money_Flow_Cr": round(nf, 2), "Top_Leader": f"{lr['Symbol']} ({lr['Chg_Pct']:+.2f}%)"
        })

    sec_df = pd.DataFrame(sec_recs).sort_values(by="Net_Money_Flow_Cr", ascending=False).reset_index(drop=True)
    named = sec_df[sec_df["Sector"] != "Others"]
    base_pool = named if not named.empty else sec_df
    bull = base_pool[base_pool["Net_Money_Flow_Cr"] > 0].sort_values(by=["Net_Money_Flow_Cr", "Avg_Chg_Pct"], ascending=False)
    if len(bull) < top_n:
        bull = base_pool.sort_values(by=["Net_Money_Flow_Cr", "Avg_Chg_Pct"], ascending=False)
    bear = base_pool[base_pool["Net_Money_Flow_Cr"] < 0].sort_values(by=["Net_Money_Flow_Cr", "Avg_Chg_Pct"], ascending=True)
    if len(bear) < top_n:
        bear = base_pool.sort_values(by=["Net_Money_Flow_Cr", "Avg_Chg_Pct"], ascending=True)

    bull_list, bear_list = bull["Sector"].head(top_n).tolist(), bear["Sector"].head(top_n).tolist()
    sec_ranks = {f"BUY|{s}": i + 1 for i, s in enumerate(bull["Sector"].tolist())}
    sec_ranks.update({f"SELL|{s}": i + 1 for i, s in enumerate(bear["Sector"].tolist())})
    top_rvol = json.loads(sdf.sort_values(by=["RVOL", "Turnover_Cr"], ascending=[False, False]).head(10).to_json(orient="records"))
    return sec_df, sdf, {
        "top_bullish_sectors": bull_list, "top_bearish_sectors": bear_list,
        "sector_ranks": sec_ranks, "top_rvol_movers": top_rvol, "source": source
    }

# --- SETUP GRADING (0-100: A+/A/B/C) ---
def compute_setup_grade(sig, sec_ranks, h1_match_set):
    score = 0
    atype, side, sec = sig.get("Type", "STOCK"), sig.get("Side", "BUY"), sig.get("Sector", "")
    if atype == "STOCK":
        rk = sec_ranks.get(f"{side}|{sec}", 99)
        score += 22 if rk <= 2 else (16 if rk == 3 else (10 if rk <= 5 else 4))
    else:
        score += 14

    rf_raw = sig.get("R_Factor")
    try:
        rf = float(rf_raw) if rf_raw not in (None, "") else None
        if rf is not None and math.isnan(rf):
            rf = None
    except Exception:
        rf = None
    if rf is not None:
        score += 22 if rf >= 3.0 else (16 if rf >= 2.0 else (10 if rf >= 1.5 else 4))
    else:
        score += 10

    try:
        adx = float(sig.get("ADX") or 0.0)
    except Exception:
        adx = 0.0
    score += 18 if adx >= 30 else (14 if adx >= 25 else (9 if adx >= 20 else 4))

    cw, piv = sig.get("CPR_Width_Pct"), sig.get("CPR_Pivot")
    ltp = float(sig.get("LTP") or 0.0)
    if cw is not None:
        score += 12 if cw < 0.35 else (7 if cw < 0.70 else 3)
        if piv and ((side == "BUY" and ltp >= piv) or (side == "SELL" and ltp <= piv)):
            score += 6
    else:
        score += 9

    vd = sig.get("VWAP_Dist_Pct")
    if vd is not None:
        score += 10 if 0.0 <= vd <= 1.5 else (5 if abs(vd) <= 2.5 else 2)
    else:
        score += 5

    if f"{sig.get('Symbol')}|{side}" in h1_match_set:
        score += 10

    score = min(100, max(0, int(score)))
    grade = "A+" if score >= 80 else ("A" if score >= 65 else ("B" if score >= 50 else "C"))
    return score, grade

def classify_signals_for_telegram(signals, sentiment_mode, top_bull, top_bear, top_n=TOP_SECTORS_COUNT, apply_sec=True):
    mode, tb, tr = str(sentiment_mode).strip().upper(), set(top_bull[:top_n]), set(top_bear[:top_n])
    all_t, tg_e = [], []
    for orig in signals:
        s = dict(orig)
        at, side = s.get("Type", "STOCK"), s.get("Side", "")
        sec = s.get("Sector") or get_stock_sector(s.get("Symbol", ""), at)
        s["Sector"] = sec
        ok, note = False, ""
        if at == "COMMODITY":
            ok, note = True, "MCX Commodity Alert"
        elif mode == "BULLISH":
            if side != "BUY":
                note = "Skipped: Market Bullish (SELL)"
            elif at == "INDEX":
                ok, note = True, "Bullish Index"
            elif apply_sec and tb and sec not in tb:
                note = f"Skipped: {sec} outside Top {top_n}"
            else:
                ok, note = True, f"Top {top_n} Bullish ({sec})"
        elif mode == "BEARISH":
            if side != "SELL":
                note = "Skipped: Market Bearish (BUY)"
            elif at == "INDEX":
                ok, note = True, "Bearish Index"
            elif apply_sec and tr and sec not in tr:
                note = f"Skipped: {sec} outside Top {top_n}"
            else:
                ok, note = True, f"Top {top_n} Bearish ({sec})"
        else:
            if at == "STOCK" and apply_sec:
                if side == "BUY" and tb and sec not in tb:
                    note = f"Skipped: {sec} outside Top {top_n} Bull"
                elif side == "SELL" and tr and sec not in tr:
                    note = f"Skipped: {sec} outside Top {top_n} Bear"
                else:
                    ok, note = True, f"All Mode Top {top_n} ({sec})"
            else:
                ok, note = True, "All Mode"
        s["Telegram_Sent"], s["Alert_Note"] = ("Yes" if ok else "No"), note
        all_t.append(s)
        if ok:
            tg_e.append(s)
    return all_t, tg_e

# --- DTYPE-SAFE JOURNAL PERSISTENCE (PURE CSV — FIXES LossySetitemError) ---
def load_local_journal():
    if os.path.exists(JOURNAL_FILE):
        try:
            with open(JOURNAL_FILE, "r", encoding="utf-8-sig", newline="") as fp:
                rows = list(csv.DictReader(fp))
            if rows:
                norm = []
                for raw_row in rows:
                    row = {c: str(_clean_cell(raw_row.get(c, ""))) for c in JOURNAL_COLUMNS}
                    if not row["Telegram_Sent"]:
                        row["Telegram_Sent"] = "Yes"
                    if not row["Trade_Tag"]:
                        row["Trade_Tag"] = "Paper"
                    if not row["Entry_Status"]:
                        row["Entry_Status"] = "DIRECT"
                    if not row["Breakeven_SL"]:
                        row["Breakeven_SL"] = "No"
                    norm.append(row)
                return pd.DataFrame(norm, columns=JOURNAL_COLUMNS, dtype=object)
        except Exception as e:
            print(f"Journal load warning: {e}")
    return pd.DataFrame(columns=JOURNAL_COLUMNS, dtype=object)

def append_signals_to_local_journal(signals, tf_label):
    if not signals:
        return 0
    existing_rows = []
    if os.path.exists(JOURNAL_FILE):
        try:
            with open(JOURNAL_FILE, "r", encoding="utf-8-sig", newline="") as fp:
                for raw_row in csv.DictReader(fp):
                    row = {c: str(_clean_cell(raw_row.get(c, ""))) for c in JOURNAL_COLUMNS}
                    if not row["Telegram_Sent"]:
                        row["Telegram_Sent"] = "Yes"
                    if not row["Trade_Tag"]:
                        row["Trade_Tag"] = "Paper"
                    if not row["Entry_Status"]:
                        row["Entry_Status"] = "DIRECT"
                    if not row["Breakeven_SL"]:
                        row["Breakeven_SL"] = "No"
                    existing_rows.append(row)
        except Exception as e:
            print(f"Journal CSV read warning: {e}")

    ex_idx = {}
    for idx, row in enumerate(existing_rows):
        sid_key = row.get("Signal_ID", "").strip()
        if sid_key:
            ex_idx[sid_key] = idx

    now = datetime.now(IST)
    d_str, l_str = now.strftime("%d-%b-%Y"), now.strftime("%d-%b-%Y %I:%M %p")
    new_rows, upd = [], 0

    for s in signals:
        sid = str(s.get("Signal_ID") or f"{tf_label}|{s['Symbol']}|{s['Side']}|{s['Candle_IST']}").strip()
        tg_st = str(_clean_cell(s.get("Telegram_Sent", "No")) or "No")

        if sid in ex_idx and ex_idx[sid] >= 0:
            row = existing_rows[ex_idx[sid]]
            chg = False
            if row.get("Telegram_Sent", "").strip().upper() != "YES" and tg_st.upper() == "YES":
                row["Telegram_Sent"] = "Yes"
                chg = True
            for col in (
                "Setup_Score", "Setup_Grade", "Entry_Status", "Entry_Price_5EMA",
                "Entry_Time_IST", "SL", "TP1", "TP2", "Breakeven_SL",
                "Max_Move_Pts", "Dist_To_TP1_Before_SL", "EOD_PnL_Pts", "Alert_Note"
            ):
                v = _clean_cell(s.get(col))
                if v != "":
                    v_str = str(v)
                    if row.get(col, "") != v_str:
                        row[col] = v_str
                        chg = True
            if chg:
                upd += 1
            continue

        ex_idx[sid] = -1
        new_rows.append({
            "Signal_ID": sid,
            "Date_IST": d_str,
            "Candle_Time_IST": str(_clean_cell(s.get("Candle_IST"))),
            "Logged_At_IST": l_str,
            "Timeframe": tf_label,
            "Type": str(_clean_cell(s.get("Type"))),
            "Sector": str(_clean_cell(s.get("Sector") or get_stock_sector(s.get("Symbol", ""), s.get("Type", "STOCK")))),
            "Symbol": str(_clean_cell(s.get("Symbol"))),
            "Side": str(_clean_cell(s.get("Side"))),
            "Setup_Score": str(_clean_cell(s.get("Setup_Score"))),
            "Setup_Grade": str(_clean_cell(s.get("Setup_Grade"))),
            "Signal_Price": str(_clean_cell(s.get("Signal_Price", s.get("LTP")))),
            "Entry_Status": str(_clean_cell(s.get("Entry_Status") or ("PENDING_5EMA" if tf_label == "5M" else "DIRECT"))),
            "Entry_Price_5EMA": str(_clean_cell(s.get("Entry_Price_5EMA"))),
            "Entry_Time_IST": str(_clean_cell(s.get("Entry_Time_IST"))),
            "SL": str(_clean_cell(s.get("SL"))),
            "TP1": str(_clean_cell(s.get("TP1"))),
            "TP2": str(_clean_cell(s.get("TP2"))),
            "Breakeven_SL": str(_clean_cell(s.get("Breakeven_SL") or "No")),
            "Max_Move_Pts": str(_clean_cell(s.get("Max_Move_Pts"))),
            "Dist_To_TP1_Before_SL": str(_clean_cell(s.get("Dist_To_TP1_Before_SL"))),
            "EOD_PnL_Pts": str(_clean_cell(s.get("EOD_PnL_Pts"))),
            "R_Factor": str(_clean_cell(s.get("R_Factor"))),
            "ADX": str(_clean_cell(s.get("ADX"))),
            "Telegram_Sent": tg_st,
            "Trade_Tag": str(_clean_cell(s.get("Trade_Tag") or "Paper")),
            "Alert_Note": str(_clean_cell(s.get("Alert_Note")))
        })

    if not new_rows and not upd:
        return 0

    all_rows = new_rows + existing_rows
    with open(JOURNAL_FILE, "w", encoding="utf-8", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=JOURNAL_COLUMNS)
        writer.writeheader()
        writer.writerows(all_rows)
    return len(new_rows) + upd

# --- MARKET HOURS & INDICATORS ---
def get_only_fno_symbols():
    _, _, u = load_upstox_instrument_maps()
    return u if len(u) >= 150 else sorted(FALLBACK_FNO_STOCKS)

def is_nse_market_open(n):
    return n.weekday() < 5 and ("09:18" <= n.strftime("%H:%M") <= "15:35")

def is_mcx_market_open(n):
    return n.weekday() < 5 and ("09:00" <= n.strftime("%H:%M") <= "23:58")

def extract_ticker_df(bdf, tk):
    if bdf is None or bdf.empty:
        return pd.DataFrame()
    if isinstance(bdf.columns, pd.MultiIndex):
        if tk in bdf.columns.get_level_values(0):
            df = bdf[tk].copy()
        elif tk in bdf.columns.get_level_values(1):
            df = bdf.xs(tk, axis=1, level=1).copy()
        else:
            return pd.DataFrame()
    else:
        df = bdf.copy()
    if not all(c in df.columns for c in ["Open", "High", "Low", "Close"]):
        return pd.DataFrame()
    if "Volume" not in df.columns:
        df["Volume"] = 0.0
    return df[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Open", "High", "Low", "Close"]).copy()

def normalize_ist(df, nse):
    out = df.copy()
    out.index = out.index.tz_localize("UTC").tz_convert(IST) if out.index.tz is None else out.index.tz_convert(IST)
    out = out[~out.index.duplicated(keep="last")].sort_index()
    return (out.between_time("09:15", "15:29") if nse else out).copy()

def drop_unclosed_bar(df, iv):
    return df.iloc[:-1].copy() if (len(df) >= 2 and datetime.now(IST) < df.index[-1] + timedelta(minutes=iv)) else df.copy()

def is_candle_fresh(ts, iv, mx):
    return 0.0 <= ((datetime.now(IST) - (ts + timedelta(minutes=iv))).total_seconds() / 60.0) <= mx

def resample_ohlcv(df, rule, nse):
    return df.resample(rule, origin="start_day", offset=("15min" if nse else "0min")).agg(
        {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}
    ).dropna(subset=["Open", "High", "Low", "Close"])

def pine_rma(s, n):
    return s.ewm(alpha=1.0 / n, adjust=False).mean()

def pine_ema(s, n):
    return s.ewm(span=n, adjust=False).mean()

def compute_rsi(c, n=14):
    d = c.diff()
    return 100.0 - (100.0 / (1.0 + pine_rma(d.clip(lower=0.0), n) / pine_rma((-d).clip(lower=0.0), n).replace(0, np.nan)))

def compute_adx(h, l, tr, n=14):
    up, dn = h.diff(), -l.diff()
    trur = pine_rma(tr, n).replace(0, np.nan)
    pl = 100.0 * pine_rma(pd.Series(np.where((up > dn) & (up > 0), up, 0.0), index=h.index), n) / trur
    mn = 100.0 * pine_rma(pd.Series(np.where((dn > up) & (dn > 0), dn, 0.0), index=h.index), n) / trur
    return pine_rma(100.0 * (pl - mn).abs() / (pl + mn).replace(0, 1.0), n)

def compute_vwap(df):
    tp, dt = (df["High"] + df["Low"] + df["Close"]) / 3.0, df.index.date
    return (tp * df["Volume"]).groupby(dt).cumsum() / df["Volume"].groupby(dt).cumsum().replace(0, np.nan)

def compute_prev_day_cpr(df_ist):
    try:
        ld = df_ist.index[-1].date()
        pb = df_ist[df_ist.index.date < ld]
        if pb.empty:
            return None, None
        pd_bars = pb[pb.index.date == pb.index[-1].date()]
        h, l, c = float(pd_bars["High"].max()), float(pd_bars["Low"].min()), float(pd_bars["Close"].iloc[-1])
        p = (h + l + c) / 3.0
        bc = (h + l) / 2.0
        tc = (p - bc) + p
        return round(p, 2), (round(abs(tc - bc) / p * 100.0, 3) if p > 0 else None)
    except Exception:
        return None, None

def evaluate_nifty_market_sentiment(tok=None):
    src, df = "Upstox API V3", pd.DataFrame()
    if tok:
        df = upstox_fetch_combined(UPSTOX_INDEX_KEYS["NIFTY 50"], "minutes", 5, 10, tok)
    if df is None or df.empty:
        src = "Yahoo Finance"
        try:
            df = extract_ticker_df(yf.download("^NSEI", period="10d", interval="5m", auto_adjust=False, progress=False), "^NSEI")
        except Exception:
            df = pd.DataFrame()
    if df is None or df.empty or len(df) < 25:
        return {"sentiment": "ALL", "ltp": 0.0, "ema20": 0.0, "day_open": 0.0, "chg_pct": 0.0, "candle_ist": "N/A", "source": src}
    df = drop_unclosed_bar(normalize_ist(df, True), 5)
    if len(df) < 25:
        return {"sentiment": "ALL", "ltp": 0.0, "ema20": 0.0, "day_open": 0.0, "chg_pct": 0.0, "candle_ist": "N/A", "source": src}
    lc, e20 = float(df["Close"].iloc[-1]), float(pine_ema(df["Close"], 20).iloc[-1])
    ld = df.index[-1].date()
    tb, pb = df[df.index.date == ld], df[df.index.date < ld]
    do = float(tb["Open"].iloc[0]) if not tb.empty else lc
    pc = float(pb["Close"].iloc[-1]) if not pb.empty else lc
    sent = "BULLISH" if (lc > e20 and lc >= do) else ("BEARISH" if (lc < e20 and lc <= do) else ("BULLISH" if lc >= e20 else "BEARISH"))
    return {
        "sentiment": sent, "ltp": round(lc, 2), "ema20": round(e20, 2), "day_open": round(do, 2),
        "chg_pct": round(((lc - pc) / pc * 100.0) if pc else 0.0, 2),
        "candle_ist": df.index[-1].strftime("%d-%b %H:%M"), "source": src
    }

# --- 5M & 1H EVALUATORS ---
def evaluate_5m_v14(sym, df_raw, atype="STOCK", enforce_age=True):
    try:
        is_nse, is_idx = atype in ("INDEX", "STOCK"), atype == "INDEX"
        df = drop_unclosed_bar(normalize_ist(df_raw, is_nse), 5)
        if len(df) < 120 or (enforce_age and not is_candle_fresh(df.index[-1], 5, MAX_SIGNAL_AGE_MINUTES)):
            return None
        vol, rf_now = df["Volume"].fillna(0.0), None
        if not is_idx:
            if vol.tail(25).sum() > 0:
                rf = vol / vol.rolling(RFACTOR_MA_LEN).mean().replace(0, np.nan)
                rf_now = float(rf.iloc[-1])
                if np.isnan(rf_now) or not (rf_now > MIN_RFACTOR_THRESHOLD):
                    return None
            elif atype == "STOCK":
                return None
        cpr_piv, cpr_w = compute_prev_day_cpr(df)
        d30 = resample_ohlcv(df, "30min", is_nse)
        if len(d30) >= EMA_SLOW_30M_LEN + 2:
            d30["e200"] = pine_ema(d30["Close"], EMA_SLOW_30M_LEN).shift(1)
            df = pd.merge_asof(df.sort_index(), d30[["e200"]].sort_index(), left_index=True, right_index=True, direction="backward")
        else:
            df["e200"] = np.nan
        pc = df["Close"].shift(1).fillna(df["Close"])
        tr = pd.concat([df["High"] - df["Low"], (df["High"] - pc).abs(), (df["Low"] - pc).abs()], axis=1).max(axis=1)
        atrs = pine_rma(tr, ATR_PERIOD).to_numpy()
        rsis = compute_rsi(df["Close"], RSI_DIV_LEN).to_numpy()
        adxs = compute_adx(df["High"], df["Low"], tr, 14).to_numpy()
        vwaps = compute_vwap(df).to_numpy()
        ema5s = pine_ema(df["Close"], EMA_SIG_PERIOD).to_numpy()
        e200s = df["e200"].to_numpy()
        vma15 = vol.rolling(VOL_MA_LEN).mean().to_numpy()
        vma20 = vol.rolling(20).mean().to_numpy()
        obv = (np.sign(df["Close"].diff()).fillna(0.0) * vol).cumsum()
        obvs, obvms = obv.to_numpy(), obv.rolling(OBV_SMA_LEN).mean().to_numpy()
        mt = 0.001 if atype == "COMMODITY" else 0.05
        cr = (df["High"] - df["Low"]).clip(lower=mt)
        bsz_s = (df["Close"] - df["Open"]).abs()
        adelt_s = vol * ((2.0 * (df["Close"] - df["Low"]) - cr) / cr)
        uwick = (df["High"] - np.maximum(df["Open"], df["Close"])).to_numpy()
        lwick = (np.minimum(df["Open"], df["Close"]) - df["Low"]).to_numpy()
        bsz, brat, adelt, dema = bsz_s.to_numpy(), (bsz_s / cr).to_numpy(), adelt_s.to_numpy(), pine_ema(adelt_s, 5).to_numpy()
        cl, op, hi, lo, vols = df["Close"].to_numpy(), df["Open"].to_numpy(), df["High"].to_numpy(), df["Low"].to_numpy(), vol.to_numpy()
        dates, n = df.index.date, len(df)
        rc, ro, rdir, lb, ub, trend, prc = cl[0], op[0], 0, np.nan, np.nan, 1, cl[0]
        r_top = r_bot = s_top = s_bot = th = tl = plp = plr = php = phr = adh = adl = msl = np.nan
        f5 = ts = eb_b = eb_s = wdb = wds = False
        dbb = dsb = -1
        ds = mst = 0
        out = None
        for i in range(n):
            ai = atrs[i] if not np.isnan(atrs[i]) else mt
            bx = max(mt, ai * (RENKO_ATR_MULT / 10.0) * RENKO_SENS)
            if cl[i] >= rc + bx:
                nb = int(np.floor((cl[i] - rc) / bx))
                ro, rc, rdir = rc + (nb - 1) * bx, rc + nb * bx, 1
            elif cl[i] <= rc - bx:
                nb = int(np.floor((rc - cl[i]) / bx))
                ro, rc, rdir = rc - (nb - 1) * bx, rc - nb * bx, -1
            rm = (ro + rc) / 2.0
            bup, blo = rm + SUPERTREND_MULT * ai, rm - SUPERTREND_MULT * ai
            if i == 0 or np.isnan(lb):
                lb, ub = blo, bup
            else:
                lb = max(blo, lb) if prc > lb else blo
                ub = min(bup, ub) if prc < ub else bup
            if trend == 1 and rc < lb:
                trend = -1
            elif trend == -1 and rc > ub:
                trend = 1
            prc = rc
            if i >= PIVOT_BARS * 2:
                pv = i - PIVOT_BARS
                if hi[pv] == np.max(hi[pv-PIVOT_BARS:pv+PIVOT_BARS+1]):
                    r_top, r_bot = hi[pv], hi[pv] - atrs[pv] * SR_ZONE_WIDTH
                if lo[pv] == np.min(lo[pv-PIVOT_BARS:pv+PIVOT_BARS+1]):
                    s_bot, s_top = lo[pv], lo[pv] + atrs[pv] * SR_ZONE_WIDTH
            if i == 0 or dates[i] != dates[i-1]:
                ds = i
                f5 = ts = eb_b = eb_s = wdb = wds = False
                th = tl = adh = adl = np.nan
            else:
                if not f5:
                    f5 = True
                elif not ts and cl[i-1] < op[i-1]:
                    ts, th, tl = True, hi[i-1], lo[i-1]
            b_eb, s_eb = ts and cl[i] > th and not eb_b, ts and cl[i] < tl and not eb_s
            if b_eb:
                eb_b = True
            if s_eb:
                eb_s = True
            if i >= RSI_PIV_LEFT + RSI_PIV_RIGHT:
                rp = i - RSI_PIV_RIGHT
                if lo[rp] == np.min(lo[rp-RSI_PIV_LEFT:rp+RSI_PIV_RIGHT+1]):
                    if not np.isnan(plp) and lo[rp] < plp and rsis[rp] > plr and rp > ds:
                        wdb, adh, dbb = True, hi[rp], i
                    plp, plr = lo[rp], rsis[rp]
                if hi[rp] == np.max(hi[rp-RSI_PIV_LEFT:rp+RSI_PIV_RIGHT+1]):
                    if not np.isnan(php) and hi[rp] > php and rsis[rp] < phr and rp > ds:
                        wds, adl, dsb = True, lo[rp], i
                    php, phr = hi[rp], rsis[rp]
            if wdb and i - dbb > DIV_WAIT_BARS:
                wdb = False
            if wds and i - dsb > DIV_WAIT_BARS:
                wds = False
            dbk, dsk = wdb and cl[i] > adh, wds and cl[i] < adl
            if dbk:
                wdb = False
            if dsk:
                wds = False
            hv = (not is_idx) and (not np.isnan(vma20[i])) and vma20[i] > 0
            aok = (not np.isnan(adxs[i])) and adxs[i] >= ADX_THRESHOLD
            vb = (not hv) or np.isnan(vwaps[i]) or cl[i] > vwaps[i]
            vs = (not hv) or np.isnan(vwaps[i]) or cl[i] < vwaps[i]
            hb, hs = np.isnan(e200s[i]) or cl[i] > e200s[i], np.isnan(e200s[i]) or cl[i] < e200s[i]
            vo = (not hv) or ((not np.isnan(vma15[i])) and vols[i] > vma15[i])
            ob = (not hv) or ((not np.isnan(obvms[i])) and obvs[i] > obvms[i])
            os_ = (not hv) or ((not np.isnan(obvms[i])) and obvs[i] < obvms[i])
            sb = ai * SR_BUFFER_MULT
            nr = (not np.isnan(r_top)) and cl[i] >= r_bot - sb and cl[i] <= r_top
            ns = (not np.isnan(s_top)) and cl[i] <= s_top + sb and cl[i] >= s_bot
            bt = uwick[i] > bsz[i] * 1.4 or (not np.isnan(r_top) and hi[i] > r_top and cl[i] < r_top) or (brat[i] < MIN_BODY_RATIO and cl[i] <= op[i])
            brt = lwick[i] > bsz[i] * 1.4 or (not np.isnan(s_bot) and lo[i] < s_bot and cl[i] > s_bot) or (brat[i] < MIN_BODY_RATIO and cl[i] >= op[i])
            db = (not hv) or (adelt[i] > 0 and dema[i] > 0)
            ds_ = (not hv) or (adelt[i] < 0 and dema[i] < 0)
            xb = hv and vols[i] > vma20[i] * EXH_MULTIPLIER and (rsis[i] > 72 or uwick[i] > bsz[i] or adelt[i] < 0)
            xs = hv and vols[i] > vma20[i] * EXH_MULTIPLIER and (rsis[i] < 28 or lwick[i] > bsz[i] or adelt[i] > 0)
            mb = ((trend == 1 and cl[i] > ema5s[i] and rdir == 1) or dbk or b_eb) and aok and not nr and vb and hb and vo and ob and not bt and db and not xb
            ms = ((trend == -1 and cl[i] < ema5s[i] and rdir == -1) or dsk or s_eb) and aok and not ns and vs and hs and vo and os_ and not brt and ds_ and not xs
            pst = mst
            if mb and mst != 1:
                mst, msl = 1, cl[i] - TSL_ATR_MULT * ai
            elif ms and mst != -1:
                mst, msl = -1, cl[i] + TSL_ATR_MULT * ai
            if mst == 1:
                msl = max(msl, max(lb, cl[i] - TSL_ATR_MULT * ai))
                if cl[i] < msl:
                    mst, msl = 0, np.nan
            elif mst == -1:
                msl = min(msl, min(ub, cl[i] + TSL_ATR_MULT * ai))
                if cl[i] > msl:
                    mst, msl = 0, np.nan
            if i == n - 1 and ((mb and mst == 1 and pst != 1) or (ms and mst == -1 and pst != -1)):
                side = "BUY" if (mb and mst == 1 and pst != 1) else "SELL"
                dec, risk = (3 if (atype == "COMMODITY" and cl[i] < 15) else 2), TSL_ATR_MULT * ai
                vw = vwaps[i]
                vd = round(((cl[i] - vw) / vw * 100.0) if side == "BUY" else ((vw - cl[i]) / vw * 100.0), 2) if (not np.isnan(vw) and vw > 0) else None
                out = {
                    "Type": atype, "Sector": get_stock_sector(sym, atype), "Symbol": sym, "Side": side,
                    "Candle_IST": df.index[i].strftime("%d-%b %H:%M"),
                    "LTP": round(float(cl[i]), dec), "Signal_Price": round(float(cl[i]), dec),
                    "R_Factor": None if rf_now is None else round(rf_now, 2), "ADX": round(float(adxs[i]), 1),
                    "CPR_Pivot": cpr_piv, "CPR_Width_Pct": cpr_w, "VWAP_Dist_Pct": vd,
                    "SL": round(float(cl[i] - risk if side == "BUY" else cl[i] + risk), dec),
                    "TP1": round(float(cl[i] + TP1_RR * risk if side == "BUY" else cl[i] - TP1_RR * risk), dec),
                    "TP2": round(float(cl[i] + TP2_RR * risk if side == "BUY" else cl[i] - TP2_RR * risk), dec)
                }
        return out
    except Exception:
        return None

def evaluate_1h_crossover(sym, df_raw, atype="STOCK", enforce_age=True):
    try:
        is_nse = atype in ("INDEX", "STOCK")
        dfb = normalize_ist(df_raw, is_nse)
        d30 = drop_unclosed_bar(resample_ohlcv(dfb, "30min", is_nse), 30)
        d1h = drop_unclosed_bar(resample_ohlcv(dfb, "60min", is_nse), 60)
        if len(d30) < EMA_SLOW_30M_LEN + 5 or len(d1h) < 50 or (enforce_age and not is_candle_fresh(d1h.index[-1], 60, MAX_SIGNAL_AGE_MINUTES)):
            return None
        d30["e200"] = pine_ema(d30["Close"], EMA_SLOW_30M_LEN)
        d1h["e30"] = pine_ema(d1h["Close"], EMA_FAST_60M_LEN)
        d1h = pd.merge_asof(d1h.sort_index(), d30[["e200"]].sort_index(), left_index=True, right_index=True, direction="backward")
        c, f, s = float(d1h["Close"].iloc[-1]), float(d1h["e30"].iloc[-1]), float(d1h["e200"].iloc[-1])
        if np.isnan(f) or np.isnan(s):
            return None
        bull = bear = False
        for k in range(CROSS_LOOKBACK_1H):
            p = -1 - k
            if abs(p - 1) <= len(d1h):
                fc, sc = float(d1h["e30"].iloc[p]), float(d1h["e200"].iloc[p])
                fp, sp = float(d1h["e30"].iloc[p-1]), float(d1h["e200"].iloc[p-1])
                if c > s and fp <= sp and fc > sc and f > s:
                    bull = True
                    break
                if c < s and fp >= sp and fc < sc and f < s:
                    bear = True
                    break
        if not (bull or bear):
            return None
        pc = d1h["Close"].shift(1).fillna(d1h["Close"])
        tr = pd.concat([d1h["High"] - d1h["Low"], (d1h["High"] - pc).abs(), (d1h["Low"] - pc).abs()], axis=1).max(axis=1)
        an = float(pine_rma(tr, ATR_PERIOD).iloc[-1])
        adx = float(compute_adx(d1h["High"], d1h["Low"], tr, 14).iloc[-1])
        se = float(pine_ema(d1h["Close"], EMA_SIG_PERIOD).iloc[-1])
        mt = 0.001 if atype == "COMMODITY" else 0.05
        br = float(((d1h["Close"] - d1h["Open"]).abs() / (d1h["High"] - d1h["Low"]).clip(lower=mt)).iloc[-1])
        if np.isnan(adx) or adx < ADX_THRESHOLD or br < MIN_1H_BODY_RATIO:
            return None
        dec, risk, o = (3 if (atype == "COMMODITY" and c < 15) else 2), TSL_ATR_MULT * an, float(d1h["Open"].iloc[-1])
        cpr_piv, cpr_w = compute_prev_day_cpr(dfb)
        if (bull and c > o and c > se) or (bear and c < o and c < se):
            side = "BUY" if bull else "SELL"
            return {
                "Type": atype, "Sector": get_stock_sector(sym, atype), "Symbol": sym, "Side": side,
                "Candle_IST": d1h.index[-1].strftime("%d-%b %H:%M"), "LTP": round(c, dec),
                "EMA30_60m": round(f, dec), "EMA200_30m": round(s, dec), "ADX": round(adx, 1),
                "CPR_Pivot": cpr_piv, "CPR_Width_Pct": cpr_w,
                "SL": round(c - risk if bull else c + risk, dec),
                "TP1": round(c + TP1_RR * risk if bull else c - TP1_RR * risk, dec),
                "TP2": round(c + TP2_RR * risk if bull else c - TP2_RR * risk, dec)
            }
        return None
    except Exception:
        return None

def _scan_one_up5(sym, ik, at, tok, e_age):
    di = upstox_fetch_intraday(ik, "minutes", 5, tok)
    if at == "STOCK" and di is not None and not di.empty:
        dc = drop_unclosed_bar(normalize_ist(di, True), 5)
        if len(dc) >= RFACTOR_MA_LEN + 2:
            v = dc["Volume"].fillna(0.0)
            vm = v.rolling(RFACTOR_MA_LEN).mean().iloc[-1]
            if pd.notna(vm) and vm > 0 and not (float(v.iloc[-1] / vm) > MIN_RFACTOR_THRESHOLD):
                return None
    parts = [d for d in (upstox_fetch_hist(ik, "minutes", 5, 28, tok), di) if d is not None and not d.empty]
    if not parts:
        return None
    df = pd.concat(parts).sort_index()
    return evaluate_5m_v14(sym, df[~df.index.duplicated(keep="last")].copy(), at, e_age)

def _scan_one_up1h(sym, ik, at, tok, e_age):
    df = upstox_fetch_combined(ik, "minutes", 30, 65, tok)
    if df is None or df.empty:
        return None
    return evaluate_1h_crossover(sym, df, at, e_age)

def scan_5m_engine(fno, rnse, rcomm, e_age, tok=None):
    res, src = [], ("Upstox API V3" if tok else "Yahoo Finance")
    if tok:
        neq, mcx, _ = load_upstox_instrument_maps()
        jobs = ([(n, ik, "COMMODITY") for n, ik in mcx.items()] if rcomm else []) + (
            ([(n, ik, "INDEX") for n, ik in UPSTOX_INDEX_KEYS.items()] + [(s, neq[s], "STOCK") for s in fno if s in neq]) if rnse else []
        )
        with ThreadPoolExecutor(max_workers=8) as ex:
            futs = [ex.submit(_scan_one_up5, s, ik, at, tok, e_age) for s, ik, at in jobs]
            for f in as_completed(futs):
                try:
                    r = f.result()
                    if r:
                        res.append(r)
                except Exception as err:
                    print(f"5M worker error: {err}")
        return res, src
    if rcomm:
        try:
            cd = yf.download(list(COMMODITY_FUTURES.values()), period="30d", interval="5m", group_by="ticker", auto_adjust=False, threads=True, progress=False)
            for n, tk in COMMODITY_FUTURES.items():
                r = evaluate_5m_v14(n, extract_ticker_df(cd, tk), "COMMODITY", e_age)
                if r:
                    res.append(r)
        except Exception:
            pass
    if rnse:
        try:
            idd = yf.download(list(MAJOR_INDICES.values()), period="30d", interval="5m", group_by="ticker", auto_adjust=False, threads=True, progress=False)
            for n, tk in MAJOR_INDICES.items():
                r = evaluate_5m_v14(n, extract_ticker_df(idd, tk), "INDEX", e_age)
                if r:
                    res.append(r)
        except Exception:
            pass
        for i in range(0, len(fno), BATCH_SIZE):
            b = fno[i:i+BATCH_SIZE]
            try:
                bd = yf.download([f"{s}.NS" for s in b], period="30d", interval="5m", group_by="ticker", auto_adjust=False, threads=True, progress=False)
                for s in b:
                    r = evaluate_5m_v14(s, extract_ticker_df(bd, f"{s}.NS"), "STOCK", e_age)
                    if r:
                        res.append(r)
            except Exception:
                pass
    return res, src

def scan_1h_engine(fno, rnse, rcomm, e_age, tok=None):
    res, src = [], ("Upstox API V3" if tok else "Yahoo Finance")
    if tok:
        neq, mcx, _ = load_upstox_instrument_maps()
        jobs = ([(n, ik, "COMMODITY") for n, ik in mcx.items()] if rcomm else []) + (
            ([(n, ik, "INDEX") for n, ik in UPSTOX_INDEX_KEYS.items()] + [(s, neq[s], "STOCK") for s in fno if s in neq]) if rnse else []
        )
        with ThreadPoolExecutor(max_workers=8) as ex:
            futs = [ex.submit(_scan_one_up1h, s, ik, at, tok, e_age) for s, ik, at in jobs]
            for f in as_completed(futs):
                try:
                    r = f.result()
                    if r:
                        res.append(r)
                except Exception as err:
                    print(f"1H worker error: {err}")
        return res, src
    if rnse:
        for i in range(0, len(fno), BATCH_SIZE):
            b = fno[i:i+BATCH_SIZE]
            try:
                bd = yf.download([f"{s}.NS" for s in b], period="60d", interval="15m", group_by="ticker", auto_adjust=False, threads=True, progress=False)
                for s in b:
                    r = evaluate_1h_crossover(s, extract_ticker_df(bd, f"{s}.NS"), "STOCK", e_age)
                    if r:
                        res.append(r)
            except Exception:
                pass
    return res, src

# --- PARALLEL 5 EMA ENTRY, BREAKEVEN TSL, TP/SL FOLLOW-UPS & EOD SQUARE-OFF ---
def _cur_sym(sym, at):
    return "" if at == "INDEX" else ("₹" if ("(MCX)" in sym or at == "STOCK") else "$")

def send_telegram_text(txt):
    print(txt)
    if not TELEGRAM_BOT_TOKEN or "YOUR_TELEGRAM" in TELEGRAM_BOT_TOKEN:
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    for i in range(0, len(txt), 3800):
        chunk = txt[i:i+3800]
        try:
            r = requests.post(url, json={"chat_id": TELEGRAM_CHAT_ID, "text": chunk, "parse_mode": "Markdown"}, timeout=15)
            if r.status_code == 400:
                requests.post(url, json={"chat_id": TELEGRAM_CHAT_ID, "text": chunk}, timeout=15)
        except Exception as e:
            print(f"Telegram send error: {e}")
        time.sleep(0.25)

def _check_one_5ema(it, neq, mcx, tok, now_ist):
    status_now = it.get("Entry_Status", "PENDING_5EMA")
    if status_now in ("EXPIRED", "SL HIT", "TP 2 HIT", "BE EXIT", "EOD CLOSED"):
        return None
    sym, at = it.get("Symbol", ""), it.get("Type", "STOCK")
    if not sym:
        return None
    sig_price_raw = _clean_cell(it.get("Signal_Price") if it.get("Signal_Price") not in (None, "") else it.get("LTP"))
    try:
        sig_price = float(sig_price_raw)
    except Exception:
        return None
    dec = 3 if (at == "COMMODITY" and sig_price < 15) else 2
    df = pd.DataFrame()
    if tok:
        ik = UPSTOX_INDEX_KEYS.get(sym) if at == "INDEX" else (mcx.get(sym) if at == "COMMODITY" else neq.get(sym))
        if ik:
            df = upstox_fetch_combined(ik, "minutes", 5, 3, tok)
    if df is None or df.empty:
        tk = MAJOR_INDICES.get(sym) if at == "INDEX" else (COMMODITY_FUTURES.get(sym) if at == "COMMODITY" else f"{sym}.NS")
        if tk:
            try:
                df = extract_ticker_df(yf.download(tk, period="3d", interval="5m", auto_adjust=False, progress=False), tk)
            except Exception:
                df = pd.DataFrame()
    if df is None or df.empty or len(df) < 10:
        return None

    df = normalize_ist(df, at in ("INDEX", "STOCK"))
    df["ema5"] = pine_ema(df["Close"], 5)
    lb = df.iloc[-1]
    bar_tag = df.index[-1].strftime("%d-%b %H:%M")
    hi, lo, cl, ema5 = float(lb["High"]), float(lb["Low"]), float(lb["Close"]), float(lb["ema5"])
    hhmm = now_ist.strftime("%H:%M")
    is_eod = now_ist.weekday() < 5 and ((at in ("INDEX", "STOCK") and hhmm >= "15:20") or (at == "COMMODITY" and hhmm >= "23:40"))

    if status_now == "PENDING_5EMA":
        if is_eod:
            it["Entry_Status"], it["Alert_Note"] = "EXPIRED", "EOD before 5 EMA touch"
            return None
        if bar_tag == it.get("Candle_IST", ""):
            return None
        if bar_tag != it.get("Last_Checked_Bar", ""):
            it["Last_Checked_Bar"] = bar_tag
            it["Candles_Checked"] = int(it.get("Candles_Checked") or 0) + 1
        touched = (lo <= ema5) if it.get("Side") == "BUY" else (hi >= ema5)
        if touched:
            ep = round(ema5, dec)
            risk_raw = _clean_cell(it.get("Risk"))
            sl_raw = _clean_cell(it.get("SL"))
            risk = float(risk_raw) if risk_raw != "" else (abs(sig_price - float(sl_raw)) if sl_raw != "" else 0.0)
            if risk <= 0:
                return None
            if it.get("Side") == "BUY":
                sl, t1, t2 = round(ep - risk, dec), round(ep + TP1_RR * risk, dec), round(ep + TP2_RR * risk, dec)
            else:
                sl, t1, t2 = round(ep + risk, dec), round(ep - TP1_RR * risk, dec), round(ep - TP2_RR * risk, dec)
            it.update({
                "Entry_Status": "ENTERED", "Entry_Price_5EMA": ep,
                "Entry_Time_IST": now_ist.strftime("%d-%b %H:%M"),
                "SL": sl, "TP1": t1, "TP2": t2, "Breakeven_SL": "No",
                "Peak_Fav_Price": ep, "Max_Move_Pts": 0.0, "Telegram_Sent": "Yes",
                "Alert_Note": f"5 EMA Entry ({it['Candles_Checked']}/5 bar)"
            })
            return ("ENTERED", it)
        elif int(it.get("Candles_Checked") or 0) >= 5:
            it["Entry_Status"], it["Alert_Note"] = "EXPIRED", "5 EMA not touched in 5 bars"
        return None

    elif status_now in ("ENTERED", "TP 1 HIT"):
        ep_raw = _clean_cell(it.get("Entry_Price_5EMA"))
        if ep_raw == "":
            return None
        ep = float(ep_raw)
        pk_raw = _clean_cell(it.get("Peak_Fav_Price"))
        pk = float(pk_raw) if pk_raw != "" else ep
        prev_st = status_now
        sl_f, tp1_f, tp2_f = float(it["SL"]), float(it["TP1"]), float(it["TP2"])
        if it.get("Side") == "BUY":
            pk = max(pk, hi)
            it["Peak_Fav_Price"], it["Max_Move_Pts"] = round(pk, dec), round(max(0.0, pk - ep), dec)
            if hi >= tp2_f:
                it["Entry_Status"], it["EOD_PnL_Pts"] = "TP 2 HIT", round(tp2_f - ep, dec)
                return ("TP 2 HIT", it)
            elif prev_st == "ENTERED" and hi >= tp1_f:
                it["Entry_Status"], it["SL"], it["Breakeven_SL"], it["Alert_Note"] = "TP 1 HIT", round(ep, dec), "Yes", "TP1 Hit • SL moved to Cost"
                return ("TP 1 HIT", it)
            elif lo <= sl_f:
                if prev_st == "TP 1 HIT":
                    it["Entry_Status"], it["EOD_PnL_Pts"], it["Alert_Note"] = "BE EXIT", 0.0, "Closed at Breakeven after TP1"
                    return ("BE EXIT", it)
                it["Entry_Status"], it["Dist_To_TP1_Before_SL"], it["EOD_PnL_Pts"] = "SL HIT", round(max(0.0, tp1_f - pk), dec), round(sl_f - ep, dec)
                return ("SL HIT", it)
        else:
            pk = min(pk, lo)
            it["Peak_Fav_Price"], it["Max_Move_Pts"] = round(pk, dec), round(max(0.0, ep - pk), dec)
            if lo <= tp2_f:
                it["Entry_Status"], it["EOD_PnL_Pts"] = "TP 2 HIT", round(ep - tp2_f, dec)
                return ("TP 2 HIT", it)
            elif prev_st == "ENTERED" and lo <= tp1_f:
                it["Entry_Status"], it["SL"], it["Breakeven_SL"], it["Alert_Note"] = "TP 1 HIT", round(ep, dec), "Yes", "TP1 Hit • SL moved to Cost"
                return ("TP 1 HIT", it)
            elif hi >= sl_f:
                if prev_st == "TP 1 HIT":
                    it["Entry_Status"], it["EOD_PnL_Pts"], it["Alert_Note"] = "BE EXIT", 0.0, "Closed at Breakeven after TP1"
                    return ("BE EXIT", it)
                it["Entry_Status"], it["Dist_To_TP1_Before_SL"], it["EOD_PnL_Pts"] = "SL HIT", round(max(0.0, pk - tp1_f), dec), round(ep - sl_f, dec)
                return ("SL HIT", it)
        if is_eod:
            pnl = round((cl - ep) if it.get("Side") == "BUY" else (ep - cl), dec)
            it["Entry_Status"], it["EOD_PnL_Pts"], it["Alert_Note"] = "EOD CLOSED", pnl, f"Auto EOD Close @ {round(cl, dec)}"
            return ("EOD CLOSED", it)
    return None

def process_5ema_entries_and_tracking(new_sigs, tok, now_str, sent_info, active_top_sec, headsup_enabled):
    raw_items = _read_json(PENDING_5EMA_FILE, [])
    items = raw_items if isinstance(raw_items, list) else []
    now_ist = datetime.now(IST)
    today_tag = now_ist.strftime("%d-%b")
    items = [x for x in items if isinstance(x, dict) and str(x.get("Candle_IST", "")).startswith(today_tag)]
    ex_ids = {x.get("Signal_ID") for x in items}
    new_headsup = []

    for s in new_sigs:
        sid = f"5M|{s['Symbol']}|{s['Side']}|{s['Candle_IST']}"
        if sid in ex_ids:
            continue
        ex_ids.add(sid)
        rec = {
            "Signal_ID": sid, "Symbol": s["Symbol"], "Type": s["Type"], "Sector": s.get("Sector", ""), "Side": s["Side"],
            "Candle_IST": s["Candle_IST"], "LTP": float(s["LTP"]), "Signal_Price": float(s["LTP"]),
            "Risk": round(abs(float(s["LTP"]) - float(s["SL"])), 3),
            "Setup_Score": s.get("Setup_Score", 0), "Setup_Grade": s.get("Setup_Grade", "B"),
            "Entry_Status": "PENDING_5EMA", "Entry_Price_5EMA": None, "Entry_Time_IST": "",
            "Candles_Checked": 0, "Last_Checked_Bar": s["Candle_IST"],
            "SL": float(s["SL"]), "TP1": float(s["TP1"]), "TP2": float(s["TP2"]), "Breakeven_SL": "No",
            "Peak_Fav_Price": None, "Max_Move_Pts": 0.0, "Dist_To_TP1_Before_SL": None, "EOD_PnL_Pts": None,
            "R_Factor": s.get("R_Factor"), "ADX": s.get("ADX"),
            "Telegram_Sent": "No", "Alert_Note": s.get("Alert_Note", "Waiting 5 EMA touch")
        }
        items.append(rec)
        if headsup_enabled and s.get("Telegram_Sent") == "Yes":
            new_headsup.append(rec)

    if not items:
        _write_json(PENDING_5EMA_FILE, [], indent=2)
        return []

    neq, mcx, _ = load_upstox_instrument_maps()
    events = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = [ex.submit(_check_one_5ema, it, neq, mcx, tok, now_ist) for it in items]
        for f in as_completed(futs):
            try:
                res = f.result()
                if res:
                    events.append(res)
            except Exception as err:
                print(f"5EMA check error: {err}")

    _write_json(PENDING_5EMA_FILE, items, indent=2)
    append_signals_to_local_journal(items, "5M")

    if new_headsup:
        hl = ["👀 *MoneyFlow Heads-Up — Wait for 5 EMA Touch*", f"🕒 {now_str}", "━━━━━━━━━━━━━━━━━━━━"]
        for x in new_headsup:
            c = _cur_sym(x["Symbol"], x["Type"])
            hl.append(f"{'🟢' if x['Side']=='BUY' else '🔴'} *{x['Symbol']}* [`{x.get('Setup_Grade','-')} {x.get('Setup_Score','')}`] — *{x['Side']}* @ `{c}{x.get('Signal_Price','')}` | RVOL: `{x.get('R_Factor') or 'Idx'}`")
        send_telegram_text("\n".join(hl))

    entered = [x for ev, x in events if ev == "ENTERED"]
    updates = [(ev, x) for ev, x in events if ev != "ENTERED"]
    if entered:
        top_txt = ", ".join(active_top_sec) if active_top_sec else "All"
        lines = [
            "🎯 *MoneyFlow — 5 EMA Touch Entry Confirmed*", f"🕒 {now_str}",
            f"🧭 Sentiment: `{sent_info.get('sentiment','ALL')}` | Top: `{top_txt}`", "━━━━━━━━━━━━━━━━━━━━"
        ]
        for x in entered:
            c = _cur_sym(x["Symbol"], x["Type"])
            lines.append(
                f"{'🟢' if x['Side']=='BUY' else '🔴'} *{x['Symbol']}* [`{x.get('Setup_Grade','-')} {x.get('Setup_Score','')}`] — *{x['Side']} ENTERED*\n"
                f"  Signal: `{c}{x.get('Signal_Price','')}` → *5 EMA Entry:* `{c}{x.get('Entry_Price_5EMA','')}`\n"
                f"  SL: `{c}{x.get('SL','')}` | TP1: `{c}{x.get('TP1','')}` | TP2: `{c}{x.get('TP2','')}`"
            )
        lines.append("━━━━━━━━━━━━━━━━━━━━\n_MoneyFlow v15 — Created by R.Modak_")
        send_telegram_text("\n".join(lines))

    if updates:
        ul = ["📢 *MoneyFlow — Trade Status Update*", f"🕒 {now_str}", "━━━━━━━━━━━━━━━━━━━━"]
        for ev, x in updates:
            c = _cur_sym(x["Symbol"], x["Type"])
            icon = "🎯" if "TP" in ev else ("🛑" if ev == "SL HIT" else ("⚖️" if ev == "BE EXIT" else "🔔"))
            gap_fmt = _fmt_num_safe(x.get("Dist_To_TP1_Before_SL"), ".2f")
            extra = (
                f" | *SL→BE:* `{c}{x.get('SL','')}`" if ev == "TP 1 HIT"
                else (f" | *TP1 Gap:* `{c}{gap_fmt}`" if ev == "SL HIT" and gap_fmt != "" else "")
            )
            pnl_fmt = _fmt_num_safe(x.get("EOD_PnL_Pts"), "+.2f")
            pnl_s = f" | *PnL:* `{c}{pnl_fmt}`" if pnl_fmt != "" else ""
            ul.append(
                f"{icon} *{x['Symbol']}* ({x['Side']}) — *{ev}*\n"
                f"  Entry: `{c}{x.get('Entry_Price_5EMA','')}` | Max Move: `+{x.get('Max_Move_Pts', 0)}`{extra}{pnl_s}"
            )
        send_telegram_text("\n".join(ul))
    return items

# --- DAILY AUTO EOD SUMMARY REPORT ---
def maybe_send_eod_summary(market_kind):
    now = datetime.now(IST)
    if now.weekday() >= 5:
        return
    today_iso, today_disp, hhmm = now.strftime("%Y-%m-%d"), now.strftime("%d-%b-%Y"), now.strftime("%H:%M")
    state = _read_json(EOD_STATE_FILE, {})
    if not isinstance(state, dict):
        state = {}
    if market_kind == "NSE":
        if not ("15:30" <= hhmm <= "16:20") or state.get("nse_date") == today_iso:
            return
    else:
        if not ("23:48" <= hhmm <= "23:59") or state.get("mcx_date") == today_iso:
            return

    df = load_local_journal()
    if df.empty:
        return
    sub = df[df["Date_IST"].astype(str).str.strip() == today_disp]
    sub = sub[sub["Type"].isin(["INDEX", "STOCK"])] if market_kind == "NSE" else sub[sub["Type"] == "COMMODITY"]
    if sub.empty:
        return
    sub5 = sub[sub["Timeframe"] == "5M"]
    tot = len(sub5)
    ent = sub5[sub5["Entry_Status"].isin(["ENTERED", "TP 1 HIT", "TP 2 HIT", "SL HIT", "BE EXIT", "EOD CLOSED"])]
    n_ent = len(ent)
    tp_c = int(ent["Entry_Status"].isin(["TP 1 HIT", "TP 2 HIT"]).sum())
    sl_c = int((ent["Entry_Status"] == "SL HIT").sum())
    be_c = int((ent["Entry_Status"] == "BE EXIT").sum())
    ec_c = int((ent["Entry_Status"] == "EOD CLOSED").sum())
    fill_r = (n_ent / tot * 100.0) if tot else 0.0
    win_r = (tp_c / (tp_c + sl_c) * 100.0) if (tp_c + sl_c) else 0.0
    mv_vals = pd.to_numeric(ent["Max_Move_Pts"], errors="coerce").dropna()
    avg_mv = round(float(mv_vals.mean()), 2) if len(mv_vals) else 0.0
    pnl_vals = pd.to_numeric(ent["EOD_PnL_Pts"], errors="coerce").dropna()
    tot_pnl = round(float(pnl_vals.sum()), 2) if len(pnl_vals) else 0.0
    best_sec = "N/A"
    if not ent.empty:
        ev_s = ent.copy()
        ev_s["mv"] = pd.to_numeric(ev_s["Max_Move_Pts"], errors="coerce").fillna(0.0)
        grp_mv = ev_s.groupby("Sector")["mv"].mean()
        if not grp_mv.empty:
            best_sec = str(grp_mv.idxmax())

    msg = "\n".join([
        f"📊 *MoneyFlow EOD Summary — {market_kind}*", f"📅 {today_disp} ({hhmm} IST)", "━━━━━━━━━━━━━━━━━━━━",
        f"• Total 5M Signals: `{tot}` | Entered: `{n_ent}` (`{fill_r:.1f}%` Fill)",
        f"• TP1/TP2: `{tp_c}` | SL: `{sl_c}` | BE Exit: `{be_c}` | EOD Close: `{ec_c}`",
        f"• Win Rate (TP vs SL): `{win_r:.1f}%`",
        f"• Avg Max Move: `+{avg_mv}` pts | Net EOD Pts: `{tot_pnl:+.2f}`",
        f"• Best Sector: `{best_sec}`",
        "━━━━━━━━━━━━━━━━━━━━\n_MoneyFlow Portal v15 — Created by R.Modak_"
    ])
    send_telegram_text(msg)
    state["nse_date" if market_kind == "NSE" else "mcx_date"] = today_iso
    _write_json(EOD_STATE_FILE, state, indent=2)

# --- PORTAL JSON MERGE & MAIN ---
def _merge_same_day(existing_list, new_list, today_tag):
    m = {}
    for s in (existing_list if isinstance(existing_list, list) else []):
        if isinstance(s, dict):
            c = str(s.get("Candle_IST", ""))
            if c.startswith(today_tag):
                m[f"{s.get('Symbol')}|{s.get('Side')}|{c}"] = s
    for s in (new_list if isinstance(new_list, list) else []):
        if isinstance(s, dict):
            c = str(s.get("Candle_IST", ""))
            m[f"{s.get('Symbol')}|{s.get('Side')}|{c}"] = s
    out = list(m.values())
    out.sort(key=lambda x: str(x.get("Candle_IST", "")), reverse=True)
    return out

def export_portal_json(now_str, src, sent_info, sec_df=None, stk_df=None, top_info=None, sigs_5m=None, sigs_1h=None, opt_bias=None, tok_meta=None):
    ex = _read_json(PORTAL_DATA_FILE, {})
    if not isinstance(ex, dict):
        ex = {}
    neq, mcx, _ = load_upstox_instrument_maps()
    today_tag = datetime.now(IST).strftime("%d-%b")
    ex.update({
        "updated_at_ist": now_str, "data_source": src, "sentiment": sent_info,
        "instrument_keys": {**ALL_TICKER_INDEX_KEYS, **mcx, **neq}, "mcx_ticker_symbols": list(mcx.keys())
    })
    if tok_meta is not None:
        ex["token_status"] = {
            "active": bool(tok_meta), "updated_at_ist": tok_meta.get("updated_at_ist", ""),
            "updated_iso": tok_meta.get("updated_iso", ""), "validity_days": int(tok_meta.get("validity_days", 30))
        }
    if sec_df is not None and not sec_df.empty:
        ex["sectors"] = json.loads(sec_df.to_json(orient="records"))
    if stk_df is not None and not stk_df.empty:
        ex["stock_flows"] = json.loads(stk_df.to_json(orient="records"))
    if top_info:
        if top_info.get("top_bullish_sectors"):
            ex["top_bullish_sectors"] = top_info["top_bullish_sectors"]
        if top_info.get("top_bearish_sectors"):
            ex["top_bearish_sectors"] = top_info["top_bearish_sectors"]
        if top_info.get("top_rvol_movers"):
            ex["top_rvol_movers"] = top_info["top_rvol_movers"]
    if opt_bias:
        ex["option_chain_bias"] = opt_bias
    if sigs_5m is not None:
        ex["signals_5m"] = _merge_same_day(ex.get("signals_5m", []), sigs_5m, today_tag)
    if sigs_1h is not None:
        ex["signals_1h"] = _merge_same_day(ex.get("signals_1h", []), sigs_1h, today_tag)
    _write_json(PORTAL_DATA_FILE, ex)

def run_5m_scan(fno, rnse, rcomm, e_age, tok, tok_meta):
    now_str = datetime.now(IST).strftime("%d-%b-%Y %I:%M %p IST")
    sent = evaluate_nifty_market_sentiment(tok)
    sec_df, stk_df, top_info = (
        compute_sector_money_flow(fno, tok, TOP_SECTORS_COUNT)
        if rnse else (pd.DataFrame(), pd.DataFrame(), {"top_bullish_sectors": [], "top_bearish_sectors": [], "sector_ranks": {}})
    )
    opt_bias = fetch_option_chain_bias(tok) if (rnse and tok) else {}
    ex_p = _read_json(PORTAL_DATA_FILE, {})
    ex_1h = ex_p.get("signals_1h", []) if isinstance(ex_p, dict) else []
    today_tag = datetime.now(IST).strftime("%d-%b")
    h1_set = {
        f"{x.get('Symbol')}|{x.get('Side')}"
        for x in (ex_1h if isinstance(ex_1h, list) else [])
        if isinstance(x, dict) and str(x.get("Candle_IST", "")).startswith(today_tag)
    }
    active_top = top_info["top_bullish_sectors"] if sent["sentiment"] == "BULLISH" else top_info["top_bearish_sectors"]
    raw, src = scan_5m_engine(fno, rnse, rcomm, e_age, tok)
    tagged, _ = (
        classify_signals_for_telegram(raw, sent["sentiment"], top_info.get("top_bullish_sectors", []), top_info.get("top_bearish_sectors", []), TOP_SECTORS_COUNT, True)
        if raw else ([], [])
    )
    for s in tagged:
        sc, gr = compute_setup_grade(s, top_info.get("sector_ranks", {}), h1_set)
        s["Setup_Score"], s["Setup_Grade"] = sc, gr
    cfg = load_portal_config()
    tracked = process_5ema_entries_and_tracking(tagged, tok, now_str, sent, active_top, cfg["send_headsup_alerts"])
    export_portal_json(now_str, src, sent, sec_df, stk_df, top_info, sigs_5m=tracked, opt_bias=opt_bias, tok_meta=tok_meta)
    maybe_send_eod_summary("NSE")
    maybe_send_eod_summary("MCX")
    print(f"[{now_str}] v15.1 5M OK | Sent={sent['sentiment']} | Tracked={len(tracked)} | OptBias={list(opt_bias.keys())}")

def run_1h_scan(fno, rnse, rcomm, e_age, tok, tok_meta):
    now_str = datetime.now(IST).strftime("%d-%b-%Y %I:%M %p IST")
    sent = evaluate_nifty_market_sentiment(tok)
    raw, src = scan_1h_engine(fno, rnse, rcomm, e_age, tok)
    if not raw:
        export_portal_json(now_str, src, sent, sigs_1h=[], tok_meta=tok_meta)
        return
    tagged, matched = classify_signals_for_telegram(raw, sent["sentiment"], [], [], TOP_SECTORS_COUNT, False)
    for s in tagged:
        sc, gr = compute_setup_grade(s, {}, set())
        s["Setup_Score"], s["Setup_Grade"] = sc, gr
    export_portal_json(now_str, src, sent, sigs_1h=tagged, tok_meta=tok_meta)
    append_signals_to_local_journal(tagged, "1H")
    if matched:
        lines = ["🚀 *MoneyFlow 1H Crossover*", f"🕒 {now_str}", "━━━━━━━━━━━━━━━━━━━━"]
        for s in matched:
            c = _cur_sym(s["Symbol"], s["Type"])
            lines.append(
                f"{'🟢' if s['Side']=='BUY' else '🔴'} *{s['Symbol']}* [`{s.get('Setup_Grade','-')} {s.get('Setup_Score','')}`] — *{s['Side']}* @ `{c}{s['LTP']}`\n"
                f"  SL: `{c}{s['SL']}` | TP1: `{c}{s['TP1']}` | TP2: `{c}{s['TP2']}`"
            )
        send_telegram_text("\n".join(lines))

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["5m", "1h", "both"], default="both")
    ap.add_argument("--market", choices=["all", "nse", "comm"], default="all")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    now_ist = datetime.now(IST)
    rnse = (args.market in ("all", "nse")) and (args.force or is_nse_market_open(now_ist))
    rcomm = (args.market in ("all", "comm")) and (args.force or is_mcx_market_open(now_ist))
    if not rnse and not rcomm:
        maybe_send_eod_summary("NSE")
        maybe_send_eod_summary("MCX")
        print(f"[{now_ist.strftime('%H:%M IST')}] Markets closed.")
    else:
        tok, tmeta = load_active_upstox_token(TELEGRAM_BOT_TOKEN)
        if tok and not validate_upstox_token(tok)[0]:
            tok, tmeta = None, {}
        fno = get_only_fno_symbols() if rnse else []
        if args.mode in ("5m", "both"):
            run_5m_scan(fno, rnse, rcomm, not args.force, tok, tmeta)
        if args.mode in ("1h", "both"):
            run_1h_scan(fno, rnse, rcomm, not args.force, tok, tmeta)
