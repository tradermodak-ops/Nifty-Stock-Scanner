# MoneyFlow Portal Auto Scanner — Cyber 3D + All Indices + All Active MCX Futures
# Created by R.Modak, Chandrakona Town

import os, io, gzip, json, math, time, base64, hashlib, argparse
from urllib.parse import quote
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone, timedelta

import requests
import numpy as np
import pandas as pd
import yfinance as yf

try:
    from cryptography.fernet import Fernet
    HAS_CRYPTO = True
except ImportError:
    HAS_CRYPTO = False

# ==============================================================================
# 1. CONFIGURATION
# ==============================================================================
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "YOUR_TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID   = os.getenv("TELEGRAM_CHAT_ID", "YOUR_TELEGRAM_CHAT_ID")

TOKEN_VAULT_FILE  = "upstox_token.enc"
PORTAL_DATA_FILE  = "portal_data.json"
PENDING_5EMA_FILE = "pending_5ema.json"
JOURNAL_FILE      = "trade_journal.csv"

JOURNAL_COLUMNS = [
    "Signal_ID", "Date_IST", "Candle_Time_IST", "Logged_At_IST",
    "Timeframe", "Type", "Sector", "Symbol", "Side",
    "Signal_Price", "Entry_Status", "Entry_Price_5EMA", "Entry_Time_IST",
    "SL", "TP1", "TP2", "Max_Move_Pts", "Dist_To_TP1_Before_SL",
    "R_Factor", "ADX", "Telegram_Sent", "Alert_Note"
]

BATCH_SIZE, TOP_SECTORS_COUNT = 40, 5
MAX_SIGNAL_AGE_MINUTES = 12.0
RFACTOR_MA_LEN, MIN_RFACTOR_THRESHOLD, REQUIRE_RFACTOR_RISING = 20, 1.50, False
MIN_1H_BODY_RATIO, EMA_FAST_60M_LEN, EMA_SLOW_30M_LEN, CROSS_LOOKBACK_1H = 0.50, 30, 200, 1
ATR_PERIOD, SUPERTREND_MULT, RENKO_ATR_MULT, RENKO_SENS = 5, 3.5, 10.0, 1.0
EMA_SIG_PERIOD, ADX_THRESHOLD, PIVOT_BARS = 5, 20.0, 10
SR_ZONE_WIDTH, SR_BUFFER_MULT, MIN_BODY_RATIO, EXH_MULTIPLIER = 0.5, 0.5, 0.35, 2.2
VOL_MA_LEN, OBV_SMA_LEN, RSI_DIV_LEN = 15, 10, 14
RSI_PIV_LEFT, RSI_PIV_RIGHT, DIV_WAIT_BARS = 5, 5, 30
TSL_ATR_MULT, TP1_RR, TP2_RR = 1.5, 2.0, 4.0

IST = timezone(timedelta(hours=5, minutes=30))
INDEX_EXCLUDE = {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50", "SENSEX", "BANKEX", "SYMBOL", "UNDERLYING"}

MAJOR_INDICES = {
    "NIFTY 50": "^NSEI", "BANK NIFTY": "^NSEBANK",
    "FIN NIFTY": "NIFTY_FIN_SERVICE.NS", "MIDCAP NIFTY": "NIFTY_MID_SELECT.NS"
}
UPSTOX_INDEX_KEYS = {
    "NIFTY 50": "NSE_INDEX|Nifty 50", "BANK NIFTY": "NSE_INDEX|Nifty Bank",
    "FIN NIFTY": "NSE_INDEX|Nifty Fin Service", "MIDCAP NIFTY": "NSE_INDEX|NIFTY MID SELECT"
}
ALL_TICKER_INDEX_KEYS = {
    "NIFTY 50":       "NSE_INDEX|Nifty 50",
    "BANK NIFTY":     "NSE_INDEX|Nifty Bank",
    "FIN NIFTY":      "NSE_INDEX|Nifty Fin Service",
    "MIDCAP NIFTY":   "NSE_INDEX|NIFTY MID SELECT",
    "SENSEX":         "BSE_INDEX|SENSEX",
    "INDIA VIX":      "NSE_INDEX|India VIX",
    "NIFTY IT":       "NSE_INDEX|Nifty IT",
    "NIFTY PHARMA":   "NSE_INDEX|Nifty Pharma",
    "NIFTY AUTO":     "NSE_INDEX|Nifty Auto",
    "NIFTY METAL":    "NSE_INDEX|Nifty Metal",
    "NIFTY FMCG":     "NSE_INDEX|Nifty FMCG",
    "NIFTY ENERGY":   "NSE_INDEX|Nifty Energy",
    "NIFTY PSU BANK": "NSE_INDEX|Nifty PSU Bank",
    "NIFTY REALTY":   "NSE_INDEX|Nifty Realty"
}

# Global Fallback if Upstox token is inactive
COMMODITY_FUTURES = {
    "GOLD (COMEX)": "GC=F", "SILVER (COMEX)": "SI=F",
    "CRUDEOIL (NYMEX)": "CL=F", "NATURALGAS (NYMEX)": "NG=F",
    "COPPER (COMEX)": "HG=F"
}

# Priority display order for MCX Futures in Live Ticker (any extra active MCX future is also auto-added!)
MCX_PRIORITY_ORDER = [
    "GOLD", "GOLDM", "GOLDGUINEA", "GOLDPETAL", "GOLDTEN",
    "SILVER", "SILVERM", "SILVERMIC",
    "CRUDEOIL", "CRUDEOILM", "NATURALGAS", "NATGASMINI",
    "COPPER", "ZINC", "ZINCMINI", "ALUMINIUM", "ALUMINI",
    "LEAD", "LEADMINI", "NICKEL",
    "MENTHAOIL", "COTTONCNDY", "KAPAS", "MCXBULLDEX", "MCXMETLDEX"
]

SECTOR_STOCKS = {
    "Banking": ["HDFCBANK","ICICIBANK","KOTAKBANK","AXISBANK","INDUSINDBK","AUBANK","BANDHANBNK","FEDERALBNK","IDFCFIRSTB","RBLBANK","YESBANK"],
    "PSU Bank": ["SBIN","BANKBARODA","PNB","CANBK","UNIONBANK","INDIANB","BANKINDIA"],
    "Financial Services": ["BAJFINANCE","BAJAJFINSV","JIOFIN","SHRIRAMFIN","CHOLAFIN","PFC","RECLTD","SBILIFE","HDFCLIFE","ICICIPRULI","ICICIGI","LICI","SBICARD","HDFCAMC","MUTHOOTFIN","MANAPPURAM","M&MFIN","LTF","ABCAPITAL","LICHSGFIN","PNBHOUSING","POONAWALLA","MFSL","BSE","CDSL","CAMS","ANGELONE","MCX","KFINTECH","IIFL","PEL","360ONE","HUDCO","IREDA","IRFC","PAYTM","POLICYBZR"],
    "IT": ["TCS","INFY","HCLTECH","WIPRO","TECHM","LTIM","COFORGE","PERSISTENT","MPHASIS","KPITTECH","OFSS","TATAELXSI","TATATECH","CYIENT","BSOFT","LTTS","NAUKRI","SONATSOFTW"],
    "Auto": ["MARUTI","M&M","TATAMOTORS","BAJAJ-AUTO","EICHERMOT","HEROMOTOCO","TVSMOTOR","ASHOKLEY","BHARATFORG","BOSCHLTD","ESCORTS","EXIDEIND","BALKRISIND","MOTHERSON","SONACOMS","TIINDIA","UNOMINDA","APOLLOTYRE","MRF","AMARAJABAT"],
    "Pharma & Health": ["SUNPHARMA","CIPLA","DRREDDY","DIVISLAB","APOLLOHOSP","LUPIN","AUROPHARMA","ALKEM","TORNTPHARM","ZYDUSLIFE","BIOCON","GLENMARK","GRANULES","LAURUSLABS","SYNGENE","MANKIND","MAXHEALTH","FORTIS","PPLPHARMA","GLAND","IPCALAB"],
    "Metal & Mining": ["TATASTEEL","HINDALCO","JSWSTEEL","VEDL","JINDALSTEL","NMDC","NATIONALUM","SAIL","HINDCOPPER","HINDZINC","JSL","APLAPOLLO","COALINDIA"],
    "FMCG": ["HINDUNILVR","ITC","NESTLEIND","BRITANNIA","TATACONSUM","GODREJCP","DABUR","MARICO","COLPAL","VBL","UNITDSPR","PATANJALI","UBL","RADICO"],
    "Energy & Power": ["NTPC","POWERGRID","TATAPOWER","ADANIGREEN","ADANIENSOL","JSWENERGY","TORNTPOWER","NHPC","SJVN","CESC","IEX","INOXWIND","SUZLON"],
    "Oil & Gas": ["RELIANCE","ONGC","IOC","BPCL","HINDPETRO","GAIL","OIL","PETRONET","IGL","MGL","ATGL","GUJGASLTD"],
    "Infra & Capital Goods": ["LT","HAL","BEL","SIEMENS","ABB","CGPOWER","CUMMINSIND","BHEL","ADANIPORTS","ADANIENT","BDL","MAZDOCK","RVNL","NBCC","NCC","IRB","GMRAIRPORT","CONCOR","TITAGARH","POLYCAB","KEI","HAVELLS","CROMPTON","VOLTAS","BLUESTARCO","DIXON","KAYNES","AMBER","PGEL","ASTRAL","SUPREMEIND","SOLARINDS","ULTRACEMCO","GRASIM","AMBUJACEM","SHREECEM","ACC","DALBHARAT","JKCEMENT","RAMCOCEM"],
    "Realty": ["DLF","GODREJPROP","LODHA","OBEROIRLTY","PRESTIGE","PHOENIXLTD","BRIGADE"],
    "Chemicals": ["PIDILITIND","SRF","PIIND","UPL","DEEPAKNTR","AARTIIND","TATACHEM","CHAMBLFERT","ASIANPAINT","BERGEPAINT","NAVINFLUOR","COROMANDEL"],
    "Consumer & Telecom": ["BHARTIARTL","INDUSTOWER","IDEA","TATACOMM","HFCL","TITAN","TRENT","DMART","ZOMATO","ETERNAL","INDIGO","IRCTC","INDHOTEL","JUBLFOOD","NYKAA","DELHIVERY","KALYANKJIL","ABFRL","PAGEIND","BATAINDIA"]
}
STOCK_SECTOR_MAP = {s.upper(): sec for sec, syms in SECTOR_STOCKS.items() for s in syms}
FALLBACK_FNO_STOCKS = sorted(STOCK_SECTOR_MAP.keys())

def get_stock_sector(symbol: str, asset_type: str = "STOCK") -> str:
    if asset_type == "INDEX": return "Major Index"
    if asset_type == "COMMODITY": return "MCX Commodity"
    return STOCK_SECTOR_MAP.get(str(symbol).strip().upper(), "Others")

# ==============================================================================
# 2. ENCRYPTED UPSTOX TOKEN VAULT
# ==============================================================================
def _derive_fernet_key(secret_material: str) -> bytes:
    return base64.urlsafe_b64encode(hashlib.sha256(secret_material.encode("utf-8")).digest())

def encrypt_upstox_vault(token_str: str, secret_material: str, validity_days: int = 30) -> str:
    if not HAS_CRYPTO: raise RuntimeError("cryptography package missing.")
    f = Fernet(_derive_fernet_key(secret_material))
    now_ist = datetime.now(IST)
    return json.dumps({
        "enc": f.encrypt(token_str.strip().encode("utf-8")).decode("utf-8"),
        "updated_at_ist": now_ist.strftime("%d-%b-%Y %I:%M %p IST"),
        "updated_iso": now_ist.isoformat(),
        "validity_days": int(validity_days)
    }, indent=2)

def decrypt_upstox_vault(vault_json_str: str, secret_material: str):
    try:
        meta = json.loads(vault_json_str)
        enc = meta.get("enc", "")
        if not enc or not HAS_CRYPTO or not secret_material or "YOUR_TELEGRAM" in secret_material:
            return None, meta
        return Fernet(_derive_fernet_key(secret_material)).decrypt(enc.encode("utf-8")).decode("utf-8").strip(), meta
    except Exception:
        return None, {}

def load_active_upstox_token(secret_material: str | None = None):
    secret = secret_material or TELEGRAM_BOT_TOKEN
    if os.path.exists(TOKEN_VAULT_FILE):
        try:
            with open(TOKEN_VAULT_FILE, "r", encoding="utf-8") as fp:
                tok, meta = decrypt_upstox_vault(fp.read(), secret)
            if tok: return tok, meta
        except Exception:
            pass
    env_tok = os.getenv("UPSTOX_ACCESS_TOKEN", "").strip()
    return (env_tok, {"updated_at_ist": "Environment Secret", "validity_days": 30}) if env_tok else (None, {})

# ==============================================================================
# 3. UPSTOX API V3 ENGINE (DYNAMICALLY LOADS ALL ACTIVE MCX FUTURES)
# ==============================================================================
_UPSTOX_INSTRUMENT_CACHE = None

def upstox_headers(token: str) -> dict:
    return {"Accept": "application/json", "Authorization": f"Bearer {token.strip()}"}

def validate_upstox_token(token: str):
    if not token or len(token.strip()) < 20: return False, "Invalid token."
    try:
        today, past = datetime.now(IST).strftime("%Y-%m-%d"), (datetime.now(IST) - timedelta(days=7)).strftime("%Y-%m-%d")
        r = requests.get(f"https://api.upstox.com/v3/historical-candle/{quote('NSE_INDEX|Nifty 50', safe='')}/days/1/{today}/{past}", headers=upstox_headers(token), timeout=10)
        return (True, "Verified") if (r.status_code == 200 and r.json().get("status") == "success") else (False, f"HTTP {r.status_code}")
    except Exception as exc:
        return False, str(exc)

def load_upstox_instrument_maps():
    """Loads ALL NSE F&O equities and ALL active front-month MCX Futures dynamically."""
    global _UPSTOX_INSTRUMENT_CACHE
    if _UPSTOX_INSTRUMENT_CACHE is not None: return _UPSTOX_INSTRUMENT_CACHE
    nse_eq_map, fno_underlyings, mcx_fut_map = {}, set(), {}

    # 1. NSE F&O Equities
    try:
        r_nse = requests.get("https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz", timeout=25)
        if r_nse.status_code == 200:
            rows = json.loads(gzip.decompress(r_nse.content).decode("utf-8"))
            eq_lookup = {}
            for row in rows:
                seg, itype = row.get("segment"), row.get("instrument_type")
                if seg == "NSE_FO" and itype == "FUT":
                    und = str(row.get("underlying_symbol") or row.get("asset_symbol") or "").strip().upper()
                    if und and und not in INDEX_EXCLUDE and " " not in und: fno_underlyings.add(und)
                elif seg == "NSE_EQ" and itype == "EQ":
                    tsym, ikey = str(row.get("trading_symbol") or "").strip().upper(), row.get("instrument_key")
                    if tsym and ikey: eq_lookup[tsym] = ikey
            for sym in sorted(fno_underlyings):
                if sym in eq_lookup: nse_eq_map[sym] = eq_lookup[sym]
    except Exception as exc:
        print(f"Upstox NSE map error: {exc}")

    # 2. ALL Active MCX Futures (auto-discovers nearest expiry for EVERY MCX commodity & index)
    try:
        r_mcx = requests.get("https://assets.upstox.com/market-quote/instruments/exchange/MCX.json.gz", timeout=25)
        if r_mcx.status_code == 200:
            rows = json.loads(gzip.decompress(r_mcx.content).decode("utf-8"))
            now_ms = int(time.time() * 1000)
            cands = {}
            for row in rows:
                if row.get("segment") != "MCX_FO": continue
                itype = str(row.get("instrument_type") or "").upper()
                if itype not in ("FUT", "FUTCOM", "FUTIDX"): continue
                exp = int(row.get("expiry") or 0)
                if exp < now_ms: continue
                tsym = str(row.get("trading_symbol") or "").strip().upper()
                root = str(row.get("asset_symbol") or row.get("underlying_symbol") or (tsym.split()[0] if tsym else "")).strip().upper()
                ikey = row.get("instrument_key")
                if not root or not ikey or " " in root: continue
                cands.setdefault(root, []).append((exp, ikey))

            # Sort roots: priority list first, then alphabetical for any additional active MCX futures
            prio_idx = {r: i for i, r in enumerate(MCX_PRIORITY_ORDER)}
            sorted_roots = sorted(cands.keys(), key=lambda r: (prio_idx.get(r, 999), r))
            for root in sorted_roots:
                cands[root].sort(key=lambda x: x[0])
                mcx_fut_map[f"{root} (MCX)"] = cands[root][0][1]
    except Exception as exc:
        print(f"Upstox MCX map error: {exc}")

    fno_list = sorted(nse_eq_map.keys()) if len(nse_eq_map) >= 150 else sorted(FALLBACK_FNO_STOCKS)
    _UPSTOX_INSTRUMENT_CACHE = (nse_eq_map, mcx_fut_map, fno_list)
    print(f"Loaded maps: {len(nse_eq_map)} NSE F&O stocks, {len(mcx_fut_map)} active MCX futures.")
    return _UPSTOX_INSTRUMENT_CACHE

def upstox_batch_quotes(instrument_keys: list[str], token: str) -> dict:
    out, keys = {}, [k for k in instrument_keys if k]
    if not keys or not token: return out
    headers = upstox_headers(token)
    for i in range(0, len(keys), 200):
        try:
            r = requests.get("https://api.upstox.com/v2/market-quote/quotes", headers=headers, params={"instrument_key": ",".join(keys[i:i+200])}, timeout=15)
            if r.status_code == 200:
                for _, item in (r.json().get("data", {}) or {}).items():
                    if item.get("instrument_token"): out[item["instrument_token"]] = item
        except Exception:
            pass
    return out

def _candles_list_to_df(candles: list) -> pd.DataFrame:
    if not candles: return pd.DataFrame()
    df = pd.DataFrame(candles)
    if df.shape[1] < 6: return pd.DataFrame()
    df = df.iloc[:, :6].copy()
    df.columns = ["Timestamp", "Open", "High", "Low", "Close", "Volume"]
    df["Timestamp"] = pd.to_datetime(df["Timestamp"], utc=True).dt.tz_convert(IST)
    df = df.set_index("Timestamp").sort_index()
    for col in ["Open", "High", "Low", "Close", "Volume"]: df[col] = pd.to_numeric(df[col], errors="coerce")
    return df.dropna(subset=["Open", "High", "Low", "Close"])

def upstox_fetch_intraday_candles(ikey: str, unit: str, interval: int, token: str) -> pd.DataFrame:
    try:
        r = requests.get(f"https://api.upstox.com/v3/historical-candle/intraday/{quote(ikey, safe='')}/{unit}/{interval}", headers=upstox_headers(token), timeout=10)
        if r.status_code == 200: return _candles_list_to_df(r.json().get("data", {}).get("candles", []))
    except Exception:
        pass
    return pd.DataFrame()

def upstox_fetch_historical_candles(ikey: str, unit: str, interval: int, days_back: int, token: str) -> pd.DataFrame:
    try:
        now_ist = datetime.now(IST)
        r = requests.get(f"https://api.upstox.com/v3/historical-candle/{quote(ikey, safe='')}/{unit}/{interval}/{now_ist.strftime('%Y-%m-%d')}/{(now_ist - timedelta(days=days_back)).strftime('%Y-%m-%d')}", headers=upstox_headers(token), timeout=12)
        if r.status_code == 200: return _candles_list_to_df(r.json().get("data", {}).get("candles", []))
    except Exception:
        pass
    return pd.DataFrame()

def upstox_fetch_combined_candles(ikey: str, unit: str, interval: int, days_back: int, token: str) -> pd.DataFrame:
    parts = [d for d in (upstox_fetch_historical_candles(ikey, unit, interval, days_back, token), upstox_fetch_intraday_candles(ikey, unit, interval, token)) if d is not None and not d.empty]
    if not parts: return pd.DataFrame()
    df = pd.concat(parts).sort_index()
    return df[~df.index.duplicated(keep="last")]

# ==============================================================================
# 4. SECTOR MONEY FLOW WITH TIME-ADJUSTED LIVE RVOL
# ==============================================================================
def _fetch_20d_avg_volumes(fno_symbols: list[str]) -> dict[str, float]:
    avg_map = {}
    for i in range(0, len(fno_symbols), 50):
        batch = fno_symbols[i : i + 50]
        try:
            bdf = yf.download(
                [f"{s}.NS" for s in batch], period="1mo", interval="1d",
                group_by="ticker", auto_adjust=False, threads=True, progress=False
            )
            for sym in batch:
                sub = extract_ticker_df(bdf, f"{sym}.NS")
                if len(sub) >= 3:
                    hist_vol = sub["Volume"].iloc[:-1].tail(20)
                    pos_vol = hist_vol[hist_vol > 0]
                    mv = float(pos_vol.mean()) if len(pos_vol) else 0.0
                    if mv > 0: avg_map[sym] = mv
        except Exception:
            pass
    return avg_map

def compute_sector_money_flow(fno_symbols: list[str], upstox_token: str | None = None, top_n: int = TOP_SECTORS_COUNT):
    stock_rows, source = [], ("Upstox API V3" if upstox_token else "Yahoo Finance")
    avg_vol_map = _fetch_20d_avg_volumes(fno_symbols)

    now_ist = datetime.now(IST)
    mkt_open = now_ist.replace(hour=9, minute=15, second=0, microsecond=0)
    elapsed_min = (now_ist - mkt_open).total_seconds() / 60.0
    time_fraction = 1.0 if (now_ist.weekday() >= 5 or elapsed_min <= 0 or elapsed_min >= 375) else (max(5.0, elapsed_min) / 375.0)

    def _calc_rvol(sym: str, vol: float) -> float:
        avg_v = avg_vol_map.get(sym, 0.0)
        return round(vol / max(1.0, avg_v * time_fraction), 2) if (avg_v > 0 and vol > 0) else 0.0

    if upstox_token:
        nse_eq_map, _, _ = load_upstox_instrument_maps()
        pairs = [(sym, nse_eq_map[sym]) for sym in fno_symbols if sym in nse_eq_map]
        quotes = upstox_batch_quotes([ik for _, ik in pairs], upstox_token)
        for sym, ikey in pairs:
            q = quotes.get(ikey)
            if not q: continue
            ltp, vol = float(q.get("last_price") or 0.0), float(q.get("volume") or 0.0)
            ohlc, net_chg = q.get("ohlc") or {}, q.get("net_change")
            prev_c = (ltp - float(net_chg)) if (net_chg is not None and ltp > 0) else float(ohlc.get("close") or ohlc.get("open") or ltp)
            if ltp <= 0 or prev_c <= 0: continue
            chg, to_cr = ((ltp - prev_c) / prev_c) * 100.0, (ltp * vol) / 1e7
            stock_rows.append({"Symbol": sym, "Sector": get_stock_sector(sym), "LTP": round(ltp, 2), "Chg_Pct": round(chg, 2), "Volume": int(vol), "RVOL": _calc_rvol(sym, vol), "Turnover_Cr": round(to_cr, 2), "Net_Flow_Cr": round(to_cr if chg > 0 else (-to_cr if chg < 0 else 0.0), 2)})

    if not stock_rows:
        source = "Yahoo Finance"
        for i in range(0, len(fno_symbols), BATCH_SIZE):
            batch = fno_symbols[i:i+BATCH_SIZE]
            try:
                bdf = yf.download([f"{s}.NS" for s in batch], period="5d", interval="1d", group_by="ticker", auto_adjust=False, threads=True, progress=False)
                for sym in batch:
                    sub = extract_ticker_df(bdf, f"{sym}.NS")
                    if len(sub) < 2: continue
                    ltp, prev_c, vol = float(sub["Close"].iloc[-1]), float(sub["Close"].iloc[-2]), float(sub["Volume"].iloc[-1] or 0.0)
                    if ltp <= 0 or prev_c <= 0: continue
                    chg, to_cr = ((ltp - prev_c) / prev_c) * 100.0, (ltp * vol) / 1e7
                    stock_rows.append({"Symbol": sym, "Sector": get_stock_sector(sym), "LTP": round(ltp, 2), "Chg_Pct": round(chg, 2), "Volume": int(vol), "RVOL": _calc_rvol(sym, vol), "Turnover_Cr": round(to_cr, 2), "Net_Flow_Cr": round(to_cr if chg > 0 else (-to_cr if chg < 0 else 0.0), 2)})
            except Exception: pass

    if not stock_rows:
        return pd.DataFrame(), pd.DataFrame(), {"top_bullish_sectors": [], "top_bearish_sectors": [], "source": source}

    stock_flow_df = pd.DataFrame(stock_rows)
    sec_records = []
    for sec, grp in stock_flow_df.groupby("Sector"):
        total_to, net_flow, avg_chg = float(grp["Turnover_Cr"].sum()), float(grp["Net_Flow_Cr"].sum()), float(grp["Chg_Pct"].mean())
        avg_rvol = round(float(grp["RVOL"].mean()), 2) if "RVOL" in grp.columns else 0.0
        lr = grp.sort_values(by=["Net_Flow_Cr", "Chg_Pct"], ascending=(net_flow < 0)).iloc[0]
        sec_records.append({"Sector": sec, "Stocks": len(grp), "Adv": int((grp["Chg_Pct"] > 0).sum()), "Dec": int((grp["Chg_Pct"] < 0).sum()), "Avg_Chg_Pct": round(avg_chg, 2), "Avg_RVOL": avg_rvol, "Total_Turnover_Cr": round(total_to, 2), "Net_Money_Flow_Cr": round(net_flow, 2), "Top_Leader": f"{lr['Symbol']} ({lr['Chg_Pct']:+.2f}%)"})

    sector_df = pd.DataFrame(sec_records).sort_values(by="Net_Money_Flow_Cr", ascending=False).reset_index(drop=True)
    named = sector_df[sector_df["Sector"] != "Others"]
    bull_pool = named[named["Net_Money_Flow_Cr"] > 0].sort_values(by=["Net_Money_Flow_Cr", "Avg_Chg_Pct"], ascending=False)
    if len(bull_pool) < top_n: bull_pool = named.sort_values(by=["Net_Money_Flow_Cr", "Avg_Chg_Pct"], ascending=False)
    bear_pool = named[named["Net_Money_Flow_Cr"] < 0].sort_values(by=["Net_Money_Flow_Cr", "Avg_Chg_Pct"], ascending=True)
    if len(bear_pool) < top_n: bear_pool = named.sort_values(by=["Net_Money_Flow_Cr", "Avg_Chg_Pct"], ascending=True)
    return sector_df, stock_flow_df, {"top_bullish_sectors": bull_pool["Sector"].head(top_n).tolist(), "top_bearish_sectors": bear_pool["Sector"].head(top_n).tolist(), "source": source}

def classify_signals_for_telegram(signals: list[dict], sentiment_mode: str, top_bullish: list[str], top_bearish: list[str], top_n: int = TOP_SECTORS_COUNT, apply_sector_filter: bool = True):
    mode, tb, tr = str(sentiment_mode).strip().upper(), set(top_bullish[:top_n]), set(top_bearish[:top_n])
    all_tagged, tg_eligible = [], []
    for orig in signals:
        s = dict(orig)
        atype, side = s.get("Type", "STOCK"), s.get("Side", "")
        sec = s.get("Sector") or get_stock_sector(s.get("Symbol", ""), atype)
        s["Sector"] = sec
        eligible, note = False, ""
        if atype == "COMMODITY": eligible, note = True, "MCX Commodity Alert"
        elif mode == "BULLISH":
            if side != "BUY": note = "Not Sent: Market Bullish (SELL)"
            elif atype == "INDEX": eligible, note = True, "Sent: Bullish Index"
            elif apply_sector_filter and tb and sec not in tb: note = f"Not Sent: {sec} not in Top {top_n} Bullish"
            else: eligible, note = True, f"Top {top_n} Bullish Sector ({sec})"
        elif mode == "BEARISH":
            if side != "SELL": note = "Not Sent: Market Bearish (BUY)"
            elif atype == "INDEX": eligible, note = True, "Sent: Bearish Index"
            elif apply_sector_filter and tr and sec not in tr: note = f"Not Sent: {sec} not in Top {top_n} Bearish"
            else: eligible, note = True, f"Top {top_n} Bearish Sector ({sec})"
        else:
            if atype == "STOCK" and apply_sector_filter:
                if side == "BUY" and tb and sec not in tb: note = f"Not Sent: {sec} not in Top {top_n} Bullish"
                elif side == "SELL" and tr and sec not in tr: note = f"Not Sent: {sec} not in Top {top_n} Bearish"
                else: eligible, note = True, f"All Mode Top {top_n} ({sec})"
            else: eligible, note = True, "All Mode"
        s["Telegram_Sent"], s["Alert_Note"] = ("Yes" if eligible else "No"), note
        all_tagged.append(s)
        if eligible: tg_eligible.append(s)
    return all_tagged, tg_eligible

# ==============================================================================
# 5. TRADE JOURNAL PERSISTENCE
# ==============================================================================
def load_local_journal() -> pd.DataFrame:
    if os.path.exists(JOURNAL_FILE):
        try:
            df = pd.read_csv(JOURNAL_FILE)
            for col in JOURNAL_COLUMNS:
                if col not in df.columns:
                    df[col] = "Yes" if col == "Telegram_Sent" else ("DIRECT" if col == "Entry_Status" else ([get_stock_sector(sym, tp) for sym, tp in zip(df.get("Symbol", ""), df.get("Type", "STOCK"))] if col == "Sector" else ""))
            return df[JOURNAL_COLUMNS]
        except Exception: pass
    return pd.DataFrame(columns=JOURNAL_COLUMNS)

def append_signals_to_local_journal(signals: list[dict], timeframe_label: str) -> int:
    if not signals: return 0
    df_ex = load_local_journal()
    ex_idx = {str(sid): idx for idx, sid in enumerate(df_ex["Signal_ID"].dropna().astype(str))}
    now_ist = datetime.now(IST)
    date_str, logged_str = now_ist.strftime("%d-%b-%Y"), now_ist.strftime("%d-%b-%Y %I:%M %p")
    new_rows, updated = [], 0
    for s in signals:
        sid = f"{timeframe_label}|{s['Symbol']}|{s['Side']}|{s['Candle_IST']}"
        sec = s.get("Sector") or get_stock_sector(s["Symbol"], s["Type"])
        tg_st, note = s.get("Telegram_Sent", "No"), s.get("Alert_Note", "")
        e_st = s.get("Entry_Status", "PENDING_5EMA" if timeframe_label == "5M" else "DIRECT")
        e_p, e_t = s.get("Entry_Price_5EMA", ""), s.get("Entry_Time_IST", "")
        max_mv, dist_tp1 = s.get("Max_Move_Pts", ""), s.get("Dist_To_TP1_Before_SL", "")
        if sid in ex_idx:
            ri, chg = ex_idx[sid], False
            if str(df_ex.at[ri, "Telegram_Sent"]).strip() != "Yes" and tg_st == "Yes":
                df_ex.at[ri, "Telegram_Sent"], df_ex.at[ri, "Alert_Note"], chg = "Yes", note, True
            for col, val in [("Entry_Status", e_st), ("Entry_Price_5EMA", e_p), ("Entry_Time_IST", e_t), ("SL", s.get("SL")), ("TP1", s.get("TP1")), ("TP2", s.get("TP2")), ("Max_Move_Pts", max_mv), ("Dist_To_TP1_Before_SL", dist_tp1), ("Alert_Note", note)]:
                if val not in (None, "") and str(df_ex.at[ri, col]) != str(val):
                    df_ex.at[ri, col], chg = val, True
            if chg: updated += 1
            continue
        ex_idx[sid] = -1
        new_rows.append({"Signal_ID": sid, "Date_IST": date_str, "Candle_Time_IST": s["Candle_IST"], "Logged_At_IST": logged_str, "Timeframe": timeframe_label, "Type": s["Type"], "Sector": sec, "Symbol": s["Symbol"], "Side": s["Side"], "Signal_Price": s.get("Signal_Price", s.get("LTP")), "Entry_Status": e_st, "Entry_Price_5EMA": e_p, "Entry_Time_IST": e_t, "SL": s["SL"], "TP1": s["TP1"], "TP2": s["TP2"], "Max_Move_Pts": max_mv, "Dist_To_TP1_Before_SL": dist_tp1, "R_Factor": s.get("R_Factor", np.nan), "ADX": s.get("ADX", np.nan), "Telegram_Sent": tg_st, "Alert_Note": note})
    if not new_rows and updated == 0: return 0
    df_out = pd.concat([pd.DataFrame(new_rows, columns=JOURNAL_COLUMNS), df_ex], ignore_index=True) if new_rows else df_ex
    df_out.to_csv(JOURNAL_FILE, index=False)
    return len(new_rows) + updated

# ==============================================================================
# 6. UTILITIES & TECHNICAL INDICATORS
# ==============================================================================
def get_only_fno_symbols() -> list[str]:
    _, _, up_fno = load_upstox_instrument_maps()
    return up_fno if len(up_fno) >= 150 else sorted(FALLBACK_FNO_STOCKS)

def is_nse_market_open(now_ist: datetime) -> bool: return now_ist.weekday() < 5 and ("09:18" <= now_ist.strftime("%H:%M") <= "15:35")
def is_mcx_market_open(now_ist: datetime) -> bool: return now_ist.weekday() < 5 and ("09:00" <= now_ist.strftime("%H:%M") <= "23:58")

def extract_ticker_df(batch_df: pd.DataFrame, ticker: str) -> pd.DataFrame:
    if batch_df is None or batch_df.empty: return pd.DataFrame()
    if isinstance(batch_df.columns, pd.MultiIndex):
        if ticker in batch_df.columns.get_level_values(0): df = batch_df[ticker].copy()
        elif ticker in batch_df.columns.get_level_values(1): df = batch_df.xs(ticker, axis=1, level=1).copy()
        else: return pd.DataFrame()
    else: df = batch_df.copy()
    if not all(c in df.columns for c in ["Open", "High", "Low", "Close"]): return pd.DataFrame()
    if "Volume" not in df.columns: df["Volume"] = 0.0
    return df[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Open", "High", "Low", "Close"])

def normalize_ist(df: pd.DataFrame, restrict_nse_hours: bool) -> pd.DataFrame:
    out = df.copy()
    out.index = out.index.tz_localize("UTC").tz_convert(IST) if out.index.tz is None else out.index.tz_convert(IST)
    return (out.between_time("09:15", "15:29") if restrict_nse_hours else out).sort_index()

def drop_unclosed_bar(df: pd.DataFrame, interval_minutes: int) -> pd.DataFrame:
    return df.iloc[:-1] if (len(df) >= 2 and datetime.now(IST) < df.index[-1] + timedelta(minutes=interval_minutes)) else df

def is_candle_fresh(last_bar_open: pd.Timestamp, interval_minutes: int, max_age_min: float) -> bool:
    return 0.0 <= ((datetime.now(IST) - (last_bar_open + timedelta(minutes=interval_minutes))).total_seconds() / 60.0) <= max_age_min

def resample_ohlcv(df_ist: pd.DataFrame, rule: str, is_nse: bool) -> pd.DataFrame:
    return df_ist.resample(rule, origin="start_day", offset=("15min" if is_nse else "0min")).agg({"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}).dropna(subset=["Open", "High", "Low", "Close"])

def pine_rma(s: pd.Series, n: int) -> pd.Series: return s.ewm(alpha=1.0/n, adjust=False).mean()
def pine_ema(s: pd.Series, n: int) -> pd.Series: return s.ewm(span=n, adjust=False).mean()

def compute_rsi(close: pd.Series, length: int = 14) -> pd.Series:
    d = close.diff()
    return 100.0 - (100.0 / (1.0 + pine_rma(d.clip(lower=0.0), length) / pine_rma((-d).clip(lower=0.0), length).replace(0, np.nan)))

def compute_adx(high: pd.Series, low: pd.Series, tr: pd.Series, length: int = 14) -> pd.Series:
    up, dn = high.diff(), -low.diff()
    trur = pine_rma(tr, length).replace(0, np.nan)
    plus = 100.0 * pine_rma(pd.Series(np.where((up > dn) & (up > 0), up, 0.0), index=high.index), length) / trur
    minus = 100.0 * pine_rma(pd.Series(np.where((dn > up) & (dn > 0), dn, 0.0), index=high.index), length) / trur
    return pine_rma(100.0 * (plus - minus).abs() / (plus + minus).replace(0, 1.0), length)

def compute_intraday_vwap(df: pd.DataFrame) -> pd.Series:
    tp, dates = (df["High"] + df["Low"] + df["Close"]) / 3.0, df.index.date
    return (tp * df["Volume"]).groupby(dates).cumsum() / df["Volume"].groupby(dates).cumsum().replace(0, np.nan)

def evaluate_nifty_market_sentiment(upstox_token: str | None = None) -> dict:
    source, df_n = "Upstox API V3", pd.DataFrame()
    if upstox_token: df_n = upstox_fetch_combined_candles(UPSTOX_INDEX_KEYS["NIFTY 50"], "minutes", 5, 10, upstox_token)
    if df_n is None or df_n.empty:
        source = "Yahoo Finance"
        try: df_n = extract_ticker_df(yf.download("^NSEI", period="10d", interval="5m", auto_adjust=False, progress=False), "^NSEI")
        except Exception: df_n = pd.DataFrame()
    if df_n is None or df_n.empty or len(df_n) < 25:
        return {"sentiment": "ALL", "ltp": 0.0, "ema20": 0.0, "day_open": 0.0, "chg_pct": 0.0, "candle_ist": "N/A", "source": source}
    df_n = drop_unclosed_bar(normalize_ist(df_n, restrict_nse_hours=True), 5)
    if len(df_n) < 25: return {"sentiment": "ALL", "ltp": 0.0, "ema20": 0.0, "day_open": 0.0, "chg_pct": 0.0, "candle_ist": "N/A", "source": source}
    lc, le20 = float(df_n["Close"].iloc[-1]), float(pine_ema(df_n["Close"], 20).iloc[-1])
    ld = df_n.index[-1].date()
    tb, pb = df_n[df_n.index.date == ld], df_n[df_n.index.date < ld]
    do, pc = (float(tb["Open"].iloc[0]) if not tb.empty else lc), (float(pb["Close"].iloc[-1]) if not pb.empty else lc)
    sent = "BULLISH" if (lc > le20 and lc >= do) else ("BEARISH" if (lc < le20 and lc <= do) else ("BULLISH" if lc >= le20 else "BEARISH"))
    return {"sentiment": sent, "ltp": round(lc, 2), "ema20": round(le20, 2), "day_open": round(do, 2), "chg_pct": round(((lc - pc) / pc * 100.0) if pc else 0.0, 2), "candle_ist": df_n.index[-1].strftime("%d-%b %H:%M"), "source": source}

# ==============================================================================
# 7. 5M & 1H SIGNAL EVALUATORS
# ==============================================================================
def evaluate_5m_v14(symbol: str, df_5m_raw: pd.DataFrame, asset_type: str = "STOCK", enforce_age_guard: bool = True):
    try:
        is_nse, is_index = asset_type in ("INDEX", "STOCK"), asset_type == "INDEX"
        df_5m = drop_unclosed_bar(normalize_ist(df_5m_raw, restrict_nse_hours=is_nse), 5)
        if len(df_5m) < 120 or (enforce_age_guard and not is_candle_fresh(df_5m.index[-1], 5, MAX_SIGNAL_AGE_MINUTES)): return None
        vol, rfactor_now = df_5m["Volume"].fillna(0.0), None
        if not is_index:
            if vol.tail(25).sum() > 0:
                rf = vol / vol.rolling(RFACTOR_MA_LEN).mean().replace(0, np.nan)
                rfactor_now, rfactor_prev = float(rf.iloc[-1]), float(rf.iloc[-2])
                if np.isnan(rfactor_now) or np.isnan(rfactor_prev) or not (rfactor_now > MIN_RFACTOR_THRESHOLD): return None
            elif asset_type == "STOCK": return None
        df_30m = resample_ohlcv(df_5m, "30min", is_nse=is_nse)
        if len(df_30m) >= EMA_SLOW_30M_LEN + 2:
            df_30m["ema200_30m"] = pine_ema(df_30m["Close"], EMA_SLOW_30M_LEN).shift(1)
            df_5m = pd.merge_asof(df_5m.sort_index(), df_30m[["ema200_30m"]].sort_index(), left_index=True, right_index=True, direction="backward")
        else: df_5m["ema200_30m"] = np.nan
        prev_c = df_5m["Close"].shift(1).fillna(df_5m["Close"])
        tr = pd.concat([df_5m["High"] - df_5m["Low"], (df_5m["High"] - prev_c).abs(), (df_5m["Low"] - prev_c).abs()], axis=1).max(axis=1)
        atr_val, rsi_val, adx_val = pine_rma(tr, ATR_PERIOD), compute_rsi(df_5m["Close"], RSI_DIV_LEN), compute_adx(df_5m["High"], df_5m["Low"], tr, 14)
        vwap_val, sig_ema = compute_intraday_vwap(df_5m), pine_ema(df_5m["Close"], EMA_SIG_PERIOD)
        vol_ma15, vol_ma20 = vol.rolling(VOL_MA_LEN).mean(), vol.rolling(20).mean()
        obv = (np.sign(df_5m["Close"].diff()).fillna(0.0) * vol).cumsum()
        obv_sma = obv.rolling(OBV_SMA_LEN).mean()
        min_tick = 0.001 if asset_type == "COMMODITY" else 0.05
        c_range = (df_5m["High"] - df_5m["Low"]).clip(lower=min_tick)
        body_sz = (df_5m["Close"] - df_5m["Open"]).abs()
        body_rat, uwick_s, lwick_s = body_sz / c_range, df_5m["High"] - np.maximum(df_5m["Open"], df_5m["Close"]), np.minimum(df_5m["Open"], df_5m["Close"]) - df_5m["Low"]
        approx_d = vol * ((2.0 * (df_5m["Close"] - df_5m["Low"]) - c_range) / c_range)
        delta_ema = pine_ema(approx_d, 5)
        closes, opens, highs, lows = df_5m["Close"].to_numpy(), df_5m["Open"].to_numpy(), df_5m["High"].to_numpy(), df_5m["Low"].to_numpy()
        atrs, rsis, adxs, vwaps, ema5s, e200s = atr_val.to_numpy(), rsi_val.to_numpy(), adx_val.to_numpy(), vwap_val.to_numpy(), sig_ema.to_numpy(), df_5m["ema200_30m"].to_numpy()
        vols, vma15, vma20, obvs, obvms = vol.to_numpy(), vol_ma15.to_numpy(), vol_ma20.to_numpy(), obv.to_numpy(), obv_sma.to_numpy()
        uwick, lwick, bsz, brat, adelt, dema = uwick_s.to_numpy(), lwick_s.to_numpy(), body_sz.to_numpy(), body_rat.to_numpy(), approx_d.to_numpy(), delta_ema.to_numpy()
        dates, n = df_5m.index.date, len(df_5m)
        r_close, r_open, r_dir, lower_band, upper_band, trend, prev_r_close = closes[0], opens[0], 0, np.nan, np.nan, 1, closes[0]
        last_res_top = last_res_bot = last_sup_top = last_sup_bot = trig_h = trig_l = prev_pl_p = prev_pl_r = prev_ph_p = prev_ph_r = active_div_h = active_div_l = master_sl = np.nan
        first_5m_passed = trigger_set = has_eb_buy = has_eb_sell = wait_div_buy = wait_div_sell = False
        div_buy_bar = div_sell_bar = -1
        day_start_idx = master_state = 0
        signal_out = None
        for i in range(n):
            atr_i = atrs[i] if not np.isnan(atrs[i]) else min_tick
            box = max(min_tick, atr_i * (RENKO_ATR_MULT / 10.0) * RENKO_SENS)
            if closes[i] >= r_close + box: nb = int(np.floor((closes[i] - r_close) / box)); r_open, r_close, r_dir = r_close + (nb - 1) * box, r_close + nb * box, 1
            elif closes[i] <= r_close - box: nb = int(np.floor((r_close - closes[i]) / box)); r_open, r_close, r_dir = r_close - (nb - 1) * box, r_close - nb * box, -1
            r_med = (r_open + r_close) / 2.0
            b_up, b_lo = r_med + SUPERTREND_MULT * atr_i, r_med - SUPERTREND_MULT * atr_i
            if i == 0 or np.isnan(lower_band): lower_band, upper_band = b_lo, b_up
            else:
                lower_band = max(b_lo, lower_band) if prev_r_close > lower_band else b_lo
                upper_band = min(b_up, upper_band) if prev_r_close < upper_band else b_up
            if trend == 1 and r_close < lower_band: trend = -1
            elif trend == -1 and r_close > upper_band: trend = 1
            prev_r_close = r_close
            if i >= PIVOT_BARS * 2:
                piv = i - PIVOT_BARS
                if highs[piv] == np.max(highs[piv-PIVOT_BARS:piv+PIVOT_BARS+1]): last_res_top, last_res_bot = highs[piv], highs[piv] - (atrs[piv] * SR_ZONE_WIDTH)
                if lows[piv] == np.min(lows[piv-PIVOT_BARS:piv+PIVOT_BARS+1]): last_sup_bot, last_sup_top = lows[piv], lows[piv] + (atrs[piv] * SR_ZONE_WIDTH)
            if i == 0 or dates[i] != dates[i-1]:
                day_start_idx = i; first_5m_passed = trigger_set = has_eb_buy = has_eb_sell = wait_div_buy = wait_div_sell = False; trig_h = trig_l = active_div_h = active_div_l = np.nan
            else:
                if not first_5m_passed: first_5m_passed = True
                elif not trigger_set and closes[i-1] < opens[i-1]: trigger_set, trig_h, trig_l = True, highs[i-1], lows[i-1]
            eb_buy, eb_sell = trigger_set and (closes[i] > trig_h) and not has_eb_buy, trigger_set and (closes[i] < trig_l) and not has_eb_sell
            if eb_buy: has_eb_buy = True
            if eb_sell: has_eb_sell = True
            if i >= RSI_PIV_LEFT + RSI_PIV_RIGHT:
                rp = i - RSI_PIV_RIGHT
                if lows[rp] == np.min(lows[rp-RSI_PIV_LEFT:rp+RSI_PIV_RIGHT+1]):
                    if not np.isnan(prev_pl_p) and lows[rp] < prev_pl_p and rsis[rp] > prev_pl_r and rp > day_start_idx: wait_div_buy, active_div_h, div_buy_bar = True, highs[rp], i
                    prev_pl_p, prev_pl_r = lows[rp], rsis[rp]
                if highs[rp] == np.max(highs[rp-RSI_PIV_LEFT:rp+RSI_PIV_RIGHT+1]):
                    if not np.isnan(prev_ph_p) and highs[rp] > prev_ph_p and rsis[rp] < prev_ph_r and rp > day_start_idx: wait_div_sell, active_div_l, div_sell_bar = True, lows[rp], i
                    prev_ph_p, prev_ph_r = highs[rp], rsis[rp]
            if wait_div_buy and (i - div_buy_bar > DIV_WAIT_BARS): wait_div_buy = False
            if wait_div_sell and (i - div_sell_bar > DIV_WAIT_BARS): wait_div_sell = False
            div_buy_brk, div_sell_brk = wait_div_buy and (closes[i] > active_div_h), wait_div_sell and (closes[i] < active_div_l)
            if div_buy_brk: wait_div_buy = False
            if div_sell_brk: wait_div_sell = False
            has_vol_i = (not is_index) and (not np.isnan(vma20[i])) and (vma20[i] > 0)
            adx_ok = (not np.isnan(adxs[i])) and (adxs[i] >= ADX_THRESHOLD)
            vwap_b, vwap_s = (not has_vol_i) or np.isnan(vwaps[i]) or (closes[i] > vwaps[i]), (not has_vol_i) or np.isnan(vwaps[i]) or (closes[i] < vwaps[i])
            htf_b, htf_s = np.isnan(e200s[i]) or (closes[i] > e200s[i]), np.isnan(e200s[i]) or (closes[i] < e200s[i])
            vol_ok = (not has_vol_i) or ((not np.isnan(vma15[i])) and (vols[i] > vma15[i]))
            obv_b, obv_s = (not has_vol_i) or ((not np.isnan(obvms[i])) and (obvs[i] > obvms[i])), (not has_vol_i) or ((not np.isnan(obvms[i])) and (obvs[i] < obvms[i]))
            sr_buf = atr_i * SR_BUFFER_MULT
            near_res = (not np.isnan(last_res_top)) and (closes[i] >= last_res_bot - sr_buf) and (closes[i] <= last_res_top)
            near_sup = (not np.isnan(last_sup_top)) and (closes[i] <= last_sup_top + sr_buf) and (closes[i] >= last_sup_bot)
            bull_trap = (uwick[i] > bsz[i] * 1.4) or (not np.isnan(last_res_top) and highs[i] > last_res_top and closes[i] < last_res_top) or (brat[i] < MIN_BODY_RATIO and closes[i] <= opens[i])
            bear_trap = (lwick[i] > bsz[i] * 1.4) or (not np.isnan(last_sup_bot) and lows[i] < last_sup_bot and closes[i] > last_sup_bot) or (brat[i] < MIN_BODY_RATIO and closes[i] >= opens[i])
            delta_b, delta_s = (not has_vol_i) or (adelt[i] > 0 and dema[i] > 0), (not has_vol_i) or (adelt[i] < 0 and dema[i] < 0)
            exh_b = has_vol_i and (vols[i] > vma20[i] * EXH_MULTIPLIER) and (rsis[i] > 72 or uwick[i] > bsz[i] or adelt[i] < 0)
            exh_s = has_vol_i and (vols[i] > vma20[i] * EXH_MULTIPLIER) and (rsis[i] < 28 or lwick[i] > bsz[i] or adelt[i] > 0)
            m_buy = ((trend == 1 and closes[i] > ema5s[i] and r_dir == 1) or div_buy_brk or eb_buy) and adx_ok and (not near_res) and vwap_b and htf_b and vol_ok and obv_b and (not bull_trap) and delta_b and (not exh_b)
            m_sell = ((trend == -1 and closes[i] < ema5s[i] and r_dir == -1) or div_sell_brk or eb_sell) and adx_ok and (not near_sup) and vwap_s and htf_s and vol_ok and obv_s and (not bear_trap) and delta_s and (not exh_s)
            prev_state = master_state
            if m_buy and master_state != 1: master_state, master_sl = 1, closes[i] - (TSL_ATR_MULT * atr_i)
            elif m_sell and master_state != -1: master_state, master_sl = -1, closes[i] + (TSL_ATR_MULT * atr_i)
            if master_state == 1:
                master_sl = max(master_sl, max(lower_band, closes[i] - TSL_ATR_MULT * atr_i))
                if closes[i] < master_sl: master_state, master_sl = 0, np.nan
            elif master_state == -1:
                master_sl = min(master_sl, min(upper_band, closes[i] + TSL_ATR_MULT * atr_i))
                if closes[i] > master_sl: master_state, master_sl = 0, np.nan
            if i == n - 1:
                dec, risk = (3 if (asset_type == "COMMODITY" and closes[i] < 15) else 2), TSL_ATR_MULT * atr_i
                if m_buy and master_state == 1 and prev_state != 1:
                    signal_out = {"Type": asset_type, "Sector": get_stock_sector(symbol, asset_type), "Symbol": symbol, "Side": "BUY", "Candle_IST": df_5m.index[i].strftime("%d-%b %H:%M"), "LTP": round(float(closes[i]), dec), "Signal_Price": round(float(closes[i]), dec), "R_Factor": None if rfactor_now is None else round(rfactor_now, 2), "ADX": round(float(adxs[i]), 1), "SL": round(float(closes[i] - risk), dec), "TP1": round(float(closes[i] + TP1_RR * risk), dec), "TP2": round(float(closes[i] + TP2_RR * risk), dec)}
                elif m_sell and master_state == -1 and prev_state != -1:
                    signal_out = {"Type": asset_type, "Sector": get_stock_sector(symbol, asset_type), "Symbol": symbol, "Side": "SELL", "Candle_IST": df_5m.index[i].strftime("%d-%b %H:%M"), "LTP": round(float(closes[i]), dec), "Signal_Price": round(float(closes[i]), dec), "R_Factor": None if rfactor_now is None else round(rfactor_now, 2), "ADX": round(float(adxs[i]), 1), "SL": round(float(closes[i] + risk), dec), "TP1": round(float(closes[i] - TP1_RR * risk), dec), "TP2": round(float(closes[i] - TP2_RR * risk), dec)}
        return signal_out
    except Exception: return None

def evaluate_1h_crossover(symbol: str, df_base_raw: pd.DataFrame, asset_type: str = "STOCK", enforce_age_guard: bool = True):
    try:
        is_nse = asset_type in ("INDEX", "STOCK")
        df_base = normalize_ist(df_base_raw, restrict_nse_hours=is_nse)
        df_30m, df_1h = drop_unclosed_bar(resample_ohlcv(df_base, "30min", is_nse), 30), drop_unclosed_bar(resample_ohlcv(df_base, "60min", is_nse), 60)
        if len(df_30m) < EMA_SLOW_30M_LEN + 5 or len(df_1h) < 50 or (enforce_age_guard and not is_candle_fresh(df_1h.index[-1], 60, MAX_SIGNAL_AGE_MINUTES)): return None
        df_30m["ema200_30m"], df_1h["ema30_60m"] = pine_ema(df_30m["Close"], EMA_SLOW_30M_LEN), pine_ema(df_1h["Close"], EMA_FAST_60M_LEN)
        df_1h = pd.merge_asof(df_1h.sort_index(), df_30m[["ema200_30m"]].sort_index(), left_index=True, right_index=True, direction="backward")
        c_now, ema30_now, ema200_now = float(df_1h["Close"].iloc[-1]), float(df_1h["ema30_60m"].iloc[-1]), float(df_1h["ema200_30m"].iloc[-1])
        if np.isnan(ema30_now) or np.isnan(ema200_now): return None
        n, is_bull_cross, is_bear_cross = len(df_1h), False, False
        for k in range(CROSS_LOOKBACK_1H):
            pos = -1 - k
            if abs(pos - 1) <= n:
                fc, sc, fp, sp = float(df_1h["ema30_60m"].iloc[pos]), float(df_1h["ema200_30m"].iloc[pos]), float(df_1h["ema30_60m"].iloc[pos-1]), float(df_1h["ema200_30m"].iloc[pos-1])
                if c_now > ema200_now and fp <= sp and fc > sc and ema30_now > ema200_now: is_bull_cross = True; break
                if c_now < ema200_now and fp >= sp and fc < sc and ema30_now < ema200_now: is_bear_cross = True; break
        if not (is_bull_cross or is_bear_cross): return None
        prev_c = df_1h["Close"].shift(1).fillna(df_1h["Close"])
        tr = pd.concat([df_1h["High"] - df_1h["Low"], (df_1h["High"] - prev_c).abs(), (df_1h["Low"] - prev_c).abs()], axis=1).max(axis=1)
        atr_val, adx_val, sig_ema = pine_rma(tr, ATR_PERIOD), compute_adx(df_1h["High"], df_1h["Low"], tr, 14), pine_ema(df_1h["Close"], EMA_SIG_PERIOD)
        min_tick = 0.001 if asset_type == "COMMODITY" else 0.05
        body_rat = (df_1h["Close"] - df_1h["Open"]).abs() / (df_1h["High"] - df_1h["Low"]).clip(lower=min_tick)
        idx = -1
        atr_now, adx_now = float(atr_val.iloc[idx]), float(adx_val.iloc[idx])
        if np.isnan(adx_now) or adx_now < ADX_THRESHOLD or float(body_rat.iloc[idx]) < MIN_1H_BODY_RATIO: return None
        dec, risk = (3 if (asset_type == "COMMODITY" and c_now < 15) else 2), TSL_ATR_MULT * atr_now
        if is_bull_cross and c_now > float(df_1h["Open"].iloc[idx]) and c_now > float(sig_ema.iloc[idx]):
            return {"Type": asset_type, "Sector": get_stock_sector(symbol, asset_type), "Symbol": symbol, "Side": "BUY", "Candle_IST": df_1h.index[idx].strftime("%d-%b %H:%M"), "LTP": round(c_now, dec), "EMA30_60m": round(ema30_now, dec), "EMA200_30m": round(ema200_now, dec), "ADX": round(adx_now, 1), "SL": round(c_now - risk, dec), "TP1": round(c_now + TP1_RR * risk, dec), "TP2": round(c_now + TP2_RR * risk, dec)}
        if is_bear_cross and c_now < float(df_1h["Open"].iloc[idx]) and c_now < float(sig_ema.iloc[idx]):
            return {"Type": asset_type, "Sector": get_stock_sector(symbol, asset_type), "Symbol": symbol, "Side": "SELL", "Candle_IST": df_1h.index[idx].strftime("%d-%b %H:%M"), "LTP": round(c_now, dec), "EMA30_60m": round(ema30_now, dec), "EMA200_30m": round(ema200_now, dec), "ADX": round(adx_now, 1), "SL": round(c_now + risk, dec), "TP1": round(c_now - TP1_RR * risk, dec), "TP2": round(c_now - TP2_RR * risk, dec)}
        return None
    except Exception: return None

# ==============================================================================
# 8. UNIFIED SCAN ENGINES (SCANS ALL ACTIVE MCX FUTURES + NSE F&O)
# ==============================================================================
def _scan_one_upstox_5m(symbol: str, ikey: str, asset_type: str, token: str, enforce_age_guard: bool):
    df_intra = upstox_fetch_intraday_candles(ikey, "minutes", 5, token)
    if asset_type == "STOCK" and df_intra is not None and not df_intra.empty:
        df_ic = drop_unclosed_bar(normalize_ist(df_intra, restrict_nse_hours=True), 5)
        if len(df_ic) >= RFACTOR_MA_LEN + 2:
            v = df_ic["Volume"].fillna(0.0); vma = v.rolling(RFACTOR_MA_LEN).mean().iloc[-1]
            if pd.notna(vma) and vma > 0 and not (float(v.iloc[-1] / vma) > MIN_RFACTOR_THRESHOLD): return None
    parts = [d for d in (upstox_fetch_historical_candles(ikey, "minutes", 5, 28, token), df_intra) if d is not None and not d.empty]
    if not parts: return None
    df_full = pd.concat(parts).sort_index()
    return evaluate_5m_v14(symbol, df_full[~df_full.index.duplicated(keep="last")], asset_type, enforce_age_guard)

def scan_5m_signals_engine(fno_symbols: list[str], run_nse: bool, run_comm: bool, enforce_age_guard: bool, upstox_token: str | None = None):
    use_upstox, results = bool(upstox_token), []
    source = "Upstox API V3" if use_upstox else "Yahoo Finance"
    if use_upstox:
        nse_eq_map, mcx_fut_map, _ = load_upstox_instrument_maps()
        if run_comm and mcx_fut_map:
            with ThreadPoolExecutor(max_workers=6) as ex:
                for f in as_completed([ex.submit(_scan_one_upstox_5m, n, ik, "COMMODITY", upstox_token, enforce_age_guard) for n, ik in mcx_fut_map.items()]):
                    if f.result(): results.append(f.result())
        if run_nse:
            with ThreadPoolExecutor(max_workers=4) as ex:
                for f in as_completed([ex.submit(_scan_one_upstox_5m, n, ik, "INDEX", upstox_token, enforce_age_guard) for n, ik in UPSTOX_INDEX_KEYS.items()]):
                    if f.result(): results.append(f.result())
            with ThreadPoolExecutor(max_workers=8) as ex:
                for f in as_completed([ex.submit(_scan_one_upstox_5m, s, nse_eq_map[s], "STOCK", upstox_token, enforce_age_guard) for s in fno_symbols if s in nse_eq_map]):
                    if f.result(): results.append(f.result())
        return results, source
    if run_comm:
        try:
            cdf = yf.download(list(COMMODITY_FUTURES.values()), period="30d", interval="5m", group_by="ticker", auto_adjust=False, threads=True, progress=False)
            for n, tk in COMMODITY_FUTURES.items():
                r = evaluate_5m_v14(n, extract_ticker_df(cdf, tk), "COMMODITY", enforce_age_guard)
                if r: results.append(r)
        except Exception: pass
    if run_nse:
        try:
            idf = yf.download(list(MAJOR_INDICES.values()), period="30d", interval="5m", group_by="ticker", auto_adjust=False, threads=True, progress=False)
            for n, tk in MAJOR_INDICES.items():
                r = evaluate_5m_v14(n, extract_ticker_df(idf, tk), "INDEX", enforce_age_guard)
                if r: results.append(r)
        except Exception: pass
        for i in range(0, len(fno_symbols), BATCH_SIZE):
            batch = fno_symbols[i:i+BATCH_SIZE]
            try:
                bdf = yf.download([f"{s}.NS" for s in batch], period="30d", interval="5m", group_by="ticker", auto_adjust=False, threads=True, progress=False)
                for s in batch:
                    r = evaluate_5m_v14(s, extract_ticker_df(bdf, f"{s}.NS"), "STOCK", enforce_age_guard)
                    if r: results.append(r)
            except Exception: pass
    return results, source

def scan_1h_signals_engine(fno_symbols: list[str], run_nse: bool, run_comm: bool, enforce_age_guard: bool, upstox_token: str | None = None):
    use_upstox, results = bool(upstox_token), []
    source = "Upstox API V3" if use_upstox else "Yahoo Finance"
    if use_upstox:
        nse_eq_map, mcx_fut_map, _ = load_upstox_instrument_maps()
        tasks = ([(n, ik, "COMMODITY") for n, ik in mcx_fut_map.items()] if run_comm else []) + (([(n, ik, "INDEX") for n, ik in UPSTOX_INDEX_KEYS.items()] + [(s, nse_eq_map[s], "STOCK") for s in fno_symbols if s in nse_eq_map]) if run_nse else [])
        with ThreadPoolExecutor(max_workers=8) as ex:
            for f in as_completed([ex.submit(lambda a, b, c: evaluate_1h_crossover(a, upstox_fetch_combined_candles(b, "minutes", 30, 65, upstox_token), c, enforce_age_guard), s, ik, at) for s, ik, at in tasks]):
                if f.result(): results.append(f.result())
        return results, source
    if run_nse:
        for i in range(0, len(fno_symbols), BATCH_SIZE):
            batch = fno_symbols[i:i+BATCH_SIZE]
            try:
                bdf = yf.download([f"{s}.NS" for s in batch], period="60d", interval="15m", group_by="ticker", auto_adjust=False, threads=True, progress=False)
                for s in batch:
                    r = evaluate_1h_crossover(s, extract_ticker_df(bdf, f"{s}.NS"), "STOCK", enforce_age_guard)
                    if r: results.append(r)
            except Exception: pass
    return results, source

# ==============================================================================
# 9. 5 EMA TOUCH ENTRY + MAX MOVE & TP1-BEFORE-SL TRACKER
# ==============================================================================
def _sanitize_json(obj):
    if isinstance(obj, dict): return {str(k): _sanitize_json(v) for k, v in obj.items()}
    if isinstance(obj, list): return [_sanitize_json(v) for v in obj]
    if isinstance(obj, np.integer): return int(obj)
    if isinstance(obj, (np.floating, float)):
        v = float(obj)
        return None if (math.isnan(v) or math.isinf(v)) else v
    return obj

def load_pending_5ema() -> list[dict]:
    if os.path.exists(PENDING_5EMA_FILE):
        try:
            with open(PENDING_5EMA_FILE, "r", encoding="utf-8") as fp: return json.load(fp)
        except Exception: pass
    return []

def save_pending_5ema(items: list[dict]):
    with open(PENDING_5EMA_FILE, "w", encoding="utf-8") as fp: json.dump(_sanitize_json(items), fp, ensure_ascii=False, indent=2)

def process_5ema_entries_and_tracking(new_signals_5m: list[dict], upstox_token: str | None, now_str: str, sent_info: dict, active_top_sec: list[str]) -> list[dict]:
    items = load_pending_5ema()
    today_tag = datetime.now(IST).strftime("%d-%b")
    items = [x for x in items if str(x.get("Candle_IST", "")).startswith(today_tag)]
    ex_ids = {x.get("Signal_ID") for x in items}

    for s in new_signals_5m:
        sid = f"5M|{s['Symbol']}|{s['Side']}|{s['Candle_IST']}"
        if sid in ex_ids: continue
        ex_ids.add(sid)
        items.append({
            "Signal_ID": sid, "Symbol": s["Symbol"], "Type": s["Type"], "Sector": s.get("Sector", ""), "Side": s["Side"],
            "Candle_IST": s["Candle_IST"], "LTP": float(s["LTP"]), "Signal_Price": float(s["LTP"]),
            "Risk": round(abs(float(s["LTP"]) - float(s["SL"])), 3),
            "Entry_Status": "PENDING_5EMA", "Entry_Price_5EMA": None, "Entry_Time_IST": "",
            "Candles_Checked": 0, "Last_Checked_Bar": s["Candle_IST"],
            "SL": float(s["SL"]), "TP1": float(s["TP1"]), "TP2": float(s["TP2"]),
            "Peak_Fav_Price": None, "Max_Move_Pts": 0.0, "Dist_To_TP1_Before_SL": None,
            "R_Factor": s.get("R_Factor"), "ADX": s.get("ADX"),
            "Telegram_Sent": "No", "Alert_Note": s.get("Alert_Note", "Waiting 5 EMA touch (max 5 bars)")
        })

    if not items:
        save_pending_5ema([]); return []

    nse_eq_map, mcx_fut_map, _ = load_upstox_instrument_maps()
    newly_entered = []

    for it in items:
        if it["Entry_Status"] in ("EXPIRED", "SL HIT", "TP 2 HIT"): continue
        sym, atype = it["Symbol"], it["Type"]
        dec = 3 if (atype == "COMMODITY" and float(it["Signal_Price"]) < 15) else 2
        df = pd.DataFrame()
        if upstox_token:
            ikey = UPSTOX_INDEX_KEYS.get(sym) if atype == "INDEX" else (mcx_fut_map.get(sym) if atype == "COMMODITY" else nse_eq_map.get(sym))
            if ikey: df = upstox_fetch_combined_candles(ikey, "minutes", 5, 3, upstox_token)
        if df is None or df.empty:
            tk = MAJOR_INDICES.get(sym) if atype == "INDEX" else (COMMODITY_FUTURES.get(sym) if atype == "COMMODITY" else f"{sym}.NS")
            if tk:
                try: df = extract_ticker_df(yf.download(tk, period="3d", interval="5m", auto_adjust=False, progress=False), tk)
                except Exception: df = pd.DataFrame()
        if df is None or df.empty or len(df) < 10: continue

        df = normalize_ist(df, restrict_nse_hours=(atype in ("INDEX", "STOCK")))
        df["ema5"] = pine_ema(df["Close"], 5)
        last_bar = df.iloc[-1]
        bar_tag = df.index[-1].strftime("%d-%b %H:%M")
        hi, lo, ema5_now = float(last_bar["High"]), float(last_bar["Low"]), float(last_bar["ema5"])

        if it["Entry_Status"] == "PENDING_5EMA":
            if bar_tag == it["Candle_IST"]: continue
            if bar_tag != it["Last_Checked_Bar"]:
                it["Last_Checked_Bar"] = bar_tag
                it["Candles_Checked"] = int(it.get("Candles_Checked", 0)) + 1

            touched = (lo <= ema5_now) if it["Side"] == "BUY" else (hi >= ema5_now)
            if touched:
                ep, risk = round(ema5_now, dec), float(it["Risk"])
                if it["Side"] == "BUY": sl_p, tp1_p, tp2_p = round(ep - risk, dec), round(ep + TP1_RR * risk, dec), round(ep + TP2_RR * risk, dec)
                else: sl_p, tp1_p, tp2_p = round(ep + risk, dec), round(ep - TP1_RR * risk, dec), round(ep - TP2_RR * risk, dec)
                it.update({"Entry_Status": "ENTERED", "Entry_Price_5EMA": ep, "Entry_Time_IST": datetime.now(IST).strftime("%d-%b %H:%M"), "SL": sl_p, "TP1": tp1_p, "TP2": tp2_p, "Peak_Fav_Price": ep, "Max_Move_Pts": 0.0, "Telegram_Sent": "Yes", "Alert_Note": f"5 EMA Entry ({it['Candles_Checked']}/5 bar)"})
                newly_entered.append(it)
            elif it["Candles_Checked"] >= 5:
                it["Entry_Status"], it["Alert_Note"] = "EXPIRED", "5 EMA not touched in 5 bars"

        elif it["Entry_Status"] in ("ENTERED", "TP 1 HIT"):
            ep = float(it["Entry_Price_5EMA"])
            peak = float(it["Peak_Fav_Price"] if it["Peak_Fav_Price"] is not None else ep)
            if it["Side"] == "BUY":
                peak = max(peak, hi)
                it["Peak_Fav_Price"], it["Max_Move_Pts"] = round(peak, dec), round(max(0.0, peak - ep), dec)
                if hi >= float(it["TP2"]): it["Entry_Status"] = "TP 2 HIT"
                elif hi >= float(it["TP1"]): it["Entry_Status"] = "TP 1 HIT"
                elif lo <= float(it["SL"]) and it["Entry_Status"] == "ENTERED":
                    it["Entry_Status"] = "SL HIT"
                    it["Dist_To_TP1_Before_SL"] = round(max(0.0, float(it["TP1"]) - peak), dec)
            else:
                peak = min(peak, lo)
                it["Peak_Fav_Price"], it["Max_Move_Pts"] = round(peak, dec), round(max(0.0, ep - peak), dec)
                if lo <= float(it["TP2"]): it["Entry_Status"] = "TP 2 HIT"
                elif lo <= float(it["TP1"]): it["Entry_Status"] = "TP 1 HIT"
                elif hi >= float(it["SL"]) and it["Entry_Status"] == "ENTERED":
                    it["Entry_Status"] = "SL HIT"
                    it["Dist_To_TP1_Before_SL"] = round(max(0.0, peak - float(it["TP1"])), dec)

    save_pending_5ema(items)
    append_signals_to_local_journal(items, "5M")

    if newly_entered:
        lines = ["🎯 *MoneyFlow — 5 EMA Touch Entry Confirmed*", f"🕒 {now_str}", format_sentiment_line(sent_info, active_top_sec), "━━━━━━━━━━━━━━━━━━━━"]
        for x in newly_entered:
            cur = "" if x["Type"] == "INDEX" else ("₹" if ("MCX" in x["Symbol"] or x["Type"] == "STOCK") else "$")
            lines.append(f"{'🟢' if x['Side']=='BUY' else '🔴'} *{clean_tg_symbol(x['Symbol'])}* ({x['Sector']}) — *{x['Side']} ENTERED*\n  Signal: `{cur}{x['Signal_Price']}` → *5 EMA Entry:* `{cur}{x['Entry_Price_5EMA']}`\n  SL: `{cur}{x['SL']}` | TP 1: `{cur}{x['TP1']}` | TP 2: `{cur}{x['TP2']}`")
        lines.append("━━━━━━━━━━━━━━━━━━━━\n_MoneyFlow Portal — Created by R.Modak, Chandrakona Town_")
        send_telegram_text("\n".join(lines))
    return items

# ==============================================================================
# 10. PORTAL JSON MERGE (EXPORTS ALL INDICES + ALL ACTIVE MCX FUTURES)
# ==============================================================================
def _merge_same_day_signals(existing_list: list[dict], new_list: list[dict], today_tag: str) -> list[dict]:
    merged = {}
    for s in (existing_list or []):
        c = str(s.get("Candle_IST", ""))
        if c.startswith(today_tag): merged[f"{s.get('Symbol')}|{s.get('Side')}|{c}"] = s
    for s in (new_list or []):
        c = str(s.get("Candle_IST", ""))
        merged[f"{s.get('Symbol')}|{s.get('Side')}|{c}"] = s
    out = list(merged.values())
    out.sort(key=lambda x: str(x.get("Candle_IST", "")), reverse=True)
    return out

def export_portal_data_json(now_str: str, source: str, sent_info: dict, sector_df=None, stock_flow_df=None, top_info=None, signals_5m=None, signals_1h=None):
    existing = {}
    if os.path.exists(PORTAL_DATA_FILE):
        try:
            with open(PORTAL_DATA_FILE, "r", encoding="utf-8") as fp: existing = json.load(fp)
        except Exception: existing = {}
    nse_eq_map, mcx_fut_map, _ = load_upstox_instrument_maps()
    ik = {**ALL_TICKER_INDEX_KEYS, **mcx_fut_map, **nse_eq_map}
    today_tag = datetime.now(IST).strftime("%d-%b")
    existing.update({
        "updated_at_ist": now_str,
        "data_source": source,
        "sentiment": sent_info,
        "instrument_keys": ik,
        "mcx_ticker_symbols": list(mcx_fut_map.keys())
    })
    if sector_df is not None and not sector_df.empty: existing["sectors"] = json.loads(sector_df.to_json(orient="records"))
    if stock_flow_df is not None and not stock_flow_df.empty: existing["stock_flows"] = json.loads(stock_flow_df.to_json(orient="records"))
    if top_info:
        if top_info.get("top_bullish_sectors"): existing["top_bullish_sectors"] = top_info["top_bullish_sectors"]
        if top_info.get("top_bearish_sectors"): existing["top_bearish_sectors"] = top_info["top_bearish_sectors"]
    if signals_5m is not None: existing["signals_5m"] = _merge_same_day_signals(existing.get("signals_5m", []), signals_5m, today_tag)
    if signals_1h is not None: existing["signals_1h"] = _merge_same_day_signals(existing.get("signals_1h", []), signals_1h, today_tag)
    with open(PORTAL_DATA_FILE, "w", encoding="utf-8") as fp:
        json.dump(_sanitize_json(existing), fp, ensure_ascii=False, allow_nan=False)
    print(f"Exported {PORTAL_DATA_FILE} (MCX Futures: {len(mcx_fut_map)}, 5M: {len(existing.get('signals_5m', []))}, 1H: {len(existing.get('signals_1h', []))}).")

def send_telegram_text(full_message: str):
    print(full_message)
    if not TELEGRAM_BOT_TOKEN or "YOUR_TELEGRAM" in TELEGRAM_BOT_TOKEN: return
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    for i in range(0, len(full_message), 3800):
        requests.post(url, json={"chat_id": TELEGRAM_CHAT_ID, "text": full_message[i:i+3800], "parse_mode": "Markdown"}, timeout=15)
        time.sleep(0.3)

def clean_tg_symbol(name: str) -> str: return str(name).replace(" (", " ").replace(")", "").strip()

def format_sentiment_line(sent_info: dict, top_sectors: list[str] | None = None) -> str:
    s = sent_info.get("sentiment", "ALL")
    txt = f"{'🟢' if s=='BULLISH' else ('🔴' if s=='BEARISH' else '🌐')} *Market Sentiment:* `{s}`"
    return txt + (f"\n💰 *Top Money-Flow Sectors:* `{', '.join(top_sectors)}`" if top_sectors else "")

def build_1h_telegram_message(tg_matched: list[dict], now_str: str, sent_info: dict) -> str:
    lines = ["🚀 *MoneyFlow Portal — 1 Hour Scan*", f"🕒 {now_str}", format_sentiment_line(sent_info), "📌 60m 30 EMA × 30m 200 EMA Crossover", "━━━━━━━━━━━━━━━━━━━━"]
    for s in tg_matched:
        cur = "" if s["Type"] == "INDEX" else ("₹" if ("MCX" in s["Symbol"] or s["Type"] == "STOCK") else "$")
        lines.append(f"{'🟢' if s['Side']=='BUY' else '🔴'} *{clean_tg_symbol(s['Symbol'])}* ({s['Sector']}) — *{s['Side']}* @ `{cur}{s['LTP']}`\n  SL: `{cur}{s['SL']}` | TP 1: `{cur}{s['TP1']}` | TP 2: `{cur}{s['TP2']}` | ADX: `{s['ADX']}`")
    lines.append("━━━━━━━━━━━━━━━━━━━━\n_MoneyFlow Portal — Created by R.Modak, Chandrakona Town_")
    return "\n".join(lines)

def run_5m_scan(fno_symbols: list[str], run_nse: bool, run_comm: bool, enforce_age_guard: bool, upstox_token: str | None):
    now_str = datetime.now(IST).strftime("%d-%b-%Y %I:%M %p IST")
    sent_info = evaluate_nifty_market_sentiment(upstox_token)
    sector_df, stock_flow_df, top_info = compute_sector_money_flow(fno_symbols, upstox_token, TOP_SECTORS_COUNT) if run_nse else (pd.DataFrame(), pd.DataFrame(), {"top_bullish_sectors": [], "top_bearish_sectors": []})
    active_top_sec = top_info["top_bullish_sectors"] if sent_info["sentiment"] == "BULLISH" else top_info["top_bearish_sectors"]
    all_raw, source = scan_5m_signals_engine(fno_symbols, run_nse, run_comm, enforce_age_guard, upstox_token)
    all_tagged, _ = classify_signals_for_telegram(all_raw, sent_info["sentiment"], top_info.get("top_bullish_sectors", []), top_info.get("top_bearish_sectors", []), TOP_SECTORS_COUNT, True) if all_raw else ([], [])
    tracked_5m = process_5ema_entries_and_tracking(all_tagged, upstox_token, now_str, sent_info, active_top_sec)
    export_portal_data_json(now_str, source, sent_info, sector_df, stock_flow_df, top_info, signals_5m=tracked_5m)
    print(f"[{now_str}] Sentiment={sent_info['sentiment']} | Source={source} | Active 5M tracked={len(tracked_5m)}")

def run_1h_crossover_scan(fno_symbols: list[str], run_nse: bool, run_comm: bool, enforce_age_guard: bool, upstox_token: str | None):
    now_str = datetime.now(IST).strftime("%d-%b-%Y %I:%M %p IST")
    sent_info = evaluate_nifty_market_sentiment(upstox_token)
    all_raw, source = scan_1h_signals_engine(fno_symbols, run_nse, run_comm, enforce_age_guard, upstox_token)
    if not all_raw:
        export_portal_data_json(now_str, source, sent_info, signals_1h=[])
        return
    all_tagged, tg_matched = classify_signals_for_telegram(all_raw, sent_info["sentiment"], [], [], TOP_SECTORS_COUNT, False)
    export_portal_data_json(now_str, source, sent_info, signals_1h=all_tagged)
    append_signals_to_local_journal(all_tagged, "1H")
    if tg_matched: send_telegram_text(build_1h_telegram_message(tg_matched, now_str, sent_info))

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["5m", "1h", "both"], default="both")
    parser.add_argument("--market", choices=["all", "nse", "comm"], default="all")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    now_ist = datetime.now(IST)
    run_nse  = (args.market in ("all", "nse"))  and (args.force or is_nse_market_open(now_ist))
    run_comm = (args.market in ("all", "comm")) and (args.force or is_mcx_market_open(now_ist))
    if not run_nse and not run_comm:
        print(f"[{now_ist.strftime('%H:%M IST')}] Markets closed.")
    else:
        upstox_token, _ = load_active_upstox_token(TELEGRAM_BOT_TOKEN)
        if upstox_token and not validate_upstox_token(upstox_token)[0]: upstox_token = None
        fno_universe = get_only_fno_symbols() if run_nse else []
        if args.mode in ("5m", "both"): run_5m_scan(fno_universe, run_nse, run_comm, not args.force, upstox_token)
        if args.mode in ("1h", "both"): run_1h_crossover_scan(fno_universe, run_nse, run_comm, not args.force, upstox_token)
