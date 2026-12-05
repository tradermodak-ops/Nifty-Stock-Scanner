# ==============================================================================
# Sri Krishna AI Renko + Early Bird Confluence V14 - Nifty 200 1H Auto Scanner
# Created by R.Modak, Chandrakona Town | Phone: 9732959990 | trade.rmodak@gmail.com
# ==============================================================================

import os
import time
import io
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests
import numpy as np
import pandas as pd
import yfinance as yf

# ==============================================================================
# 1. USER CONFIGURATION (TELEGRAM & V14 PARAMETERS)
# ==============================================================================
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "YOUR_TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID   = os.getenv("TELEGRAM_CHAT_ID", "YOUR_TELEGRAM_CHAT_ID")

# Schedule Mode:
# True  = Runs automatically in a continuous loop every 1 hour during NSE market hours
# False = Runs a single scan immediately (Ideal for GitHub Actions / Cron / Task Scheduler)
CONTINUOUS_LOOP_MODE = False
MAX_WORKERS          = 12   # Parallel threads (scans all 200 stocks in ~10-15 seconds)
CROSS_LOOKBACK_BARS  = 1    # 1 = Exact latest 1H candle crossover; 2 = Within last 2 1H bars

# V14 Custom Settings (Exact Match with Your TradingView Setup)
ATR_PERIOD       = 5
SUPERTREND_MULT  = 3.5
RENKO_ATR_MULT   = 10.0
RENKO_SENS       = 1.0
EMA_SIG_PERIOD   = 5
EMA_FAST_60M_LEN = 30
EMA_SLOW_30M_LEN = 200
ADX_THRESHOLD    = 20.0
PIVOT_BARS       = 10
SR_ZONE_WIDTH    = 0.5
SR_BUFFER_MULT   = 0.5
MIN_BODY_RATIO   = 0.35
EXH_MULTIPLIER   = 2.2
VOL_MA_LEN       = 15
OBV_SMA_LEN      = 10
TSL_ATR_MULT     = 1.5
TP1_RR           = 2.0
TP2_RR           = 4.0

IST = timezone(timedelta(hours=5, minutes=30))

# Fallback Nifty 200 List (Used automatically if live NSE CSV fetch is blocked)
FALLBACK_NIFTY_200 = [
    "ABB", "ABCAPITAL", "ABFRL", "ACC", "ADANIENSOL", "ADANIENT", "ADANIGREEN", "ADANIPORTS",
    "ADANIPOWER", "ATGL", "AWL", "ALKEM", "AMBUJACEM", "APOLLOHOSP", "APOLLOTYRE", "ASHOKLEY",
    "ASIANPAINT", "ASTRAL", "AUROPHARMA", "DMART", "AXISBANK", "BAJAJ-AUTO", "BAJFINANCE",
    "BAJAJFINSV", "BAJAJHLDNG", "BALKRISIND", "BANDHANBNK", "BANKBARODA", "BANKINDIA", "MAHABANK",
    "BDL", "BEL", "BHARATFORG", "BHARTIARTL", "BHARTIHEXA", "BHEL", "BIOCON", "BOSCHLTD",
    "BPCL", "BRITANNIA", "BSE", "CANBK", "CGPOWER", "CHOLAFIN", "CIPLA", "COALINDIA", "COCHINSHIP",
    "COFORGE", "COLPAL", "CONCOR", "CUMMINSIND", "DABUR", "DALBHARAT", "DEEPAKNTR", "DELHIVERY",
    "DIVISLAB", "DIXON", "DLF", "DRREDDY", "EICHERMOT", "ESCORTS", "EXIDEIND", "FACT",
    "FEDERALBNK", "FORTIS", "GAIL", "GLAND", "GMRAIRPORT", "GODREJCP", "GODREJPROP", "GRASIM",
    "GUJGASLTD", "HAL", "HAVELLS", "HCLTECH", "HDFCAMC", "HDFCBANK", "HDFCLIFE", "HEROMOTOCO",
    "HINDALCO", "HINDCOPPER", "HINDPETRO", "HINDUNILVR", "HINDZINC", "HUDCO", "ICICIBANK",
    "ICICIGI", "ICICIPRULI", "IDBI", "IDEA", "IDFCFIRSTB", "IGL", "INDHOTEL", "INDIANB",
    "INDIGO", "INDUSINDBK", "INDUSTOWER", "INFY", "IOB", "IOC", "IPCALAB", "IRB", "IRCTC",
    "IRFC", "ITC", "JINDALSTEL", "JIOFIN", "JSWENERGY", "JSWINFRA", "JSWSTEEL", "JUBLFOOD",
    "KALYANKJIL", "KEI", "KOTAKBANK", "KPITTECH", "LICHSGFIN", "LICI", "LODHA", "LT", "LTF",
    "LTIM", "LTTS", "LUPIN", "M&M", "M&MFIN", "MANKIND", "MARICO", "MARUTI", "MAXHEALTH",
    "MAZDOCK", "MFSL", "MOTHERSON", "MPHASIS", "MRF", "MRPL", "MUTHOOTFIN", "NATIONALUM",
    "NAUKRI", "NESTLEIND", "NHPC", "NLCINDIA", "NMDC", "NTPC", "NYKAA", "OBEROIRLTY", "OFSS",
    "OIL", "ONGC", "PAGEIND", "PATANJALI", "PAYTM", "PERSISTENT", "PETRONET", "PFC", "PHOENIXLTD",
    "PIDILITIND", "PIIND", "PNB", "POLICYBZR", "POLYCAB", "POONAWALLA", "POWERGRID", "PRESTIGE",
    "RECLTD", "RELIANCE", "RVNL", "SAIL", "SBICARD", "SBILIFE", "SBIN", "SCHAEFFLER",
    "SHREECEM", "SHRIRAMFIN", "SIEMENS", "SJVN", "SOLARINDS", "SONACOMS", "SRF", "SUNPHARMA",
    "SUNDARMFIN", "SUPREMEIND", "SUZLON", "SYNGENE", "TATACHEM", "TATACOMM", "TATACONSUM",
    "TATAELXSI", "TATAMOTORS", "TATAPOWER", "TATASTEEL", "TATATECH", "TCS", "TECHM", "TIINDIA",
    "TITAN", "TORNTPHARM", "TORNTPOWER", "TRENT", "TVSMOTOR", "ULTRACEMCO", "UNIONBANK",
    "UNITDSPR", "UPL", "VBL", "VEDL", "VOLTAS", "WIPRO", "YESBANK", "ZOMATO", "ZYDUSLIFE"
]


# ==============================================================================
# 2. FETCH LIVE NIFTY 200 CONSTITUENTS AUTOMATICALLY
# ==============================================================================
def get_nifty200_symbols() -> list[str]:
    """Automatically fetches official Nifty 200 stock symbols from NSE Indices."""
    url = "https://www.niftyindices.com/IndexConstituent/ind_nifty200list.csv"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "text/csv,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Referer": "https://www.niftyindices.com/"
    }
    try:
        resp = requests.get(url, headers=headers, timeout=12)
        if resp.status_code == 200 and "Symbol" in resp.text:
            df = pd.read_csv(io.StringIO(resp.text))
            symbols = [str(s).strip().upper() for s in df["Symbol"].dropna().unique() if str(s).strip()]
            if len(symbols) >= 180:
                return symbols
    except Exception:
        pass
    return FALLBACK_NIFTY_200


# ==============================================================================
# 3. TECHNICAL INDICATOR & V14 ENGINE HELPERS
# ==============================================================================
def pine_rma(series: pd.Series, length: int) -> pd.Series:
    """Wilder's Smoothing (exact match to Pine Script ta.rma)."""
    return series.ewm(alpha=1.0 / length, adjust=False).mean()


def pine_ema(series: pd.Series, length: int) -> pd.Series:
    """Exact match to Pine Script ta.ema."""
    return series.ewm(span=length, adjust=False).mean()


def compute_rsi(close: pd.Series, length: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = pine_rma(gain, length)
    avg_loss = pine_rma(loss, length)
    rs = avg_gain / avg_loss.replace(0, np.nan)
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
    """Session-reset intraday VWAP in IST."""
    tp = (df["High"] + df["Low"] + df["Close"]) / 3.0
    pv = tp * df["Volume"]
    dates = df.index.tz_convert(IST).date
    cum_pv = pv.groupby(dates).cumsum()
    cum_vol = df["Volume"].groupby(dates).cumsum().replace(0, np.nan)
    return cum_pv / cum_vol


def resample_nse_timeframe(df_15m: pd.DataFrame, rule: str) -> pd.DataFrame:
    """Resamples 15m data to NSE session-aligned 30m or 60m (09:15 IST start) candles."""
    df_ist = df_15m.copy()
    if df_ist.index.tz is None:
        df_ist.index = df_ist.index.tz_localize("UTC").tz_convert(IST)
    else:
        df_ist.index = df_ist.index.tz_convert(IST)

    # Filter regular NSE trading hours (09:15 to 15:29)
    df_ist = df_ist.between_time("09:15", "15:29")
    ohlcv = df_ist.resample(rule, origin="start_day", offset="15min").agg({
        "Open": "first",
        "High": "max",
        "Low": "min",
        "Close": "last",
        "Volume": "sum"
    }).dropna()
    return ohlcv


# ==============================================================================
# 4. SINGLE-STOCK V14 + 1H EMA CROSSOVER EVALUATOR
# ==============================================================================
def evaluate_stock(symbol: str) -> dict | None:
    ticker = f"{symbol}.NS"
    try:
        # Download 60 days of 15m data (yields ~1,500 30m bars & ~750 1H bars for 200 EMA)
        raw = yf.download(ticker, period="60d", interval="15m", progress=False, auto_adjust=False)
        if raw is None or raw.empty:
            return None

        if isinstance(raw.columns, pd.MultiIndex):
            raw.columns = raw.columns.get_level_values(0)

        df_30m = resample_nse_timeframe(raw, "30min")
        df_1h  = resample_nse_timeframe(raw, "60min")

        if len(df_30m) < EMA_SLOW_30M_LEN + 10 or len(df_1h) < 50:
            return None

        # Compute 30m 200 EMA and 60m 30 EMA
        df_30m["ema200_30m"] = pine_ema(df_30m["Close"], EMA_SLOW_30M_LEN)
        df_1h["ema30_60m"]   = pine_ema(df_1h["Close"], EMA_FAST_60M_LEN)

        # Align confirmed 30m 200 EMA onto 1H bars without future lookahead
        df_1h = pd.merge_asof(
            df_1h.sort_index(),
            df_30m[["ema200_30m"]].sort_index(),
            left_index=True,
            right_index=True,
            direction="backward"
        )

        # True Range & ATR(5) on 1H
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

        # Volume, OBV & Volume Delta
        vol = df_1h["Volume"].fillna(0.0)
        vol_ma15 = vol.rolling(VOL_MA_LEN).mean()
        vol_ma20 = vol.rolling(20).mean()
        obv = (np.sign(df_1h["Close"].diff()).fillna(0.0) * vol).cumsum()
        obv_sma = obv.rolling(OBV_SMA_LEN).mean()

        c_range = (df_1h["High"] - df_1h["Low"]).clip(lower=0.05)
        body_sz = (df_1h["Close"] - df_1h["Open"]).abs()
        body_rat = body_sz / c_range
        upper_wick = df_1h["High"] - np.maximum(df_1h["Open"], df_1h["Close"])
        delta_ratio = (2.0 * (df_1h["Close"] - df_1h["Low"]) - c_range) / c_range
        approx_delta = vol * delta_ratio
        delta_ema = pine_ema(approx_delta, 5)

        # Synthetic Renko + Supertrend State Machine (Bar-by-Bar)
        closes = df_1h["Close"].to_numpy()
        opens  = df_1h["Open"].to_numpy()
        highs  = df_1h["High"].to_numpy()
        atrs   = atr_val.to_numpy()
        n = len(df_1h)

        r_close = closes[0]
        r_open  = opens[0]
        r_dir   = 0
        lower_band = np.nan
        upper_band = np.nan
        trend = 1
        prev_r_close = r_close

        last_res_top = np.nan
        last_res_bot = np.nan

        for i in range(n):
            box = max(0.05, atrs[i] * (RENKO_ATR_MULT / 10.0) * RENKO_SENS) if not np.isnan(atrs[i]) else 0.05
            if closes[i] >= r_close + box:
                nb = int(np.floor((closes[i] - r_close) / box))
                r_open = r_close + (nb - 1) * box
                r_close = r_close + nb * box
                r_dir = 1
            elif closes[i] <= r_close - box:
                nb = int(np.floor((r_close - closes[i]) / box))
                r_open = r_close - (nb - 1) * box
                r_close = r_close - nb * box
                r_dir = -1

            r_med = (r_open + r_close) / 2.0
            b_up = r_med + SUPERTREND_MULT * atrs[i]
            b_lo = r_med - SUPERTREND_MULT * atrs[i]

            if i == 0 or np.isnan(lower_band):
                lower_band = b_lo
                upper_band = b_up
            else:
                lower_band = max(b_lo, lower_band) if prev_r_close > lower_band else b_lo
                upper_band = min(b_up, upper_band) if prev_r_close < upper_band else b_up

            if trend == 1 and r_close < lower_band:
                trend = -1
            elif trend == -1 and r_close > upper_band:
                trend = 1

            prev_r_close = r_close

            # Pivot High S&R Zone (confirmed with PIVOT_BARS lag)
            if i >= PIVOT_BARS * 2:
                piv_idx = i - PIVOT_BARS
                win_highs = highs[piv_idx - PIVOT_BARS : piv_idx + PIVOT_BARS + 1]
                if highs[piv_idx] == np.max(win_highs):
                    last_res_top = highs[piv_idx]
                    last_res_bot = highs[piv_idx] - (atrs[piv_idx] * SR_ZONE_WIDTH)

        # Evaluate Latest Confirmed 1H Candle (index -1)
        idx = -1
        c_now = float(closes[idx])
        h_now = float(highs[idx])
        o_now = float(opens[idx])
        atr_now = float(atrs[idx])
        ema30_now = float(df_1h["ema30_60m"].iloc[idx])
        ema200_now = float(df_1h["ema200_30m"].iloc[idx])

        # 1. Price > 200 EMA (30 Minute)
        cond_price_above_200 = c_now > ema200_now

        # 2. 30 EMA (60 Minute) crosses above 200 EMA (30 Minute) from below
        cond_ema_cross = False
        for k in range(CROSS_LOOKBACK_BARS):
            pos = -1 - k
            if abs(pos - 1) <= n:
                f_cur  = float(df_1h["ema30_60m"].iloc[pos])
                s_cur  = float(df_1h["ema200_30m"].iloc[pos])
                f_prev = float(df_1h["ema30_60m"].iloc[pos - 1])
                s_prev = float(df_1h["ema200_30m"].iloc[pos - 1])
                if (f_prev <= s_prev) and (f_cur > s_cur) and (ema30_now > ema200_now):
                    cond_ema_cross = True
                    break

        if not (cond_price_above_200 and cond_ema_cross):
            return None

        # 3. Full V14 Bullish Filters
        v14_core_bull = (trend == 1) and (r_dir == 1) and (c_now > float(sig_ema.iloc[idx]))
        adx_ok        = float(adx_val.iloc[idx]) >= ADX_THRESHOLD
        vwap_ok       = np.isnan(vwap_1h.iloc[idx]) or (c_now > float(vwap_1h.iloc[idx]))
        vol_ok        = float(vol.iloc[idx]) > float(vol_ma15.iloc[idx])
        obv_ok        = float(obv.iloc[idx]) > float(obv_sma.iloc[idx])

        sr_buf = atr_now * SR_BUFFER_MULT
        is_near_res = (not np.isnan(last_res_top)) and (c_now >= last_res_bot - sr_buf) and (c_now <= last_res_top)
        sr_ok = not is_near_res

        is_bull_trap = (
            (float(upper_wick.iloc[idx]) > float(body_sz.iloc[idx]) * 1.4)
            or (not np.isnan(last_res_top) and h_now > last_res_top and c_now < last_res_top)
            or (float(body_rat.iloc[idx]) < MIN_BODY_RATIO and c_now <= o_now)
        )
        sweep_ok = not is_bull_trap

        delta_ok = (float(approx_delta.iloc[idx]) > 0) and (float(delta_ema.iloc[idx]) > 0)
        is_exh = (float(vol.iloc[idx]) > float(vol_ma20.iloc[idx]) * EXH_MULTIPLIER) and (
            float(rsi_val.iloc[idx]) > 72
            or float(upper_wick.iloc[idx]) > float(body_sz.iloc[idx])
            or float(approx_delta.iloc[idx]) < 0
        )

        if v14_core_bull and adx_ok and vwap_ok and vol_ok and obv_ok and sr_ok and sweep_ok and delta_ok and not is_exh:
            init_risk = TSL_ATR_MULT * atr_now
            sl_price  = c_now - init_risk
            tp1_price = c_now + TP1_RR * init_risk
            tp2_price = c_now + TP2_RR * init_risk
            return {
                "Symbol": symbol,
                "Candle_IST": df_1h.index[idx].strftime("%Y-%m-%d %H:%M"),
                "LTP": round(c_now, 2),
                "EMA30_60m": round(ema30_now, 2),
                "EMA200_30m": round(ema200_now, 2),
                "ADX": round(float(adx_val.iloc[idx]), 1),
                "SL": round(sl_price, 2),
                "TP1_2R": round(tp1_price, 2),
                "TP2_4R": round(tp2_price, 2)
            }
    except Exception:
        return None
    return None


# ==============================================================================
# 5. TELEGRAM ALERT & FULL NIFTY 200 SCAN RUNNER
# ==============================================================================
def send_telegram_alert(signals: list[dict], scanned_count: int):
    now_str = datetime.now(IST).strftime("%d-%b-%Y %I:%M %p IST")
    if not signals:
        msg = (
            f"📊 *Sri Krishna V14 Nifty 200 (1H Scan)*\n"
            f"🕒 {now_str}\n"
            f"✅ Scanned: {scanned_count} Stocks\n"
            f"ℹ️ No new 1H EMA Crossover + V14 BUY signals on this candle."
        )
    else:
        lines = [
            f"🚀 *SRI KRISHNA V14 — NIFTY 200 1H BUY ALERT*",
            f"🕒 {now_str} | Scanned: {scanned_count} Stocks",
            f"📌 Rule: 1H Close > 30m 200 EMA & 60m 30 EMA Cross ↑",
            "━━━━━━━━━━━━━━━━━━━━"
        ]
        for s in signals:
            lines.append(
                f"🟢 *{s['Symbol']}* @ ₹{s['LTP']}\n"
                f"   • 60m 30 EMA: `{s['EMA30_60m']}` | 30m 200 EMA: `{s['EMA200_30m']}`\n"
                f"   • ADX: `{s['ADX']}` | SL: `₹{s['SL']}`\n"
                f"   • TP1 (1:2): `₹{s['TP1_2R']}` | TP2 (1:4): `₹{s['TP2_4R']}`"
            )
        lines.append("━━━━━━━━━━━━━━━━━━━━\n_Created by R.Modak, Chandrakona Town_")
        msg = "\n".join(lines)

    print(msg)
    if TELEGRAM_BOT_TOKEN and "YOUR_TELEGRAM" not in TELEGRAM_BOT_TOKEN:
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
        requests.post(url, json={"chat_id": TELEGRAM_CHAT_ID, "text": msg, "parse_mode": "Markdown"}, timeout=15)


def run_full_scan():
    symbols = get_nifty200_symbols()
    print(f"[{datetime.now(IST).strftime('%H:%M:%S IST')}] Scanning {len(symbols)} Nifty 200 stocks...")
    matched = []
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = {executor.submit(evaluate_stock, sym): sym for sym in symbols}
        for future in as_completed(futures):
            res = future.result()
            if res is not None:
                matched.append(res)

    matched.sort(key=lambda x: x["Symbol"])
    if matched:
        pd.DataFrame(matched).to_csv("nifty200_v14_1h_signals.csv", index=False)
    send_telegram_alert(matched, len(symbols))


if __name__ == "__main__":
    if not CONTINUOUS_LOOP_MODE:
        run_full_scan()
    else:
        last_ran_hour = -1
        while True:
            now_ist = datetime.now(IST)
            # Trigger automatically at minute 16 of every NSE trading hour (10:16 to 15:16 IST)
            in_market = (now_ist.weekday() < 5) and (10 <= now_ist.hour <= 15)
            if in_market and now_ist.minute == 16 and now_ist.hour != last_ran_hour:
                last_ran_hour = now_ist.hour
                run_full_scan()
            time.sleep(20)
