# ==============================================================================
# Focused Auto Scanner: 4 Major Indices + All NSE F&O Stocks + 4 Commodities
#   1) 5 Minute Live Alert : Rising R Factor (>= 1.5x) + BUY/SELL + 5m Age Guard
#   2) 1 Hour Scan         : 60m 30 EMA / 30m 200 EMA BUY & SELL (Body >= 50%)
#   3) Real-Time Trigger   : cron-job.org -> GitHub repository_dispatch
# Created by R.Modak, Chandrakona Town
# ==============================================================================

import os
import io
import time
import argparse
from datetime import datetime, timezone, timedelta

import requests
import numpy as np
import pandas as pd
import yfinance as yf

# ==============================================================================
# 1. USER CONFIGURATION (TELEGRAM, ASSETS, FILTER #5 & CANDLE AGE GUARD)
# ==============================================================================
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "YOUR_TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID   = os.getenv("TELEGRAM_CHAT_ID", "YOUR_TELEGRAM_CHAT_ID")

BATCH_SIZE          = 40
SEND_EMPTY_5M_ALERT = False  # False = No spam every 5 min when 0 signals
SEND_EMPTY_1H_ALERT = True   # True  = Send hourly status summary even if 0 crossovers

# Candle Age Guard (Stale Signal Blocker)
MAX_SIGNAL_AGE_MINUTES = 5.0  # Blocks any BUY/SELL signal older than 5 minutes after candle close

# Strictly 4 Major Indian Indices
MAJOR_INDICES = {
    "NIFTY 50":     "^NSEI",
    "BANK NIFTY":   "^NSEBANK",
    "FIN NIFTY":    "NIFTY_FIN_SERVICE.NS",
    "MIDCAP NIFTY": "NIFTY_MID_SELECT.NS"
}

# Strictly 4 Commodity Futures (Gold, Silver, Crude Oil, Natural Gas)
COMMODITY_FUTURES = {
    "GOLD FUTURE (COMEX)":        "GC=F",
    "SILVER FUTURE (COMEX)":      "SI=F",
    "CRUDE OIL FUTURE (NYMEX)":   "CL=F",
    "NATURAL GAS FUTURE (NYMEX)": "NG=F"
}

# Filter #5: Stricter 5-Minute R Factor & 1-Hour Crossover Candle Strength
RFACTOR_MA_LEN         = 20     # Baseline average volume bars (20 x 5m)
MIN_RFACTOR_THRESHOLD  = 1.50   # Upgraded from 1.20x -> 1.50x minimum R Factor
REQUIRE_RFACTOR_RISING = True   # Current 5m R Factor must be strictly higher than previous 5m bar
MIN_1H_BODY_RATIO      = 0.50   # Mandatory >= 50% solid candle body on 1H crossover candle

# 1-Hour EMA Crossover Settings (Both BUY & SELL)
EMA_FAST_60M_LEN       = 30
EMA_SLOW_30M_LEN       = 200
CROSS_LOOKBACK_1H      = 1      # 1 = Exact latest 1H candle crossover/crossunder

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

# Fallback NSE F&O Stocks ONLY (Used only if live NSE F&O CSV fetch fails)
FALLBACK_FNO_STOCKS = [
    "360ONE", "AARTIIND", "ABB", "ABCAPITAL", "ABFRL", "ACC", "ADANIENSOL", "ADANIENT",
    "ADANIGREEN", "ADANIPORTS", "ALKEM", "AMBER", "AMBUJACEM", "ANGELONE", "APLAPOLLO",
    "APOLLOHOSP", "ASHOKLEY", "ASIANPAINT", "ASTRAL", "ATGL", "AUBANK", "AUROPHARMA",
    "AXISBANK", "BAJAJ-AUTO", "BAJAJFINSV", "BAJFINANCE", "BALKRISIND", "BANDHANBNK",
    "BANKBARODA", "BANKINDIA", "BDL", "BEL", "BHARATFORG", "BHARTIARTL", "BHEL", "BIOCON",
    "BLUESTARCO", "BOSCHLTD", "BPCL", "BRITANNIA", "BSE", "BSOFT", "CAMS", "CANBK",
    "CDSL", "CESC", "CGPOWER", "CHAMBLFERT", "CHOLAFIN", "CIPLA", "COALINDIA", "COFORGE",
    "COLPAL", "CONCOR", "CROMPTON", "CUMMINSIND", "CYIENT", "DABUR", "DALBHARAT",
    "DEEPAKNTR", "DELHIVERY", "DIVISLAB", "DIXON", "DLF", "DMART", "DRREDDY", "EICHERMOT",
    "ESCORTS", "EXIDEIND", "FEDERALBNK", "FORTIS", "GAIL", "GLENMARK", "GMRAIRPORT",
    "GODREJCP", "GODREJPROP", "GRANULES", "GRASIM", "HAL", "HAVELLS", "HCLTECH", "HDFCAMC",
    "HDFCBANK", "HDFCLIFE", "HEROMOTOCO", "HFCL", "HINDALCO", "HINDCOPPER", "HINDPETRO",
    "HINDUNILVR", "HINDZINC", "HUDCO", "ICICIBANK", "ICICIGI", "ICICIPRULI", "IDEA",
    "IDFCFIRSTB", "IEX", "IGL", "IIFL", "INDHOTEL", "INDIANB", "INDIGO", "INDUSINDBK",
    "INDUSTOWER", "INFY", "INOXWIND", "IOC", "IRB", "IRCTC", "IREDA", "IRFC", "ITC",
    "JINDALSTEL", "JIOFIN", "JSL", "JSWENERGY", "JSWSTEEL", "JUBLFOOD", "KALYANKJIL",
    "KAYNES", "KEI", "KFINTECH", "KOTAKBANK", "KPITTECH", "LAURUSLABS", "LICHSGFIN",
    "LICI", "LODHA", "LT", "LTF", "LTIM", "LUPIN", "M&M", "M&MFIN", "MANAPPURAM",
    "MANKIND", "MARICO", "MARUTI", "MAXHEALTH", "MAZDOCK", "MCX", "MFSL", "MGL",
    "MOTHERSON", "MPHASIS", "MUTHOOTFIN", "NATIONALUM", "NAUKRI", "NBCC", "NCC",
    "NESTLEIND", "NHPC", "NMDC", "NTPC", "NYKAA", "OBEROIRLTY", "OFSS", "OIL", "ONGC",
    "PAGEIND", "PATANJALI", "PAYTM", "PEL", "PERSISTENT", "PETRONET", "PFC", "PGEL",
    "PHOENIXLTD", "PIDILITIND", "PIIND", "PNB", "PNBHOUSING", "POLICYBZR", "POLYCAB",
    "POONAWALLA", "POWERGRID", "PPLPHARMA", "PRESTIGE", "RBLBANK", "RECLTD", "RELIANCE",
    "RVNL", "SAIL", "SBICARD", "SBILIFE", "SBIN", "SHREECEM", "SHRIRAMFIN", "SIEMENS",
    "SJVN", "SOLARINDS", "SONACOMS", "SRF", "SUNPHARMA", "SUPREMEIND", "SUZLON",
    "SYNGENE", "TATACHEM", "TATACOMM", "TATACONSUM", "TATAELXSI", "TATAMOTORS",
    "TATAPOWER", "TATASTEEL", "TATATECH", "TCS", "TECHM", "TIINDIA", "TITAGARH", "TITAN",
    "TORNTPHARM", "TORNTPOWER", "TRENT", "TVSMOTOR", "ULTRACEMCO", "UNIONBANK",
    "UNITDSPR", "UNOMINDA", "UPL", "VBL", "VEDL", "VOLTAS", "WIPRO", "YESBANK",
    "ZOMATO", "ZYDUSLIFE"
]


# ==============================================================================
# 2. FETCH ONLY LIVE NSE F&O STOCKS AUTOMATICALLY
# ==============================================================================
def get_only_fno_symbols() -> list[str]:
    """Fetches exclusively active NSE F&O stock symbols from official NSE F&O lot CSV."""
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
# 3. MARKET SESSION, CANDLE AGE GUARD & TIMEFRAME UTILITIES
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
    """Candle Age Guard: Returns True ONLY if the confirmed candle closed within max_age_min."""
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
# 4. CORE TECHNICAL INDICATOR HELPERS (PINE SCRIPT V6 EXACT MATH)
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


# ==============================================================================
# 5. MODE A: 5-MINUTE SCANNER (4 INDICES + F&O STOCKS + 4 COMMODITIES)
# ==============================================================================
def evaluate_5m_v14(symbol: str, df_5m_raw: pd.DataFrame, asset_type: str = "STOCK", enforce_age_guard: bool = True) -> dict | None:
    """asset_type: 'INDEX', 'STOCK', or 'COMMODITY'"""
    try:
        is_nse   = asset_type in ("INDEX", "STOCK")
        is_index = asset_type == "INDEX"

        df_5m = drop_unclosed_bar(normalize_ist(df_5m_raw, restrict_nse_hours=is_nse), 5)
        if len(df_5m) < 120:
            return None

        # Candle Age Guard: Block signals older than 5 minutes after 5m candle close
        if enforce_age_guard and not is_candle_fresh(df_5m.index[-1], 5, MAX_SIGNAL_AGE_MINUTES):
            return None

        vol = df_5m["Volume"].fillna(0.0)
        has_live_volume = bool(vol.tail(25).sum() > 0)

        # Filter #5 (Part A): Stricter Rising R Factor >= 1.50x
        rfactor_now = None
        if not is_index:
            if has_live_volume:
                vol_ma_rf    = vol.rolling(RFACTOR_MA_LEN).mean().replace(0, np.nan)
                rf_series    = vol / vol_ma_rf
                rfactor_now  = float(rf_series.iloc[-1])
                rfactor_prev = float(rf_series.iloc[-2])
                if np.isnan(rfactor_now) or np.isnan(rfactor_prev):
                    return None
                if rfactor_now < MIN_RFACTOR_THRESHOLD:
                    return None
                if REQUIRE_RFACTOR_RISING and not (rfactor_now > rfactor_prev):
                    return None
            elif asset_type == "STOCK":
                return None

        # Align 30m 200 EMA (Non-Repainting HTF Filter)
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

        # Core Indicators on 5m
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
                if m_buy and master_state == 1 and prev_state != 1:
                    risk = TSL_ATR_MULT * atr_i
                    signal_out = {
                        "Type": asset_type,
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
# 6. MODE B: 1-HOUR SCANNER (BUY & SELL EMA CROSSOVER + BODY >= 50% + AGE GUARD)
# ==============================================================================
def evaluate_1h_crossover(symbol: str, df_15m_raw: pd.DataFrame, asset_type: str = "STOCK", enforce_age_guard: bool = True) -> dict | None:
    try:
        is_nse   = asset_type in ("INDEX", "STOCK")
        is_index = asset_type == "INDEX"

        df_15m = normalize_ist(df_15m_raw, restrict_nse_hours=is_nse)
        df_30m = drop_unclosed_bar(resample_ohlcv(df_15m, "30min", is_nse=is_nse), 30)
        df_1h  = drop_unclosed_bar(resample_ohlcv(df_15m, "60min", is_nse=is_nse), 60)

        if len(df_30m) < EMA_SLOW_30M_LEN + 5 or len(df_1h) < 50:
            return None

        # Candle Age Guard: Block signals older than 5 minutes after 1H candle close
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

        # Check BOTH Bullish Crossover (BUY) and Bearish Crossunder (SELL)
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

        # Full Filter Engine on 1H Candles (Both Long & Short)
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

        # Filter #5 (Part B): 1H Crossover Candle Strength (Body Ratio >= 50%)
        strong_body_1h = float(body_rat.iloc[idx]) >= MIN_1H_BODY_RATIO

        # Evaluate BUY Crossover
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

        # Evaluate SELL Crossunder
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
# 7. TELEGRAM DISPATCHER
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


# ==============================================================================
# 8. BATCH SCAN RUNNERS (4 INDICES + 4 COMMODITIES + ONLY NSE F&O STOCKS)
# ==============================================================================
def run_5m_scan(fno_symbols: list[str], run_nse: bool, run_comm: bool, enforce_age_guard: bool):
    now_str = datetime.now(IST).strftime("%d-%b-%Y %I:%M %p IST")
    idx_matched, comm_matched, stock_matched = [], [], []

    # 1. Commodities (Gold, Silver, Crude Oil, Natural Gas)
    if run_comm:
        try:
            comm_df = yf.download(
                tickers=list(COMMODITY_FUTURES.values()), period="30d", interval="5m",
                group_by="ticker", auto_adjust=False, threads=True, progress=False
            )
            for name, tk in COMMODITY_FUTURES.items():
                df_one = extract_ticker_df(comm_df, tk)
                if not df_one.empty:
                    res = evaluate_5m_v14(name, df_one, asset_type="COMMODITY", enforce_age_guard=enforce_age_guard)
                    if res:
                        comm_matched.append(res)
        except Exception as exc:
            print(f"Commodity 5m error: {exc}")

    # 2. 4 Major Indices + Only NSE F&O Stocks
    if run_nse:
        try:
            idx_df = yf.download(
                tickers=list(MAJOR_INDICES.values()), period="30d", interval="5m",
                group_by="ticker", auto_adjust=False, threads=True, progress=False
            )
            for name, tk in MAJOR_INDICES.items():
                df_one = extract_ticker_df(idx_df, tk)
                if not df_one.empty:
                    res = evaluate_5m_v14(name, df_one, asset_type="INDEX", enforce_age_guard=enforce_age_guard)
                    if res:
                        idx_matched.append(res)
        except Exception as exc:
            print(f"Indices 5m error: {exc}")

        for start in range(0, len(fno_symbols), BATCH_SIZE):
            batch = fno_symbols[start : start + BATCH_SIZE]
            tickers = [f"{s}.NS" for s in batch]
            try:
                batch_df = yf.download(
                    tickers=tickers, period="30d", interval="5m",
                    group_by="ticker", auto_adjust=False, threads=True, progress=False
                )
                for sym in batch:
                    df_sym = extract_ticker_df(batch_df, f"{sym}.NS")
                    if not df_sym.empty:
                        res = evaluate_5m_v14(sym, df_sym, asset_type="STOCK", enforce_age_guard=enforce_age_guard)
                        if res:
                            stock_matched.append(res)
            except Exception as exc:
                print(f"F&O 5m batch error ({batch[0]}..): {exc}")

    all_matched = comm_matched + idx_matched + stock_matched
    if not all_matched:
        if SEND_EMPTY_5M_ALERT:
            scope = "Indices + F&O + Commodities" if (run_nse and run_comm) else "Commodities"
            send_telegram_text(f"⏱️ *5 Minute Live Alert* ({scope})\n🕒 {now_str}\nℹ️ No fresh 5m BUY/SELL signals.")
        else:
            print(f"[{now_str}] No fresh 5m BUY/SELL signals found.")
        return

    pd.DataFrame(all_matched).to_csv("5m_fno_indices_comm_signals.csv", index=False)

    lines = [
        f"⚡ *5 Minute Live Alert*",
        f"🕒 {now_str}",
        "━━━━━━━━━━━━━━━━━━━━"
    ]

    if comm_matched:
        lines.append(f"🛢️ *COMMODITY FUTURES ({len(comm_matched)})*")
        for s in comm_matched:
            icon = "🟢" if s["Side"] == "BUY" else "🔴"
            rf_txt = f" | R Factor: `{s['R_Factor']} ↑`" if s["R_Factor"] is not None else ""
            lines.append(
                f"{icon} *{s['Symbol']}* — *{s['Side']}* @ `${s['LTP']}`{rf_txt}\n"
                f"  SL: `${s['SL']}` | TP 1: `${s['TP1']}` | TP 2: `${s['TP2']}` | ADX: `{s['ADX']}`"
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

    buys  = sorted([m for m in stock_matched if m["Side"] == "BUY"],  key=lambda x: x["R_Factor"], reverse=True)
    sells = sorted([m for m in stock_matched if m["Side"] == "SELL"], key=lambda x: x["R_Factor"], reverse=True)

    if buys:
        lines.append(f"🟢 *F&O STOCKS BUY + RISING R FACTOR ({len(buys)})*")
        for s in buys:
            lines.append(
                f"• *{s['Symbol']}* @ ₹{s['LTP']} | R Factor: `{s['R_Factor']} ↑`\n"
                f"  SL: `₹{s['SL']}` | TP 1: `₹{s['TP1']}` | TP 2: `₹{s['TP2']}` | ADX: `{s['ADX']}`"
            )
    if sells:
        if buys:
            lines.append("────────────────────")
        lines.append(f"🔴 *F&O STOCKS SELL + RISING R FACTOR ({len(sells)})*")
        for s in sells:
            lines.append(
                f"• *{s['Symbol']}* @ ₹{s['LTP']} | R Factor: `{s['R_Factor']} ↑`\n"
                f"  SL: `₹{s['SL']}` | TP 1: `₹{s['TP1']}` | TP 2: `₹{s['TP2']}` | ADX: `{s['ADX']}`"
            )

    lines.append("━━━━━━━━━━━━━━━━━━━━\n_Created by R.Modak, Chandrakona Town_")
    send_telegram_text("\n".join(lines))


def run_1h_crossover_scan(fno_symbols: list[str], run_nse: bool, run_comm: bool, enforce_age_guard: bool):
    now_str = datetime.now(IST).strftime("%d-%b-%Y %I:%M %p IST")
    idx_matched, comm_matched, stock_matched = [], [], []

    # 1. Commodities (Gold, Silver, Crude Oil, Natural Gas)
    if run_comm:
        try:
            comm_df = yf.download(
                tickers=list(COMMODITY_FUTURES.values()), period="60d", interval="15m",
                group_by="ticker", auto_adjust=False, threads=True, progress=False
            )
            for name, tk in COMMODITY_FUTURES.items():
                df_one = extract_ticker_df(comm_df, tk)
                if not df_one.empty:
                    res = evaluate_1h_crossover(name, df_one, asset_type="COMMODITY", enforce_age_guard=enforce_age_guard)
                    if res:
                        comm_matched.append(res)
        except Exception as exc:
            print(f"Commodity 1H error: {exc}")

    # 2. 4 Major Indices + Only NSE F&O Stocks
    if run_nse:
        try:
            idx_df = yf.download(
                tickers=list(MAJOR_INDICES.values()), period="60d", interval="15m",
                group_by="ticker", auto_adjust=False, threads=True, progress=False
            )
            for name, tk in MAJOR_INDICES.items():
                df_one = extract_ticker_df(idx_df, tk)
                if not df_one.empty:
                    res = evaluate_1h_crossover(name, df_one, asset_type="INDEX", enforce_age_guard=enforce_age_guard)
                    if res:
                        idx_matched.append(res)
        except Exception as exc:
            print(f"Indices 1H error: {exc}")

        for start in range(0, len(fno_symbols), BATCH_SIZE):
            batch = fno_symbols[start : start + BATCH_SIZE]
            tickers = [f"{s}.NS" for s in batch]
            try:
                batch_df = yf.download(
                    tickers=tickers, period="60d", interval="15m",
                    group_by="ticker", auto_adjust=False, threads=True, progress=False
                )
                for sym in batch:
                    df_sym = extract_ticker_df(batch_df, f"{sym}.NS")
                    if not df_sym.empty:
                        res = evaluate_1h_crossover(sym, df_sym, asset_type="STOCK", enforce_age_guard=enforce_age_guard)
                        if res:
                            stock_matched.append(res)
            except Exception as exc:
                print(f"F&O 1H batch error ({batch[0]}..): {exc}")

    all_matched = comm_matched + idx_matched + stock_matched
    if not all_matched:
        if SEND_EMPTY_1H_ALERT:
            scope = f"4 Indices + {len(fno_symbols)} F&O + 4 Commodities" if (run_nse and run_comm) else ("4 Commodities" if run_comm else f"4 Indices + {len(fno_symbols)} F&O")
            send_telegram_text(
                f"📊 *1 Hour Scan* ({scope})\n"
                f"🕒 {now_str}\n"
                f"ℹ️ No fresh 1H BUY or SELL EMA crossover signals on this candle."
            )
        return

    pd.DataFrame(all_matched).to_csv("1h_fno_indices_comm_signals.csv", index=False)

    lines = [
        f"🚀 *1 Hour Scan*",
        f"🕒 {now_str}",
        f"📌 Rule: 60m 30 EMA × 30m 200 EMA Crossover (Body ≥ 50%)",
        "━━━━━━━━━━━━━━━━━━━━"
    ]

    if comm_matched:
        lines.append(f"🛢️ *COMMODITY FUTURES ({len(comm_matched)})*")
        for s in comm_matched:
            icon = "🟢" if s["Side"] == "BUY" else "🔴"
            arrow = "↑" if s["Side"] == "BUY" else "↓"
            lines.append(
                f"{icon} *{s['Symbol']}* — *{s['Side']} CROSS {arrow}* @ `${s['LTP']}`\n"
                f"  • 60m 30 EMA: `{s['EMA30_60m']}` | 30m 200 EMA: `{s['EMA200_30m']}` | ADX: `{s['ADX']}`\n"
                f"  • SL: `${s['SL']}` | TP 1: `${s['TP1']}` | TP 2: `${s['TP2']}`"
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
                f"• *{s['Symbol']}* @ ₹{s['LTP']}\n"
                f"  60m 30 EMA: `{s['EMA30_60m']}` | 30m 200 EMA: `{s['EMA200_30m']}` | ADX: `{s['ADX']}`\n"
                f"  SL: `₹{s['SL']}` | TP 1: `₹{s['TP1']}` | TP 2: `₹{s['TP2']}`"
            )
    if sells_1h:
        if buys_1h:
            lines.append("────────────────────")
        lines.append(f"🔴 *F&O STOCKS 1H SELL CROSSOVER ({len(sells_1h)})*")
        for s in sells_1h:
            lines.append(
                f"• *{s['Symbol']}* @ ₹{s['LTP']}\n"
                f"  60m 30 EMA: `{s['EMA30_60m']}` | 30m 200 EMA: `{s['EMA200_30m']}` | ADX: `{s['ADX']}`\n"
                f"  SL: `₹{s['SL']}` | TP 1: `₹{s['TP1']}` | TP 2: `₹{s['TP2']}`"
            )

    lines.append("━━━━━━━━━━━━━━━━━━━━\n_Created by R.Modak, Chandrakona Town_")
    send_telegram_text("\n".join(lines))


# ==============================================================================
# 9. CLI ENTRY POINT
# ==============================================================================
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="5 Minute Live Alert & 1 Hour Scan Auto Scanner")
    parser.add_argument("--mode", choices=["5m", "1h", "both"], default="both")
    parser.add_argument("--market", choices=["all", "nse", "comm"], default="all", help="Market scope override")
    parser.add_argument("--force", action="store_true", help="Bypass session & candle age guard (for manual tests)")
    args = parser.parse_args()

    now_ist = datetime.now(IST)
    run_nse  = (args.market in ("all", "nse"))  and (args.force or is_nse_market_open(now_ist))
    run_comm = (args.market in ("all", "comm")) and (args.force or is_mcx_market_open(now_ist))
    enforce_age_guard = not args.force

    if not run_nse and not run_comm:
        print(f"[{now_ist.strftime('%H:%M IST')}] Markets are closed. Skipping scan.")
    else:
        fno_universe = get_only_fno_symbols() if run_nse else []
        if args.mode in ("5m", "both"):
            run_5m_scan(fno_universe, run_nse=run_nse, run_comm=run_comm, enforce_age_guard=enforce_age_guard)
        if args.mode in ("1h", "both"):
            run_1h_crossover_scan(fno_universe, run_nse=run_nse, run_comm=run_comm, enforce_age_guard=enforce_age_guard)
