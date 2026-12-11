# ==============================================================================
# Live Market Scanner Web Portal (5 Minute Live Alert & 1 Hour Scan)
# Public Signal View + Admin PIN Lock for Telegram Dispatch
# Created by R.Modak, Chandrakona Town
# ==============================================================================

import os
from datetime import datetime

import pandas as pd
import yfinance as yf
import streamlit as st
import streamlit.components.v1 as components

import nifty200_v14_auto_scanner as scanner

# ==============================================================================
# 1. PAGE CONFIGURATION & CUSTOM STYLING
# ==============================================================================
st.set_page_config(
    page_title="5 Minute Live Alert & 1 Hour Scan",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="expanded"
)

st.markdown("""
<style>
    .block-container { padding-top: 1.2rem; padding-bottom: 2rem; }
    .portal-header {
        background: linear-gradient(90deg, #0f172a 0%, #1e293b 100%);
        padding: 16px 22px;
        border-radius: 10px;
        border-left: 5px solid #22c55e;
        margin-bottom: 16px;
        color: #f8fafc;
    }
    .portal-header h2 { margin: 0; font-size: 1.45rem; font-weight: 700; }
    .portal-header p { margin: 4px 0 0 0; font-size: 0.88rem; color: #cbd5e1; }
    .badge-open {
        background-color: #166534; color: #dcfce7;
        padding: 3px 10px; border-radius: 12px; font-size: 0.78rem; font-weight: 600;
    }
    .badge-closed {
        background-color: #7f1d1d; color: #fee2e2;
        padding: 3px 10px; border-radius: 12px; font-size: 0.78rem; font-weight: 600;
    }
    .footer-box {
        text-align: center; color: #64748b; font-size: 0.85rem;
        margin-top: 28px; padding-top: 12px; border-top: 1px solid #e2e8f0;
    }
</style>
""", unsafe_allow_html=True)

# Load Telegram credentials & Admin PIN from Streamlit Secrets
TG_TOKEN  = st.secrets.get("TELEGRAM_BOT_TOKEN", os.getenv("TELEGRAM_BOT_TOKEN", scanner.TELEGRAM_BOT_TOKEN))
TG_CHAT   = st.secrets.get("TELEGRAM_CHAT_ID", os.getenv("TELEGRAM_CHAT_ID", scanner.TELEGRAM_CHAT_ID))
ADMIN_PIN = str(st.secrets.get("ADMIN_PIN", os.getenv("ADMIN_PIN", "9990"))).strip()

scanner.TELEGRAM_BOT_TOKEN = TG_TOKEN
scanner.TELEGRAM_CHAT_ID   = TG_CHAT


# ==============================================================================
# 2. SIDEBAR CONTROLS, ADMIN PIN UNLOCK & LIVE PARAMETERS
# ==============================================================================
with st.sidebar:
    st.header("⚙️ Scanner Controls")

    st.subheader("1. Markets to Scan")
    scan_indices = st.checkbox("4 Major Indices (Nifty, BankNifty, Fin, Midcap)", value=True)
    scan_fno     = st.checkbox("All NSE F&O Stocks", value=True)
    scan_comm    = st.checkbox("4 Commodities (Gold, Silver, Crude, NatGas)", value=True)

    st.divider()
    st.subheader("2. Filter Thresholds")
    min_rfactor = st.slider(
        "Min R Factor (5m Rising Volume)",
        min_value=1.00, max_value=4.00, value=1.50, step=0.10
    )
    min_adx = st.slider(
        "Min ADX Strength",
        min_value=10.0, max_value=40.0, value=20.0, step=1.0
    )
    min_1h_body = st.slider(
        "1H Crossover Min Candle Body (%)",
        min_value=30, max_value=80, value=50, step=5
    )
    strict_age = st.checkbox(
        "Strict 5m Candle Age Guard",
        value=False,
        help="Enable during live market hours to hide signals older than 5 minutes. Keep unchecked after market hours or on weekends to view last session signals."
    )

    st.divider()
    st.subheader("3. Auto-Refresh")
    auto_refresh = st.checkbox("Auto-Refresh Every 5 Minutes", value=False)
    if st.button("🔄 Force Refresh Data Now", use_container_width=True, key="btn_force_refresh"):
        st.cache_data.clear()
        st.rerun()

    st.divider()
    st.subheader("🔐 Admin Access (Telegram)")
    entered_pin = st.text_input(
        "Enter Admin PIN to unlock Telegram",
        type="password",
        placeholder="Enter PIN",
        key="admin_pin_input"
    )
    is_admin = bool(ADMIN_PIN) and (entered_pin.strip() == ADMIN_PIN)
    if entered_pin:
        if is_admin:
            st.success("🔓 Telegram Buttons Unlocked")
        else:
            st.error("❌ Incorrect Admin PIN")

# Apply user-selected thresholds to scanner module
scanner.MIN_RFACTOR_THRESHOLD = float(min_rfactor)
scanner.ADX_THRESHOLD         = float(min_adx)
scanner.MIN_1H_BODY_RATIO     = float(min_1h_body) / 100.0

if auto_refresh:
    components.html(
        "<script>setTimeout(function(){ window.parent.location.reload(); }, 300000);</script>",
        height=0
    )


# ==============================================================================
# 3. CACHED DATA FETCHING & SCAN EXECUTION
# ==============================================================================
@st.cache_data(ttl=240, show_spinner=False)
def cached_fno_list() -> list[str]:
    return scanner.get_only_fno_symbols()


@st.cache_data(ttl=240, show_spinner=False)
def run_cached_5m_portal(
    fno_tuple: tuple[str, ...],
    inc_idx: bool,
    inc_fno: bool,
    inc_comm: bool,
    rf_val: float,
    adx_val: float,
    age_guard: bool
) -> list[dict]:
    scanner.MIN_RFACTOR_THRESHOLD = rf_val
    scanner.ADX_THRESHOLD         = adx_val
    results = []

    if inc_comm:
        try:
            comm_df = yf.download(
                tickers=list(scanner.COMMODITY_FUTURES.values()), period="30d", interval="5m",
                group_by="ticker", auto_adjust=False, threads=True, progress=False
            )
            for name, tk in scanner.COMMODITY_FUTURES.items():
                df_one = scanner.extract_ticker_df(comm_df, tk)
                if not df_one.empty:
                    res = scanner.evaluate_5m_v14(name, df_one, asset_type="COMMODITY", enforce_age_guard=age_guard)
                    if res:
                        results.append(res)
        except Exception:
            pass

    if inc_idx:
        try:
            idx_df = yf.download(
                tickers=list(scanner.MAJOR_INDICES.values()), period="30d", interval="5m",
                group_by="ticker", auto_adjust=False, threads=True, progress=False
            )
            for name, tk in scanner.MAJOR_INDICES.items():
                df_one = scanner.extract_ticker_df(idx_df, tk)
                if not df_one.empty:
                    res = scanner.evaluate_5m_v14(name, df_one, asset_type="INDEX", enforce_age_guard=age_guard)
                    if res:
                        results.append(res)
        except Exception:
            pass

    if inc_fno and fno_tuple:
        fno_list = list(fno_tuple)
        for start in range(0, len(fno_list), scanner.BATCH_SIZE):
            batch = fno_list[start : start + scanner.BATCH_SIZE]
            tickers = [f"{s}.NS" for s in batch]
            try:
                batch_df = yf.download(
                    tickers=tickers, period="30d", interval="5m",
                    group_by="ticker", auto_adjust=False, threads=True, progress=False
                )
                for sym in batch:
                    df_sym = scanner.extract_ticker_df(batch_df, f"{sym}.NS")
                    if not df_sym.empty:
                        res = scanner.evaluate_5m_v14(sym, df_sym, asset_type="STOCK", enforce_age_guard=age_guard)
                        if res:
                            results.append(res)
            except Exception:
                pass

    return results


@st.cache_data(ttl=600, show_spinner=False)
def run_cached_1h_portal(
    fno_tuple: tuple[str, ...],
    inc_idx: bool,
    inc_fno: bool,
    inc_comm: bool,
    adx_val: float,
    body_ratio_val: float,
    age_guard: bool
) -> list[dict]:
    scanner.ADX_THRESHOLD     = adx_val
    scanner.MIN_1H_BODY_RATIO = body_ratio_val
    results = []

    if inc_comm:
        try:
            comm_df = yf.download(
                tickers=list(scanner.COMMODITY_FUTURES.values()), period="60d", interval="15m",
                group_by="ticker", auto_adjust=False, threads=True, progress=False
            )
            for name, tk in scanner.COMMODITY_FUTURES.items():
                df_one = scanner.extract_ticker_df(comm_df, tk)
                if not df_one.empty:
                    res = scanner.evaluate_1h_crossover(name, df_one, asset_type="COMMODITY", enforce_age_guard=age_guard)
                    if res:
                        results.append(res)
        except Exception:
            pass

    if inc_idx:
        try:
            idx_df = yf.download(
                tickers=list(scanner.MAJOR_INDICES.values()), period="60d", interval="15m",
                group_by="ticker", auto_adjust=False, threads=True, progress=False
            )
            for name, tk in scanner.MAJOR_INDICES.items():
                df_one = scanner.extract_ticker_df(idx_df, tk)
                if not df_one.empty:
                    res = scanner.evaluate_1h_crossover(name, df_one, asset_type="INDEX", enforce_age_guard=age_guard)
                    if res:
                        results.append(res)
        except Exception:
            pass

    if inc_fno and fno_tuple:
        fno_list = list(fno_tuple)
        for start in range(0, len(fno_list), scanner.BATCH_SIZE):
            batch = fno_list[start : start + scanner.BATCH_SIZE]
            tickers = [f"{s}.NS" for s in batch]
            try:
                batch_df = yf.download(
                    tickers=tickers, period="60d", interval="15m",
                    group_by="ticker", auto_adjust=False, threads=True, progress=False
                )
                for sym in batch:
                    df_sym = scanner.extract_ticker_df(batch_df, f"{sym}.NS")
                    if not df_sym.empty:
                        res = scanner.evaluate_1h_crossover(sym, df_sym, asset_type="STOCK", enforce_age_guard=age_guard)
                        if res:
                            results.append(res)
            except Exception:
                pass

    return results


# ==============================================================================
# 4. TELEGRAM MESSAGE BUILDERS (EXACT FORMAT)
# ==============================================================================
def dispatch_5m_telegram(signals: list[dict], now_str: str):
    if not signals:
        return
    comm  = [s for s in signals if s["Type"] == "COMMODITY"]
    idx   = [s for s in signals if s["Type"] == "INDEX"]
    buys  = sorted([s for s in signals if s["Type"] == "STOCK" and s["Side"] == "BUY"],  key=lambda x: x["R_Factor"] or 0, reverse=True)
    sells = sorted([s for s in signals if s["Type"] == "STOCK" and s["Side"] == "SELL"], key=lambda x: x["R_Factor"] or 0, reverse=True)

    lines = [f"⚡ *5 Minute Live Alert*", f"🕒 {now_str}", "━━━━━━━━━━━━━━━━━━━━"]
    if comm:
        lines.append(f"🛢️ *COMMODITY FUTURES ({len(comm)})*")
        for s in comm:
            icon = "🟢" if s["Side"] == "BUY" else "🔴"
            rf_txt = f" | R Factor: `{s['R_Factor']} ↑`" if s.get("R_Factor") is not None else ""
            lines.append(
                f"{icon} *{s['Symbol']}* — *{s['Side']}* @ `${s['LTP']}`{rf_txt}\n"
                f"  SL: `${s['SL']}` | TP 1: `${s['TP1']}` | TP 2: `${s['TP2']}` | ADX: `{s['ADX']}`"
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
    scanner.send_telegram_text("\n".join(lines))


def dispatch_1h_telegram(signals: list[dict], now_str: str):
    if not signals:
        return
    comm  = [s for s in signals if s["Type"] == "COMMODITY"]
    idx   = [s for s in signals if s["Type"] == "INDEX"]
    buys  = sorted([s for s in signals if s["Type"] == "STOCK" and s["Side"] == "BUY"],  key=lambda x: x["Symbol"])
    sells = sorted([s for s in signals if s["Type"] == "STOCK" and s["Side"] == "SELL"], key=lambda x: x["Symbol"])

    lines = [
        f"🚀 *1 Hour Scan*",
        f"🕒 {now_str}",
        f"📌 Rule: 60m 30 EMA × 30m 200 EMA Crossover (Body ≥ {min_1h_body}%)",
        "━━━━━━━━━━━━━━━━━━━━"
    ]
    if comm:
        lines.append(f"🛢️ *COMMODITY FUTURES ({len(comm)})*")
        for s in comm:
            icon = "🟢" if s["Side"] == "BUY" else "🔴"
            arrow = "↑" if s["Side"] == "BUY" else "↓"
            lines.append(
                f"{icon} *{s['Symbol']}* — *{s['Side']} CROSS {arrow}* @ `${s['LTP']}`\n"
                f"  • 60m 30 EMA: `{s['EMA30_60m']}` | 30m 200 EMA: `{s['EMA200_30m']}` | ADX: `{s['ADX']}`\n"
                f"  • SL: `${s['SL']}` | TP 1: `${s['TP1']}` | TP 2: `${s['TP2']}`"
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
                f"• *{s['Symbol']}* @ ₹{s['LTP']}\n"
                f"  60m 30 EMA: `{s['EMA30_60m']}` | 30m 200 EMA: `{s['EMA200_30m']}` | ADX: `{s['ADX']}`\n"
                f"  SL: `₹{s['SL']}` | TP 1: `₹{s['TP1']}` | TP 2: `₹{s['TP2']}`"
            )
    if sells:
        if buys:
            lines.append("────────────────────")
        lines.append(f"🔴 *F&O STOCKS 1H SELL CROSSOVER ({len(sells)})*")
        for s in sells:
            lines.append(
                f"• *{s['Symbol']}* @ ₹{s['LTP']}\n"
                f"  60m 30 EMA: `{s['EMA30_60m']}` | 30m 200 EMA: `{s['EMA200_30m']}` | ADX: `{s['ADX']}`\n"
                f"  SL: `₹{s['SL']}` | TP 1: `₹{s['TP1']}` | TP 2: `₹{s['TP2']}`"
            )

    lines.append("━━━━━━━━━━━━━━━━━━━━\n_Created by R.Modak, Chandrakona Town_")
    scanner.send_telegram_text("\n".join(lines))


# ==============================================================================
# 5. TABLE FORMATTING HELPER
# ==============================================================================
def style_signal_table(df: pd.DataFrame, is_1h: bool = False):
    if df.empty:
        return df
    out = df.copy()
    out["Side"] = out["Side"].map({"BUY": "🟢 BUY", "SELL": "🔴 SELL"})
    if is_1h:
        cols = ["Symbol", "Side", "LTP", "EMA30_60m", "EMA200_30m", "ADX", "SL", "TP1", "TP2", "Candle_IST"]
        rename_map = {
            "EMA30_60m": "60m 30 EMA",
            "EMA200_30m": "30m 200 EMA",
            "TP1": "TP 1",
            "TP2": "TP 2",
            "Candle_IST": "Candle (IST)"
        }
    else:
        cols = ["Symbol", "Side", "LTP", "R_Factor", "ADX", "SL", "TP1", "TP2", "Candle_IST"]
        rename_map = {
            "R_Factor": "R Factor",
            "TP1": "TP 1",
            "TP2": "TP 2",
            "Candle_IST": "Candle (IST)"
        }
    avail = [c for c in cols if c in out.columns]
    out = out[avail].rename(columns=rename_map)
    if "R Factor" in out.columns:
        out["R Factor"] = out["R Factor"].apply(lambda x: f"{x:.2f}x ↑" if pd.notna(x) else "Index")
    return out


# ==============================================================================
# 6. MAIN PORTAL LAYOUT
# ==============================================================================
now_ist = datetime.now(scanner.IST)
now_str = now_ist.strftime("%d-%b-%Y %I:%M %p IST")
nse_open = scanner.is_nse_market_open(now_ist)
mcx_open = scanner.is_mcx_market_open(now_ist)

nse_badge = '<span class="badge-open">NSE OPEN</span>' if nse_open else '<span class="badge-closed">NSE CLOSED</span>'
mcx_badge = '<span class="badge-open">COMMODITIES OPEN</span>' if mcx_open else '<span class="badge-closed">COMMODITIES CLOSED</span>'

st.markdown(f"""
<div class="portal-header">
    <h2>📊 Live Market Scanner Portal — 5 Minute Live Alert & 1 Hour Scan</h2>
    <p>🕒 {now_str} &nbsp;|&nbsp; {nse_badge} &nbsp; {mcx_badge}</p>
</div>
""", unsafe_allow_html=True)

fno_symbols = cached_fno_list() if scan_fno else []

with st.spinner("Scanning 4 Major Indices, NSE F&O Stocks & 4 Commodity Futures..."):
    signals_5m = run_cached_5m_portal(
        tuple(fno_symbols), scan_indices, scan_fno, scan_comm,
        float(min_rfactor), float(min_adx), strict_age
    )
    signals_1h = run_cached_1h_portal(
        tuple(fno_symbols), scan_indices, scan_fno, scan_comm,
        float(min_adx), float(min_1h_body) / 100.0, strict_age
    )

# Top KPI Summary Row
m1, m2, m3, m4 = st.columns(4)
m1.metric("⚡ 5M Live Signals", len(signals_5m))
m2.metric("🚀 1H Crossover Signals", len(signals_1h))
m3.metric("🟢 Total BUY Signals", sum(1 for s in (signals_5m + signals_1h) if s["Side"] == "BUY"))
m4.metric("🔴 Total SELL Signals", sum(1 for s in (signals_5m + signals_1h) if s["Side"] == "SELL"))

tab_5m, tab_1h = st.tabs(["⚡ 5 Minute Live Alert", "🚀 1 Hour Scan"])

# ------------------------------------------------------------------------------
# TAB 1: 5 MINUTE LIVE ALERT
# ------------------------------------------------------------------------------
with tab_5m:
    col_f1, col_b1, col_b2 = st.columns([2, 1, 1])
    with col_f1:
        side_filter_5m = st.radio("Filter 5M Direction:", ["All", "BUY Only", "SELL Only"], horizontal=True, key="f5m")
    with col_b1:
        if is_admin:
            if st.button("📤 Send 5M Alert to Telegram", use_container_width=True, disabled=(len(signals_5m) == 0), key="tg_5m_send"):
                dispatch_5m_telegram(signals_5m, now_str)
                st.success("5 Minute Live Alert sent to Telegram!")
        else:
            st.button(
                "🔒 Telegram Locked (Admin Only)",
                use_container_width=True,
                disabled=True,
                key="tg_5m_locked",
                help="Enter Admin PIN in the sidebar to unlock Telegram dispatch"
            )
    with col_b2:
        if signals_5m:
            csv_5m = pd.DataFrame(signals_5m).to_csv(index=False).encode("utf-8")
            st.download_button("📥 Download 5M CSV", csv_5m, "5m_live_alert.csv", "text/csv", use_container_width=True, key="csv_5m_dl")

    filtered_5m = signals_5m
    if side_filter_5m == "BUY Only":
        filtered_5m = [s for s in signals_5m if s["Side"] == "BUY"]
    elif side_filter_5m == "SELL Only":
        filtered_5m = [s for s in signals_5m if s["Side"] == "SELL"]

    if not filtered_5m:
        st.info("No 5-minute BUY or SELL signals matched the current filters.")
    else:
        df_5m_all = pd.DataFrame(filtered_5m)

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
            st.subheader(f"📈 NSE F&O Stocks — Rising R Factor ({len(df_5m_stk)})")
            st.dataframe(style_signal_table(df_5m_stk, is_1h=False), use_container_width=True, hide_index=True)

# ------------------------------------------------------------------------------
# TAB 2: 1 HOUR SCAN
# ------------------------------------------------------------------------------
with tab_1h:
    col_f2, col_b3, col_b4 = st.columns([2, 1, 1])
    with col_f2:
        side_filter_1h = st.radio("Filter 1H Crossover:", ["All", "BUY Only", "SELL Only"], horizontal=True, key="f1h")
    with col_b3:
        if is_admin:
            if st.button("📤 Send 1H Scan to Telegram", use_container_width=True, disabled=(len(signals_1h) == 0), key="tg_1h_send"):
                dispatch_1h_telegram(signals_1h, now_str)
                st.success("1 Hour Scan sent to Telegram!")
        else:
            st.button(
                "🔒 Telegram Locked (Admin Only)",
                use_container_width=True,
                disabled=True,
                key="tg_1h_locked",
                help="Enter Admin PIN in the sidebar to unlock Telegram dispatch"
            )
    with col_b4:
        if signals_1h:
            csv_1h = pd.DataFrame(signals_1h).to_csv(index=False).encode("utf-8")
            st.download_button("📥 Download 1H CSV", csv_1h, "1h_scan_signals.csv", "text/csv", use_container_width=True, key="csv_1h_dl")

    filtered_1h = signals_1h
    if side_filter_1h == "BUY Only":
        filtered_1h = [s for s in signals_1h if s["Side"] == "BUY"]
    elif side_filter_1h == "SELL Only":
        filtered_1h = [s for s in signals_1h if s["Side"] == "SELL"]

    if not filtered_1h:
        st.info("No 1-hour EMA crossover BUY or SELL signals matched the current filters.")
    else:
        df_1h_all = pd.DataFrame(filtered_1h)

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

st.markdown('<div class="footer-box">Created by R.Modak, Chandrakona Town</div>', unsafe_allow_html=True)
