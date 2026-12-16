# ==============================================================================
# MoneyFlow Portal — 5-Sec Live Price + Clickable TradingView Links + Trading Hours
# Features:
#   - 5-Second Auto-Updating Live Ticker Bar & Live LTP inside all Signal/Journal Tables
#   - One-Click TradingView Chart Links (Auto 5m / 1H interval + Optional Custom Layout ID)
#   - Configurable NSE & MCX Trading Hours (Default MCX Winter Close 23:55 IST)
#   - Sector Money Flow Tab + Top 2-3 Sector Linked 5M Alerts + Strict RVOL > 3.0
#   - Admin-Only Complete Trade Journal (Telegram Sent Status) & Upstox 30-Day Manager
# Created by R.Modak, Chandrakona Town
# ==============================================================================

import os
import io
import base64
from urllib.parse import quote
from datetime import datetime, timedelta

import requests
import numpy as np
import pandas as pd
import yfinance as yf
import streamlit as st
import streamlit.components.v1 as components

try:
    from streamlit_autorefresh import st_autorefresh
    HAS_AUTOREFRESH = True
except ImportError:
    HAS_AUTOREFRESH = False

import nifty200_v14_auto_scanner as scanner

# ==============================================================================
# 1. PAGE CONFIGURATION & CUSTOM STYLING
# ==============================================================================
st.set_page_config(
    page_title="MoneyFlow Portal",
    page_icon="💰",
    layout="wide",
    initial_sidebar_state="expanded"
)

st.markdown("""
<style>
    .block-container { padding-top: 1.0rem; padding-bottom: 2rem; }
    .portal-header {
        background: linear-gradient(90deg, #0f172a 0%, #1e293b 100%);
        padding: 15px 22px;
        border-radius: 10px;
        border-left: 5px solid #22c55e;
        margin-bottom: 12px;
        color: #f8fafc;
    }
    .portal-header h2 { margin: 0; font-size: 1.45rem; font-weight: 700; }
    .portal-header p { margin: 6px 0 0 0; font-size: 0.87rem; color: #cbd5e1; line-height: 1.6; }
    .badge-open {
        background-color: #166534; color: #dcfce7;
        padding: 3px 10px; border-radius: 12px; font-size: 0.77rem; font-weight: 600;
    }
    .badge-closed {
        background-color: #7f1d1d; color: #fee2e2;
        padding: 3px 10px; border-radius: 12px; font-size: 0.77rem; font-weight: 600;
    }
    .badge-bull {
        background-color: #15803d; color: #ffffff;
        padding: 4px 12px; border-radius: 12px; font-size: 0.81rem; font-weight: 700;
    }
    .badge-bear {
        background-color: #b91c1c; color: #ffffff;
        padding: 4px 12px; border-radius: 12px; font-size: 0.81rem; font-weight: 700;
    }
    .badge-all {
        background-color: #0369a1; color: #ffffff;
        padding: 4px 12px; border-radius: 12px; font-size: 0.81rem; font-weight: 700;
    }
    .badge-api {
        background-color: #3730a3; color: #e0e7ff;
        padding: 3px 10px; border-radius: 12px; font-size: 0.77rem; font-weight: 600;
    }
    .ticker-strip {
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(155px, 1fr));
        gap: 8px;
        margin-bottom: 14px;
    }
    .ticker-card {
        display: block;
        text-decoration: none !important;
        background: #0f172a;
        border: 1px solid #334155;
        border-radius: 8px;
        padding: 9px 12px;
        color: #f8fafc !important;
        transition: border-color 0.2s, transform 0.15s;
    }
    .ticker-card:hover {
        border-color: #38bdf8;
        transform: translateY(-1px);
    }
    .ticker-name {
        font-size: 0.74rem;
        font-weight: 600;
        color: #94a3b8;
        display: flex;
        justify-content: space-between;
    }
    .ticker-price {
        font-size: 1.06rem;
        font-weight: 700;
        margin-top: 3px;
        color: #f8fafc;
    }
    .chg-up { color: #4ade80; font-size: 0.78rem; font-weight: 600; }
    .chg-dn { color: #f87171; font-size: 0.78rem; font-weight: 600; }
    .chg-fl { color: #cbd5e1; font-size: 0.78rem; font-weight: 600; }
    .live-dot {
        display: inline-block;
        width: 8px; height: 8px;
        border-radius: 50%;
        background: #22c55e;
        margin-right: 5px;
    }
    .footer-box {
        text-align: center; color: #64748b; font-size: 0.85rem;
        margin-top: 28px; padding-top: 12px; border-top: 1px solid #e2e8f0;
    }
</style>
""", unsafe_allow_html=True)

# Load Secrets
TG_TOKEN     = st.secrets.get("TELEGRAM_BOT_TOKEN", os.getenv("TELEGRAM_BOT_TOKEN", scanner.TELEGRAM_BOT_TOKEN))
TG_CHAT      = st.secrets.get("TELEGRAM_CHAT_ID", os.getenv("TELEGRAM_CHAT_ID", scanner.TELEGRAM_CHAT_ID))
ADMIN_PIN    = str(st.secrets.get("ADMIN_PIN", os.getenv("ADMIN_PIN", "9990"))).strip()
GITHUB_TOKEN = st.secrets.get("GITHUB_TOKEN", os.getenv("GITHUB_TOKEN", "")).strip()
GITHUB_REPO  = st.secrets.get("GITHUB_REPO", os.getenv("GITHUB_REPO", "tradermodak-ops/Nifty-Stock-Scanner")).strip()

scanner.TELEGRAM_BOT_TOKEN = TG_TOKEN
scanner.TELEGRAM_CHAT_ID   = TG_CHAT

if "is_admin_auth" not in st.session_state:
    st.session_state["is_admin_auth"] = False


# ==============================================================================
# 2. TRADINGVIEW CHART LINK BUILDER & SESSION HELPERS
# ==============================================================================
TV_SPECIAL_MAP = {
    "NIFTY 50":                   "NSE:NIFTY",
    "BANK NIFTY":                 "NSE:BANKNIFTY",
    "FIN NIFTY":                  "NSE:CNXFINANCE",
    "MIDCAP NIFTY":               "NSE:NIFTY_MID_SELECT",
    "GOLD FUTURE (MCX)":          "MCX:GOLD1!",
    "SILVER FUTURE (MCX)":        "MCX:SILVER1!",
    "CRUDE OIL FUTURE (MCX)":     "MCX:CRUDEOIL1!",
    "NATURAL GAS FUTURE (MCX)":   "MCX:NATURALGAS1!",
    "GOLD FUTURE (COMEX)":        "COMEX:GC1!",
    "SILVER FUTURE (COMEX)":      "COMEX:SI1!",
    "CRUDE OIL FUTURE (NYMEX)":   "NYMEX:CL1!",
    "NATURAL GAS FUTURE (NYMEX)": "NYMEX:NG1!",
}


def build_tradingview_url(symbol: str, asset_type: str = "STOCK", interval: str = "5", layout_id: str = "") -> str:
    """Builds a clickable TradingView chart URL whose #fragment renders the clean symbol name."""
    raw_sym = str(symbol).strip()
    sym_u = raw_sym.upper()

    if sym_u in TV_SPECIAL_MAP:
        tv_sym = TV_SPECIAL_MAP[sym_u]
    elif asset_type == "COMMODITY":
        root = sym_u.split()[0]
        tv_sym = f"MCX:{root}1!"
    else:
        tv_sym = "NSE:" + sym_u.replace("&", "_").replace("-", "_")

    clean_layout = str(layout_id).strip().strip("/")
    base_url = f"https://www.tradingview.com/chart/{clean_layout}/" if clean_layout else "https://www.tradingview.com/chart/"
    # Fragment has no spaces so LinkColumn validates and displays cleanly
    label_frag = raw_sym.replace(" (", "_").replace(")", "").replace(" ", "_")
    return f"{base_url}?symbol={quote(tv_sym, safe='')}&interval={interval}#{label_frag}"


def is_time_in_session(now_ist: datetime, start_hhmm: str, end_hhmm: str) -> bool:
    if now_ist.weekday() >= 5:
        return False
    cur = now_ist.strftime("%H:%M")
    return start_hhmm <= cur <= end_hhmm


# ==============================================================================
# 3. GITHUB PERSISTENCE (ENCRYPTED UPSTOX VAULT & COMPLETE TRADE JOURNAL)
# ==============================================================================
def _gh_headers() -> dict:
    h = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28"
    }
    if GITHUB_TOKEN:
        h["Authorization"] = f"Bearer {GITHUB_TOKEN}"
    return h


def github_get_file(filename: str) -> tuple[str | None, str | None]:
    api_url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{filename}"
    try:
        r = requests.get(api_url, headers=_gh_headers(), timeout=10)
        if r.status_code == 200:
            payload = r.json()
            sha = payload.get("sha")
            text = base64.b64decode(payload.get("content", "")).decode("utf-8")
            return text, sha
    except Exception:
        pass
    return None, None


def github_put_file(filename: str, content_str: str, commit_msg: str, sha: str | None = None) -> tuple[bool, str]:
    if not GITHUB_TOKEN:
        return False, "GITHUB_TOKEN is missing in Streamlit Secrets."
    if sha is None:
        _, sha = github_get_file(filename)
    api_url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{filename}"
    body = {
        "message": commit_msg,
        "content": base64.b64encode(content_str.encode("utf-8")).decode("utf-8"),
        "branch": "main"
    }
    if sha:
        body["sha"] = sha
    try:
        r = requests.put(api_url, headers=_gh_headers(), json=body, timeout=15)
        if r.status_code in (200, 201):
            return True, "Saved to GitHub successfully!"
        return False, f"GitHub API HTTP {r.status_code}: {r.text[:160]}"
    except Exception as exc:
        return False, str(exc)


@st.cache_data(ttl=120, show_spinner=False)
def load_remote_upstox_token() -> tuple[str | None, dict]:
    raw_vault, _ = github_get_file(scanner.TOKEN_VAULT_FILE)
    if raw_vault:
        tok, meta = scanner.decrypt_upstox_vault(raw_vault, TG_TOKEN)
        if tok:
            return tok, meta
    return scanner.load_active_upstox_token(TG_TOKEN)


def get_token_days_status(meta: dict) -> tuple[int, int, str]:
    val_days = int(meta.get("validity_days", 30))
    iso_str = meta.get("updated_iso", "")
    if not iso_str:
        return 0, val_days, "Not set"
    try:
        dt_upd = datetime.fromisoformat(iso_str)
        now_ist = datetime.now(scanner.IST)
        elapsed = max(0, (now_ist - dt_upd).days)
        left = max(0, val_days - elapsed)
        next_dt = (dt_upd + timedelta(days=val_days)).strftime("%d-%b-%Y")
        return elapsed, left, next_dt
    except Exception:
        return 0, val_days, "Unknown"


def load_persistent_journal() -> tuple[pd.DataFrame, str | None]:
    csv_text, sha = github_get_file(scanner.JOURNAL_FILE)
    if csv_text is not None:
        if csv_text.strip():
            df = pd.read_csv(io.StringIO(csv_text))
            for col in scanner.JOURNAL_COLUMNS:
                if col not in df.columns:
                    if col == "Telegram_Sent":
                        df[col] = "Yes"
                    elif col == "Sector":
                        df[col] = [
                            scanner.get_stock_sector(sym, tp)
                            for sym, tp in zip(df.get("Symbol", ""), df.get("Type", "STOCK"))
                        ]
                    else:
                        df[col] = ""
            df[scanner.JOURNAL_COLUMNS].to_csv(scanner.JOURNAL_FILE, index=False)
            return df[scanner.JOURNAL_COLUMNS], sha
        return pd.DataFrame(columns=scanner.JOURNAL_COLUMNS), sha
    return scanner.load_local_journal(), None


def push_journal_to_github(df_journal: pd.DataFrame, sha: str | None, commit_msg: str) -> bool:
    df_journal.to_csv(scanner.JOURNAL_FILE, index=False)
    csv_str = df_journal[scanner.JOURNAL_COLUMNS].to_csv(index=False)
    ok, _ = github_put_file(scanner.JOURNAL_FILE, csv_str, commit_msg, sha=sha)
    return ok


def sync_all_signals_to_journal(
    signals_5m_all: list[dict],
    signals_1h_all: list[dict],
    mark_sent_ids: set[str] | None = None
):
    if not signals_5m_all and not signals_1h_all:
        return
    mark_sent_ids = mark_sent_ids or set()
    df_existing, sha = load_persistent_journal()
    existing_idx_map = {
        str(sid): idx for idx, sid in enumerate(df_existing["Signal_ID"].dropna().astype(str))
    }

    now_ist = datetime.now(scanner.IST)
    date_str = now_ist.strftime("%d-%b-%Y")
    logged_str = now_ist.strftime("%d-%b-%Y %I:%M %p")

    new_rows = []
    updated_count = 0

    for tf_label, sig_list in [("5M", signals_5m_all), ("1H", signals_1h_all)]:
        for s in sig_list:
            sig_id = f"{tf_label}|{s['Symbol']}|{s['Side']}|{s['Candle_IST']}"
            is_sent_now = sig_id in mark_sent_ids
            tg_val = "Yes" if is_sent_now else "No"
            note = s.get("Alert_Note", "")
            if is_sent_now:
                note = "Sent Manually from Portal"
            elif not note:
                note = "Portal Scan (Not Dispatched)"

            if sig_id in existing_idx_map:
                row_i = existing_idx_map[sig_id]
                prev_tg = str(df_existing.at[row_i, "Telegram_Sent"]).strip()
                if prev_tg != "Yes" and is_sent_now:
                    df_existing.at[row_i, "Telegram_Sent"] = "Yes"
                    df_existing.at[row_i, "Alert_Note"] = note
                    updated_count += 1
                continue

            existing_idx_map[sig_id] = -1
            sec = s.get("Sector") or scanner.get_stock_sector(s["Symbol"], s["Type"])
            new_rows.append({
                "Signal_ID":       sig_id,
                "Date_IST":        date_str,
                "Candle_Time_IST": s["Candle_IST"],
                "Logged_At_IST":   logged_str,
                "Timeframe":       tf_label,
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
                "Telegram_Sent":   tg_val,
                "Alert_Note":      note
            })

    if new_rows or updated_count > 0:
        if new_rows:
            df_new = pd.DataFrame(new_rows, columns=scanner.JOURNAL_COLUMNS)
            df_combined = pd.concat([df_new, df_existing], ignore_index=True)
        else:
            df_combined = df_existing
        push_journal_to_github(df_combined, sha, f"MoneyFlow Portal journal sync (+{len(new_rows)} new, {updated_count} updated) [skip ci]")


# ==============================================================================
# 4. FAST 5-SECOND LIVE QUOTE ENGINE (UPSTOX BATCH API + YAHOO FALLBACK)
# ==============================================================================
def resolve_yf_ticker(symbol: str, asset_type: str) -> str:
    if asset_type == "INDEX":
        return scanner.MAJOR_INDICES.get(symbol, symbol)
    if asset_type == "COMMODITY":
        if symbol in scanner.COMMODITY_FUTURES:
            return scanner.COMMODITY_FUTURES[symbol]
        u = symbol.upper()
        if "GOLD" in u:
            return "GC=F"
        if "SILVER" in u:
            return "SI=F"
        if "CRUDE" in u:
            return "CL=F"
        if "NATURAL" in u:
            return "NG=F"
        return symbol
    return f"{symbol}.NS"


@st.cache_data(ttl=4, show_spinner=False)
def _fetch_upstox_live_quotes_fast(items_tuple: tuple[tuple[str, str], ...], upstox_token: str) -> dict[str, dict]:
    """Single Upstox Batch Quote call (4-sec cache) returning {'ltp': float, 'chg_pct': float}."""
    out = {}
    if not items_tuple or not upstox_token:
        return out
    nse_eq_map, mcx_fut_map, _ = scanner.load_upstox_instrument_maps()
    key_to_sym = {}
    for sym, atype in set(items_tuple):
        if atype == "INDEX":
            ikey = scanner.UPSTOX_INDEX_KEYS.get(sym)
        elif atype == "COMMODITY":
            ikey = mcx_fut_map.get(sym)
            if not ikey:
                # Match COMEX/NYMEX label to active MCX future if token is Upstox
                u = sym.upper()
                for m_lbl, m_key in mcx_fut_map.items():
                    if u.split()[0] in m_lbl.upper():
                        ikey = m_key
                        break
        else:
            ikey = nse_eq_map.get(sym)
        if ikey:
            key_to_sym[ikey] = sym

    if not key_to_sym:
        return out

    quotes = scanner.upstox_batch_quotes(list(key_to_sym.keys()), upstox_token)
    for ikey, sym in key_to_sym.items():
        q = quotes.get(ikey)
        if not q or not q.get("last_price"):
            continue
        ltp = float(q["last_price"])
        net_chg = q.get("net_change")
        ohlc = q.get("ohlc") or {}
        if net_chg is not None and ltp > 0:
            prev_close = ltp - float(net_chg)
        else:
            prev_close = float(ohlc.get("close") or ohlc.get("open") or ltp)
        chg_pct = ((ltp - prev_close) / prev_close * 100.0) if prev_close > 0 else 0.0
        out[sym] = {"ltp": ltp, "chg_pct": round(chg_pct, 2)}
    return out


@st.cache_data(ttl=25, show_spinner=False)
def _fetch_yf_live_quotes_fallback(items_tuple: tuple[tuple[str, str], ...]) -> dict[str, dict]:
    """Yahoo Finance fallback (25-sec cache to avoid rate limits)."""
    out = {}
    yf_map = {resolve_yf_ticker(sym, atype): sym for sym, atype in set(items_tuple)}
    tickers = list(yf_map.keys())
    for start in range(0, len(tickers), 40):
        batch = tickers[start : start + 40]
        try:
            df_b = yf.download(tickers=batch, period="5d", interval="5m", group_by="ticker", auto_adjust=False, threads=True, progress=False)
            for tk in batch:
                sub = scanner.extract_ticker_df(df_b, tk)
                if sub.empty:
                    continue
                ltp = float(sub["Close"].iloc[-1])
                dates = sub.index.date
                prev_bars = sub[dates < dates[-1]]
                prev_c = float(prev_bars["Close"].iloc[-1]) if not prev_bars.empty else float(sub["Open"].iloc[0])
                chg_pct = ((ltp - prev_c) / prev_c * 100.0) if prev_c > 0 else 0.0
                out[yf_map[tk]] = {"ltp": ltp, "chg_pct": round(chg_pct, 2)}
        except Exception:
            pass
    return out


def get_live_quotes_fast(items: list[tuple[str, str]], upstox_token: str | None) -> dict[str, dict]:
    unique_items = tuple(sorted(set(items)))
    if not unique_items:
        return {}
    res = {}
    if upstox_token:
        res = _fetch_upstox_live_quotes_fast(unique_items, upstox_token)
    missing = tuple(it for it in unique_items if it[0] not in res)
    if missing:
        fb = _fetch_yf_live_quotes_fallback(missing)
        res.update(fb)
    return res


def compute_live_signal_status(sig_p: float, cur_p: float, sl_p: float, tp1_p: float, tp2_p: float, side: str, dec: int) -> tuple[float, str, str]:
    if np.isnan(cur_p):
        return np.nan, "N/A", "⏳ WAITING"
    cur_r = round(cur_p, dec)
    diff = (cur_r - sig_p) if side == "BUY" else (sig_p - cur_r)
    pct  = (diff / sig_p) * 100.0 if sig_p != 0 else 0.0
    if side == "BUY":
        st_lbl = "🎯 TP 2 HIT" if cur_r >= tp2_p else ("✅ TP 1 HIT" if cur_r >= tp1_p else ("🛑 SL HIT" if cur_r <= sl_p else "⏳ RUNNING"))
    else:
        st_lbl = "🎯 TP 2 HIT" if cur_r <= tp2_p else ("✅ TP 1 HIT" if cur_r <= tp1_p else ("🛑 SL HIT" if cur_r >= sl_p else "⏳ RUNNING"))
    return cur_r, f"{diff:+.{dec}f} ({pct:+.2f}%)", st_lbl


# ==============================================================================
# 5. CACHED HEAVY SCANNING FUNCTIONS (5-MIN CYCLE)
# ==============================================================================
@st.cache_data(ttl=240, show_spinner=False)
def cached_fno_list() -> list[str]:
    return scanner.get_only_fno_symbols()


@st.cache_data(ttl=240, show_spinner=False)
def cached_market_sentiment(upstox_token: str | None) -> dict:
    return scanner.evaluate_nifty_market_sentiment(upstox_token)


@st.cache_data(ttl=240, show_spinner=False)
def cached_sector_money_flow(fno_tuple: tuple[str, ...], upstox_token: str | None, top_n: int):
    return scanner.compute_sector_money_flow(list(fno_tuple), upstox_token, top_n=top_n)


@st.cache_data(ttl=240, show_spinner=False)
def cached_5m_scan_all(
    fno_tuple: tuple[str, ...],
    inc_idx: bool,
    inc_fno: bool,
    inc_comm: bool,
    rvol_val: float,
    adx_val: float,
    age_guard: bool,
    upstox_token: str | None
) -> tuple[list[dict], str]:
    scanner.MIN_RFACTOR_THRESHOLD = rvol_val
    scanner.ADX_THRESHOLD         = adx_val
    res, src = scanner.scan_5m_signals_engine(
        list(fno_tuple) if inc_fno else [],
        run_nse=(inc_idx or inc_fno),
        run_comm=inc_comm,
        enforce_age_guard=age_guard,
        upstox_token=upstox_token
    )
    if not inc_idx:
        res = [r for r in res if r["Type"] != "INDEX"]
    if not inc_fno:
        res = [r for r in res if r["Type"] != "STOCK"]
    return res, src


@st.cache_data(ttl=600, show_spinner=False)
def cached_1h_scan_all(
    fno_tuple: tuple[str, ...],
    inc_idx: bool,
    inc_fno: bool,
    inc_comm: bool,
    adx_val: float,
    body_ratio_val: float,
    age_guard: bool,
    upstox_token: str | None
) -> tuple[list[dict], str]:
    scanner.ADX_THRESHOLD     = adx_val
    scanner.MIN_1H_BODY_RATIO = body_ratio_val
    res, src = scanner.scan_1h_signals_engine(
        list(fno_tuple) if inc_fno else [],
        run_nse=(inc_idx or inc_fno),
        run_comm=inc_comm,
        enforce_age_guard=age_guard,
        upstox_token=upstox_token
    )
    if not inc_idx:
        res = [r for r in res if r["Type"] != "INDEX"]
    if not inc_fno:
        res = [r for r in res if r["Type"] != "STOCK"]
    return res, src


# ==============================================================================
# 6. LOAD TOKEN, LIVE SENTIMENT & SIDEBAR CONTROLS
# ==============================================================================
active_upstox_token, token_meta = load_remote_upstox_token()
days_used, days_left, next_refresh_date = get_token_days_status(token_meta)
live_sent_info = cached_market_sentiment(active_upstox_token)

if "sentiment_selector" not in st.session_state:
    live_s = live_sent_info.get("sentiment", "ALL")
    st.session_state["sentiment_selector"] = "Bullish" if live_s == "BULLISH" else ("Bearish" if live_s == "BEARISH" else "All")

with st.sidebar:
    st.header("💰 MoneyFlow Portal")

    st.subheader("1. Live Feed & Auto-Scan")
    live_5s_enabled = st.checkbox(
        "⚡ 5-Second Live Price Feed",
        value=True,
        help="Updates Top Ticker Bar & table Live LTP every 5 seconds without reloading the full scanner."
    )
    auto_refresh = st.checkbox("🔄 Auto-Scan Every 5 Minutes", value=True)
    if st.button("⚡ Force Full Scan Now", use_container_width=True, key="btn_force_refresh"):
        st.cache_data.clear()
        st.rerun()

    st.divider()
    st.subheader("2. Market Sentiment & Top Sectors")
    sentiment_mode = st.radio(
        "Select Sentiment Mode:",
        options=["Bullish", "Bearish", "All"],
        key="sentiment_selector",
        horizontal=True
    )
    top_n_sectors = st.select_slider(
        "Top Money-Flow Sectors (5M Alerts):",
        options=[2, 3],
        value=3
    )
    apply_sector_filter = st.checkbox("Link Top Sector Money Flow to 5M Alerts", value=True)

    st.divider()
    st.subheader("3. Markets & Filter Thresholds")
    scan_indices = st.checkbox("4 Major Indices", value=True)
    scan_fno     = st.checkbox("All NSE F&O Stocks", value=True)
    scan_comm    = st.checkbox("4 Commodities (MCX / Global)", value=True)

    min_rvol    = st.slider("Min RVOL (Strictly Greater Than)", 1.50, 6.00, 3.00, 0.25)
    min_adx     = st.slider("Min ADX Strength", 10.0, 40.0, 20.0, 1.0)
    min_1h_body = st.slider("1H Crossover Min Body (%)", 30, 80, 50, 5)
    strict_age  = st.checkbox("Strict 5m Candle Age Guard", value=False)

    with st.expander("🕒 Trading Hours & TradingView", expanded=False):
        nse_start = st.text_input("NSE Open (HH:MM IST)", value="09:15", key="nse_open_t")
        nse_end   = st.text_input("NSE Close (HH:MM IST)", value="15:30", key="nse_close_t")
        mcx_start = st.text_input("MCX Open (HH:MM IST)", value="09:00", key="mcx_open_t")
        mcx_end   = st.text_input("MCX Close (HH:MM IST)", value="23:55", key="mcx_close_t")
        tv_layout_id = st.text_input(
            "TradingView Layout ID (Optional)",
            value="",
            placeholder="e.g. XyZ12AbC (blank = default chart)",
            key="tv_layout_id"
        )

    st.divider()
    st.subheader("🔐 Admin Access")
    if st.session_state["is_admin_auth"]:
        st.success("🔓 Admin Mode Active")
        if st.button("🔒 Lock Admin Access", use_container_width=True, key="btn_lock_admin"):
            st.session_state["is_admin_auth"] = False
            st.rerun()
    else:
        entered_pin = st.text_input(
            "Enter Admin PIN (Journal, Telegram & Upstox API)",
            type="password",
            placeholder="Enter PIN",
            key="sidebar_admin_pin"
        )
        if entered_pin:
            if bool(ADMIN_PIN) and (entered_pin.strip() == ADMIN_PIN):
                st.session_state["is_admin_auth"] = True
                st.rerun()
            else:
                st.error("❌ Incorrect Admin PIN")

is_admin = bool(st.session_state["is_admin_auth"])

if is_admin:
    with st.sidebar:
        st.divider()
        st.subheader("🔑 Upstox API Manager (30-Day Cycle)")
        if active_upstox_token:
            st.caption(f"🟢 **Active** (`{token_meta.get('updated_at_ist', 'N/A')}`)")
            if days_left <= 3:
                st.warning(f"⚠️ {days_left} days left! Please refresh token.")
            else:
                st.info(f"📅 Day {days_used}/30 | Next refresh: **{next_refresh_date}**")
        else:
            st.warning("🟡 Using Yahoo Finance fallback (No Upstox token saved).")

        new_upstox_tok = st.text_area(
            "Paste Upstox Analytics / Access Token:",
            height=85,
            placeholder="eyJ0eXAiOiJKV1QiLCJhbGc...",
            key="new_upstox_token_input"
        )
        if st.button("🧪 Test & Save Upstox Token", use_container_width=True, key="btn_save_upstox"):
            tok_clean = new_upstox_tok.strip()
            if not tok_clean:
                st.error("Please paste your Upstox token first.")
            else:
                with st.spinner("Verifying token with Upstox API V3..."):
                    valid, v_msg = scanner.validate_upstox_token(tok_clean)
                if not valid:
                    st.error(f"❌ {v_msg}")
                else:
                    try:
                        enc_json = scanner.encrypt_upstox_vault(tok_clean, TG_TOKEN, validity_days=30)
                        ok_gh, gh_msg = github_put_file(
                            scanner.TOKEN_VAULT_FILE,
                            enc_json,
                            "Update encrypted Upstox API token from MoneyFlow Portal [skip ci]"
                        )
                        if ok_gh:
                            st.success("✅ Token Verified, Encrypted & Saved!")
                            st.cache_data.clear()
                            st.rerun()
                        else:
                            st.error(f"GitHub Save Failed: {gh_msg}")
                    except Exception as exc:
                        st.error(f"Encryption error: {exc}")

# Auto-Scan full refresh every 5 minutes (300,000 ms)
if auto_refresh:
    if HAS_AUTOREFRESH:
        st_autorefresh(interval=300_000, key="moneyflow_auto_5m_tick")
    else:
        components.html(
            "<script>setTimeout(function(){ window.parent.location.reload(); }, 300000);</script>",
            height=0
        )


# Fragment helper for 5-second live price updates
def _live_fragment_decorator(enabled: bool, seconds: int = 5):
    if enabled and hasattr(st, "fragment"):
        return st.fragment(run_every=seconds)
    return lambda fn: fn


# ==============================================================================
# 7. TABLE STYLING WITH LIVE 5-SEC LTP & CLICKABLE TRADINGVIEW LINKS
# ==============================================================================
TV_LINK_COL_CFG = {
    "Symbol": st.column_config.LinkColumn(
        "Symbol (Chart)",
        help="Click to open live chart on TradingView",
        display_text=r"#(.+)$"
    )
}


def format_signal_table_live(df: pd.DataFrame, live_quotes: dict, is_1h: bool = False) -> pd.DataFrame:
    if df.empty:
        return df
    out = df.copy()
    tf_interval = "60" if is_1h else "5"

    live_ltps, live_moves, live_statuses, tv_urls = [], [], [], []
    for _, row in out.iterrows():
        sym   = str(row["Symbol"])
        atype = str(row["Type"])
        side  = str(row["Side"])
        sig_p = float(row["LTP"])
        sl_p  = float(row["SL"])
        tp1_p = float(row["TP1"])
        tp2_p = float(row["TP2"])
        dec   = 3 if (atype == "COMMODITY" and sig_p < 15) else 2

        q = live_quotes.get(sym)
        cur_p = float(q["ltp"]) if q else np.nan
        cur_r, mv_txt, st_lbl = compute_live_signal_status(sig_p, cur_p, sl_p, tp1_p, tp2_p, side, dec)

        live_ltps.append(cur_r)
        live_moves.append(mv_txt)
        live_statuses.append(st_lbl)
        tv_urls.append(build_tradingview_url(sym, atype, interval=tf_interval, layout_id=tv_layout_id))

    out["Symbol"]      = tv_urls
    out["Live_LTP"]    = live_ltps
    out["Live_Move"]   = live_moves
    out["Live_Status"] = live_statuses
    out["Side"]        = out["Side"].map({"BUY": "🟢 BUY", "SELL": "🔴 SELL"})

    if is_1h:
        cols = [
            "Symbol", "Sector", "Side", "LTP", "Live_LTP", "Live_Move", "Live_Status",
            "EMA30_60m", "EMA200_30m", "ADX", "SL", "TP1", "TP2", "Candle_IST"
        ]
        rename_map = {
            "LTP": "Signal Rate",
            "Live_LTP": "Live LTP",
            "Live_Move": "Move",
            "Live_Status": "Status",
            "EMA30_60m": "60m 30 EMA",
            "EMA200_30m": "30m 200 EMA",
            "TP1": "TP 1",
            "TP2": "TP 2",
            "Candle_IST": "Candle (IST)"
        }
    else:
        cols = [
            "Symbol", "Sector", "Side", "LTP", "Live_LTP", "Live_Move", "Live_Status",
            "R_Factor", "ADX", "SL", "TP1", "TP2", "Candle_IST"
        ]
        rename_map = {
            "LTP": "Signal Rate",
            "Live_LTP": "Live LTP",
            "Live_Move": "Move",
            "Live_Status": "Status",
            "R_Factor": "RVOL",
            "TP1": "TP 1",
            "TP2": "TP 2",
            "Candle_IST": "Candle (IST)"
        }

    avail = [c for c in cols if c in out.columns]
    out = out[avail].rename(columns=rename_map)
    if "RVOL" in out.columns:
        out["RVOL"] = out["RVOL"].apply(lambda x: f"{float(x):.2f}x 🔥" if pd.notna(x) else "Index")
    return out


# ==============================================================================
# 8. RUN ENGINE & CLASSIFY SIGNALS
# ==============================================================================
now_ist = datetime.now(scanner.IST)
now_str = now_ist.strftime("%d-%b-%Y %I:%M %p IST")
nse_open = is_time_in_session(now_ist, nse_start.strip(), nse_end.strip())
mcx_open = is_time_in_session(now_ist, mcx_start.strip(), mcx_end.strip())

with st.spinner("Scanning Sector Money Flow, Indices, NSE F&O Stocks & Commodities..."):
    fno_symbols = cached_fno_list()
    sector_df, stock_flow_df, top_sec_info = cached_sector_money_flow(tuple(fno_symbols), active_upstox_token, top_n_sectors)

    signals_5m_all, src_5m = cached_5m_scan_all(
        tuple(fno_symbols), scan_indices, scan_fno, scan_comm,
        float(min_rvol), float(min_adx), strict_age, active_upstox_token
    )
    signals_1h_all, src_1h = cached_1h_scan_all(
        tuple(fno_symbols), scan_indices, scan_fno, scan_comm,
        float(min_adx), float(min_1h_body) / 100.0, strict_age, active_upstox_token
    )

sent_key = sentiment_mode.upper()
top_bull_list = top_sec_info.get("top_bullish_sectors", [])
top_bear_list = top_sec_info.get("top_bearish_sectors", [])

tagged_5m_all, eligible_5m = scanner.classify_signals_for_telegram(
    signals_5m_all,
    sentiment_mode=sent_key,
    top_bullish_sectors=top_bull_list,
    top_bearish_sectors=top_bear_list,
    top_n=top_n_sectors,
    apply_sector_filter=apply_sector_filter
)

tagged_1h_all, eligible_1h = scanner.classify_signals_for_telegram(
    signals_1h_all,
    sentiment_mode=sent_key,
    top_bullish_sectors=top_bull_list,
    top_bearish_sectors=top_bear_list,
    top_n=top_n_sectors,
    apply_sector_filter=False
)

sync_all_signals_to_journal(tagged_5m_all, tagged_1h_all)


# ==============================================================================
# 9. HEADER + 5-SECOND LIVE TICKER BAR (CLICKABLE TRADINGVIEW CARDS)
# ==============================================================================
nse_badge = f'<span class="badge-open">NSE OPEN ({nse_start}–{nse_end})</span>' if nse_open else f'<span class="badge-closed">NSE CLOSED ({nse_start}–{nse_end})</span>'
mcx_badge = f'<span class="badge-open">MCX OPEN ({mcx_start}–{mcx_end})</span>' if mcx_open else f'<span class="badge-closed">MCX CLOSED ({mcx_start}–{mcx_end})</span>'
api_badge = f'<span class="badge-api">DATA: {src_5m}</span>'

if sent_key == "BULLISH":
    active_top_display = top_bull_list[:top_n_sectors]
    sent_badge = f'<span class="badge-bull">🟢 MODE: BULLISH — Top {top_n_sectors} Bullish Sectors</span>'
elif sent_key == "BEARISH":
    active_top_display = top_bear_list[:top_n_sectors]
    sent_badge = f'<span class="badge-bear">🔴 MODE: BEARISH — Top {top_n_sectors} Bearish Sectors</span>'
else:
    active_top_display = list(dict.fromkeys(top_bull_list[:top_n_sectors] + top_bear_list[:top_n_sectors]))
    sent_badge = '<span class="badge-all">🌐 MODE: ALL — Bullish & Bearish</span>'

live_s_txt = live_sent_info.get("sentiment", "ALL")
feed_txt = "⚡ Live LTP: 5s ON" if live_5s_enabled else "⏸️ Live LTP: OFF"

st.markdown(f"""
<div class="portal-header">
    <h2>💰 MoneyFlow Portal — Live Prices & Sector Money Flow</h2>
    <p>🕒 {now_str} &nbsp;|&nbsp; {feed_txt} &nbsp;|&nbsp; {nse_badge} &nbsp; {mcx_badge} &nbsp; {api_badge}</p>
    <p style="margin-top:8px;">
        {sent_badge} &nbsp;
        <small style="color:#cbd5e1;">Auto-Sentiment: <b>{live_s_txt}</b> &nbsp;•&nbsp; Click any Index / Stock / Commodity to open TradingView Chart</small>
    </p>
</div>
""", unsafe_allow_html=True)

TICKER_WATCHLIST = [
    ("NIFTY 50",                 "INDEX",     "NIFTY 50",     ""),
    ("BANK NIFTY",               "INDEX",     "BANK NIFTY",   ""),
    ("FIN NIFTY",                "INDEX",     "FIN NIFTY",    ""),
    ("MIDCAP NIFTY",             "INDEX",     "MIDCAP NIFTY", ""),
    ("GOLD FUTURE (MCX)" if active_upstox_token else "GOLD FUTURE (COMEX)",       "COMMODITY", "GOLD",      "₹" if active_upstox_token else "$"),
    ("CRUDE OIL FUTURE (MCX)" if active_upstox_token else "CRUDE OIL FUTURE (NYMEX)", "COMMODITY", "CRUDE OIL", "₹" if active_upstox_token else "$"),
]


@_live_fragment_decorator(live_5s_enabled, seconds=5)
def render_live_ticker_bar():
    pairs = [(sym, atype) for sym, atype, _, _ in TICKER_WATCHLIST]
    quotes = get_live_quotes_fast(pairs, active_upstox_token)
    tick_time = datetime.now(scanner.IST).strftime("%I:%M:%S %p IST")

    cards_html = []
    for sym, atype, short_lbl, cur_sym in TICKER_WATCHLIST:
        q = quotes.get(sym)
        tv_url = build_tradingview_url(sym, atype, interval="5", layout_id=tv_layout_id)
        if q:
            ltp_val = q["ltp"]
            chg = q["chg_pct"]
            chg_cls = "chg-up" if chg > 0 else ("chg-dn" if chg < 0 else "chg-fl")
            arrow = "▲" if chg > 0 else ("▼" if chg < 0 else "•")
            price_str = f"{cur_sym}{ltp_val:,.2f}"
            chg_str = f'<span class="{chg_cls}">{arrow} {chg:+.2f}%</span>'
        else:
            price_str = "—"
            chg_str = '<span class="chg-fl">Loading...</span>'

        cards_html.append(
            f'<a class="ticker-card" href="{tv_url}" target="_blank" rel="noopener noreferrer">'
            f'<div class="ticker-name"><span>{short_lbl}</span><span>↗ TV</span></div>'
            f'<div class="ticker-price">{price_str}</div>'
            f'<div>{chg_str}</div>'
            f'</a>'
        )

    st.markdown(
        f'<div style="font-size:0.78rem;color:#64748b;margin-bottom:5px;">'
        f'<span class="live-dot"></span><b>Live Market Ticker</b> — Last updated: <b>{tick_time}</b> (Click card to open TradingView)'
        f'</div>'
        f'<div class="ticker-strip">{"".join(cards_html)}</div>',
        unsafe_allow_html=True
    )


render_live_ticker_bar()

if is_admin:
    df_journal_raw, journal_sha = load_persistent_journal()
else:
    df_journal_raw, journal_sha = pd.DataFrame(columns=scanner.JOURNAL_COLUMNS), None

m1, m2, m3, m4 = st.columns(4)
m1.metric("💰 Top Bullish Sector", top_bull_list[0] if top_bull_list else "N/A")
m2.metric("📉 Top Bearish Sector", top_bear_list[0] if top_bear_list else "N/A")
m3.metric(f"⚡ 5M Alert Signals (RVOL > {min_rvol}x)", f"{len(eligible_5m)} / {len(tagged_5m_all)} total")
if is_admin:
    m4.metric("📒 Journal Entries (All)", len(df_journal_raw))
else:
    m4.metric("📒 Trade Journal", "🔒 Admin Only")

tab_sector, tab_5m, tab_1h, tab_journal = st.tabs([
    "💰 Sector Money Flow",
    "⚡ 5 Minute Live Alert",
    "🚀 1 Hour Scan",
    "📒 Trade Journal (Admin Only)" if not is_admin else "📒 Trade Journal (Live 5s)"
])


# ==============================================================================
# TAB 1: SECTOR MONEY FLOW (WITH 5s LIVE DRILL-DOWN + TRADINGVIEW LINKS)
# ==============================================================================
with tab_sector:
    if sector_df.empty:
        st.info("Sector Money Flow data is currently unavailable. Click Force Full Scan to retry.")
    else:
        sc1, sc2 = st.columns(2)
        with sc1:
            st.success(f"🟢 **Top {top_n_sectors} Bullish Money-Flow Sectors (5M BUY Alerts):** {', '.join(top_bull_list[:top_n_sectors]) or 'None'}")
        with sc2:
            st.error(f"🔴 **Top {top_n_sectors} Bearish Money-Flow Sectors (5M SELL Alerts):** {', '.join(top_bear_list[:top_n_sectors]) or 'None'}")

        tot_to = float(stock_flow_df["Turnover_Cr"].sum()) if not stock_flow_df.empty else 0.0
        tot_adv = int((stock_flow_df["Chg_Pct"] > 0).sum()) if not stock_flow_df.empty else 0
        tot_dec = int((stock_flow_df["Chg_Pct"] < 0).sum()) if not stock_flow_df.empty else 0

        sk1, sk2, sk3, sk4 = st.columns(4)
        sk1.metric("💵 Total F&O Turnover", f"₹{tot_to:,.0f} Cr")
        sk2.metric("🟢 Advancing Stocks", tot_adv)
        sk3.metric("🔴 Declining Stocks", tot_dec)
        sk4.metric("📡 Flow Source", top_sec_info.get("source", "N/A"))

        st.subheader("📊 Net Sector Money Flow (₹ Crore)")
        chart_df = sector_df[["Sector", "Net_Money_Flow_Cr"]].set_index("Sector")
        st.bar_chart(chart_df, height=300)

        st.subheader("📋 All NSE Sectors Breakdown")
        sec_show = sector_df.copy()
        sec_show["Adv / Dec"] = sec_show["Adv"].astype(str) + " / " + sec_show["Dec"].astype(str)
        sec_show["Avg_Chg_Pct"] = sec_show["Avg_Chg_Pct"].apply(lambda x: f"{x:+.2f}%")
        sec_show["Total_Turnover_Cr"] = sec_show["Total_Turnover_Cr"].apply(lambda x: f"₹{x:,.1f} Cr")
        sec_show["Net_Money_Flow_Cr"] = sec_show["Net_Money_Flow_Cr"].apply(lambda x: f"₹{x:+,.1f} Cr")

        st.dataframe(
            sec_show[["Sector", "Flow_Bias", "Avg_Chg_Pct", "Net_Money_Flow_Cr", "Total_Turnover_Cr", "Adv / Dec", "Top_Leader"]].rename(columns={
                "Flow_Bias": "Money Flow Bias",
                "Avg_Chg_Pct": "Avg % Chg",
                "Net_Money_Flow_Cr": "Net Flow (₹ Cr)",
                "Total_Turnover_Cr": "Total Turnover",
                "Top_Leader": "Sector Leader"
            }),
            use_container_width=True,
            hide_index=True
        )

        st.divider()
        st.subheader("🔍 Sector Stock Drill-Down (Live 5s LTP + Clickable TradingView)")
        sec_choices = sector_df["Sector"].tolist()
        picked_sec = st.selectbox("Select a Sector to inspect constituent F&O stocks:", sec_choices, key="drill_sector")

        @_live_fragment_decorator(live_5s_enabled, seconds=5)
        def render_sector_drill_live():
            if not picked_sec or stock_flow_df.empty:
                return
            sub_s = stock_flow_df[stock_flow_df["Sector"] == picked_sec].sort_values(by="Net_Flow_Cr", ascending=False).copy()
            pairs = [(sym, "STOCK") for sym in sub_s["Symbol"].tolist()]
            lquotes = get_live_quotes_fast(pairs, active_upstox_token)

            live_ltps, live_chgs, tv_links = [], [], []
            for _, r in sub_s.iterrows():
                sym = str(r["Symbol"])
                q = lquotes.get(sym)
                live_ltps.append(round(q["ltp"], 2) if q else r["LTP"])
                c_val = q["chg_pct"] if q else r["Chg_Pct"]
                live_chgs.append(f"{c_val:+.2f}%")
                tv_links.append(build_tradingview_url(sym, "STOCK", interval="5", layout_id=tv_layout_id))

            sub_s["Symbol"]      = tv_links
            sub_s["LTP"]         = live_ltps
            sub_s["Chg_Pct"]     = live_chgs
            sub_s["Turnover_Cr"] = sub_s["Turnover_Cr"].apply(lambda x: f"₹{x:,.2f} Cr")
            sub_s["Net_Flow_Cr"] = sub_s["Net_Flow_Cr"].apply(lambda x: f"₹{x:+,.2f} Cr")

            st.caption(f"⚡ Live LTP synced at {datetime.now(scanner.IST).strftime('%I:%M:%S %p IST')} — Click any stock name to open 5m TradingView chart.")
            st.dataframe(
                sub_s[["Symbol", "LTP", "Chg_Pct", "Turnover_Cr", "Net_Flow_Cr", "Volume"]].rename(columns={
                    "LTP": "Live LTP",
                    "Chg_Pct": "% Chg",
                    "Turnover_Cr": "Turnover",
                    "Net_Flow_Cr": "Net Flow"
                }),
                use_container_width=True,
                hide_index=True,
                column_config=TV_LINK_COL_CFG
            )

        render_sector_drill_live()


# ==============================================================================
# TAB 2: 5 MINUTE LIVE ALERT (LIVE 5s LTP + CLICKABLE 5M TRADINGVIEW CHARTS)
# ==============================================================================
with tab_5m:
    if apply_sector_filter:
        st.info(f"💰 **Active Sector Filter ({sentiment_mode} Mode):** Showing F&O stocks with `RVOL > {min_rvol}x` from Top {top_n_sectors} Sectors: **{', '.join(active_top_display) or 'All'}**")

    col_f1, col_b1, col_b2 = st.columns([2, 1, 1])
    with col_f1:
        view_scope_5m = st.radio(
            "Display Scope:",
            ["Alert-Eligible Only (Top Sectors)", "Show All Detected (BUY & SELL)"],
            horizontal=True,
            key="f5m_scope"
        )
    with col_b1:
        if is_admin:
            if st.button("📤 Send 5M Alert to Telegram", use_container_width=True, disabled=(len(eligible_5m) == 0), key="tg_5m_send"):
                custom_sent = dict(live_sent_info)
                custom_sent["sentiment"] = sent_key
                msg_5m = scanner.build_5m_telegram_message(
                    eligible_5m, now_str, custom_sent, active_top_display,
                    rvol_thresh=min_rvol, top_n=top_n_sectors
                )
                scanner.send_telegram_text(msg_5m)
                sent_ids = {f"5M|{s['Symbol']}|{s['Side']}|{s['Candle_IST']}" for s in eligible_5m}
                sync_all_signals_to_journal(tagged_5m_all, [], mark_sent_ids=sent_ids)
                st.success(f"Sent {len(eligible_5m)} top-sector signal(s) to Telegram & updated Journal!")
        else:
            st.button("🔒 Telegram Locked (Admin Only)", use_container_width=True, disabled=True, key="tg_5m_locked")
    with col_b2:
        dl_list_5m = eligible_5m if view_scope_5m.startswith("Alert") else tagged_5m_all
        if dl_list_5m:
            csv_5m = pd.DataFrame(dl_list_5m).to_csv(index=False).encode("utf-8")
            st.download_button("📥 Download 5M CSV", csv_5m, "moneyflow_5m_alerts.csv", "text/csv", use_container_width=True, key="csv_5m_dl")

    display_5m = eligible_5m if view_scope_5m.startswith("Alert") else tagged_5m_all

    @_live_fragment_decorator(live_5s_enabled, seconds=5)
    def render_5m_tables_live():
        if not display_5m:
            st.info(f"No 5-minute signals matched (Mode: {sentiment_mode}, Top {top_n_sectors} Sectors, RVOL > {min_rvol}x).")
            return

        pairs = [(s["Symbol"], s["Type"]) for s in display_5m]
        lquotes = get_live_quotes_fast(pairs, active_upstox_token)
        st.caption(f"⚡ 5-Sec Live LTP updated: {datetime.now(scanner.IST).strftime('%I:%M:%S %p IST')} — Click any Symbol to open 5m TradingView chart.")

        df_5m_all = pd.DataFrame(display_5m)

        df_5m_comm = df_5m_all[df_5m_all["Type"] == "COMMODITY"]
        if not df_5m_comm.empty:
            st.subheader(f"🛢️ Commodity Futures ({len(df_5m_comm)})")
            st.dataframe(format_signal_table_live(df_5m_comm, lquotes, is_1h=False), use_container_width=True, hide_index=True, column_config=TV_LINK_COL_CFG)

        df_5m_idx = df_5m_all[df_5m_all["Type"] == "INDEX"]
        if not df_5m_idx.empty:
            st.subheader(f"🏛️ Major Indices ({len(df_5m_idx)})")
            st.dataframe(format_signal_table_live(df_5m_idx, lquotes, is_1h=False), use_container_width=True, hide_index=True, column_config=TV_LINK_COL_CFG)

        df_5m_stk = df_5m_all[df_5m_all["Type"] == "STOCK"].sort_values(by="R_Factor", ascending=False)
        if not df_5m_stk.empty:
            st.subheader(f"📈 NSE F&O Stocks — RVOL > {min_rvol}x ({len(df_5m_stk)})")
            st.dataframe(format_signal_table_live(df_5m_stk, lquotes, is_1h=False), use_container_width=True, hide_index=True, column_config=TV_LINK_COL_CFG)

    render_5m_tables_live()


# ==============================================================================
# TAB 3: 1 HOUR SCAN (LIVE 5s LTP + CLICKABLE 1H TRADINGVIEW CHARTS)
# ==============================================================================
with tab_1h:
    col_f2, col_b3, col_b4 = st.columns([2, 1, 1])
    with col_f2:
        view_scope_1h = st.radio(
            "Display 1H Scope:",
            ["Sentiment Aligned", "Show All (BUY & SELL)"],
            horizontal=True,
            key="f1h_scope"
        )
    with col_b3:
        if is_admin:
            if st.button("📤 Send 1H Scan to Telegram", use_container_width=True, disabled=(len(eligible_1h) == 0), key="tg_1h_send"):
                custom_sent = dict(live_sent_info)
                custom_sent["sentiment"] = sent_key
                msg_1h = scanner.build_1h_telegram_message(eligible_1h, now_str, custom_sent)
                scanner.send_telegram_text(msg_1h)
                sent_ids = {f"1H|{s['Symbol']}|{s['Side']}|{s['Candle_IST']}" for s in eligible_1h}
                sync_all_signals_to_journal([], tagged_1h_all, mark_sent_ids=sent_ids)
                st.success(f"Sent {len(eligible_1h)} 1H signal(s) to Telegram & updated Journal!")
        else:
            st.button("🔒 Telegram Locked (Admin Only)", use_container_width=True, disabled=True, key="tg_1h_locked")
    with col_b4:
        dl_list_1h = eligible_1h if view_scope_1h.startswith("Sentiment") else tagged_1h_all
        if dl_list_1h:
            csv_1h = pd.DataFrame(dl_list_1h).to_csv(index=False).encode("utf-8")
            st.download_button("📥 Download 1H CSV", csv_1h, "moneyflow_1h_scan.csv", "text/csv", use_container_width=True, key="csv_1h_dl")

    display_1h = eligible_1h if view_scope_1h.startswith("Sentiment") else tagged_1h_all

    @_live_fragment_decorator(live_5s_enabled, seconds=5)
    def render_1h_tables_live():
        if not display_1h:
            st.info(f"No 1-hour EMA crossover signals matched (Mode: {sentiment_mode}).")
            return

        pairs = [(s["Symbol"], s["Type"]) for s in display_1h]
        lquotes = get_live_quotes_fast(pairs, active_upstox_token)
        st.caption(f"⚡ 5-Sec Live LTP updated: {datetime.now(scanner.IST).strftime('%I:%M:%S %p IST')} — Click any Symbol to open 1H TradingView chart.")

        df_1h_all = pd.DataFrame(display_1h)

        df_1h_comm = df_1h_all[df_1h_all["Type"] == "COMMODITY"]
        if not df_1h_comm.empty:
            st.subheader(f"🛢️ Commodity Futures ({len(df_1h_comm)})")
            st.dataframe(format_signal_table_live(df_1h_comm, lquotes, is_1h=True), use_container_width=True, hide_index=True, column_config=TV_LINK_COL_CFG)

        df_1h_idx = df_1h_all[df_1h_all["Type"] == "INDEX"]
        if not df_1h_idx.empty:
            st.subheader(f"🏛️ Major Indices ({len(df_1h_idx)})")
            st.dataframe(format_signal_table_live(df_1h_idx, lquotes, is_1h=True), use_container_width=True, hide_index=True, column_config=TV_LINK_COL_CFG)

        df_1h_stk = df_1h_all[df_1h_all["Type"] == "STOCK"].sort_values(by=["Side", "Symbol"])
        if not df_1h_stk.empty:
            st.subheader(f"📈 NSE F&O Stocks — 1H EMA Crossover ({len(df_1h_stk)})")
            st.dataframe(format_signal_table_live(df_1h_stk, lquotes, is_1h=True), use_container_width=True, hide_index=True, column_config=TV_LINK_COL_CFG)

    render_1h_tables_live()


# ==============================================================================
# TAB 4: TRADE JOURNAL (ADMIN-ONLY — 5s LIVE LTP + CLICKABLE TRADINGVIEW)
# ==============================================================================
with tab_journal:
    if not is_admin:
        st.warning("🔒 **Restricted Area (Admin Only):** ট্রেড জার্নাল, লাইভ প্রাইস ট্র্যাকার এবং Upstox API টোকেন ম্যানেজার শুধুমাত্র অ্যাডমিনের জন্য সংরক্ষিত।")
        c_lock1, c_lock2 = st.columns([1.5, 2.5])
        with c_lock1:
            tab_pin = st.text_input("Admin PIN দিয়ে জার্নাল খুলুন:", type="password", placeholder="Enter Admin PIN", key="tab_journal_pin")
            if st.button("🔓 Unlock Admin Panel & Journal", key="btn_unlock_journal"):
                if bool(ADMIN_PIN) and (tab_pin.strip() == ADMIN_PIN):
                    st.session_state["is_admin_auth"] = True
                    st.rerun()
                else:
                    st.error("❌ ভুল PIN দেওয়া হয়েছে।")
    else:
        if df_journal_raw.empty:
            st.info("Journal is currently empty. Both Bullish and Bearish signals will automatically be logged here with Telegram status.")
        else:
            jf1, jf2, jf3, jf4, jf5 = st.columns([1.1, 0.8, 1.0, 0.9, 1.1])
            with jf1:
                dates_avail = ["All Dates"] + sorted(df_journal_raw["Date_IST"].dropna().unique().tolist(), reverse=True)
                sel_date = st.selectbox("Date:", dates_avail, key="j_date")
            with jf2:
                sel_tf = st.selectbox("TF:", ["All", "5M", "1H"], key="j_tf")
            with jf3:
                secs_avail = ["All Sectors"] + sorted(df_journal_raw["Sector"].dropna().astype(str).unique().tolist())
                sel_sec = st.selectbox("Sector:", secs_avail, key="j_sec")
            with jf4:
                sel_side = st.selectbox("Signal:", ["All", "BUY", "SELL"], key="j_side")
            with jf5:
                sel_tg = st.selectbox("Telegram:", ["All", "✅ Sent", "⏭️ Not Sent"], key="j_tg")

            @_live_fragment_decorator(live_5s_enabled, seconds=5)
            def render_live_journal_table():
                df_view = df_journal_raw.copy()
                if sel_date != "All Dates":
                    df_view = df_view[df_view["Date_IST"] == sel_date]
                if sel_tf != "All":
                    df_view = df_view[df_view["Timeframe"] == sel_tf]
                if sel_sec != "All Sectors":
                    df_view = df_view[df_view["Sector"].astype(str) == sel_sec]
                if sel_side != "All":
                    df_view = df_view[df_view["Side"] == sel_side]
                if sel_tg == "✅ Sent":
                    df_view = df_view[df_view["Telegram_Sent"].astype(str).str.upper() == "YES"]
                elif sel_tg == "⏭️ Not Sent":
                    df_view = df_view[df_view["Telegram_Sent"].astype(str).str.upper() != "YES"]

                pairs = list(zip(df_view["Symbol"].astype(str), df_view["Type"].astype(str)))
                lquotes = get_live_quotes_fast(pairs, active_upstox_token)

                live_prices, pts_moves, statuses, tv_urls = [], [], [], []
                for _, row in df_view.iterrows():
                    sym   = str(row["Symbol"])
                    atype = str(row["Type"])
                    sig_p = float(row["Signal_Price"])
                    sl_p  = float(row["SL"])
                    tp1_p = float(row["TP1"])
                    tp2_p = float(row["TP2"])
                    side  = str(row["Side"])
                    tf_iv = "60" if str(row["Timeframe"]).upper() == "1H" else "5"
                    dec   = 3 if (atype == "COMMODITY" and sig_p < 15) else 2

                    q = lquotes.get(sym)
                    cur_p = float(q["ltp"]) if q else np.nan
                    cur_r, mv_txt, st_lbl = compute_live_signal_status(sig_p, cur_p, sl_p, tp1_p, tp2_p, side, dec)

                    live_prices.append(cur_r)
                    pts_moves.append(mv_txt)
                    statuses.append(st_lbl)
                    tv_urls.append(build_tradingview_url(sym, atype, interval=tf_iv, layout_id=tv_layout_id))

                df_view["Live_Price"] = live_prices
                df_view["Move"]       = pts_moves
                df_view["Status"]     = statuses

                jm1, jm2, jm3, jm4, jm5 = st.columns(5)
                sent_cnt   = int((df_view["Telegram_Sent"].astype(str).str.upper() == "YES").sum())
                not_sent_c = len(df_view) - sent_cnt
                tp_hits    = int(df_view["Status"].str.contains("TP 1|TP 2", na=False).sum())
                sl_hits    = int(df_view["Status"].str.contains("SL HIT", na=False).sum())
                jm1.metric("📋 Total Logged", len(df_view))
                jm2.metric("✅ Sent to Telegram", sent_cnt)
                jm3.metric("⏭️ Not Sent", not_sent_c)
                jm4.metric("🎯 Target Hit", tp_hits)
                jm5.metric("🛑 SL Hit", sl_hits)

                jb1, jb2, jb3 = st.columns([1, 1, 1])
                with jb1:
                    if st.button("⚡ Refresh Live LTP Now", use_container_width=True, key="btn_refresh_ltp"):
                        _fetch_upstox_live_quotes_fast.clear()
                        _fetch_yf_live_quotes_fallback.clear()
                        st.rerun()
                with jb2:
                    export_cols = [
                        "Date_IST", "Candle_Time_IST", "Timeframe", "Sector", "Symbol", "Side",
                        "Telegram_Sent", "Alert_Note", "Signal_Price", "Live_Price", "Move",
                        "SL", "TP1", "TP2", "Status", "R_Factor", "ADX"
                    ]
                    csv_j = df_view[export_cols].to_csv(index=False).encode("utf-8")
                    st.download_button("📥 Download Journal CSV", csv_j, "moneyflow_journal_live.csv", "text/csv", use_container_width=True, key="btn_dl_journal")
                with jb3:
                    if st.button("🗑️ Clear Journal (Admin)", use_container_width=True, key="btn_clear_journal"):
                        empty_df = pd.DataFrame(columns=scanner.JOURNAL_COLUMNS)
                        push_journal_to_github(empty_df, journal_sha, "Clear MoneyFlow trade journal [skip ci]")
                        st.success("Trade Journal cleared!")
                        st.rerun()

                st.caption(f"⚡ Journal Live LTP synced: {datetime.now(scanner.IST).strftime('%I:%M:%S %p IST')} — Click any Symbol to open TradingView chart.")

                display_df = df_view.copy()
                display_df["Symbol"] = tv_urls
                display_df["Side"] = display_df["Side"].map({"BUY": "🟢 BUY", "SELL": "🔴 SELL"})
                display_df["Telegram_Sent"] = display_df["Telegram_Sent"].apply(
                    lambda x: "✅ Sent" if str(x).strip().upper() == "YES" else "⏭️ Not Sent"
                )
                display_df["R_Factor"] = display_df["R_Factor"].apply(lambda x: f"{float(x):.2f}x 🔥" if pd.notna(x) else "-")

                show_cols = [
                    "Date_IST", "Candle_Time_IST", "Timeframe", "Sector", "Symbol", "Side",
                    "Telegram_Sent", "Signal_Price", "Live_Price", "Move", "SL", "TP1", "TP2",
                    "Status", "R_Factor", "Alert_Note"
                ]
                rename_j = {
                    "Date_IST": "Date",
                    "Candle_Time_IST": "Time (IST)",
                    "Timeframe": "TF",
                    "Telegram_Sent": "Telegram",
                    "Signal_Price": "Signal Rate",
                    "Live_Price": "Live Price",
                    "Move": "Points / %",
                    "TP1": "TP 1",
                    "TP2": "TP 2",
                    "R_Factor": "RVOL",
                    "Alert_Note": "Filter Reason"
                }
                st.dataframe(
                    display_df[show_cols].rename(columns=rename_j),
                    use_container_width=True,
                    hide_index=True,
                    column_config=TV_LINK_COL_CFG
                )

            render_live_journal_table()

st.markdown('<div class="footer-box">MoneyFlow Portal — Created by R.Modak, Chandrakona Town</div>', unsafe_allow_html=True)
