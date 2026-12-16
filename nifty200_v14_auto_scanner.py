# ==============================================================================
# MoneyFlow Portal Auto Scanner Engine
#   1) Sector Money Flow   : Live Turnover (Cr), Net Flow & Top 2-3 Bullish/Bearish Sectors
#   2) 5 Minute Live Alert : Sentiment + Top N Money-Flow Sectors + Strict RVOL > 3.0
#   3) 1 Hour Scan         : 60m 30 EMA / 30m 200 EMA Crossover (Body >= 50%)
#   4) Complete Journal    : Logs ALL Bullish & Bearish signals with Telegram_Sent (Yes/No)
#   5) Data Engine         : Upstox API V3 (Encrypted Vault) + yfinance Fallback
# Created by R.Modak, Chandrakona Town
# ==============================================================================

import os
import io
import gzip
import json
import time
import base64
import hashlib
import argparse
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
# 1. USER CONFIGURATION
# ==============================================================================
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "YOUR_TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID   = os.getenv("TELEGRAM_CHAT_ID", "YOUR_TELEGRAM_CHAT_ID")

TOKEN_VAULT_FILE   = "upstox_token.enc"
JOURNAL_FILE       = "trade_journal.csv"
JOURNAL_COLUMNS    = [
    "Signal_ID", "Date_IST", "Candle_Time_IST", "Logged_At_IST",
    "Timeframe", "Type", "Sector", "Symbol", "Side", "Signal_Price",
    "SL", "TP1", "TP2", "R_Factor", "ADX", "Telegram_Sent", "Alert_Note"
]

BATCH_SIZE          = 40
TOP_SECTORS_COUNT   = 3      # Top 2-3 Money-Flow Sectors allowed for 5m Telegram Alerts
SEND_EMPTY_5M_ALERT = False
SEND_EMPTY_1H_ALERT = True

# Candle Age Guard (Stale Signal Blocker)
MAX_SIGNAL_AGE_MINUTES = 5.0

# Strictly 4 Major Indian Indices
MAJOR_INDICES = {
    "NIFTY 50":     "^NSEI",
    "BANK NIFTY":   "^NSEBANK",
    "FIN NIFTY":    "NIFTY_FIN_SERVICE.NS",
    "MIDCAP NIFTY": "NIFTY_MID_SELECT.NS"
}

UPSTOX_INDEX_KEYS = {
    "NIFTY 50":     "NSE_INDEX|Nifty 50",
    "BANK NIFTY":   "NSE_INDEX|Nifty Bank",
    "FIN NIFTY":    "NSE_INDEX|Nifty Fin Service",
    "MIDCAP NIFTY": "NSE_INDEX|NIFTY MID SELECT"
}

# Strictly 4 Commodity Futures
COMMODITY_FUTURES = {
    "GOLD FUTURE (COMEX)":        "GC=F",
    "SILVER FUTURE (COMEX)":      "SI=F",
    "CRUDE OIL FUTURE (NYMEX)":   "CL=F",
    "NATURAL GAS FUTURE (NYMEX)": "NG=F"
}

MCX_COMMODITY_ROOTS = {
    "GOLD FUTURE (MCX)":        "GOLD",
    "SILVER FUTURE (MCX)":      "SILVER",
    "CRUDE OIL FUTURE (MCX)":   "CRUDEOIL",
    "NATURAL GAS FUTURE (MCX)": "NATURALGAS"
}

# Strict RVOL > 3.0 Filter & 1H Crossover Strength
RFACTOR_MA_LEN         = 20
MIN_RFACTOR_THRESHOLD  = 3.00
REQUIRE_RFACTOR_RISING = False
MIN_1H_BODY_RATIO      = 0.50

# 1-Hour EMA Crossover Settings
EMA_FAST_60M_LEN       = 30
EMA_SLOW_30M_LEN       = 200
CROSS_LOOKBACK_1H      = 1

# Core Engine Parameters
ATR_PERIOD             = 5
SUPERTREND_MULT        = 3.5
RENKO_ATR_MULT         = 10.0
RENKO_SENS             = 1.0
EMA_SIG_PERIOD         = 5
ADX_THRESHOLD          = 20.0
PIVOT_BARS             = 10
SR_ZONE_WIDTH          = 0.5
SR_BUFFER_MULT         = 0.5
MIN_BODY_RATIO         = 0.35
EXH_MULTIPLIER         = 2.2
VOL_MA_LEN             = 15
OBV_SMA_LEN            = 10
RSI_DIV_LEN            = 14
RSI_PIV_LEFT           = 5
RSI_PIV_RIGHT          = 5
DIV_WAIT_BARS          = 30
TSL_ATR_MULT           = 1.5
TP1_RR                 = 2.0
TP2_RR                 = 4.0

IST = timezone(timedelta(hours=5, minutes=30))

INDEX_EXCLUDE = {
    "NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50",
    "SENSEX", "BANKEX", "SYMBOL", "UNDERLYING"
}

# ==============================================================================
# 2. NSE F&O SECTOR CLASSIFICATION MAP
# ==============================================================================
SECTOR_STOCKS = {
    "Banking": [
        "HDFCBANK", "ICICIBANK", "KOTAKBANK", "AXISBANK", "INDUSINDBK",
        "AUBANK", "BANDHANBNK", "FEDERALBNK", "IDFCFIRSTB", "RBLBANK", "YESBANK"
    ],
    "PSU Bank": [
        "SBIN", "BANKBARODA", "PNB", "CANBK", "UNIONBANK", "INDIANB", "BANKINDIA"
    ],
    "Financial Services": [
        "BAJFINANCE", "BAJAJFINSV", "JIOFIN", "SHRIRAMFIN", "CHOLAFIN", "PFC", "RECLTD",
        "SBILIFE", "HDFCLIFE", "ICICIPRULI", "ICICIGI", "LICI", "SBICARD", "HDFCAMC",
        "MUTHOOTFIN", "MANAPPURAM", "M&MFIN", "LTF", "ABCAPITAL", "LICHSGFIN",
        "PNBHOUSING", "POONAWALLA", "MFSL", "BSE", "CDSL", "CAMS", "ANGELONE",
        "MCX", "KFINTECH", "IIFL", "PEL", "360ONE", "HUDCO", "IREDA", "IRFC",
        "PAYTM", "POLICYBZR"
    ],
    "IT": [
        "TCS", "INFY", "HCLTECH", "WIPRO", "TECHM", "LTIM", "COFORGE", "PERSISTENT",
        "MPHASIS", "KPITTECH", "OFSS", "TATAELXSI", "TATATECH", "CYIENT", "BSOFT",
        "LTTS", "NAUKRI", "SONATSOFTW"
    ],
    "Auto": [
        "MARUTI", "M&M", "TATAMOTORS", "BAJAJ-AUTO", "EICHERMOT", "HEROMOTOCO",
        "TVSMOTOR", "ASHOKLEY", "BHARATFORG", "BOSCHLTD", "ESCORTS", "EXIDEIND",
        "BALKRISIND", "MOTHERSON", "SONACOMS", "TIINDIA", "UNOMINDA", "APOLLOTYRE",
        "MRF", "AMARAJABAT"
    ],
    "Pharma & Health": [
        "SUNPHARMA", "CIPLA", "DRREDDY", "DIVISLAB", "APOLLOHOSP", "LUPIN",
        "AUROPHARMA", "ALKEM", "TORNTPHARM", "ZYDUSLIFE", "BIOCON", "GLENMARK",
        "GRANULES", "LAURUSLABS", "SYNGENE", "MANKIND", "MAXHEALTH", "FORTIS",
        "PPLPHARMA", "GLAND", "IPCALAB"
    ],
    "Metal & Mining": [
        "TATASTEEL", "HINDALCO", "JSWSTEEL", "VEDL", "JINDALSTEL", "NMDC",
        "NATIONALUM", "SAIL", "HINDCOPPER", "HINDZINC", "JSL", "APLAPOLLO", "COALINDIA"
    ],
    "FMCG": [
        "HINDUNILVR", "ITC", "NESTLEIND", "BRITANNIA", "TATACONSUM", "GODREJCP",
        "DABUR", "MARICO", "COLPAL", "VBL", "UNITDSPR", "PATANJALI", "UBL", "RADICO"
    ],
    "Energy & Power": [
        "NTPC", "POWERGRID", "TATAPOWER", "ADANIGREEN", "ADANIENSOL", "JSWENERGY",
        "TORNTPOWER", "NHPC", "SJVN", "CESC", "IEX", "INOXWIND", "SUZLON"
    ],
    "Oil & Gas": [
        "RELIANCE", "ONGC", "IOC", "BPCL", "HINDPETRO", "GAIL", "OIL",
        "PETRONET", "IGL", "MGL", "ATGL", "GUJGASLTD"
    ],
    "Infra & Capital Goods": [
        "LT", "HAL", "BEL", "SIEMENS", "ABB", "CGPOWER", "CUMMINSIND", "BHEL",
        "ADANIPORTS", "ADANIENT", "BDL", "MAZDOCK", "RVNL", "NBCC", "NCC",
        "IRB", "GMRAIRPORT", "CONCOR", "TITAGARH", "POLYCAB", "KEI", "HAVELLS",
        "CROMPTON", "VOLTAS", "BLUESTARCO", "DIXON", "KAYNES", "AMBER", "PGEL",
        "ASTRAL", "SUPREMEIND", "SOLARINDS", "ULTRACEMCO", "GRASIM", "AMBUJACEM",
        "SHREECEM", "ACC", "DALBHARAT", "JKCEMENT", "RAMCOCEM"
    ],
    "Realty": [
        "DLF", "GODREJPROP", "LODHA", "OBEROIRLTY", "PRESTIGE", "PHOENIXLTD", "BRIGADE"
    ],
    "Chemicals": [
        "PIDILITIND", "SRF", "PIIND", "UPL", "DEEPAKNTR", "AARTIIND", "TATACHEM",
        "CHAMBLFERT", "ASIANPAINT", "BERGEPAINT", "NAVINFLUOR", "COROMANDEL"
    ],
    "Consumer & Telecom": [
        "BHARTIARTL", "INDUSTOWER", "IDEA", "TATACOMM", "HFCL", "TITAN", "TRENT",
        "DMART", "ZOMATO", "ETERNAL", "INDIGO", "IRCTC", "INDHOTEL", "JUBLFOOD",
        "NYKAA", "DELHIVERY", "KALYANKJIL", "ABFRL", "PAGEIND", "BATAINDIA"
    ]
}

STOCK_SECTOR_MAP = {}
for _sec_name, _sym_list in SECTOR_STOCKS.items():
    for _s in _sym_list:
        STOCK_SECTOR_MAP[_s.upper()] = _sec_name


def get_stock_sector(symbol: str, asset_type: str = "STOCK") -> str:
    if asset_type == "INDEX":
        return "Major Index"
    if asset_type == "COMMODITY":
        return "Commodity"
    return STOCK_SECTOR_MAP.get(str(symbol).strip().upper(), "Others")


FALLBACK_FNO_STOCKS = sorted(STOCK_SECTOR_MAP.keys())


# ==============================================================================
# 3. ENCRYPTED UPSTOX TOKEN VAULT (SAFE FOR PUBLIC REPO)
# ==============================================================================
def _derive_fernet_key(secret_material: str) -> bytes:
    digest = hashlib.sha256(secret_material.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest)


def encrypt_upstox_vault(token_str: str, secret_material: str, validity_days: int = 30) -> str:
    if not HAS_CRYPTO:
        raise RuntimeError("cryptography package is not installed.")
    f = Fernet(_derive_fernet_key(secret_material))
    now_ist = datetime.now(IST)
    payload = {
        "enc": f.encrypt(token_str.strip().encode("utf-8")).decode("utf-8"),
        "updated_at_ist": now_ist.strftime("%d-%b-%Y %I:%M %p IST"),
        "updated_iso": now_ist.isoformat(),
        "validity_days": int(validity_days)
    }
    return json.dumps(payload, indent=2)


def decrypt_upstox_vault(vault_json_str: str, secret_material: str) -> tuple[str | None, dict]:
    try:
        meta = json.loads(vault_json_str)
        enc = meta.get("enc", "")
        if not enc or not HAS_CRYPTO or not secret_material or "YOUR_TELEGRAM" in secret_material:
            return None, meta
        f = Fernet(_derive_fernet_key(secret_material))
        token = f.decrypt(enc.encode("utf-8")).decode("utf-8").strip()
        return token, meta
    except Exception:
        return None, {}


def load_active_upstox_token(secret_material: str | None = None) -> tuple[str | None, dict]:
    secret = secret_material or TELEGRAM_BOT_TOKEN
    if os.path.exists(TOKEN_VAULT_FILE):
        try:
            with open(TOKEN_VAULT_FILE, "r", encoding="utf-8") as fp:
                tok, meta = decrypt_upstox_vault(fp.read(), secret)
            if tok:
                return tok, meta
        except Exception:
            pass
    env_tok = os.getenv("UPSTOX_ACCESS_TOKEN", "").strip()
    if env_tok:
        return env_tok, {"updated_at_ist": "Environment Secret", "validity_days": 30}
    return None, {}


# ==============================================================================
# 4. UPSTOX API V3 DATA ENGINE
# ==============================================================================
_UPSTOX_INSTRUMENT_CACHE = None


def upstox_headers(token: str) -> dict:
    return {
        "Accept": "application/json",
        "Authorization": f"Bearer {token.strip()}"
    }


def validate_upstox_token(token: str) -> tuple[bool, str]:
    if not token or len(token.strip()) < 20:
        return False, "Token format looks invalid."
    try:
        today = datetime.now(IST).strftime("%Y-%m-%d")
        past  = (datetime.now(IST) - timedelta(days=7)).strftime("%Y-%m-%d")
        key_enc = quote("NSE_INDEX|Nifty 50", safe="")
        url = f"https://api.upstox.com/v3/historical-candle/{key_enc}/days/1/{today}/{past}"
        r = requests.get(url, headers=upstox_headers(token), timeout=10)
        if r.status_code == 200 and r.json().get("status") == "success":
            return True, "Upstox API V3 Token Verified Successfully!"
        return False, f"Upstox rejected token (HTTP {r.status_code}): {r.text[:160]}"
    except Exception as exc:
        return False, f"Connection error: {exc}"


def load_upstox_instrument_maps() -> tuple[dict[str, str], dict[str, str], list[str]]:
    global _UPSTOX_INSTRUMENT_CACHE
    if _UPSTOX_INSTRUMENT_CACHE is not None:
        return _UPSTOX_INSTRUMENT_CACHE

    nse_eq_map = {}
    fno_underlyings = set()
    mcx_fut_map = {}

    try:
        r_nse = requests.get(
            "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz",
            timeout=25
        )
        if r_nse.status_code == 200:
            rows = json.loads(gzip.decompress(r_nse.content).decode("utf-8"))
            eq_lookup = {}
            for row in rows:
                seg = row.get("segment")
                itype = row.get("instrument_type")
                if seg == "NSE_FO" and itype == "FUT":
                    und = str(row.get("underlying_symbol") or row.get("asset_symbol") or "").strip().upper()
                    if und and und not in INDEX_EXCLUDE and " " not in und:
                        fno_underlyings.add(und)
                elif seg == "NSE_EQ" and itype == "EQ":
                    tsym = str(row.get("trading_symbol") or "").strip().upper()
                    ikey = row.get("instrument_key")
                    if tsym and ikey:
                        eq_lookup[tsym] = ikey

            for sym in sorted(fno_underlyings):
                if sym in eq_lookup:
                    nse_eq_map[sym] = eq_lookup[sym]
    except Exception as exc:
        print(f"Upstox NSE instrument master error: {exc}")

    try:
        r_mcx = requests.get(
            "https://assets.upstox.com/market-quote/instruments/exchange/MCX.json.gz",
            timeout=25
        )
        if r_mcx.status_code == 200:
            rows = json.loads(gzip.decompress(r_mcx.content).decode("utf-8"))
            now_ms = int(time.time() * 1000)
            candidates = {root: [] for root in MCX_COMMODITY_ROOTS.values()}

            for row in rows:
                if row.get("segment") != "MCX_FO" or row.get("instrument_type") != "FUT":
                    continue
                exp = row.get("expiry", 0) or 0
                if exp < now_ms:
                    continue
                tsym = str(row.get("trading_symbol") or "").strip().upper()
                root = str(row.get("asset_symbol") or row.get("underlying_symbol") or "").strip().upper()
                if root in candidates and tsym.startswith(f"{root} "):
                    candidates[root].append((exp, row.get("instrument_key")))

            for label, root in MCX_COMMODITY_ROOTS.items():
                if candidates[root]:
                    candidates[root].sort(key=lambda x: x[0])
                    mcx_fut_map[label] = candidates[root][0][1]
    except Exception as exc:
        print(f"Upstox MCX instrument master error: {exc}")

    fno_list = sorted(nse_eq_map.keys()) if len(nse_eq_map) >= 150 else sorted(FALLBACK_FNO_STOCKS)
    _UPSTOX_INSTRUMENT_CACHE = (nse_eq_map, mcx_fut_map, fno_list)
    return _UPSTOX_INSTRUMENT_CACHE


def upstox_batch_quotes(instrument_keys: list[str], token: str) -> dict[str, dict]:
    out = {}
    keys = [k for k in instrument_keys if k]
    if not keys or not token:
        return out
    headers = upstox_headers(token)
    for i in range(0, len(keys), 200):
        chunk = keys[i : i + 200]
        try:
            url = "https://api.upstox.com/v2/market-quote/quotes"
            r = requests.get(url, headers=headers, params={"instrument_key": ",".join(chunk)}, timeout=15)
            if r.status_code == 200:
                data = r.json().get("data", {}) or {}
                for _, item in data.items():
                    ikey = item.get("instrument_token")
                    if ikey:
                        out[ikey] = item
        except Exception:
            pass
    return out


def _candles_list_to_df(candles: list) -> pd.DataFrame:
    if not candles:
        return pd.DataFrame()
    df = pd.DataFrame(candles)
    if df.shape[1] < 6:
        return pd.DataFrame()
    df = df.iloc[:, :6].copy()
    df.columns = ["Timestamp", "Open", "High", "Low", "Close", "Volume"]
    df["Timestamp"] = pd.to_datetime(df["Timestamp"], utc=True).dt.tz_convert(IST)
    df = df.set_index("Timestamp").sort_index()
    for col in ["Open", "High", "Low", "Close", "Volume"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    return df.dropna(subset=["Open", "High", "Low", "Close"])


def upstox_fetch_intraday_candles(instrument_key: str, unit: str, interval: int, token: str) -> pd.DataFrame:
    try:
        key_enc = quote(instrument_key, safe="")
        url = f"https://api.upstox.com/v3/historical-candle/intraday/{key_enc}/{unit}/{interval}"
        r = requests.get(url, headers=upstox_headers(token), timeout=10)
        if r.status_code == 200:
            candles = r.json().get("data", {}).get("candles", [])
            return _candles_list_to_df(candles)
    except Exception:
        pass
    return pd.DataFrame()


def upstox_fetch_historical_candles(instrument_key: str, unit: str, interval: int, days_back: int, token: str) -> pd.DataFrame:
    try:
        key_enc = quote(instrument_key, safe="")
        now_ist = datetime.now(IST)
        to_str = now_ist.strftime("%Y-%m-%d")
        from_str = (now_ist - timedelta(days=days_back)).strftime("%Y-%m-%d")
        url = f"https://api.upstox.com/v3/historical-candle/{key_enc}/{unit}/{interval}/{to_str}/{from_str}"
        r = requests.get(url, headers=upstox_headers(token), timeout=12)
        if r.status_code == 200:
            candles = r.json().get("data", {}).get("candles", [])
            return _candles_list_to_df(candles)
    except Exception:
        pass
    return pd.DataFrame()


def upstox_fetch_combined_candles(instrument_key: str, unit: str, interval: int, days_back: int, token: str) -> pd.DataFrame:
    df_hist = upstox_fetch_historical_candles(instrument_key, unit, interval, days_back, token)
    df_intra = upstox_fetch_intraday_candles(instrument_key, unit, interval, token)
    parts = [d for d in (df_hist, df_intra) if d is not None and not d.empty]
    if not parts:
        return pd.DataFrame()
    df = pd.concat(parts).sort_index()
    return df[~df.index.duplicated(keep="last")]


# ==============================================================================
# 5. SECTOR MONEY FLOW ENGINE (UPSTOX BATCH QUOTE + YAHOO FALLBACK)
# ==============================================================================
def compute_sector_money_flow(
    fno_symbols: list[str],
    upstox_token: str | None = None,
    top_n: int = TOP_SECTORS_COUNT
) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """
    Computes live Sector Money Flow across all NSE F&O stocks.
    Returns:
      - sector_df: Aggregated sector money flow table
      - stock_flow_df: Per-stock turnover, % change & signed flow table
      - top_info: dict with 'top_bullish_sectors', 'top_bearish_sectors', 'source'
    """
    stock_rows = []
    source = "Upstox API V3" if upstox_token else "Yahoo Finance"

    if upstox_token:
        nse_eq_map, _, _ = load_upstox_instrument_maps()
        pairs = [(sym, nse_eq_map[sym]) for sym in fno_symbols if sym in nse_eq_map]
        quotes = upstox_batch_quotes([ik for _, ik in pairs], upstox_token)
        for sym, ikey in pairs:
            q = quotes.get(ikey)
            if not q:
                continue
            ltp = float(q.get("last_price") or 0.0)
            vol = float(q.get("volume") or 0.0)
            ohlc = q.get("ohlc") or {}
            net_chg = q.get("net_change")
            if net_chg is not None and ltp > 0:
                prev_close = ltp - float(net_chg)
            else:
                prev_close = float(ohlc.get("close") or ohlc.get("open") or ltp)
            if ltp <= 0 or prev_close <= 0:
                continue
            chg_pct = ((ltp - prev_close) / prev_close) * 100.0
            turnover_cr = (ltp * vol) / 1e7  # INR Crore
            signed_flow_cr = turnover_cr if chg_pct > 0 else (-turnover_cr if chg_pct < 0 else 0.0)
            stock_rows.append({
                "Symbol": sym,
                "Sector": get_stock_sector(sym, "STOCK"),
                "LTP": round(ltp, 2),
                "Chg_Pct": round(chg_pct, 2),
                "Volume": int(vol),
                "Turnover_Cr": round(turnover_cr, 2),
                "Net_Flow_Cr": round(signed_flow_cr, 2)
            })

    if not stock_rows:
        source = "Yahoo Finance"
        for start in range(0, len(fno_symbols), BATCH_SIZE):
            batch = fno_symbols[start : start + BATCH_SIZE]
            tickers = [f"{s}.NS" for s in batch]
            try:
                bdf = yf.download(
                    tickers=tickers, period="5d", interval="1d",
                    group_by="ticker", auto_adjust=False, threads=True, progress=False
                )
                for sym in batch:
                    sub = extract_ticker_df(bdf, f"{sym}.NS")
                    if len(sub) < 2:
                        continue
                    ltp = float(sub["Close"].iloc[-1])
                    prev_close = float(sub["Close"].iloc[-2])
                    vol = float(sub["Volume"].iloc[-1] or 0.0)
                    if ltp <= 0 or prev_close <= 0:
                        continue
                    chg_pct = ((ltp - prev_close) / prev_close) * 100.0
                    turnover_cr = (ltp * vol) / 1e7
                    signed_flow_cr = turnover_cr if chg_pct > 0 else (-turnover_cr if chg_pct < 0 else 0.0)
                    stock_rows.append({
                        "Symbol": sym,
                        "Sector": get_stock_sector(sym, "STOCK"),
                        "LTP": round(ltp, 2),
                        "Chg_Pct": round(chg_pct, 2),
                        "Volume": int(vol),
                        "Turnover_Cr": round(turnover_cr, 2),
                        "Net_Flow_Cr": round(signed_flow_cr, 2)
                    })
            except Exception:
                pass

    if not stock_rows:
        empty_s = pd.DataFrame(columns=[
            "Sector", "Stocks", "Adv", "Dec", "Avg_Chg_Pct",
            "Total_Turnover_Cr", "Net_Money_Flow_Cr", "Flow_Bias", "Top_Leader"
        ])
        return empty_s, pd.DataFrame(), {
            "top_bullish_sectors": [],
            "top_bearish_sectors": [],
            "source": source
        }

    stock_flow_df = pd.DataFrame(stock_rows)

    sec_records = []
    for sec, grp in stock_flow_df.groupby("Sector"):
        total_to = float(grp["Turnover_Cr"].sum())
        net_flow = float(grp["Net_Flow_Cr"].sum())
        avg_chg  = float(grp["Chg_Pct"].mean())
        adv_cnt  = int((grp["Chg_Pct"] > 0).sum())
        dec_cnt  = int((grp["Chg_Pct"] < 0).sum())

        if net_flow >= 0:
            leader_row = grp.sort_values(by=["Net_Flow_Cr", "Chg_Pct"], ascending=False).iloc[0]
        else:
            leader_row = grp.sort_values(by=["Net_Flow_Cr", "Chg_Pct"], ascending=True).iloc[0]
        leader_txt = f"{leader_row['Symbol']} ({leader_row['Chg_Pct']:+.2f}%)"

        if net_flow > 0 and avg_chg > 0:
            bias = "🟢 Strong Inflow"
        elif net_flow > 0:
            bias = "🟢 Mild Inflow"
        elif net_flow < 0 and avg_chg < 0:
            bias = "🔴 Strong Outflow"
        elif net_flow < 0:
            bias = "🔴 Mild Outflow"
        else:
            bias = "🟡 Flat"

        sec_records.append({
            "Sector": sec,
            "Stocks": len(grp),
            "Adv": adv_cnt,
            "Dec": dec_cnt,
            "Avg_Chg_Pct": round(avg_chg, 2),
            "Total_Turnover_Cr": round(total_to, 2),
            "Net_Money_Flow_Cr": round(net_flow, 2),
            "Flow_Bias": bias,
            "Top_Leader": leader_txt
        })

    sector_df = pd.DataFrame(sec_records).sort_values(by="Net_Money_Flow_Cr", ascending=False).reset_index(drop=True)

    # Top N Bullish Money-Flow Sectors (exclude generic 'Others' unless needed)
    named_sec = sector_df[sector_df["Sector"] != "Others"]
    bull_pool = named_sec[named_sec["Net_Money_Flow_Cr"] > 0].sort_values(
        by=["Net_Money_Flow_Cr", "Avg_Chg_Pct"], ascending=False
    )
    if len(bull_pool) < top_n:
        bull_pool = named_sec.sort_values(by=["Net_Money_Flow_Cr", "Avg_Chg_Pct"], ascending=False)
    top_bullish = bull_pool["Sector"].head(top_n).tolist()

    # Top N Bearish Money-Flow Sectors (most negative Net Money Flow first)
    bear_pool = named_sec[named_sec["Net_Money_Flow_Cr"] < 0].sort_values(
        by=["Net_Money_Flow_Cr", "Avg_Chg_Pct"], ascending=True
    )
    if len(bear_pool) < top_n:
        bear_pool = named_sec.sort_values(by=["Net_Money_Flow_Cr", "Avg_Chg_Pct"], ascending=True)
    top_bearish = bear_pool["Sector"].head(top_n).tolist()

    top_info = {
        "top_bullish_sectors": top_bullish,
        "top_bearish_sectors": top_bearish,
        "source": source
    }
    return sector_df, stock_flow_df, top_info


# ==============================================================================
# 6. SIGNAL ELIGIBILITY CLASSIFIER (TELEGRAM VS COMPLETE JOURNAL)
# ==============================================================================
def classify_signals_for_telegram(
    signals: list[dict],
    sentiment_mode: str,
    top_bullish_sectors: list[str],
    top_bearish_sectors: list[str],
    top_n: int = TOP_SECTORS_COUNT,
    apply_sector_filter: bool = True
) -> tuple[list[dict], list[dict]]:
    """
    Evaluates every BUY & SELL signal and tags:
      - Telegram_Sent: 'Yes' if eligible for Telegram alert, else 'No'
      - Alert_Note: Exact reason why it was sent or filtered out
    Returns: (all_tagged_signals, eligible_for_telegram_signals)
    """
    mode = str(sentiment_mode).strip().upper()
    top_bull = set(top_bullish_sectors[:top_n])
    top_bear = set(top_bearish_sectors[:top_n])

    all_tagged = []
    tg_eligible = []

    for orig in signals:
        s = dict(orig)
        atype = s.get("Type", "STOCK")
        side  = s.get("Side", "")
        sec   = s.get("Sector") or get_stock_sector(s.get("Symbol", ""), atype)
        s["Sector"] = sec

        eligible = False
        note = ""

        if atype == "COMMODITY":
            eligible = True
            note = "Commodity Alert"
        elif mode == "BULLISH":
            if side != "BUY":
                eligible = False
                note = "Not Sent: Market Bullish (SELL)"
            elif atype == "INDEX":
                eligible = True
                note = "Sent: Bullish Index"
            else:
                if apply_sector_filter and top_bull and (sec not in top_bull):
                    eligible = False
                    note = f"Not Sent: {sec} not in Top {top_n} Bullish Sectors"
                else:
                    eligible = True
                    note = f"Sent: Top {top_n} Bullish Sector ({sec})"
        elif mode == "BEARISH":
            if side != "SELL":
                eligible = False
                note = "Not Sent: Market Bearish (BUY)"
            elif atype == "INDEX":
                eligible = True
                note = "Sent: Bearish Index"
            else:
                if apply_sector_filter and top_bear and (sec not in top_bear):
                    eligible = False
                    note = f"Not Sent: {sec} not in Top {top_n} Bearish Sectors"
                else:
                    eligible = True
                    note = f"Sent: Top {top_n} Bearish Sector ({sec})"
        elif mode == "ALL":
            if atype == "STOCK" and apply_sector_filter:
                if side == "BUY" and top_bull and (sec not in top_bull):
                    eligible = False
                    note = f"Not Sent: {sec} not in Top {top_n} Bullish Sectors"
                elif side == "SELL" and top_bear and (sec not in top_bear):
                    eligible = False
                    note = f"Not Sent: {sec} not in Top {top_n} Bearish Sectors"
                else:
                    eligible = True
                    note = f"Sent: All Mode Top {top_n} Sector ({sec})"
            else:
                eligible = True
                note = "Sent: All Mode"
        else:
            # NEUTRAL / Sideways market
            eligible = False
            note = "Not Sent: Market Neutral / Sideways"

        s["Telegram_Sent"] = "Yes" if eligible else "No"
        s["Alert_Note"] = note
        all_tagged.append(s)
        if eligible:
            tg_eligible.append(s)

    return all_tagged, tg_eligible


# ==============================================================================
# 7. TRADE JOURNAL PERSISTENCE HELPERS (RECORDS ALL SIGNALS + TELEGRAM STATUS)
# ==============================================================================
def load_local_journal() -> pd.DataFrame:
    if os.path.exists(JOURNAL_FILE):
        try:
            df = pd.read_csv(JOURNAL_FILE)
            for col in JOURNAL_COLUMNS:
                if col not in df.columns:
                    if col == "Telegram_Sent":
                        df[col] = "Yes"
                    elif col == "Sector":
                        df[col] = [
                            get_stock_sector(sym, tp)
                            for sym, tp in zip(df.get("Symbol", ""), df.get("Type", "STOCK"))
                        ]
                    else:
                        df[col] = ""
            return df[JOURNAL_COLUMNS]
        except Exception:
            pass
    return pd.DataFrame(columns=JOURNAL_COLUMNS)


def append_signals_to_local_journal(signals: list[dict], timeframe_label: str) -> int:
    """
    Logs ALL signals (both BUY & SELL) into trade_journal.csv.
    Preserves Telegram_Sent='Yes' if already sent; upgrades 'No' -> 'Yes' when dispatched.
    """
    if not signals:
        return 0
    df_existing = load_local_journal()
    existing_idx_map = {
        str(sid): idx for idx, sid in enumerate(df_existing["Signal_ID"].dropna().astype(str))
    }

    now_ist = datetime.now(IST)
    date_str = now_ist.strftime("%d-%b-%Y")
    logged_str = now_ist.strftime("%d-%b-%Y %I:%M %p")

    new_rows = []
    updated_count = 0

    for s in signals:
        sig_id = f"{timeframe_label}|{s['Symbol']}|{s['Side']}|{s['Candle_IST']}"
        tg_status = s.get("Telegram_Sent", "No")
        note = s.get("Alert_Note", "")
        sec = s.get("Sector") or get_stock_sector(s["Symbol"], s["Type"])

        if sig_id in existing_idx_map:
            row_i = existing_idx_map[sig_id]
            prev_tg = str(df_existing.at[row_i, "Telegram_Sent"]).strip()
            if prev_tg != "Yes" and tg_status == "Yes":
                df_existing.at[row_i, "Telegram_Sent"] = "Yes"
                df_existing.at[row_i, "Alert_Note"] = note
                updated_count += 1
            continue

        existing_idx_map[sig_id] = -1
        new_rows.append({
            "Signal_ID":       sig_id,
            "Date_IST":        date_str,
            "Candle_Time_IST": s["Candle_IST"],
            "Logged_At_IST":   logged_str,
            "Timeframe":       timeframe_label,
            "Type":            s["Type"],
            "Sector":          sec,
            "Symbol":          s["Symbol"],
            "Side":            s["Side"],
            "Signal_Price":    s["LTP"],
            "SL":              s["SL"],
            "TP1":             s["TP1"],
            "TP2":             s["TP2"],
            "R_Factor":        s.get("R_Factor", np.nan),
            "ADX":             s.get("ADX", np.nan),
            "Telegram_Sent":   tg_status,
            "Alert_Note":      note
        })

    if not new_rows and updated_count == 0:
        return 0

    if new_rows:
        df_new = pd.DataFrame(new_rows, columns=JOURNAL_COLUMNS)
        df_combined = pd.concat([df_new, df_existing], ignore_index=True)
    else:
        df_combined = df_existing

    df_combined.to_csv(JOURNAL_FILE, index=False)
    print(f"Journal updated: +{len(new_rows)} new, {updated_count} status updated ({timeframe_label}).")
    return len(new_rows) + updated_count


# ==============================================================================
# 8. FETCH LIVE NSE F&O STOCK LIST
# ==============================================================================
def get_only_fno_symbols() -> list[str]:
    _, _, upstox_fno = load_upstox_instrument_maps()
    if len(upstox_fno) >= 150:
        return upstox_fno

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "text/csv,*/*;q=0.8",
        "Referer": "https://www.nseindia.com/"
    }
    live_symbols = set()
    try:
        r_fo = requests.get("https://nsearchives.nseindia.com/content/fo/fo_mktlots.csv", headers=headers, timeout=12)
        if r_fo.status_code == 200 and "SYMBOL" in r_fo.text.upper():
            df_fo = pd.read_csv(io.StringIO(r_fo.text))
            df_fo.columns = [c.strip().upper() for c in df_fo.columns]
            if "SYMBOL" in df_fo.columns:
                for s in df_fo["SYMBOL"].dropna().astype(str):
                    clean = s.strip().upper()
                    if clean and clean not in INDEX_EXCLUDE and " " not in clean:
                        live_symbols.add(clean)
    except Exception:
        pass

    if len(live_symbols) >= 150:
        return sorted(live_symbols)
    return sorted(FALLBACK_FNO_STOCKS)


# ==============================================================================
# 9. MARKET SESSION, CANDLE AGE GUARD & TIMEFRAME UTILITIES
# ==============================================================================
def is_nse_market_open(now_ist: datetime) -> bool:
    if now_ist.weekday() >= 5:
        return False
    hhmm = now_ist.strftime("%H:%M")
    return "09:18" <= hhmm <= "15:35"


def is_mcx_market_open(now_ist: datetime) -> bool:
    if now_ist.weekday() >= 5:
        return False
    hhmm = now_ist.strftime("%H:%M")
    return "09:00" <= hhmm <= "23:35"


def extract_ticker_df(batch_df: pd.DataFrame, ticker: str) -> pd.DataFrame:
    if batch_df is None or batch_df.empty:
        return pd.DataFrame()
    if isinstance(batch_df.columns, pd.MultiIndex):
        lvl0 = batch_df.columns.get_level_values(0)
        lvl1 = batch_df.columns.get_level_values(1)
        if ticker in lvl0:
            df = batch_df[ticker].copy()
        elif ticker in lvl1:
            df = batch_df.xs(ticker, axis=1, level=1).copy()
        else:
            return pd.DataFrame()
    else:
        df = batch_df.copy()

    required = ["Open", "High", "Low", "Close"]
    if not all(col in df.columns for col in required):
        return pd.DataFrame()
    if "Volume" not in df.columns:
        df["Volume"] = 0.0
    return df[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=required)


def normalize_ist(df: pd.DataFrame, restrict_nse_hours: bool) -> pd.DataFrame:
    out = df.copy()
    if out.index.tz is None:
        out.index = out.index.tz_localize("UTC").tz_convert(IST)
    else:
        out.index = out.index.tz_convert(IST)
    if restrict_nse_hours:
        out = out.between_time("09:15", "15:29")
    return out.sort_index()


def drop_unclosed_bar(df: pd.DataFrame, interval_minutes: int) -> pd.DataFrame:
    if len(df) < 2:
        return df
    now_ist = datetime.now(IST)
    last_bar_end = df.index[-1] + timedelta(minutes=interval_minutes)
    if now_ist < last_bar_end:
        return df.iloc[:-1]
    return df


def is_candle_fresh(last_bar_open: pd.Timestamp, interval_minutes: int, max_age_min: float) -> bool:
    now_ist = datetime.now(IST)
    candle_close_time = last_bar_open + timedelta(minutes=interval_minutes)
    age_minutes = (now_ist - candle_close_time).total_seconds() / 60.0
    return 0.0 <= age_minutes <= max_age_min


def resample_ohlcv(df_ist: pd.DataFrame, rule: str, is_nse: bool) -> pd.DataFrame:
    offset_str = "15min" if is_nse else "0min"
    return df_ist.resample(rule, origin="start_day", offset=offset_str).agg({
        "Open": "first",
        "High": "max",
        "Low": "min",
        "Close": "last",
        "Volume": "sum"
    }).dropna(subset=["Open", "High", "Low", "Close"])


# ==============================================================================
# 10. TECHNICAL INDICATORS & LIVE NIFTY 50 SENTIMENT ENGINE
# ==============================================================================
def pine_rma(series: pd.Series, length: int) -> pd.Series:
    return series.ewm(alpha=1.0 / length, adjust=False).mean()


def pine_ema(series: pd.Series, length: int) -> pd.Series:
    return series.ewm(span=length, adjust=False).mean()


def compute_rsi(close: pd.Series, length: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    rs = pine_rma(gain, length) / pine_rma(loss, length).replace(0, np.nan)
    return 100.0 - (100.0 / (1.0 + rs))


def compute_adx(high: pd.Series, low: pd.Series, tr: pd.Series, length: int = 14) -> pd.Series:
    up = high.diff()
    down = -low.diff()
    plus_dm = np.where((up > down) & (up > 0), up, 0.0)
    minus_dm = np.where((down > up) & (down > 0), down, 0.0)
    trur = pine_rma(tr, length).replace(0, np.nan)
    plus = 100.0 * pine_rma(pd.Series(plus_dm, index=high.index), length) / trur
    minus = 100.0 * pine_rma(pd.Series(minus_dm, index=high.index), length) / trur
    dx = 100.0 * (plus - minus).abs() / (plus + minus).replace(0, 1.0)
    return pine_rma(dx, length)


def compute_intraday_vwap(df: pd.DataFrame) -> pd.Series:
    tp = (df["High"] + df["Low"] + df["Close"]) / 3.0
    pv = tp * df["Volume"]
    dates = df.index.date
    cum_pv = pv.groupby(dates).cumsum()
    cum_vol = df["Volume"].groupby(dates).cumsum().replace(0, np.nan)
    return cum_pv / cum_vol


def evaluate_nifty_market_sentiment(upstox_token: str | None = None) -> dict:
    source = "Upstox API V3"
    df_nifty = pd.DataFrame()
    if upstox_token:
        df_nifty = upstox_fetch_combined_candles(UPSTOX_INDEX_KEYS["NIFTY 50"], "minutes", 5, 10, upstox_token)

    if df_nifty is None or df_nifty.empty:
        source = "Yahoo Finance"
        try:
            raw = yf.download("^NSEI", period="10d", interval="5m", auto_adjust=False, progress=False)
            df_nifty = extract_ticker_df(raw, "^NSEI")
        except Exception:
            df_nifty = pd.DataFrame()

    if df_nifty is None or df_nifty.empty or len(df_nifty) < 25:
        return {
            "sentiment": "ALL",
            "ltp": 0.0, "ema20": 0.0, "day_open": 0.0,
            "chg_pct": 0.0, "candle_ist": "N/A", "source": source
        }

    df_n = drop_unclosed_bar(normalize_ist(df_nifty, restrict_nse_hours=True), 5)
    if len(df_n) < 25:
        return {
            "sentiment": "ALL", "ltp": 0.0, "ema20": 0.0,
            "day_open": 0.0, "chg_pct": 0.0, "candle_ist": "N/A", "source": source
        }

    ema20_s = pine_ema(df_n["Close"], 20)
    last_close = float(df_n["Close"].iloc[-1])
    last_ema20 = float(ema20_s.iloc[-1])

    last_date = df_n.index[-1].date()
    today_bars = df_n[df_n.index.date == last_date]
    prev_bars  = df_n[df_n.index.date < last_date]

    day_open   = float(today_bars["Open"].iloc[0]) if not today_bars.empty else last_close
    prev_close = float(prev_bars["Close"].iloc[-1]) if not prev_bars.empty else day_open
    chg_pct    = ((last_close - prev_close) / prev_close * 100.0) if prev_close else 0.0

    if (last_close > last_ema20) and (last_close >= day_open):
        sentiment = "BULLISH"
    elif (last_close < last_ema20) and (last_close <= day_open):
        sentiment = "BEARISH"
    else:
        sentiment = "BULLISH" if last_close >= last_ema20 else "BEARISH"

    return {
        "sentiment": sentiment,
        "ltp": round(last_close, 2),
        "ema20": round(last_ema20, 2),
        "day_open": round(day_open, 2),
        "chg_pct": round(chg_pct, 2),
        "candle_ist": df_n.index[-1].strftime("%d-%b %H:%M"),
        "source": source
    }


# ==============================================================================
# 11. MODE A: 5-MINUTE SCANNER (EVALUATES BOTH BUY & SELL FOR FULL JOURNAL)
# ==============================================================================
def evaluate_5m_v14(
    symbol: str,
    df_5m_raw: pd.DataFrame,
    asset_type: str = "STOCK",
    enforce_age_guard: bool = True
) -> dict | None:
    try:
        is_nse   = asset_type in ("INDEX", "STOCK")
        is_index = asset_type == "INDEX"

        df_5m = drop_unclosed_bar(normalize_ist(df_5m_raw, restrict_nse_hours=is_nse), 5)
        if len(df_5m) < 120:
            return None

        if enforce_age_guard and not is_candle_fresh(df_5m.index[-1], 5, MAX_SIGNAL_AGE_MINUTES):
            return None

        vol = df_5m["Volume"].fillna(0.0)
        has_live_volume = bool(vol.tail(25).sum() > 0)

        # Strict RVOL > 3.0 Filter
        rfactor_now = None
        if not is_index:
            if has_live_volume:
                vol_ma_rf    = vol.rolling(RFACTOR_MA_LEN).mean().replace(0, np.nan)
                rf_series    = vol / vol_ma_rf
                rfactor_now  = float(rf_series.iloc[-1])
                rfactor_prev = float(rf_series.iloc[-2])
                if np.isnan(rfactor_now) or np.isnan(rfactor_prev):
                    return None
                if not (rfactor_now > MIN_RFACTOR_THRESHOLD):
                    return None
                if REQUIRE_RFACTOR_RISING and not (rfactor_now > rfactor_prev):
                    return None
            elif asset_type == "STOCK":
                return None

        df_30m = resample_ohlcv(df_5m, "30min", is_nse=is_nse)
        if len(df_30m) >= EMA_SLOW_30M_LEN + 2:
            df_30m["ema200_30m"] = pine_ema(df_30m["Close"], EMA_SLOW_30M_LEN).shift(1)
            df_5m = pd.merge_asof(
                df_5m.sort_index(),
                df_30m[["ema200_30m"]].sort_index(),
                left_index=True, right_index=True, direction="backward"
            )
        else:
            df_5m["ema200_30m"] = np.nan

        prev_c = df_5m["Close"].shift(1).fillna(df_5m["Close"])
        tr = pd.concat([
            df_5m["High"] - df_5m["Low"],
            (df_5m["High"] - prev_c).abs(),
            (df_5m["Low"] - prev_c).abs()
        ], axis=1).max(axis=1)

        atr_val  = pine_rma(tr, ATR_PERIOD)
        rsi_val  = compute_rsi(df_5m["Close"], RSI_DIV_LEN)
        adx_val  = compute_adx(df_5m["High"], df_5m["Low"], tr, 14)
        vwap_val = compute_intraday_vwap(df_5m)
        sig_ema  = pine_ema(df_5m["Close"], EMA_SIG_PERIOD)

        vol_ma15 = vol.rolling(VOL_MA_LEN).mean()
        vol_ma20 = vol.rolling(20).mean()
        obv      = (np.sign(df_5m["Close"].diff()).fillna(0.0) * vol).cumsum()
        obv_sma  = obv.rolling(OBV_SMA_LEN).mean()

        min_tick    = 0.001 if asset_type == "COMMODITY" else 0.05
        c_range     = (df_5m["High"] - df_5m["Low"]).clip(lower=min_tick)
        body_sz     = (df_5m["Close"] - df_5m["Open"]).abs()
        body_rat    = body_sz / c_range
        upper_wick  = df_5m["High"] - np.maximum(df_5m["Open"], df_5m["Close"])
        lower_wick  = np.minimum(df_5m["Open"], df_5m["Close"]) - df_5m["Low"]
        delta_ratio = (2.0 * (df_5m["Close"] - df_5m["Low"]) - c_range) / c_range
        approx_d    = vol * delta_ratio
        delta_ema   = pine_ema(approx_d, 5)

        closes = df_5m["Close"].to_numpy()
        opens  = df_5m["Open"].to_numpy()
        highs  = df_5m["High"].to_numpy()
        lows   = df_5m["Low"].to_numpy()
        atrs   = atr_val.to_numpy()
        rsis   = rsi_val.to_numpy()
        adxs   = adx_val.to_numpy()
        vwaps  = vwap_val.to_numpy()
        ema5s  = sig_ema.to_numpy()
        e200s  = df_5m["ema200_30m"].to_numpy()
        vols   = vol.to_numpy()
        vma15  = vol_ma15.to_numpy()
        vma20  = vol_ma20.to_numpy()
        obvs   = obv.to_numpy()
        obvms  = obv_sma.to_numpy()
        uwick  = upper_wick.to_numpy()
        lwick  = lower_wick.to_numpy()
        bsz    = body_sz.to_numpy()
        brat   = body_rat.to_numpy()
        adelt  = approx_d.to_numpy()
        dema   = delta_ema.to_numpy()
        dates  = df_5m.index.date
        n      = len(df_5m)

        r_close, r_open, r_dir = closes[0], opens[0], 0
        lower_band, upper_band, trend, prev_r_close = np.nan, np.nan, 1, r_close
        last_res_top, last_res_bot = np.nan, np.nan
        last_sup_top, last_sup_bot = np.nan, np.nan

        first_5m_passed, trigger_set = False, False
        trig_h, trig_l = np.nan, np.nan
        has_eb_buy, has_eb_sell = False, False

        prev_pl_p, prev_pl_r = np.nan, np.nan
        prev_ph_p, prev_ph_r = np.nan, np.nan
        wait_div_buy, wait_div_sell = False, False
        active_div_h, active_div_l = np.nan, np.nan
        div_buy_bar, div_sell_bar = -1, -1
        day_start_idx = 0

        master_state = 0
        master_sl    = np.nan
        signal_out   = None

        for i in range(n):
            atr_i = atrs[i] if not np.isnan(atrs[i]) else min_tick
            box   = max(min_tick, atr_i * (RENKO_ATR_MULT / 10.0) * RENKO_SENS)

            if closes[i] >= r_close + box:
                nb = int(np.floor((closes[i] - r_close) / box))
                r_open  = r_close + (nb - 1) * box
                r_close = r_close + nb * box
                r_dir   = 1
            elif closes[i] <= r_close - box:
                nb = int(np.floor((r_close - closes[i]) / box))
                r_open  = r_close - (nb - 1) * box
                r_close = r_close - nb * box
                r_dir   = -1

            r_med = (r_open + r_close) / 2.0
            b_up  = r_med + SUPERTREND_MULT * atr_i
            b_lo  = r_med - SUPERTREND_MULT * atr_i
            if i == 0 or np.isnan(lower_band):
                lower_band, upper_band = b_lo, b_up
            else:
                lower_band = max(b_lo, lower_band) if prev_r_close > lower_band else b_lo
                upper_band = min(b_up, upper_band) if prev_r_close < upper_band else b_up

            if trend == 1 and r_close < lower_band:
                trend = -1
            elif trend == -1 and r_close > upper_band:
                trend = 1
            prev_r_close = r_close

            if i >= PIVOT_BARS * 2:
                piv = i - PIVOT_BARS
                if highs[piv] == np.max(highs[piv - PIVOT_BARS : piv + PIVOT_BARS + 1]):
                    last_res_top = highs[piv]
                    last_res_bot = highs[piv] - (atrs[piv] * SR_ZONE_WIDTH)
                if lows[piv] == np.min(lows[piv - PIVOT_BARS : piv + PIVOT_BARS + 1]):
                    last_sup_bot = lows[piv]
                    last_sup_top = lows[piv] + (atrs[piv] * SR_ZONE_WIDTH)

            is_new_day = (i == 0) or (dates[i] != dates[i - 1])
            if is_new_day:
                day_start_idx   = i
                first_5m_passed = False
                trigger_set     = False
                trig_h, trig_l  = np.nan, np.nan
                has_eb_buy      = False
                has_eb_sell     = False
                wait_div_buy    = False
                wait_div_sell   = False
                active_div_h    = np.nan
                active_div_l    = np.nan
            else:
                if not first_5m_passed:
                    first_5m_passed = True
                elif not trigger_set and closes[i - 1] < opens[i - 1]:
                    trigger_set = True
                    trig_h = highs[i - 1]
                    trig_l = lows[i - 1]

            eb_buy  = trigger_set and (closes[i] > trig_h) and not has_eb_buy
            eb_sell = trigger_set and (closes[i] < trig_l) and not has_eb_sell
            if eb_buy:
                has_eb_buy = True
            if eb_sell:
                has_eb_sell = True

            if i >= RSI_PIV_LEFT + RSI_PIV_RIGHT:
                rp = i - RSI_PIV_RIGHT
                allow_div = rp > day_start_idx
                if lows[rp] == np.min(lows[rp - RSI_PIV_LEFT : rp + RSI_PIV_RIGHT + 1]):
                    if not np.isnan(prev_pl_p) and lows[rp] < prev_pl_p and rsis[rp] > prev_pl_r and allow_div:
                        wait_div_buy = True
                        active_div_h = highs[rp]
                        div_buy_bar  = i
                    prev_pl_p = lows[rp]
                    prev_pl_r = rsis[rp]
                if highs[rp] == np.max(highs[rp - RSI_PIV_LEFT : rp + RSI_PIV_RIGHT + 1]):
                    if not np.isnan(prev_ph_p) and highs[rp] > prev_ph_p and rsis[rp] < prev_ph_r and allow_div:
                        wait_div_sell = True
                        active_div_l  = lows[rp]
                        div_sell_bar  = i
                    prev_ph_p = highs[rp]
                    prev_ph_r = rsis[rp]

            if wait_div_buy and (i - div_buy_bar > DIV_WAIT_BARS):
                wait_div_buy = False
            if wait_div_sell and (i - div_sell_bar > DIV_WAIT_BARS):
                wait_div_sell = False

            div_buy_brk  = wait_div_buy and (closes[i] > active_div_h)
            div_sell_brk = wait_div_sell and (closes[i] < active_div_l)
            if div_buy_brk:
                wait_div_buy = False
            if div_sell_brk:
                wait_div_sell = False

            has_vol_i = (not is_index) and (not np.isnan(vma20[i])) and (vma20[i] > 0)

            adx_ok    = (not np.isnan(adxs[i])) and (adxs[i] >= ADX_THRESHOLD)
            vwap_b    = (not has_vol_i) or np.isnan(vwaps[i]) or (closes[i] > vwaps[i])
            vwap_s    = (not has_vol_i) or np.isnan(vwaps[i]) or (closes[i] < vwaps[i])
            htf_b     = np.isnan(e200s[i]) or (closes[i] > e200s[i])
            htf_s     = np.isnan(e200s[i]) or (closes[i] < e200s[i])
            vol_ok    = (not has_vol_i) or ((not np.isnan(vma15[i])) and (vols[i] > vma15[i]))
            obv_b     = (not has_vol_i) or ((not np.isnan(obvms[i])) and (obvs[i] > obvms[i]))
            obv_s     = (not has_vol_i) or ((not np.isnan(obvms[i])) and (obvs[i] < obvms[i]))

            sr_buf    = atr_i * SR_BUFFER_MULT
            near_res  = (not np.isnan(last_res_top)) and (closes[i] >= last_res_bot - sr_buf) and (closes[i] <= last_res_top)
            near_sup  = (not np.isnan(last_sup_top)) and (closes[i] <= last_sup_top + sr_buf) and (closes[i] >= last_sup_bot)

            bull_trap = (uwick[i] > bsz[i] * 1.4) or (not np.isnan(last_res_top) and highs[i] > last_res_top and closes[i] < last_res_top) or (brat[i] < MIN_BODY_RATIO and closes[i] <= opens[i])
            bear_trap = (lwick[i] > bsz[i] * 1.4) or (not np.isnan(last_sup_bot) and lows[i] < last_sup_bot and closes[i] > last_sup_bot) or (brat[i] < MIN_BODY_RATIO and closes[i] >= opens[i])

            delta_b   = (not has_vol_i) or ((adelt[i] > 0) and (dema[i] > 0))
            delta_s   = (not has_vol_i) or ((adelt[i] < 0) and (dema[i] < 0))
            exh_b     = has_vol_i and (vols[i] > vma20[i] * EXH_MULTIPLIER) and (rsis[i] > 72 or uwick[i] > bsz[i] or adelt[i] < 0)
            exh_s     = has_vol_i and (vols[i] > vma20[i] * EXH_MULTIPLIER) and (rsis[i] < 28 or lwick[i] > bsz[i] or adelt[i] > 0)

            raw_buy   = (trend == 1 and closes[i] > ema5s[i] and r_dir == 1)
            raw_sell  = (trend == -1 and closes[i] < ema5s[i] and r_dir == -1)

            core_buy  = raw_buy or div_buy_brk or eb_buy
            core_sell = raw_sell or div_sell_brk or eb_sell

            buy_ok    = adx_ok and (not near_res) and vwap_b and htf_b and vol_ok and obv_b and (not bull_trap) and delta_b and (not exh_b)
            sell_ok   = adx_ok and (not near_sup) and vwap_s and htf_s and vol_ok and obv_s and (not bear_trap) and delta_s and (not exh_s)

            m_buy     = core_buy and buy_ok
            m_sell    = core_sell and sell_ok

            prev_state = master_state
            if m_buy and master_state != 1:
                master_state = 1
                master_sl    = closes[i] - (TSL_ATR_MULT * atr_i)
            elif m_sell and master_state != -1:
                master_state = -1
                master_sl    = closes[i] + (TSL_ATR_MULT * atr_i)

            if master_state == 1:
                master_sl = max(master_sl, max(lower_band, closes[i] - TSL_ATR_MULT * atr_i))
                if closes[i] < master_sl:
                    master_state = 0
                    master_sl    = np.nan
            elif master_state == -1:
                master_sl = min(master_sl, min(upper_band, closes[i] + TSL_ATR_MULT * atr_i))
                if closes[i] > master_sl:
                    master_state = 0
                    master_sl    = np.nan

            if i == n - 1:
                dec = 3 if (asset_type == "COMMODITY" and closes[i] < 15) else 2
                sec = get_stock_sector(symbol, asset_type)
                if m_buy and master_state == 1 and prev_state != 1:
                    risk = TSL_ATR_MULT * atr_i
                    signal_out = {
                        "Type": asset_type,
                        "Sector": sec,
                        "Symbol": symbol,
                        "Side": "BUY",
                        "Candle_IST": df_5m.index[i].strftime("%d-%b %H:%M"),
                        "LTP": round(float(closes[i]), dec),
                        "R_Factor": None if rfactor_now is None else round(rfactor_now, 2),
                        "ADX": round(float(adxs[i]), 1),
                        "SL": round(float(closes[i] - risk), dec),
                        "TP1": round(float(closes[i] + TP1_RR * risk), dec),
                        "TP2": round(float(closes[i] + TP2_RR * risk), dec)
                    }
                elif m_sell and master_state == -1 and prev_state != -1:
                    risk = TSL_ATR_MULT * atr_i
                    signal_out = {
                        "Type": asset_type,
                        "Sector": sec,
                        "Symbol": symbol,
                        "Side": "SELL",
                        "Candle_IST": df_5m.index[i].strftime("%d-%b %H:%M"),
                        "LTP": round(float(closes[i]), dec),
                        "R_Factor": None if rfactor_now is None else round(rfactor_now, 2),
                        "ADX": round(float(adxs[i]), 1),
                        "SL": round(float(closes[i] + risk), dec),
                        "TP1": round(float(closes[i] - TP1_RR * risk), dec),
                        "TP2": round(float(closes[i] - TP2_RR * risk), dec)
                    }

        return signal_out
    except Exception:
        return None


# ==============================================================================
# 12. MODE B: 1-HOUR SCANNER (EVALUATES BOTH BUY & SELL FOR FULL JOURNAL)
# ==============================================================================
def evaluate_1h_crossover(
    symbol: str,
    df_base_raw: pd.DataFrame,
    asset_type: str = "STOCK",
    enforce_age_guard: bool = True
) -> dict | None:
    try:
        is_nse   = asset_type in ("INDEX", "STOCK")
        is_index = asset_type == "INDEX"

        df_base = normalize_ist(df_base_raw, restrict_nse_hours=is_nse)
        df_30m = drop_unclosed_bar(resample_ohlcv(df_base, "30min", is_nse=is_nse), 30)
        df_1h  = drop_unclosed_bar(resample_ohlcv(df_base, "60min", is_nse=is_nse), 60)

        if len(df_30m) < EMA_SLOW_30M_LEN + 5 or len(df_1h) < 50:
            return None

        if enforce_age_guard and not is_candle_fresh(df_1h.index[-1], 60, MAX_SIGNAL_AGE_MINUTES):
            return None

        df_30m["ema200_30m"] = pine_ema(df_30m["Close"], EMA_SLOW_30M_LEN)
        df_1h["ema30_60m"]   = pine_ema(df_1h["Close"], EMA_FAST_60M_LEN)

        df_1h = pd.merge_asof(
            df_1h.sort_index(),
            df_30m[["ema200_30m"]].sort_index(),
            left_index=True, right_index=True, direction="backward"
        )

        c_now      = float(df_1h["Close"].iloc[-1])
        ema30_now  = float(df_1h["ema30_60m"].iloc[-1])
        ema200_now = float(df_1h["ema200_30m"].iloc[-1])
        if np.isnan(ema30_now) or np.isnan(ema200_now):
            return None

        n = len(df_1h)
        is_bull_cross = False
        is_bear_cross = False

        for k in range(CROSS_LOOKBACK_1H):
            pos = -1 - k
            if abs(pos - 1) <= n:
                f_cur, s_cur   = float(df_1h["ema30_60m"].iloc[pos]), float(df_1h["ema200_30m"].iloc[pos])
                f_prev, s_prev = float(df_1h["ema30_60m"].iloc[pos - 1]), float(df_1h["ema200_30m"].iloc[pos - 1])
                if (c_now > ema200_now) and (f_prev <= s_prev) and (f_cur > s_cur) and (ema30_now > ema200_now):
                    is_bull_cross = True
                    break
                if (c_now < ema200_now) and (f_prev >= s_prev) and (f_cur < s_cur) and (ema30_now < ema200_now):
                    is_bear_cross = True
                    break

        if not (is_bull_cross or is_bear_cross):
            return None

        prev_c = df_1h["Close"].shift(1).fillna(df_1h["Close"])
        tr = pd.concat([
            df_1h["High"] - df_1h["Low"],
            (df_1h["High"] - prev_c).abs(),
            (df_1h["Low"] - prev_c).abs()
        ], axis=1).max(axis=1)

        atr_val = pine_rma(tr, ATR_PERIOD)
        rsi_val = compute_rsi(df_1h["Close"], 14)
        adx_val = compute_adx(df_1h["High"], df_1h["Low"], tr, 14)
        vwap_1h = compute_intraday_vwap(df_1h)
        sig_ema = pine_ema(df_1h["Close"], EMA_SIG_PERIOD)

        vol      = df_1h["Volume"].fillna(0.0)
        vol_ma15 = vol.rolling(VOL_MA_LEN).mean()
        vol_ma20 = vol.rolling(20).mean()
        obv      = (np.sign(df_1h["Close"].diff()).fillna(0.0) * vol).cumsum()
        obv_sma  = obv.rolling(OBV_SMA_LEN).mean()

        min_tick    = 0.001 if asset_type == "COMMODITY" else 0.05
        c_range     = (df_1h["High"] - df_1h["Low"]).clip(lower=min_tick)
        body_sz     = (df_1h["Close"] - df_1h["Open"]).abs()
        body_rat    = body_sz / c_range
        upper_wick  = df_1h["High"] - np.maximum(df_1h["Open"], df_1h["Close"])
        lower_wick  = np.minimum(df_1h["Open"], df_1h["Close"]) - df_1h["Low"]
        delta_ratio = (2.0 * (df_1h["Close"] - df_1h["Low"]) - c_range) / c_range
        approx_d    = vol * delta_ratio
        delta_ema   = pine_ema(approx_d, 5)

        closes = df_1h["Close"].to_numpy()
        opens  = df_1h["Open"].to_numpy()
        highs  = df_1h["High"].to_numpy()
        lows   = df_1h["Low"].to_numpy()
        atrs   = atr_val.to_numpy()

        r_close, r_open, r_dir = closes[0], opens[0], 0
        lower_band, upper_band, trend, prev_r_close = np.nan, np.nan, 1, r_close
        last_res_top, last_res_bot = np.nan, np.nan
        last_sup_top, last_sup_bot = np.nan, np.nan

        for i in range(n):
            atr_i = atrs[i] if not np.isnan(atrs[i]) else min_tick
            box = max(min_tick, atr_i * (RENKO_ATR_MULT / 10.0) * RENKO_SENS)
            if closes[i] >= r_close + box:
                nb = int(np.floor((closes[i] - r_close) / box))
                r_open  = r_close + (nb - 1) * box
                r_close = r_close + nb * box
                r_dir   = 1
            elif closes[i] <= r_close - box:
                nb = int(np.floor((r_close - closes[i]) / box))
                r_open  = r_close - (nb - 1) * box
                r_close = r_close - nb * box
                r_dir   = -1

            r_med = (r_open + r_close) / 2.0
            b_up  = r_med + SUPERTREND_MULT * atr_i
            b_lo  = r_med - SUPERTREND_MULT * atr_i
            if i == 0 or np.isnan(lower_band):
                lower_band, upper_band = b_lo, b_up
            else:
                lower_band = max(b_lo, lower_band) if prev_r_close > lower_band else b_lo
                upper_band = min(b_up, upper_band) if prev_r_close < upper_band else b_up
            if trend == 1 and r_close < lower_band:
                trend = -1
            elif trend == -1 and r_close > upper_band:
                trend = 1
            prev_r_close = r_close

            if i >= PIVOT_BARS * 2:
                piv = i - PIVOT_BARS
                if highs[piv] == np.max(highs[piv - PIVOT_BARS : piv + PIVOT_BARS + 1]):
                    last_res_top = highs[piv]
                    last_res_bot = highs[piv] - (atrs[piv] * SR_ZONE_WIDTH)
                if lows[piv] == np.min(lows[piv - PIVOT_BARS : piv + PIVOT_BARS + 1]):
                    last_sup_bot = lows[piv]
                    last_sup_top = lows[piv] + (atrs[piv] * SR_ZONE_WIDTH)

        idx = -1
        atr_now   = float(atrs[idx])
        adx_now   = float(adx_val.iloc[idx])
        has_vol_i = (not is_index) and (not np.isnan(vol_ma20.iloc[idx])) and (float(vol_ma20.iloc[idx]) > 0)

        adx_ok  = (not np.isnan(adx_now)) and (adx_now >= ADX_THRESHOLD)
        vol_ok  = (not has_vol_i) or ((not np.isnan(vol_ma15.iloc[idx])) and (float(vol.iloc[idx]) > float(vol_ma15.iloc[idx])))
        sr_buf  = atr_now * SR_BUFFER_MULT
        dec     = 3 if (asset_type == "COMMODITY" and c_now < 15) else 2
        risk    = TSL_ATR_MULT * atr_now
        sec     = get_stock_sector(symbol, asset_type)

        strong_body_1h = float(body_rat.iloc[idx]) >= MIN_1H_BODY_RATIO

        if is_bull_cross:
            strong_bull_candle = strong_body_1h and (c_now > float(opens[idx]))
            v14_bull  = (trend == 1) and (r_dir == 1) and (c_now > float(sig_ema.iloc[idx]))
            vwap_b    = (not has_vol_i) or np.isnan(vwap_1h.iloc[idx]) or (c_now > float(vwap_1h.iloc[idx]))
            obv_b     = (not has_vol_i) or ((not np.isnan(obv_sma.iloc[idx])) and (float(obv.iloc[idx]) > float(obv_sma.iloc[idx])))
            near_res  = (not np.isnan(last_res_top)) and (c_now >= last_res_bot - sr_buf) and (c_now <= last_res_top)
            bull_trap = (
                (float(upper_wick.iloc[idx]) > float(body_sz.iloc[idx]) * 1.4)
                or (not np.isnan(last_res_top) and float(highs[idx]) > last_res_top and c_now < last_res_top)
                or (float(body_rat.iloc[idx]) < MIN_BODY_RATIO and c_now <= float(opens[idx]))
            )
            delta_b   = (not has_vol_i) or ((float(approx_d.iloc[idx]) > 0) and (float(delta_ema.iloc[idx]) > 0))
            exh_b     = has_vol_i and (float(vol.iloc[idx]) > float(vol_ma20.iloc[idx]) * EXH_MULTIPLIER) and (
                float(rsi_val.iloc[idx]) > 72
                or float(upper_wick.iloc[idx]) > float(body_sz.iloc[idx])
                or float(approx_d.iloc[idx]) < 0
            )
            if strong_bull_candle and v14_bull and adx_ok and vwap_b and vol_ok and obv_b and (not near_res) and (not bull_trap) and delta_b and (not exh_b):
                return {
                    "Type": asset_type,
                    "Sector": sec,
                    "Symbol": symbol,
                    "Side": "BUY",
                    "Candle_IST": df_1h.index[idx].strftime("%d-%b %H:%M"),
                    "LTP": round(c_now, dec),
                    "EMA30_60m": round(ema30_now, dec),
                    "EMA200_30m": round(ema200_now, dec),
                    "ADX": round(adx_now, 1),
                    "SL": round(c_now - risk, dec),
                    "TP1": round(c_now + TP1_RR * risk, dec),
                    "TP2": round(c_now + TP2_RR * risk, dec)
                }

        if is_bear_cross:
            strong_bear_candle = strong_body_1h and (c_now < float(opens[idx]))
            v14_bear  = (trend == -1) and (r_dir == -1) and (c_now < float(sig_ema.iloc[idx]))
            vwap_s    = (not has_vol_i) or np.isnan(vwap_1h.iloc[idx]) or (c_now < float(vwap_1h.iloc[idx]))
            obv_s     = (not has_vol_i) or ((not np.isnan(obv_sma.iloc[idx])) and (float(obv.iloc[idx]) < float(obv_sma.iloc[idx])))
            near_sup  = (not np.isnan(last_sup_top)) and (c_now <= last_sup_top + sr_buf) and (c_now >= last_sup_bot)
            bear_trap = (
                (float(lower_wick.iloc[idx]) > float(body_sz.iloc[idx]) * 1.4)
                or (not np.isnan(last_sup_bot) and float(lows[idx]) < last_sup_bot and c_now > last_sup_bot)
                or (float(body_rat.iloc[idx]) < MIN_BODY_RATIO and c_now >= float(opens[idx]))
            )
            delta_s   = (not has_vol_i) or ((float(approx_d.iloc[idx]) < 0) and (float(delta_ema.iloc[idx]) < 0))
            exh_s     = has_vol_i and (float(vol.iloc[idx]) > float(vol_ma20.iloc[idx]) * EXH_MULTIPLIER) and (
                float(rsi_val.iloc[idx]) < 28
                or float(lower_wick.iloc[idx]) > float(body_sz.iloc[idx])
                or float(approx_d.iloc[idx]) > 0
            )
            if strong_bear_candle and v14_bear and adx_ok and vwap_s and vol_ok and obv_s and (not near_sup) and (not bear_trap) and delta_s and (not exh_s):
                return {
                    "Type": asset_type,
                    "Sector": sec,
                    "Symbol": symbol,
                    "Side": "SELL",
                    "Candle_IST": df_1h.index[idx].strftime("%d-%b %H:%M"),
                    "LTP": round(c_now, dec),
                    "EMA30_60m": round(ema30_now, dec),
                    "EMA200_30m": round(ema200_now, dec),
                    "ADX": round(adx_now, 1),
                    "SL": round(c_now + risk, dec),
                    "TP1": round(c_now - TP1_RR * risk, dec),
                    "TP2": round(c_now - TP2_RR * risk, dec)
                }

        return None
    except Exception:
        return None


# ==============================================================================
# 13. UNIFIED SCAN ENGINES (DETECTS ALL BUY & SELL SIGNALS)
# ==============================================================================
def _scan_one_upstox_5m(symbol: str, ikey: str, asset_type: str, token: str, enforce_age_guard: bool) -> dict | None:
    df_intra = upstox_fetch_intraday_candles(ikey, "minutes", 5, token)
    if asset_type == "STOCK" and df_intra is not None and not df_intra.empty:
        df_i_clean = drop_unclosed_bar(normalize_ist(df_intra, restrict_nse_hours=True), 5)
        if len(df_i_clean) >= RFACTOR_MA_LEN + 2:
            v = df_i_clean["Volume"].fillna(0.0)
            vma = v.rolling(RFACTOR_MA_LEN).mean().iloc[-1]
            if pd.notna(vma) and vma > 0:
                if not (float(v.iloc[-1] / vma) > MIN_RFACTOR_THRESHOLD):
                    return None

    df_hist = upstox_fetch_historical_candles(ikey, "minutes", 5, 28, token)
    parts = [d for d in (df_hist, df_intra) if d is not None and not d.empty]
    if not parts:
        return None
    df_full = pd.concat(parts).sort_index()
    df_full = df_full[~df_full.index.duplicated(keep="last")]
    return evaluate_5m_v14(symbol, df_full, asset_type=asset_type, enforce_age_guard=enforce_age_guard)


def scan_5m_signals_engine(
    fno_symbols: list[str],
    run_nse: bool,
    run_comm: bool,
    enforce_age_guard: bool,
    upstox_token: str | None = None
) -> tuple[list[dict], str]:
    """Scans and returns ALL valid 5m BUY & SELL signals (RVOL > threshold) across all sectors."""
    use_upstox = bool(upstox_token)
    data_source = "Upstox API V3" if use_upstox else "Yahoo Finance"
    results = []

    if use_upstox:
        nse_eq_map, mcx_fut_map, _ = load_upstox_instrument_maps()

        if run_comm:
            if mcx_fut_map:
                with ThreadPoolExecutor(max_workers=4) as ex:
                    futs = {
                        ex.submit(_scan_one_upstox_5m, name, ikey, "COMMODITY", upstox_token, enforce_age_guard): name
                        for name, ikey in mcx_fut_map.items()
                    }
                    for f in as_completed(futs):
                        res = f.result()
                        if res:
                            results.append(res)
            else:
                try:
                    comm_df = yf.download(list(COMMODITY_FUTURES.values()), period="30d", interval="5m", group_by="ticker", auto_adjust=False, threads=True, progress=False)
                    for name, tk in COMMODITY_FUTURES.items():
                        df_one = extract_ticker_df(comm_df, tk)
                        if not df_one.empty:
                            res = evaluate_5m_v14(name, df_one, asset_type="COMMODITY", enforce_age_guard=enforce_age_guard)
                            if res:
                                results.append(res)
                except Exception:
                    pass

        if run_nse:
            with ThreadPoolExecutor(max_workers=4) as ex:
                futs = {
                    ex.submit(_scan_one_upstox_5m, name, ikey, "INDEX", upstox_token, enforce_age_guard): name
                    for name, ikey in UPSTOX_INDEX_KEYS.items()
                }
                for f in as_completed(futs):
                    res = f.result()
                    if res:
                        results.append(res)

            stock_items = [(sym, nse_eq_map[sym]) for sym in fno_symbols if sym in nse_eq_map]
            with ThreadPoolExecutor(max_workers=8) as ex:
                futs = {
                    ex.submit(_scan_one_upstox_5m, sym, ikey, "STOCK", upstox_token, enforce_age_guard): sym
                    for sym, ikey in stock_items
                }
                for f in as_completed(futs):
                    res = f.result()
                    if res:
                        results.append(res)

        return results, data_source

    # Fallback: Yahoo Finance Engine
    if run_comm:
        try:
            comm_df = yf.download(list(COMMODITY_FUTURES.values()), period="30d", interval="5m", group_by="ticker", auto_adjust=False, threads=True, progress=False)
            for name, tk in COMMODITY_FUTURES.items():
                df_one = extract_ticker_df(comm_df, tk)
                if not df_one.empty:
                    res = evaluate_5m_v14(name, df_one, asset_type="COMMODITY", enforce_age_guard=enforce_age_guard)
                    if res:
                        results.append(res)
        except Exception:
            pass

    if run_nse:
        try:
            idx_df = yf.download(list(MAJOR_INDICES.values()), period="30d", interval="5m", group_by="ticker", auto_adjust=False, threads=True, progress=False)
            for name, tk in MAJOR_INDICES.items():
                df_one = extract_ticker_df(idx_df, tk)
                if not df_one.empty:
                    res = evaluate_5m_v14(name, df_one, asset_type="INDEX", enforce_age_guard=enforce_age_guard)
                    if res:
                        results.append(res)
        except Exception:
            pass

        for start in range(0, len(fno_symbols), BATCH_SIZE):
            batch = fno_symbols[start : start + BATCH_SIZE]
            tickers = [f"{s}.NS" for s in batch]
            try:
                batch_df = yf.download(tickers=tickers, period="30d", interval="5m", group_by="ticker", auto_adjust=False, threads=True, progress=False)
                for sym in batch:
                    df_sym = extract_ticker_df(batch_df, f"{sym}.NS")
                    if not df_sym.empty:
                        res = evaluate_5m_v14(sym, df_sym, asset_type="STOCK", enforce_age_guard=enforce_age_guard)
                        if res:
                            results.append(res)
            except Exception:
                pass

    return results, data_source


def scan_1h_signals_engine(
    fno_symbols: list[str],
    run_nse: bool,
    run_comm: bool,
    enforce_age_guard: bool,
    upstox_token: str | None = None
) -> tuple[list[dict], str]:
    """Scans and returns ALL valid 1H BUY & SELL crossover signals."""
    use_upstox = bool(upstox_token)
    data_source = "Upstox API V3" if use_upstox else "Yahoo Finance"
    results = []

    if use_upstox:
        nse_eq_map, mcx_fut_map, _ = load_upstox_instrument_maps()

        def _worker_1h(sym: str, ikey: str, atype: str):
            df_30 = upstox_fetch_combined_candles(ikey, "minutes", 30, 65, upstox_token)
            if df_30 is None or df_30.empty:
                return None
            return evaluate_1h_crossover(sym, df_30, asset_type=atype, enforce_age_guard=enforce_age_guard)

        tasks = []
        if run_comm:
            for name, ikey in mcx_fut_map.items():
                tasks.append((name, ikey, "COMMODITY"))
        if run_nse:
            for name, ikey in UPSTOX_INDEX_KEYS.items():
                tasks.append((name, ikey, "INDEX"))
            for sym in fno_symbols:
                if sym in nse_eq_map:
                    tasks.append((sym, nse_eq_map[sym], "STOCK"))

        with ThreadPoolExecutor(max_workers=8) as ex:
            futs = {ex.submit(_worker_1h, s, ik, at): s for s, ik, at in tasks}
            for f in as_completed(futs):
                res = f.result()
                if res:
                    results.append(res)

        return results, data_source

    # Fallback: Yahoo Finance Engine
    if run_comm:
        try:
            comm_df = yf.download(list(COMMODITY_FUTURES.values()), period="60d", interval="15m", group_by="ticker", auto_adjust=False, threads=True, progress=False)
            for name, tk in COMMODITY_FUTURES.items():
                df_one = extract_ticker_df(comm_df, tk)
                if not df_one.empty:
                    res = evaluate_1h_crossover(name, df_one, asset_type="COMMODITY", enforce_age_guard=enforce_age_guard)
                    if res:
                        results.append(res)
        except Exception:
            pass

    if run_nse:
        try:
            idx_df = yf.download(list(MAJOR_INDICES.values()), period="60d", interval="15m", group_by="ticker", auto_adjust=False, threads=True, progress=False)
            for name, tk in MAJOR_INDICES.items():
                df_one = extract_ticker_df(idx_df, tk)
                if not df_one.empty:
                    res = evaluate_1h_crossover(name, df_one, asset_type="INDEX", enforce_age_guard=enforce_age_guard)
                    if res:
                        results.append(res)
        except Exception:
            pass

        for start in range(0, len(fno_symbols), BATCH_SIZE):
            batch = fno_symbols[start : start + BATCH_SIZE]
            tickers = [f"{s}.NS" for s in batch]
            try:
                batch_df = yf.download(tickers=tickers, period="60d", interval="15m", group_by="ticker", auto_adjust=False, threads=True, progress=False)
                for sym in batch:
                    df_sym = extract_ticker_df(batch_df, f"{sym}.NS")
                    if not df_sym.empty:
                        res = evaluate_1h_crossover(sym, df_sym, asset_type="STOCK", enforce_age_guard=enforce_age_guard)
                        if res:
                            results.append(res)
            except Exception:
                pass

    return results, data_source


# ==============================================================================
# 14. TELEGRAM DISPATCHER & CLI RUNNERS
# ==============================================================================
def send_telegram_text(full_message: str):
    print(full_message)
    if not TELEGRAM_BOT_TOKEN or "YOUR_TELEGRAM" in TELEGRAM_BOT_TOKEN:
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    max_len = 3800
    chunks = [full_message[i : i + max_len] for i in range(0, len(full_message), max_len)]
    for part in chunks:
        requests.post(
            url,
            json={"chat_id": TELEGRAM_CHAT_ID, "text": part, "parse_mode": "Markdown"},
            timeout=15
        )
        time.sleep(0.3)


def format_sentiment_line(sent_info: dict, top_sectors: list[str] | None = None) -> str:
    s = sent_info.get("sentiment", "ALL")
    icon = "🟢" if s == "BULLISH" else ("🔴" if s == "BEARISH" else "🌐")
    mode = "Top Bullish Sectors BUY Only" if s == "BULLISH" else ("Top Bearish Sectors SELL Only" if s == "BEARISH" else "All Signals")
    txt = (
        f"{icon} *Market Sentiment:* `{s}` ({mode})\n"
        f"📈 *NIFTY 50:* `{sent_info.get('ltp', 0)}` ({sent_info.get('chg_pct', 0):+.2f}%) | `5m 20 EMA: {sent_info.get('ema20', 0)}`"
    )
    if top_sectors:
        txt += f"\n💰 *Top Money-Flow Sectors:* `{', '.join(top_sectors)}`"
    return txt


def run_5m_scan(fno_symbols: list[str], run_nse: bool, run_comm: bool, enforce_age_guard: bool, upstox_token: str | None):
    now_str = datetime.now(IST).strftime("%d-%b-%Y %I:%M %p IST")
    sent_info = evaluate_nifty_market_sentiment(upstox_token)
    _, _, top_info = compute_sector_money_flow(fno_symbols, upstox_token, top_n=TOP_SECTORS_COUNT) if run_nse else (pd.DataFrame(), pd.DataFrame(), {"top_bullish_sectors": [], "top_bearish_sectors": []})

    all_raw, source = scan_5m_signals_engine(
        fno_symbols, run_nse=run_nse, run_comm=run_comm,
        enforce_age_guard=enforce_age_guard, upstox_token=upstox_token
    )

    if not all_raw:
        print(f"[{now_str}] Sentiment={sent_info['sentiment']} | Source={source} | No 5m signals with RVOL > {MIN_RFACTOR_THRESHOLD}x.")
        return

    # Classify ALL signals: Tag Telegram_Sent ('Yes'/'No') based on Sentiment + Top 3 Money-Flow Sectors
    all_tagged, tg_matched = classify_signals_for_telegram(
        all_raw,
        sentiment_mode=sent_info["sentiment"],
        top_bullish_sectors=top_info.get("top_bullish_sectors", []),
        top_bearish_sectors=top_info.get("top_bearish_sectors", []),
        top_n=TOP_SECTORS_COUNT,
        apply_sector_filter=True
    )

    # ALWAYS save BOTH Bullish & Bearish signals to Journal (with Telegram_Sent='Yes'/'No')
    append_signals_to_local_journal(all_tagged, "5M")
    pd.DataFrame(all_tagged).to_csv("5m_fno_indices_comm_signals.csv", index=False)

    if not tg_matched:
        print(f"[{now_str}] Logged {len(all_tagged)} signal(s) to journal, 0 qualified for Telegram alert.")
        return

    active_top_sec = top_info["top_bullish_sectors"] if sent_info["sentiment"] == "BULLISH" else top_info["top_bearish_sectors"]

    comm_matched  = [m for m in tg_matched if m["Type"] == "COMMODITY"]
    idx_matched   = [m for m in tg_matched if m["Type"] == "INDEX"]
    stock_matched = [m for m in tg_matched if m["Type"] == "STOCK"]

    lines = [
        f"⚡ *MoneyFlow Portal — 5M Live Alert* (`{source}`)",
        f"🕒 {now_str}",
        format_sentiment_line(sent_info, active_top_sec),
        f"🔥 *Filter:* Strict RVOL > `{MIN_RFACTOR_THRESHOLD}x` | Top `{TOP_SECTORS_COUNT}` Sectors",
        "━━━━━━━━━━━━━━━━━━━━"
    ]

    if comm_matched:
        lines.append(f"🛢️ *COMMODITY FUTURES ({len(comm_matched)})*")
        for s in comm_matched:
            icon = "🟢" if s["Side"] == "BUY" else "🔴"
            cur_sym = "₹" if "MCX" in s["Symbol"] else "$"
            rf_txt = f" | RVOL: `{s['R_Factor']}x`" if s["R_Factor"] is not None else ""
            lines.append(
                f"{icon} *{s['Symbol']}* — *{s['Side']}* @ `{cur_sym}{s['LTP']}`{rf_txt}\n"
                f"  SL: `{cur_sym}{s['SL']}` | TP 1: `{cur_sym}{s['TP1']}` | TP 2: `{cur_sym}{s['TP2']}` | ADX: `{s['ADX']}`"
            )
        if idx_matched or stock_matched:
            lines.append("━━━━━━━━━━━━━━━━━━━━")

    if idx_matched:
        lines.append(f"🏛️ *MAJOR INDICES ({len(idx_matched)})*")
        for s in idx_matched:
            icon = "🟢" if s["Side"] == "BUY" else "🔴"
            lines.append(
                f"{icon} *{s['Symbol']}* — *{s['Side']}* @ `{s['LTP']}`\n"
                f"  SL: `{s['SL']}` | TP 1: `{s['TP1']}` | TP 2: `{s['TP2']}` | ADX: `{s['ADX']}`"
            )
        if stock_matched:
            lines.append("━━━━━━━━━━━━━━━━━━━━")

    buys  = sorted([m for m in stock_matched if m["Side"] == "BUY"],  key=lambda x: x["R_Factor"] or 0, reverse=True)
    sells = sorted([m for m in stock_matched if m["Side"] == "SELL"], key=lambda x: x["R_Factor"] or 0, reverse=True)

    if buys:
        lines.append(f"🟢 *TOP SECTOR BULLISH F&O STOCKS ({len(buys)})*")
        for s in buys:
            lines.append(
                f"• *{s['Symbol']}* `[{s['Sector']}]` @ ₹{s['LTP']} | RVOL: `{s['R_Factor']}x`\n"
                f"  SL: `₹{s['SL']}` | TP 1: `₹{s['TP1']}` | TP 2: `₹{s['TP2']}` | ADX: `{s['ADX']}`"
            )
    if sells:
        if buys:
            lines.append("────────────────────")
        lines.append(f"🔴 *TOP SECTOR BEARISH F&O STOCKS ({len(sells)})*")
        for s in sells:
            lines.append(
                f"• *{s['Symbol']}* `[{s['Sector']}]` @ ₹{s['LTP']} | RVOL: `{s['R_Factor']}x`\n"
                f"  SL: `₹{s['SL']}` | TP 1: `₹{s['TP1']}` | TP 2: `₹{s['TP2']}` | ADX: `{s['ADX']}`"
            )

    lines.append("━━━━━━━━━━━━━━━━━━━━\n_MoneyFlow Portal — Created by R.Modak, Chandrakona Town_")
    send_telegram_text("\n".join(lines))


def run_1h_crossover_scan(fno_symbols: list[str], run_nse: bool, run_comm: bool, enforce_age_guard: bool, upstox_token: str | None):
    now_str = datetime.now(IST).strftime("%d-%b-%Y %I:%M %p IST")
    sent_info = evaluate_nifty_market_sentiment(upstox_token)
    all_raw, source = scan_1h_signals_engine(
        fno_symbols, run_nse=run_nse, run_comm=run_comm,
        enforce_age_guard=enforce_age_guard, upstox_token=upstox_token
    )

    if not all_raw:
        if SEND_EMPTY_1H_ALERT:
            send_telegram_text(
                f"📊 *MoneyFlow Portal — 1 Hour Scan* (`{source}`)\n"
                f"🕒 {now_str}\n{format_sentiment_line(sent_info)}\n"
                f"ℹ️ No 1H EMA crossover signals on this candle."
            )
        return

    all_tagged, tg_matched = classify_signals_for_telegram(
        all_raw,
        sentiment_mode=sent_info["sentiment"],
        top_bullish_sectors=[],
        top_bearish_sectors=[],
        top_n=TOP_SECTORS_COUNT,
        apply_sector_filter=False
    )

    # ALWAYS log BOTH BUY & SELL 1H signals to journal
    append_signals_to_local_journal(all_tagged, "1H")
    pd.DataFrame(all_tagged).to_csv("1h_fno_indices_comm_signals.csv", index=False)

    if not tg_matched:
        if SEND_EMPTY_1H_ALERT:
            send_telegram_text(
                f"📊 *MoneyFlow Portal — 1 Hour Scan* (`{source}`)\n"
                f"🕒 {now_str}\n{format_sentiment_line(sent_info)}\n"
                f"ℹ️ {len(all_tagged)} signal(s) saved to journal, 0 aligned with current market sentiment."
            )
        return

    comm_matched  = [m for m in tg_matched if m["Type"] == "COMMODITY"]
    idx_matched   = [m for m in tg_matched if m["Type"] == "INDEX"]
    stock_matched = [m for m in tg_matched if m["Type"] == "STOCK"]

    lines = [
        f"🚀 *MoneyFlow Portal — 1 Hour Scan* (`{source}`)",
        f"🕒 {now_str}",
        format_sentiment_line(sent_info),
        f"📌 Rule: 60m 30 EMA × 30m 200 EMA Crossover (Body ≥ 50%)",
        "━━━━━━━━━━━━━━━━━━━━"
    ]

    if comm_matched:
        lines.append(f"🛢️ *COMMODITY FUTURES ({len(comm_matched)})*")
        for s in comm_matched:
            icon = "🟢" if s["Side"] == "BUY" else "🔴"
            arrow = "↑" if s["Side"] == "BUY" else "↓"
            cur_sym = "₹" if "MCX" in s["Symbol"] else "$"
            lines.append(
                f"{icon} *{s['Symbol']}* — *{s['Side']} CROSS {arrow}* @ `{cur_sym}{s['LTP']}`\n"
                f"  • 60m 30 EMA: `{s['EMA30_60m']}` | 30m 200 EMA: `{s['EMA200_30m']}` | ADX: `{s['ADX']}`\n"
                f"  • SL: `{cur_sym}{s['SL']}` | TP 1: `{cur_sym}{s['TP1']}` | TP 2: `{cur_sym}{s['TP2']}`"
            )
        if idx_matched or stock_matched:
            lines.append("━━━━━━━━━━━━━━━━━━━━")

    if idx_matched:
        lines.append(f"🏛️ *MAJOR INDICES ({len(idx_matched)})*")
        for s in idx_matched:
            icon = "🟢" if s["Side"] == "BUY" else "🔴"
            arrow = "↑" if s["Side"] == "BUY" else "↓"
            lines.append(
                f"{icon} *{s['Symbol']}* — *{s['Side']} CROSS {arrow}* @ `{s['LTP']}`\n"
                f"  • 60m 30 EMA: `{s['EMA30_60m']}` | 30m 200 EMA: `{s['EMA200_30m']}` | ADX: `{s['ADX']}`\n"
                f"  • SL: `{s['SL']}` | TP 1: `{s['TP1']}` | TP 2: `{s['TP2']}`"
            )
        if stock_matched:
            lines.append("━━━━━━━━━━━━━━━━━━━━")

    buys_1h  = sorted([m for m in stock_matched if m["Side"] == "BUY"],  key=lambda x: x["Symbol"])
    sells_1h = sorted([m for m in stock_matched if m["Side"] == "SELL"], key=lambda x: x["Symbol"])

    if buys_1h:
        lines.append(f"🟢 *F&O STOCKS 1H BUY CROSSOVER ({len(buys_1h)})*")
        for s in buys_1h:
            lines.append(
                f"• *{s['Symbol']}* `[{s['Sector']}]` @ ₹{s['LTP']}\n"
                f"  60m 30 EMA: `{s['EMA30_60m']}` | 30m 200 EMA: `{s['EMA200_30m']}` | ADX: `{s['ADX']}`\n"
                f"  SL: `₹{s['SL']}` | TP 1: `₹{s['TP1']}` | TP 2: `₹{s['TP2']}`"
            )
    if sells_1h:
        if buys_1h:
            lines.append("────────────────────")
        lines.append(f"🔴 *F&O STOCKS 1H SELL CROSSOVER ({len(sells_1h)})*")
        for s in sells_1h:
            lines.append(
                f"• *{s['Symbol']}* `[{s['Sector']}]` @ ₹{s['LTP']}\n"
                f"  60m 30 EMA: `{s['EMA30_60m']}` | 30m 200 EMA: `{s['EMA200_30m']}` | ADX: `{s['ADX']}`\n"
                f"  SL: `₹{s['SL']}` | TP 1: `₹{s['TP1']}` | TP 2: `₹{s['TP2']}`"
            )

    lines.append("━━━━━━━━━━━━━━━━━━━━\n_MoneyFlow Portal — Created by R.Modak, Chandrakona Town_")
    send_telegram_text("\n".join(lines))


# ==============================================================================
# 15. CLI ENTRY POINT
# ==============================================================================
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="MoneyFlow Portal Auto Scanner")
    parser.add_argument("--mode", choices=["5m", "1h", "both"], default="both")
    parser.add_argument("--market", choices=["all", "nse", "comm"], default="all")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    now_ist = datetime.now(IST)
    run_nse  = (args.market in ("all", "nse"))  and (args.force or is_nse_market_open(now_ist))
    run_comm = (args.market in ("all", "comm")) and (args.force or is_mcx_market_open(now_ist))
    enforce_age_guard = not args.force

    if not run_nse and not run_comm:
        print(f"[{now_ist.strftime('%H:%M IST')}] Markets are closed. Skipping scan.")
    else:
        upstox_token, _ = load_active_upstox_token(TELEGRAM_BOT_TOKEN)
        if upstox_token:
            ok, msg = validate_upstox_token(upstox_token)
            if not ok:
                print(f"Upstox token invalid ({msg}). Falling back to Yahoo Finance.")
                upstox_token = None

        fno_universe = get_only_fno_symbols() if run_nse else []
        if args.mode in ("5m", "both"):
            run_5m_scan(fno_universe, run_nse=run_nse, run_comm=run_comm, enforce_age_guard=enforce_age_guard, upstox_token=upstox_token)
        if args.mode in ("1h", "both"):
            run_1h_crossover_scan(fno_universe, run_nse=run_nse, run_comm=run_comm, enforce_age_guard=enforce_age_guard, upstox_token=upstox_token)
