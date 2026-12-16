# ==============================================================================
# MoneyFlow Portal — Sector Money Flow, 5M Top-Sector Alerts, 1H Scan & Journal
# Features:
#   - Dedicated Sector Money Flow Tab (Bar Chart, Turnover, Adv/Dec & Drill-Down)
#   - Sentiment Selector: Bullish / Bearish / All (auto-initialized from Live NIFTY)
#   - Top 2-3 Money-Flow Sector Filter linked directly to 5M Alerts & Telegram
#   - Complete Admin-Only Journal (Logs BOTH Bullish & Bearish + Telegram Sent Status)
#   - Auto-Scans every 5 minutes + Admin-Only Upstox 30-Day Token Manager
# Created by R.Modak, Chandrakona Town
# ==============================================================================

import os
import io
import base64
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
    .block-container { padding-top: 1.1rem; padding-bottom: 2rem; }
    .portal-header {
        background: linear-gradient(90deg, #0f172a 0%, #1e293b 100%);
        padding: 16px 22px;
        border-radius: 10px;
        border-left: 5px solid #22c55e;
        margin-bottom: 14px;
        color: #f8fafc;
    }
    .portal-header h2 { margin: 0; font-size: 1.48rem; font-weight: 700; }
    .portal-header p { margin: 6px 0 0 0; font-size: 0.88rem; color: #cbd5e1; line-height: 1.6; }
    .badge-open {
        background-color: #166534; color: #dcfce7;
        padding: 3px 10px; border-radius: 12px; font-size: 0.78rem; font-weight: 600;
    }
    .badge-closed {
        background-color: #7f1d1d; color: #fee2e2;
        padding: 3px 10px; border-radius: 12px; font-size: 0.78rem; font-weight: 600;
    }
    .badge-bull {
        background-color: #15803d; color: #ffffff;
        padding: 4px 12px; border-radius: 12px; font-size: 0.82rem; font-weight: 700;
    }
    .badge-bear {
        background-color: #b91c1c; color: #ffffff;
        padding: 4px 12px; border-radius: 12px; font-size: 0.82rem; font-weight: 700;
    }
    .badge-all {
        background-color: #0369a1; color: #ffffff;
        padding: 4px 12px; border-radius: 12px; font-size: 0.82rem; font-weight: 700;
    }
    .badge-api {
        background-color: #3730a3; color: #e0e7ff;
        padding: 3px 10px; border-radius: 12px; font-size: 0.78rem; font-weight: 600;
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
# 2. GITHUB PERSISTENCE (ENCRYPTED UPSTOX VAULT & COMPLETE TRADE JOURNAL)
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
    """
    Saves BOTH Bullish & Bearish signals into trade_journal.csv.
    Preserves Telegram_Sent='Yes' if already sent by GitHub Actions or Manual Dispatch.
    """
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


def resolve_yf_ticker(symbol: str, asset_type: str) -> str:
    if asset_type == "INDEX":
        return scanner.MAJOR_INDICES.get(symbol, symbol)
    if asset_type == "COMMODITY":
        return scanner.COMMODITY_FUTURES.get(symbol, symbol)
    return f"{symbol}.NS"


@st.cache_data(ttl=60, show_spinner=False)
def fetch_live_prices_map(items_tuple: tuple[tuple[str, str], ...], upstox_token: str | None) -> dict[str, float]:
    prices = {}
    items = sorted(set(items_tuple))
    if not items:
        return prices

    missing = []
    if upstox_token:
        nse_eq_map, mcx_fut_map, _ = scanner.load_upstox_instrument_maps()
        key_to_sym = {}
        for sym, atype in items:
            ikey = scanner.UPSTOX_INDEX_KEYS.get(sym) if atype == "INDEX" else (mcx_fut_map.get(sym) if atype == "COMMODITY" else nse_eq_map.get(sym))
            if ikey:
                key_to_sym[ikey] = sym
            else:
                missing.append((sym, atype))

        if key_to_sym:
            quotes = scanner.upstox_batch_quotes(list(key_to_sym.keys()), upstox_token)
            for ikey, sym in key_to_sym.items():
                q = quotes.get(ikey)
                if q and q.get("last_price"):
                    prices[sym] = float(q["last_price"])
                else:
                    missing.append((sym, "STOCK"))
    else:
        missing = items

    yf_map = {resolve_yf_ticker(sym, atype): sym for sym, atype in missing if sym not in prices}
    yf_tickers = list(yf_map.keys())
    for start in range(0, len(yf_tickers), 40):
        batch = yf_tickers[start : start + 40]
        try:
            df_b = yf.download(tickers=batch, period="5d", interval="5m", group_by="ticker", auto_adjust=False, threads=True, progress=False)
            for tk in batch:
                sub = scanner.extract_ticker_df(df_b, tk)
                if not sub.empty:
                    prices[yf_map[tk]] = float(sub["Close"].iloc[-1])
        except Exception:
            pass
    return prices


def enrich_journal_with_live_data(df_j: pd.DataFrame, upstox_token: str | None) -> pd.DataFrame:
    if df_j.empty:
        return df_j
    df = df_j.copy()
    pairs = tuple(zip(df["Symbol"].astype(str), df["Type"].astype(str)))
    live_map = fetch_live_prices_map(pairs, upstox_token)

    live_prices, pts_moves, statuses = [], [], []
    for _, row in df.iterrows():
        sym   = str(row["Symbol"])
        sig_p = float(row["Signal_Price"])
        sl_p  = float(row["SL"])
        tp1_p = float(row["TP1"])
        tp2_p = float(row["TP2"])
        side  = str(row["Side"])
        dec   = 3 if (str(row["Type"]) == "COMMODITY" and sig_p < 15) else 2

        cur_p = live_map.get(sym, np.nan)
        if np.isnan(cur_p):
            live_prices.append(np.nan)
            pts_moves.append("N/A")
            statuses.append("⏳ WAITING")
            continue

        cur_p_r = round(cur_p, dec)
        diff = (cur_p_r - sig_p) if side == "BUY" else (sig_p - cur_p_r)
        pct  = (diff / sig_p) * 100.0 if sig_p != 0 else 0.0

        if side == "BUY":
            st_label = "🎯 TP 2 HIT" if cur_p_r >= tp2_p else ("✅ TP 1 HIT" if cur_p_r >= tp1_p else ("🛑 SL HIT" if cur_p_r <= sl_p else "⏳ RUNNING"))
        else:
            st_label = "🎯 TP 2 HIT" if cur_p_r <= tp2_p else ("✅ TP 1 HIT" if cur_p_r <= tp1_p else ("🛑 SL HIT" if cur_p_r >= sl_p else "⏳ RUNNING"))

        live_prices.append(cur_p_r)
        pts_moves.append(f"{diff:+.{dec}f} ({pct:+.2f}%)")
        statuses.append(st_label)

    df["Live_Price"] = live_prices
    df["Move"]       = pts_moves
    df["Status"]     = statuses
    return df


# ==============================================================================
# 3. CACHED DATA FETCHING FUNCTIONS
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
# 4. LOAD TOKEN, LIVE NIFTY SENTIMENT & SIDEBAR CONTROLS
# ==============================================================================
active_upstox_token, token_meta = load_remote_upstox_token()
days_used, days_left, next_refresh_date = get_token_days_status(token_meta)
live_sent_info = cached_market_sentiment(active_upstox_token)

# Initialize Sentiment selector once from Live NIFTY Sentiment
if "sentiment_selector" not in st.session_state:
    live_s = live_sent_info.get("sentiment", "ALL")
    st.session_state["sentiment_selector"] = "Bullish" if live_s == "BULLISH" else ("Bearish" if live_s == "BEARISH" else "All")

with st.sidebar:
    st.header("💰 MoneyFlow Portal")

    st.subheader("1. Auto-Scan (Every 5 Minutes)")
    auto_refresh = st.checkbox("🔄 Auto-Scan Every 5 Minutes", value=True)
    if st.button("⚡ Scan Now (Force Refresh)", use_container_width=True, key="btn_force_refresh"):
        st.cache_data.clear()
        st.rerun()

    st.divider()
    st.subheader("2. Market Sentiment & Top Sectors")
    sentiment_mode = st.radio(
        "Select Sentiment Mode:",
        options=["Bullish", "Bearish", "All"],
        key="sentiment_selector",
        horizontal=True,
        help="Bullish = Top Bullish Sector BUY stocks | Bearish = Top Bearish Sector SELL stocks | All = Both sides"
    )
    top_n_sectors = st.select_slider(
        "Top Money-Flow Sectors (5M Alerts):",
        options=[2, 3],
        value=3,
        help="5M Alerts only include F&O stocks from the Top 2 or Top 3 Money-Flow sectors."
    )
    apply_sector_filter = st.checkbox(
        "Link Top Sector Money Flow to 5M Alerts",
        value=True
    )

    st.divider()
    st.subheader("3. Markets & Filter Thresholds")
    scan_indices = st.checkbox("4 Major Indices", value=True)
    scan_fno     = st.checkbox("All NSE F&O Stocks", value=True)
    scan_comm    = st.checkbox("4 Commodities (MCX / Global)", value=True)

    min_rvol = st.slider("Min RVOL (Strictly Greater Than)", 1.50, 6.00, 3.00, 0.25)
    min_adx     = st.slider("Min ADX Strength", 10.0, 40.0, 20.0, 1.0)
    min_1h_body = st.slider("1H Crossover Min Body (%)", 30, 80, 50, 5)
    strict_age  = st.checkbox(
        "Strict 5m Candle Age Guard",
        value=False,
        help="Enable during live market hours to hide signals older than 5 minutes."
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

# Auto-Refresh every 5 minutes (300,000 ms)
if auto_refresh:
    if HAS_AUTOREFRESH:
        st_autorefresh(interval=300_000, key="moneyflow_auto_5m_tick")
    else:
        components.html(
            "<script>setTimeout(function(){ window.parent.location.reload(); }, 300000);</script>",
            height=0
        )


# ==============================================================================
# 5. TELEGRAM MESSAGE DISPATCHERS
# ==============================================================================
def dispatch_5m_telegram(signals: list[dict], now_str: str, sent_info: dict, top_sec: list[str], source: str):
    if not signals:
        return
    comm  = [s for s in signals if s["Type"] == "COMMODITY"]
    idx   = [s for s in signals if s["Type"] == "INDEX"]
    buys  = sorted([s for s in signals if s["Type"] == "STOCK" and s["Side"] == "BUY"],  key=lambda x: x["R_Factor"] or 0, reverse=True)
    sells = sorted([s for s in signals if s["Type"] == "STOCK" and s["Side"] == "SELL"], key=lambda x: x["R_Factor"] or 0, reverse=True)

    lines = [
        f"⚡ *MoneyFlow Portal — 5M Live Alert* (`{source}`)",
        f"🕒 {now_str}",
        scanner.format_sentiment_line(sent_info, top_sec),
        f"🔥 *Filter:* Strict RVOL > `{min_rvol}x` | Top `{top_n_sectors}` Sectors",
        "━━━━━━━━━━━━━━━━━━━━"
    ]
    if comm:
        lines.append(f"🛢️ *COMMODITY FUTURES ({len(comm)})*")
        for s in comm:
            icon = "🟢" if s["Side"] == "BUY" else "🔴"
            cur_sym = "₹" if "MCX" in s["Symbol"] else "$"
            rf_txt = f" | RVOL: `{s['R_Factor']}x`" if s.get("R_Factor") is not None else ""
            lines.append(
                f"{icon} *{s['Symbol']}* — *{s['Side']}* @ `{cur_sym}{s['LTP']}`{rf_txt}\n"
                f"  SL: `{cur_sym}{s['SL']}` | TP 1: `{cur_sym}{s['TP1']}` | TP 2: `{cur_sym}{s['TP2']}` | ADX: `{s['ADX']}`"
            )
        if idx or buys or sells:
            lines.append("━━━━━━━━━━━━━━━━━━━━")

    if idx:
        lines.append(f"🏛️ *MAJOR INDICES ({len(idx)})*")
        for s in idx:
            icon = "🟢" if s["Side"] == "BUY" else "🔴"
            lines.append(
                f"{icon} *{s['Symbol']}* — *{s['Side']}* @ `{s['LTP']}`\n"
                f"  SL: `{s['SL']}` | TP 1: `{s['TP1']}` | TP 2: `{s['TP2']}` | ADX: `{s['ADX']}`"
            )
        if buys or sells:
            lines.append("━━━━━━━━━━━━━━━━━━━━")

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
    scanner.send_telegram_text("\n".join(lines))


def dispatch_1h_telegram(signals: list[dict], now_str: str, sent_info: dict, source: str):
    if not signals:
        return
    comm  = [s for s in signals if s["Type"] == "COMMODITY"]
    idx   = [s for s in signals if s["Type"] == "INDEX"]
    buys  = sorted([s for s in signals if s["Type"] == "STOCK" and s["Side"] == "BUY"],  key=lambda x: x["Symbol"])
    sells = sorted([s for s in signals if s["Type"] == "STOCK" and s["Side"] == "SELL"], key=lambda x: x["Symbol"])

    lines = [
        f"🚀 *MoneyFlow Portal — 1 Hour Scan* (`{source}`)",
        f"🕒 {now_str}",
        scanner.format_sentiment_line(sent_info),
        f"📌 Rule: 60m 30 EMA × 30m 200 EMA Crossover (Body ≥ {min_1h_body}%)",
        "━━━━━━━━━━━━━━━━━━━━"
    ]
    if comm:
        lines.append(f"🛢️ *COMMODITY FUTURES ({len(comm)})*")
        for s in comm:
            icon = "🟢" if s["Side"] == "BUY" else "🔴"
            arrow = "↑" if s["Side"] == "BUY" else "↓"
            cur_sym = "₹" if "MCX" in s["Symbol"] else "$"
            lines.append(
                f"{icon} *{s['Symbol']}* — *{s['Side']} CROSS {arrow}* @ `{cur_sym}{s['LTP']}`\n"
                f"  • 60m 30 EMA: `{s['EMA30_60m']}` | 30m 200 EMA: `{s['EMA200_30m']}` | ADX: `{s['ADX']}`\n"
                f"  • SL: `{cur_sym}{s['SL']}` | TP 1: `{cur_sym}{s['TP1']}` | TP 2: `{cur_sym}{s['TP2']}`"
            )
        if idx or buys or sells:
            lines.append("━━━━━━━━━━━━━━━━━━━━")

    if idx:
        lines.append(f"🏛️ *MAJOR INDICES ({len(idx)})*")
        for s in idx:
            icon = "🟢" if s["Side"] == "BUY" else "🔴"
            arrow = "↑" if s["Side"] == "BUY" else "↓"
            lines.append(
                f"{icon} *{s['Symbol']}* — *{s['Side']} CROSS {arrow}* @ `{s['LTP']}`\n"
                f"  • 60m 30 EMA: `{s['EMA30_60m']}` | 30m 200 EMA: `{s['EMA200_30m']}` | ADX: `{s['ADX']}`\n"
                f"  • SL: `{s['SL']}` | TP 1: `{s['TP1']}` | TP 2: `{s['TP2']}`"
            )
        if buys or sells:
            lines.append("━━━━━━━━━━━━━━━━━━━━")

    if buys:
        lines.append(f"🟢 *F&O STOCKS 1H BUY CROSSOVER ({len(buys)})*")
        for s in buys:
            lines.append(
                f"• *{s['Symbol']}* `[{s['Sector']}]` @ ₹{s['LTP']}\n"
                f"  60m 30 EMA: `{s['EMA30_60m']}` | 30m 200 EMA: `{s['EMA200_30m']}` | ADX: `{s['ADX']}`\n"
                f"  SL: `₹{s['SL']}` | TP 1: `₹{s['TP1']}` | TP 2: `₹{s['TP2']}`"
            )
    if sells:
        if buys:
            lines.append("────────────────────")
        lines.append(f"🔴 *F&O STOCKS 1H SELL CROSSOVER ({len(sells)})*")
        for s in sells:
            lines.append(
                f"• *{s['Symbol']}* `[{s['Sector']}]` @ ₹{s['LTP']}\n"
                f"  60m 30 EMA: `{s['EMA30_60m']}` | 30m 200 EMA: `{s['EMA200_30m']}` | ADX: `{s['ADX']}`\n"
                f"  SL: `₹{s['SL']}` | TP 1: `₹{s['TP1']}` | TP 2: `₹{s['TP2']}`"
            )

    lines.append("━━━━━━━━━━━━━━━━━━━━\n_MoneyFlow Portal — Created by R.Modak, Chandrakona Town_")
    scanner.send_telegram_text("\n".join(lines))


# ==============================================================================
# 6. TABLE FORMATTING HELPER
# ==============================================================================
def style_signal_table(df: pd.DataFrame, is_1h: bool = False):
    if df.empty:
        return df
    out = df.copy()
    out["Side"] = out["Side"].map({"BUY": "🟢 BUY", "SELL": "🔴 SELL"})
    if is_1h:
        cols = ["Symbol", "Sector", "Side", "LTP", "EMA30_60m", "EMA200_30m", "ADX", "SL", "TP1", "TP2", "Candle_IST"]
        rename_map = {
            "EMA30_60m": "60m 30 EMA",
            "EMA200_30m": "30m 200 EMA",
            "TP1": "TP 1",
            "TP2": "TP 2",
            "Candle_IST": "Candle (IST)"
        }
    else:
        cols = ["Symbol", "Sector", "Side", "LTP", "R_Factor", "ADX", "SL", "TP1", "TP2", "Candle_IST"]
        rename_map = {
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
# 7. RUN ENGINE & CLASSIFY SIGNALS
# ==============================================================================
now_ist = datetime.now(scanner.IST)
now_str = now_ist.strftime("%d-%b-%Y %I:%M %p IST")
nse_open = scanner.is_nse_market_open(now_ist)
mcx_open = scanner.is_mcx_market_open(now_ist)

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

# Classify signals based on selected Sentiment Mode (Bullish / Bearish / All) + Top N Sectors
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

# Sync ALL Bullish & Bearish signals to Journal (never overwrites existing Telegram_Sent='Yes')
sync_all_signals_to_journal(tagged_5m_all, tagged_1h_all)

# ==============================================================================
# 8. HEADER & KPI SUMMARY
# ==============================================================================
nse_badge = '<span class="badge-open">NSE OPEN</span>' if nse_open else '<span class="badge-closed">NSE CLOSED</span>'
mcx_badge = '<span class="badge-open">MCX OPEN</span>' if mcx_open else '<span class="badge-closed">MCX CLOSED</span>'
api_badge = f'<span class="badge-api">DATA: {src_5m}</span>'

if sent_key == "BULLISH":
    active_top_display = top_bull_list[:top_n_sectors]
    sent_badge = f'<span class="badge-bull">🟢 MODE: BULLISH (Top {top_n_sectors} Bullish Sectors BUY)</span>'
elif sent_key == "BEARISH":
    active_top_display = top_bear_list[:top_n_sectors]
    sent_badge = f'<span class="badge-bear">🔴 MODE: BEARISH (Top {top_n_sectors} Bearish Sectors SELL)</span>'
else:
    active_top_display = list(dict.fromkeys(top_bull_list[:top_n_sectors] + top_bear_list[:top_n_sectors]))
    sent_badge = f'<span class="badge-all">🌐 MODE: ALL (Bullish & Bearish)</span>'

live_s_txt = live_sent_info.get("sentiment", "ALL")
auto_txt = "🔄 Auto-Scan: ON (5m)" if auto_refresh else "⏸️ Auto-Scan: OFF"

st.markdown(f"""
<div class="portal-header">
    <h2>💰 MoneyFlow Portal — Sector Money Flow & Live Signals</h2>
    <p>🕒 {now_str} &nbsp;|&nbsp; {auto_txt} &nbsp;|&nbsp; {nse_badge} &nbsp; {mcx_badge} &nbsp; {api_badge}</p>
    <p style="margin-top:8px;">
        {sent_badge} &nbsp;
        <small style="color:#cbd5e1;">Live NIFTY 50: <b>{live_sent_info['ltp']}</b> ({live_sent_info['chg_pct']:+.2f}%) • Auto-Sentiment: <b>{live_s_txt}</b></small>
    </p>
</div>
""", unsafe_allow_html=True)

if is_admin:
    df_journal_raw, journal_sha = load_persistent_journal()
else:
    df_journal_raw, journal_sha = pd.DataFrame(columns=scanner.JOURNAL_COLUMNS), None

m1, m2, m3, m4 = st.columns(4)
m1.metric("💰 Top Bullish Sector", top_bull_list[0] if top_bull_list else "N/A")
m2.metric("📉 Top Bearish Sector", top_bear_list[0] if top_bear_list else "N/A")
m3.metric(f"⚡ 5M Alert Signals (RVOL > {min_rvol}x)", f"{len(eligible_5m)} (of {len(tagged_5m_all)} total)")
if is_admin:
    m4.metric("📒 Journal Entries (All)", len(df_journal_raw))
else:
    m4.metric("📒 Trade Journal", "🔒 Admin Only")

tab_sector, tab_5m, tab_1h, tab_journal = st.tabs([
    "💰 Sector Money Flow",
    "⚡ 5 Minute Live Alert",
    "🚀 1 Hour Scan",
    "📒 Trade Journal (Admin Only)" if not is_admin else "📒 Trade Journal (Live Price)"
])

# ------------------------------------------------------------------------------
# TAB 1: SECTOR MONEY FLOW
# ------------------------------------------------------------------------------
with tab_sector:
    if sector_df.empty:
        st.info("Sector Money Flow data is currently unavailable. Click Force Refresh to retry.")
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
        st.subheader("🔍 Sector Stock Drill-Down")
        sec_choices = sector_df["Sector"].tolist()
        picked_sec = st.selectbox("Select a Sector to inspect constituent F&O stocks:", sec_choices, key="drill_sector")
        if picked_sec and not stock_flow_df.empty:
            sub_s = stock_flow_df[stock_flow_df["Sector"] == picked_sec].sort_values(by="Net_Flow_Cr", ascending=False).copy()
            sub_s["Chg_Pct"] = sub_s["Chg_Pct"].apply(lambda x: f"{x:+.2f}%")
            sub_s["Turnover_Cr"] = sub_s["Turnover_Cr"].apply(lambda x: f"₹{x:,.2f} Cr")
            sub_s["Net_Flow_Cr"] = sub_s["Net_Flow_Cr"].apply(lambda x: f"₹{x:+,.2f} Cr")
            st.dataframe(
                sub_s[["Symbol", "LTP", "Chg_Pct", "Turnover_Cr", "Net_Flow_Cr", "Volume"]].rename(columns={
                    "Chg_Pct": "% Chg",
                    "Turnover_Cr": "Turnover",
                    "Net_Flow_Cr": "Net Flow"
                }),
                use_container_width=True,
                hide_index=True
            )

# ------------------------------------------------------------------------------
# TAB 2: 5 MINUTE LIVE ALERT (LINKED TO TOP MONEY-FLOW SECTORS)
# ------------------------------------------------------------------------------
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
                dispatch_5m_telegram(eligible_5m, now_str, custom_sent, active_top_display, src_5m)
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

    if not display_5m:
        st.info(f"No 5-minute signals matched (Mode: {sentiment_mode}, Top {top_n_sectors} Sectors, RVOL > {min_rvol}x).")
    else:
        df_5m_all = pd.DataFrame(display_5m)

        df_5m_comm = df_5m_all[df_5m_all["Type"] == "COMMODITY"]
        if not df_5m_comm.empty:
            st.subheader(f"🛢️ Commodity Futures ({len(df_5m_comm)})")
            st.dataframe(style_signal_table(df_5m_comm, is_1h=False), use_container_width=True, hide_index=True)

        df_5m_idx = df_5m_all[df_5m_all["Type"] == "INDEX"]
        if not df_5m_idx.empty:
            st.subheader(f"🏛️ Major Indices ({len(df_5m_idx)})")
            st.dataframe(style_signal_table(df_5m_idx, is_1h=False), use_container_width=True, hide_index=True)

        df_5m_stk = df_5m_all[df_5m_all["Type"] == "STOCK"].sort_values(by="R_Factor", ascending=False)
        if not df_5m_stk.empty:
            st.subheader(f"📈 NSE F&O Stocks — RVOL > {min_rvol}x ({len(df_5m_stk)})")
            st.dataframe(style_signal_table(df_5m_stk, is_1h=False), use_container_width=True, hide_index=True)

# ------------------------------------------------------------------------------
# TAB 3: 1 HOUR SCAN
# ------------------------------------------------------------------------------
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
                dispatch_1h_telegram(eligible_1h, now_str, custom_sent, src_1h)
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

    if not display_1h:
        st.info(f"No 1-hour EMA crossover signals matched (Mode: {sentiment_mode}).")
    else:
        df_1h_all = pd.DataFrame(display_1h)

        df_1h_comm = df_1h_all[df_1h_all["Type"] == "COMMODITY"]
        if not df_1h_comm.empty:
            st.subheader(f"🛢️ Commodity Futures ({len(df_1h_comm)})")
            st.dataframe(style_signal_table(df_1h_comm, is_1h=True), use_container_width=True, hide_index=True)

        df_1h_idx = df_1h_all[df_1h_all["Type"] == "INDEX"]
        if not df_1h_idx.empty:
            st.subheader(f"🏛️ Major Indices ({len(df_1h_idx)})")
            st.dataframe(style_signal_table(df_1h_idx, is_1h=True), use_container_width=True, hide_index=True)

        df_1h_stk = df_1h_all[df_1h_all["Type"] == "STOCK"].sort_values(by=["Side", "Symbol"])
        if not df_1h_stk.empty:
            st.subheader(f"📈 NSE F&O Stocks — 1H EMA Crossover ({len(df_1h_stk)})")
            st.dataframe(style_signal_table(df_1h_stk, is_1h=True), use_container_width=True, hide_index=True)

# ------------------------------------------------------------------------------
# TAB 4: TRADE JOURNAL (STRICTLY ADMIN-ONLY — ALL SIGNALS + TELEGRAM STATUS)
# ------------------------------------------------------------------------------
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
            with st.spinner("Fetching Current Live Prices (LTP) for Journal..."):
                df_j_live = enrich_journal_with_live_data(df_journal_raw, active_upstox_token)

            jf1, jf2, jf3, jf4, jf5 = st.columns([1.1, 0.8, 1.0, 0.9, 1.1])
            with jf1:
                dates_avail = ["All Dates"] + sorted(df_j_live["Date_IST"].dropna().unique().tolist(), reverse=True)
                sel_date = st.selectbox("Date:", dates_avail, key="j_date")
            with jf2:
                sel_tf = st.selectbox("TF:", ["All", "5M", "1H"], key="j_tf")
            with jf3:
                secs_avail = ["All Sectors"] + sorted(df_j_live["Sector"].dropna().astype(str).unique().tolist())
                sel_sec = st.selectbox("Sector:", secs_avail, key="j_sec")
            with jf4:
                sel_side = st.selectbox("Signal:", ["All", "BUY", "SELL"], key="j_side")
            with jf5:
                sel_tg = st.selectbox("Telegram:", ["All", "✅ Sent", "⏭️ Not Sent"], key="j_tg")

            df_view = df_j_live.copy()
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

            jm1, jm2, jm3, jm4, jm5 = st.columns(5)
            sent_cnt    = int((df_view["Telegram_Sent"].astype(str).str.upper() == "YES").sum())
            not_sent_c  = len(df_view) - sent_cnt
            tp_hits     = int(df_view["Status"].str.contains("TP 1|TP 2", na=False).sum())
            sl_hits     = int(df_view["Status"].str.contains("SL HIT", na=False).sum())
            jm1.metric("📋 Total Logged", len(df_view))
            jm2.metric("✅ Sent to Telegram", sent_cnt)
            jm3.metric("⏭️ Not Sent", not_sent_c)
            jm4.metric("🎯 Target Hit", tp_hits)
            jm5.metric("🛑 SL Hit", sl_hits)

            jb1, jb2, jb3 = st.columns([1, 1, 1])
            with jb1:
                if st.button("⚡ Refresh Live LTP Now", use_container_width=True, key="btn_refresh_ltp"):
                    fetch_live_prices_map.clear()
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

            display_df = df_view.copy()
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
                hide_index=True
            )

st.markdown('<div class="footer-box">MoneyFlow Portal — Created by R.Modak, Chandrakona Town</div>', unsafe_allow_html=True)
