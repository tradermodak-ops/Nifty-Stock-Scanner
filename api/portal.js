// MoneyFlow Portal v17.0 — Vercel Serverless API
// Features: 1-Minute Live Option Chain OI & Writer Trap/Unwinding Engine (50s Server Cache)
//           Real-Time Indicator Webhook (Stocks/Index/Futures/Options + RVOL + IST Timestamp)
//           User Access Manager (Username, Password, Expiry, Block/Unblock) + Global Locked Admin Config
//           Filtered MCX Commodities (Gold/GoldM, Crudeoil/CrudeoilM, NaturalGas/NatGasMini only)
// Created by R.Modak, Chandrakona Town

const crypto = require("crypto");

const TG_TOKEN       = (process.env.TELEGRAM_BOT_TOKEN || "").trim();
const TG_CHAT        = (process.env.TELEGRAM_CHAT_ID || "").trim();
const ADMIN_PIN      = (process.env.ADMIN_PIN || "9990").trim();
const WEBHOOK_SECRET = (process.env.WEBHOOK_SECRET || ADMIN_PIN).trim();
const GITHUB_TOKEN   = (process.env.GITHUB_TOKEN || "").trim();
const GITHUB_REPO    = (process.env.GITHUB_REPO || "tradermodak-ops/Nifty-Stock-Scanner").trim();
const SESSION_SECRET = (process.env.SESSION_SECRET || `${ADMIN_PIN}|${TG_TOKEN}|mf_v16_secret`).trim();

const JOURNAL_FILE     = "trade_journal.csv";
const PORTAL_DATA_FILE = "portal_data.json";
const TOKEN_VAULT_FILE = "upstox_token.enc";
const CONFIG_FILE      = "portal_config.json";
const USERS_FILE       = "portal_users.json";
const TV_SIGNALS_FILE  = "tv_signals.json";

const JOURNAL_COLUMNS = [
  "Signal_ID","Date_IST","Candle_Time_IST","Logged_At_IST","Timeframe","Type","Sector","Symbol","Side",
  "Setup_Score","Setup_Grade","Signal_Price","Entry_Status","Entry_Price_5EMA","Entry_Time_IST",
  "SL","TP1","TP2","Breakeven_SL","Max_Move_Pts","Dist_To_TP1_Before_SL","EOD_PnL_Pts",
  "R_Factor","ADX","Telegram_Sent","Trade_Tag","Alert_Note"
];

const DEFAULT_CONFIG = {
  config_version: 1,
  sentiment_mode: "ALL",
  top_sectors: 5,
  min_rvol: 0.0,
  risk_per_trade: 1000,
  link_sectors: true,
  nse_open: "09:15",
  nse_close: "15:30",
  mcx_open: "09:00",
  mcx_close: "23:55",
  tv_layout: "",
  send_headsup_alerts: false,
  send_status_alerts: true,
  send_eod_summary: true,
  default_audio_alert: true,
  live_5s_default: true,
  data_source_pref: "AUTO"
};

let cachedToken      = { token: null, meta: {}, ts: 0 };
let cachedCfg        = { data: null, ts: 0 };
let cachedUsers      = { data: null, sha: null, ts: 0 };
let cachedTv         = { data: [], ver: 0, ts: 0 };
let cachedPortalBase = { data: null, ts: 0 };
let cachedLiveOi     = { data: null, ts: 0, date_iso: "", updated_at_ist: "" };
let liveOiPeaks      = { date_iso: "", peaks: {} };

function safeJsonParse(txt, fallback) {
  try { return txt ? JSON.parse(txt) : fallback; } catch (e) { return fallback; }
}

// --- PASSWORD HASHING (SCRYPT) & HMAC SESSION TOKENS ---
function hashPassword(pw) {
  const salt = crypto.randomBytes(16).toString("hex");
  const hash = crypto.scryptSync(String(pw), salt, 32).toString("hex");
  return `${salt}:${hash}`;
}
function verifyPassword(pw, stored) {
  try {
    const [salt, hashHex] = String(stored || "").split(":");
    if (!salt || !hashHex) return false;
    const derived = crypto.scryptSync(String(pw), salt, 32);
    const expected = Buffer.from(hashHex, "hex");
    return derived.length === expected.length && crypto.timingSafeEqual(derived, expected);
  } catch (e) { return false; }
}
function b64url(buf) {
  return Buffer.from(buf).toString("base64").replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}
function signSession(payload) {
  const body = b64url(JSON.stringify({ ...payload, exp: Date.now() + 7 * 86400000 }));
  const sig = b64url(crypto.createHmac("sha256", SESSION_SECRET).update(body).digest());
  return `${body}.${sig}`;
}
function verifySessionToken(tok) {
  try {
    const [body, sig] = String(tok || "").split(".");
    if (!body || !sig) return null;
    const expected = b64url(crypto.createHmac("sha256", SESSION_SECRET).update(body).digest());
    const a = Buffer.from(sig), b = Buffer.from(expected);
    if (a.length !== b.length || !crypto.timingSafeEqual(a, b)) return null;
    const data = JSON.parse(Buffer.from(body.replace(/-/g, "+").replace(/_/g, "/"), "base64").toString("utf8"));
    if (!data?.exp || Date.now() > data.exp) return null;
    return data;
  } catch (e) { return null; }
}

// --- FERNET ENCRYPTION FOR UPSTOX TOKEN ---
function deriveKeys(secret) {
  const d = crypto.createHash("sha256").update(secret, "utf8").digest();
  return { sign: d.subarray(0, 16), enc: d.subarray(16, 32) };
}
function fernetEncrypt(pt, secret) {
  const { sign, enc } = deriveKeys(secret), v = Buffer.from([0x80]), ts = Buffer.alloc(8);
  ts.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 1000)));
  const iv = crypto.randomBytes(16), c = crypto.createCipheriv("aes-128-cbc", enc, iv);
  const ct = Buffer.concat([c.update(pt, "utf8"), c.final()]), pl = Buffer.concat([v, ts, iv, ct]);
  const mac = crypto.createHmac("sha256", sign).update(pl).digest();
  return Buffer.concat([pl, mac]).toString("base64").replace(/\+/g, "-").replace(/\//g, "_");
}
function fernetDecrypt(tok, secret) {
  const { sign, enc } = deriveKeys(secret), raw = Buffer.from(tok.replace(/-/g, "+").replace(/_/g, "/"), "base64");
  if (raw.length < 57 || raw[0] !== 0x80) throw new Error("Bad Fernet");
  const pl = raw.subarray(0, raw.length - 32), mac = raw.subarray(raw.length - 32);
  if (!crypto.timingSafeEqual(mac, crypto.createHmac("sha256", sign).update(pl).digest())) throw new Error("HMAC mismatch");
  const dc = crypto.createDecipheriv("aes-128-cbc", enc, raw.subarray(9, 25));
  return Buffer.concat([dc.update(raw.subarray(25, raw.length - 32)), dc.final()]).toString("utf8").trim();
}

// --- GITHUB REST HELPERS ---
function ghHdr() {
  const h = { Accept: "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "MoneyFlow-v17.0" };
  if (GITHUB_TOKEN) h.Authorization = `Bearer ${GITHUB_TOKEN}`;
  return h;
}
async function ghGet(fn) {
  const r = await fetch(`https://api.github.com/repos/${GITHUB_REPO}/contents/${fn}?t=${Date.now()}`, { headers: ghHdr() });
  if (!r.ok) return { text: null, sha: null };
  const j = await r.json();
  return { text: Buffer.from(j.content || "", "base64").toString("utf8"), sha: j.sha || null };
}
async function ghPut(fn, str, msg, sha = null) {
  if (!GITHUB_TOKEN) return { ok: false, error: "GITHUB_TOKEN missing" };
  const fileSha = sha || (await ghGet(fn)).sha;
  const body = { message: msg, content: Buffer.from(str, "utf8").toString("base64"), branch: "main" };
  if (fileSha) body.sha = fileSha;
  const r = await fetch(`https://api.github.com/repos/${GITHUB_REPO}/contents/${fn}`, {
    method: "PUT", headers: { ...ghHdr(), "Content-Type": "application/json" }, body: JSON.stringify(body)
  });
  return r.ok ? { ok: true } : { ok: false, error: `GitHub HTTP ${r.status}` };
}

// --- IST TIME HELPERS ---
function istTodayIso() {
  return new Date(Date.now() + 5.5 * 3600000).toISOString().slice(0, 10);
}
function istNow() {
  const d = new Date(Date.now() + 5.5 * 3600000);
  const mo = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];
  const dd = String(d.getUTCDate()).padStart(2, "0"), yy = d.getUTCFullYear();
  let hr = d.getUTCHours(); const mn = String(d.getUTCMinutes()).padStart(2, "0"), ap = hr >= 12 ? "PM" : "AM"; hr = hr % 12 || 12;
  return {
    display: `${dd}-${mo[d.getUTCMonth()]}-${yy} ${String(hr).padStart(2, "0")}:${mn} ${ap} IST`,
    short: `${dd}-${mo[d.getUTCMonth()]} ${String(hr).padStart(2, "0")}:${mn} ${ap} IST`,
    candle: `${dd}-${mo[d.getUTCMonth()]} ${String(d.getUTCHours()).padStart(2, "0")}:${mn}`,
    iso: `${yy}-${String(d.getUTCMonth() + 1).padStart(2, "0")}-${dd}T${String(d.getUTCHours()).padStart(2, "0")}:${mn}:${String(d.getUTCSeconds()).padStart(2, "0")}+05:30`
  };
}

// --- ASSET TYPE DETECTOR FOR WEBHOOK ---
function detectAssetType(rawSym, explicitType = "") {
  const et = String(explicitType || "").trim().toUpperCase();
  if (["STOCK", "INDEX", "FUTURE", "OPTION", "COMMODITY"].includes(et)) return et;
  const u = String(rawSym || "").toUpperCase();
  if (/\d+(CE|PE)$/.test(u) || /\b(CE|PE|CALL|PUT)\b/.test(u)) return "OPTION";
  if (u.startsWith("MCX:") || /\b(GOLD|GOLDM|CRUDEOIL|CRUDEOILM|NATURALGAS|NATGASMINI)\b/.test(u)) return "COMMODITY";
  if (/FUT$|1!$|2!$/.test(u)) return "FUTURE";
  if (/^(NSE:)?(NIFTY|BANKNIFTY|FINNIFTY|MIDCPNIFTY|CNXFINANCE|NIFTY_MID_SELECT|SENSEX|INDIAVIX|NIFTY 50|BANK NIFTY|FIN NIFTY|MIDCAP NIFTY)$/.test(u)) return "INDEX";
  return "STOCK";
}

// --- LOADERS ---
async function loadConfig(fresh = false) {
  if (!fresh && cachedCfg.data && (Date.now() - cachedCfg.ts) < 12000) return cachedCfg.data;
  const { text } = await ghGet(CONFIG_FILE);
  const parsed = safeJsonParse(text, {});
  const merged = { ...DEFAULT_CONFIG, ...(parsed && typeof parsed === "object" ? parsed : {}) };
  cachedCfg = { data: merged, ts: Date.now() };
  return merged;
}
async function loadUsers(fresh = false) {
  if (!fresh && cachedUsers.data && (Date.now() - cachedUsers.ts) < 20000) return cachedUsers;
  const { text, sha } = await ghGet(USERS_FILE);
  const arr = safeJsonParse(text, []);
  cachedUsers = { data: Array.isArray(arr) ? arr : [], sha, ts: Date.now() };
  return cachedUsers;
}
async function loadTvSignals(fresh = false) {
  if (!fresh && (Date.now() - cachedTv.ts) < 8000) return cachedTv;
  const { text } = await ghGet(TV_SIGNALS_FILE);
  const parsed = safeJsonParse(text, { ver: 0, signals: [] });
  const arr = Array.isArray(parsed) ? parsed : (Array.isArray(parsed.signals) ? parsed.signals : []);
  const ver = Number(parsed.ver || (arr[0]?.ts || 0));
  cachedTv = { data: arr, ver, ts: Date.now() };
  return cachedTv;
}
async function loadPortalBase(fresh = false) {
  if (!fresh && cachedPortalBase.data && (Date.now() - cachedPortalBase.ts) < 45000) return cachedPortalBase.data;
  const { text } = await ghGet(PORTAL_DATA_FILE);
  const parsed = safeJsonParse(text, null);
  if (parsed) cachedPortalBase = { data: parsed, ts: Date.now() };
  return parsed;
}
function isUserExpired(u) {
  return Boolean(u?.expiry && String(u.expiry).trim() && istTodayIso() > String(u.expiry).trim());
}
async function authenticateRequest(req, body = {}) {
  const hdr = String(req.headers.authorization || "");
  const tok = hdr.startsWith("Bearer ") ? hdr.slice(7).trim() : String(req.query.token || body.session_token || "").trim();
  const sess = verifySessionToken(tok);
  if (!sess) return { ok: false, error: "Session missing or expired. Please login again." };
  if (sess.role === "admin") return { ok: true, role: "admin", username: "Admin" };
  if (sess.role === "user") {
    const { data: users } = await loadUsers(false);
    const u = users.find(x => String(x.username).toLowerCase() === String(sess.username).toLowerCase());
    if (!u) return { ok: false, error: "Your account has been removed." };
    if (u.active === false) return { ok: false, error: "Your account is blocked. Please contact Admin." };
    if (isUserExpired(u)) return { ok: false, error: `Your access expired on ${u.expiry}.` };
    return { ok: true, role: "user", username: u.username, expiry: u.expiry || "" };
  }
  return { ok: false, error: "Invalid session." };
}

// --- UPSTOX QUOTES & 1-MINUTE LIVE OI ENGINE ---
function calcDaysLeft(meta) {
  if (!meta?.updated_iso) return null;
  const exp = new Date(meta.updated_iso).getTime() + Number(meta.validity_days || 30) * 86400000;
  return Math.max(0, Math.ceil((exp - Date.now()) / 86400000));
}
async function loadToken(fresh = false) {
  if (!fresh && cachedToken.token && (Date.now() - cachedToken.ts) < 120000) return cachedToken;
  try {
    const { text } = await ghGet(TOKEN_VAULT_FILE);
    if (text && TG_TOKEN) {
      const m = JSON.parse(text);
      if (m.enc) { cachedToken = { token: fernetDecrypt(m.enc, TG_TOKEN), meta: m, ts: Date.now() }; return cachedToken; }
    }
  } catch (e) {}
  const envT = (process.env.UPSTOX_ACCESS_TOKEN || "").trim();
  if (envT) { cachedToken = { token: envT, meta: { updated_at_ist: "Vercel Env", validity_days: 30 }, ts: Date.now() }; return cachedToken; }
  return { token: null, meta: {}, ts: Date.now() };
}
async function valUpstox(tok) {
  try {
    const d0 = istTodayIso(), d7 = new Date(Date.now() + 5.5 * 3600000 - 7 * 86400000).toISOString().slice(0, 10);
    const r = await fetch(`https://api.upstox.com/v3/historical-candle/${encodeURIComponent("NSE_INDEX|Nifty 50")}/days/1/${d0}/${d7}`, {
      headers: { Accept: "application/json", Authorization: `Bearer ${tok}` }
    });
    return (r.ok && (await r.json()).status === "success") ? { ok: true } : { ok: false, error: `HTTP ${r.status}` };
  } catch (e) { return { ok: false, error: e.message }; }
}
async function upQuotesFull(keys, tok) {
  const out = {};
  const uniq = [...new Set(keys.filter(Boolean))];
  for (let i = 0; i < uniq.length; i += 200) {
    try {
      const r = await fetch(`https://api.upstox.com/v2/market-quote/quotes?instrument_key=${encodeURIComponent(uniq.slice(i, i + 200).join(","))}`, {
        headers: { Accept: "application/json", Authorization: `Bearer ${tok}` }
      });
      if (r.ok) {
        const body = await r.json();
        for (const it of Object.values(body.data || {})) {
          if (!it || !it.instrument_token) continue;
          const ltp = Number(it.last_price || 0);
          const pc = it.net_change != null ? ltp - Number(it.net_change) : Number((it.ohlc || {}).close || (it.ohlc || {}).open || ltp);
          out[it.instrument_token] = {
            ltp: +ltp.toFixed(3),
            chg_pct: +(pc > 0 && ltp > 0 ? ((ltp - pc) / pc) * 100 : 0).toFixed(2),
            vol: Number(it.volume || 0),
            oi: Number(it.oi || 0),
            oi_day_high: Number(it.oi_day_high || 0),
            oi_day_low: Number(it.oi_day_low || 0)
          };
        }
      }
    } catch (e) {}
  }
  return out;
}

// 1-Minute Live Option Chain OI Updater (Updates all 5 Indices + 6 MCX in 2 batch calls with 50s server cache)
async function fetchLiveOptionChains1m(tok, force = false) {
  const todayIso = istTodayIso();
  if (liveOiPeaks.date_iso !== todayIso) {
    liveOiPeaks = { date_iso: todayIso, peaks: {} };
  }
  if (!force && cachedLiveOi.data && cachedLiveOi.date_iso === todayIso && (Date.now() - cachedLiveOi.ts) < 50000) {
    return { ok: true, option_chain_bias: cachedLiveOi.data, updated_at_ist: cachedLiveOi.updated_at_ist, source: "Upstox 1m Cache", cached: true };
  }

  const baseData = await loadPortalBase(false);
  const baseOc = baseData?.option_chain_bias;
  if (!baseOc || typeof baseOc !== "object" || !Object.keys(baseOc).length) {
    return { ok: false, error: "Base option chain not ready yet." };
  }
  if (!tok) {
    return { ok: true, option_chain_bias: baseOc, updated_at_ist: baseData.updated_at_ist || istNow().short, source: "Snapshot", cached: true };
  }

  const ikeys = [];
  const ikMap = baseData.instrument_keys || {};
  for (const [sym, oc] of Object.entries(baseOc)) {
    if (!oc || !Array.isArray(oc.strikes)) continue;
    const spotKey = oc.spot_ikey || ikMap[sym];
    if (spotKey) ikeys.push(spotKey);
    for (const st of oc.strikes) {
      if (st.ce_ikey) ikeys.push(st.ce_ikey);
      if (st.pe_ikey) ikeys.push(st.pe_ikey);
    }
  }
  if (!ikeys.length) {
    return { ok: true, option_chain_bias: baseOc, updated_at_ist: baseData.updated_at_ist || istNow().short, source: "Snapshot (Run v17 Scanner for 1m OI)", cached: true };
  }

  const qmap = await upQuotesFull(ikeys, tok);
  const tsIst = istNow().short;
  const updated = {};

  for (const [sym, oc] of Object.entries(baseOc)) {
    if (!oc || !Array.isArray(oc.strikes)) continue;
    const spotKey = oc.spot_ikey || ikMap[sym];
    const sq = spotKey ? qmap[spotKey] : null;
    const spot = (sq && sq.ltp > 0) ? +sq.ltp.toFixed(2) : Number(oc.spot || 0);

    let ceOiTot = 0, peOiTot = 0, ceChgTot = 0, peChgTot = 0;
    const nextStrikes = oc.strikes.map(st => {
      const cq = st.ce_ikey ? qmap[st.ce_ikey] : null;
      const pq = st.pe_ikey ? qmap[st.pe_ikey] : null;

      const oldCeOi = Number(st.ce_oi || 0);
      const oldPeOi = Number(st.pe_oi || 0);
      const ceOi = (cq && cq.oi >= 0 && (cq.oi > 0 || cq.ltp > 0)) ? cq.oi : oldCeOi;
      const peOi = (pq && pq.oi >= 0 && (pq.oi > 0 || pq.ltp > 0)) ? pq.oi : oldPeOi;
      const ceLtp = (cq && cq.ltp > 0) ? +cq.ltp.toFixed(2) : Number(st.ce_ltp || 0);
      const peLtp = (pq && pq.ltp > 0) ? +pq.ltp.toFixed(2) : Number(st.pe_ltp || 0);

      // Exact Change in OI relative to previous session (preserves prev_oi baseline seamlessly)
      const cePrev = (st.ce_prev_oi != null) ? Number(st.ce_prev_oi) : (oldCeOi - Number(st.ce_chg || 0));
      const pePrev = (st.pe_prev_oi != null) ? Number(st.pe_prev_oi) : (oldPeOi - Number(st.pe_chg || 0));
      const ceChg = Math.round(ceOi - cePrev);
      const peChg = Math.round(peOi - pePrev);

      // Market Open OI & Intraday Peak OI tracking
      const ceOpen = Number(st.ce_open_oi != null ? st.ce_open_oi : (oldCeOi || ceOi));
      const peOpen = Number(st.pe_open_oi != null ? st.pe_open_oi : (oldPeOi || peOi));

      const cePkKey = `${sym}|${st.strike}|CE`;
      const pePkKey = `${sym}|${st.strike}|PE`;
      const cePeak = Math.max(
        Number(st.ce_peak_oi || 0),
        Number(liveOiPeaks.peaks[cePkKey] || 0),
        ceOi, ceOpen,
        Number(cq?.oi_day_high || 0)
      );
      const pePeak = Math.max(
        Number(st.pe_peak_oi || 0),
        Number(liveOiPeaks.peaks[pePkKey] || 0),
        peOi, peOpen,
        Number(pq?.oi_day_high || 0)
      );
      liveOiPeaks.peaks[cePkKey] = cePeak;
      liveOiPeaks.peaks[pePkKey] = pePeak;

      const ceFade = cePeak > 0 ? +(((cePeak - ceOi) / cePeak) * 100).toFixed(1) : 0;
      const peFade = pePeak > 0 ? +(((pePeak - peOi) / pePeak) * 100).toFixed(1) : 0;

      ceOiTot += ceOi;
      peOiTot += peOi;
      ceChgTot += ceChg;
      peChgTot += peChg;

      return {
        ...st,
        ce_ltp: ceLtp,
        ce_oi: Math.round(ceOi),
        ce_chg: ceChg,
        ce_prev_oi: Math.round(cePrev),
        ce_open_oi: Math.round(ceOpen),
        ce_peak_oi: Math.round(cePeak),
        ce_fade_pct: ceFade,
        pe_ltp: peLtp,
        pe_oi: Math.round(peOi),
        pe_chg: peChg,
        pe_prev_oi: Math.round(pePrev),
        pe_open_oi: Math.round(peOpen),
        pe_peak_oi: Math.round(pePeak),
        pe_fade_pct: peFade
      };
    });

    // Identify ATM, Principal Support (max PE OI), Principal Resistance (max CE OI) & Unwinding Traps
    let atmStrike = oc.atm_strike;
    if (spot > 0 && nextStrikes.length) {
      let bestDist = Infinity;
      for (const s of nextStrikes) {
        const d = Math.abs(s.strike - spot);
        if (d < bestDist) { bestDist = d; atmStrike = s.strike; }
      }
      nextStrikes.forEach(s => { s.is_atm = (s.strike === atmStrike); });
    }

    const supRow = nextStrikes.reduce((a, b) => (b.pe_oi > (a?.pe_oi ?? -1) ? b : a), nextStrikes[0]);
    const resRow = nextStrikes.reduce((a, b) => (b.ce_oi > (a?.ce_oi ?? -1) ? b : a), nextStrikes[0]);
    // Also detect peak-based trap on the strike that had the highest peak resistance/support today
    const resPeakRow = nextStrikes.reduce((a, b) => (b.ce_peak_oi > (a?.ce_peak_oi ?? -1) ? b : a), nextStrikes[0]);
    const supPeakRow = nextStrikes.reduce((a, b) => (b.pe_peak_oi > (a?.pe_peak_oi ?? -1) ? b : a), nextStrikes[0]);

    const callUnwind = Boolean(resPeakRow && resPeakRow.ce_peak_oi > 0 && resPeakRow.ce_fade_pct >= 15);
    const putUnwind  = Boolean(supPeakRow && supPeakRow.pe_peak_oi > 0 && supPeakRow.pe_fade_pct >= 15);
    let trapAlert = "", trapNote = "";
    if (callUnwind && (!putUnwind || resPeakRow.ce_fade_pct >= supPeakRow.pe_fade_pct)) {
      trapAlert = "CALL_UNWINDING";
      trapNote = `${resPeakRow.strike} CE -${resPeakRow.ce_fade_pct}% from Peak`;
    } else if (putUnwind) {
      trapAlert = "PUT_UNWINDING";
      trapNote = `${supPeakRow.strike} PE -${supPeakRow.pe_fade_pct}% from Peak`;
    }

    const pcr = ceOiTot > 0 ? +(peOiTot / ceOiTot).toFixed(2) : 0;
    let bias = "NEUTRAL";
    if ((pcr >= 1.15 && peChgTot >= ceChgTot) || (peChgTot > ceChgTot * 1.25 && pcr >= 0.90)) bias = "BULLISH";
    else if ((pcr <= 0.85 && ceChgTot >= peChgTot) || (ceChgTot > peChgTot * 1.25 && pcr <= 1.10)) bias = "BEARISH";

    updated[sym] = {
      ...oc,
      spot,
      atm_strike: atmStrike,
      pcr,
      ce_oi_total: Math.round(ceOiTot),
      pe_oi_total: Math.round(peOiTot),
      ce_oi_chg_total: Math.round(ceChgTot),
      pe_oi_chg_total: Math.round(peChgTot),
      bias,
      support_strike: supRow ? supRow.strike : atmStrike,
      support_oi: supRow ? supRow.pe_oi : 0,
      support_open_oi: supRow ? supRow.pe_open_oi : 0,
      support_peak_oi: supRow ? supRow.pe_peak_oi : 0,
      support_fade_pct: supRow ? supRow.pe_fade_pct : 0,
      resistance_strike: resRow ? resRow.strike : atmStrike,
      resistance_oi: resRow ? resRow.ce_oi : 0,
      resistance_open_oi: resRow ? resRow.ce_open_oi : 0,
      resistance_peak_oi: resRow ? resRow.ce_peak_oi : 0,
      resistance_fade_pct: resRow ? resRow.ce_fade_pct : 0,
      call_unwinding: callUnwind,
      put_unwinding: putUnwind,
      trap_alert: trapAlert,
      trap_note: trapNote,
      timestamp_ist: tsIst,
      strikes: nextStrikes
    };
  }

  cachedLiveOi = { data: updated, ts: Date.now(), date_iso: todayIso, updated_at_ist: tsIst };
  return { ok: true, option_chain_bias: updated, updated_at_ist: tsIst, source: "Upstox Live 1m", cached: false };
}

const YF_MAP = {
  "NIFTY 50":"^NSEI","BANK NIFTY":"^NSEBANK","FIN NIFTY":"NIFTY_FIN_SERVICE.NS","MIDCAP NIFTY":"NIFTY_MID_SELECT.NS",
  "SENSEX":"^BSESN","INDIA VIX":"^INDIAVIX","NIFTY IT":"^CNXIT","NIFTY PHARMA":"^CNXPHARMA","NIFTY AUTO":"^CNXAUTO",
  "NIFTY METAL":"^CNXMETAL","NIFTY FMCG":"^CNXFMCG","NIFTY ENERGY":"^CNXENERGY","NIFTY PSU BANK":"^CNXPSUBANK",
  "NIFTY REALTY":"^CNXREALTY",
  "GOLD (COMEX)":"GC=F","CRUDEOIL (NYMEX)":"CL=F","NATURALGAS (NYMEX)":"NG=F"
};

async function yfQuotes(syms) {
  const out = {};
  const valid = syms.filter(s => YF_MAP[s] || (!s.includes("(MCX)") && !/\d+(CE|PE)$/i.test(s) && !s.includes(" "))).slice(0, 28);
  await Promise.all(valid.map(async s => {
    try {
      const r = await fetch(`https://query1.finance.yahoo.com/v8/finance/chart/${encodeURIComponent(YF_MAP[s] || s + ".NS")}?range=2d&interval=5m`, { headers: { "User-Agent": "Mozilla/5.0" } });
      const m = r.ok && (await r.json())?.chart?.result?.[0]?.meta;
      if (m?.regularMarketPrice) {
        const ltp = +m.regularMarketPrice, pc = +(m.chartPreviousClose || m.previousClose || ltp);
        out[s] = { ltp: +ltp.toFixed(3), chg_pct: +(pc > 0 ? ((ltp - pc) / pc) * 100 : 0).toFixed(2) };
      }
    } catch (e) {}
  }));
  return out;
}

// --- CSV & TELEGRAM ---
function parseCsvLine(ln) {
  const a = []; let cur = "", q = false;
  for (let i = 0; i < ln.length; i++) {
    const c = ln[i];
    if (q) { if (c === '"' && ln[i + 1] === '"') { cur += '"'; i++; } else if (c === '"') q = false; else cur += c; }
    else { if (c === '"') q = true; else if (c === ",") { a.push(cur); cur = ""; } else cur += c; }
  }
  a.push(cur); return a;
}
function parseCsv(txt) {
  const ls = (txt || "").split(/\r?\n/).filter(l => l.trim()); if (ls.length < 2) return [];
  const hs = parseCsvLine(ls[0]).map(x => x.replace(/^\uFEFF/, "").trim());
  return ls.slice(1).map(l => { const v = parseCsvLine(l), o = {}; hs.forEach((h, i) => o[h] = (v[i] || "").trim()); if (!o.Trade_Tag) o.Trade_Tag = "Paper"; return o; });
}
const escCsv = v => { const s = v == null ? "" : String(v); return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s; };
const toCsv = rows => [JOURNAL_COLUMNS.join(","), ...rows.map(r => JOURNAL_COLUMNS.map(c => escCsv(r[c] ?? "")).join(","))].join("\n") + "\n";

async function sendTelegramChunks(text) {
  if (!TG_TOKEN || !TG_CHAT) return { ok: false, error: "Telegram credentials missing" };
  for (let i = 0; i < text.length; i += 3800) {
    const chunk = text.slice(i, i + 3800);
    let r = await fetch(`https://api.telegram.org/bot${TG_TOKEN}/sendMessage`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ chat_id: TG_CHAT, text: chunk, parse_mode: "Markdown" })
    });
    if (r.status === 400) {
      r = await fetch(`https://api.telegram.org/bot${TG_TOKEN}/sendMessage`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ chat_id: TG_CHAT, text: chunk })
      });
    }
    if (!r.ok) return { ok: false, error: `TG HTTP ${r.status}` };
  }
  return { ok: true };
}

// --- MAIN HANDLER ---
module.exports = async (req, res) => {
  res.setHeader("Cache-Control", "no-store");
  try {
    if (req.method === "POST") {
      const b = typeof req.body === "string" ? safeJsonParse(req.body, {}) : (req.body || {});

      // 1. TRADINGVIEW / INDICATOR WEBHOOK
      if (req.query.action === "tv_webhook" || b.action === "tv_webhook") {
        const sec = String(req.query.secret || b.secret || "").trim();
        if (!sec || sec !== WEBHOOK_SECRET) {
          return res.status(401).json({ ok: false, error: "Invalid webhook secret" });
        }
        const rawSym = String(b.symbol || b.ticker || "").trim().toUpperCase();
        const sym = rawSym.replace(/^[A-Z]+:/, "").replace(/1!$/, "").trim();
        if (!sym) return res.status(400).json({ ok: false, error: "Symbol is required" });

        const side = String(b.side || b.signal || b.action_type || "BUY").trim().toUpperCase().includes("SELL") ? "SELL" : "BUY";
        const price = Number(b.price || b.ltp || b.close || 0);
        const rvolRaw = b.rvol !== undefined && b.rvol !== "" ? Number(b.rvol) : null;
        const rvol = (rvolRaw !== null && !isNaN(rvolRaw) && rvolRaw > 0) ? +rvolRaw.toFixed(2) : null;
        const assetType = detectAssetType(rawSym || sym, b.type || b.asset_type);
        const now = istNow();

        const entry = {
          id: `${sym}|${side}|${Date.now()}`,
          ts: Date.now(),
          date_iso: istTodayIso(),
          Candle_IST: now.candle,
          Timestamp_IST: now.short,
          Symbol: sym,
          Raw_Symbol: rawSym || sym,
          Type: assetType,
          Sector: String(b.sector || (assetType === "OPTION" ? "Options" : assetType === "COMMODITY" ? "MCX Commodity" : assetType === "INDEX" ? "Major Index" : assetType === "FUTURE" ? "Futures" : "Indicator")).trim(),
          Side: side,
          LTP: price > 0 ? +price.toFixed(2) : 0,
          Signal_Price: price > 0 ? +price.toFixed(2) : 0,
          Entry_Price_5EMA: price > 0 ? +price.toFixed(2) : null,
          Entry_Status: "INDICATOR",
          R_Factor: rvol,
          Timeframe: String(b.tf || b.interval || "5m").trim(),
          SL: b.sl !== undefined && b.sl !== "" && !isNaN(Number(b.sl)) ? +Number(b.sl).toFixed(2) : "",
          TP1: b.tp1 !== undefined && b.tp1 !== "" && !isNaN(Number(b.tp1)) ? +Number(b.tp1).toFixed(2) : "",
          TP2: b.tp2 !== undefined && b.tp2 !== "" && !isNaN(Number(b.tp2)) ? +Number(b.tp2).toFixed(2) : "",
          Setup_Grade: "TV",
          Setup_Score: "",
          Source: "TradingView Indicator",
          Alert_Note: String(b.note || b.strategy || "MoneyFlow Pro (v16)").trim()
        };

        const { text, sha } = await ghGet(TV_SIGNALS_FILE);
        const prev = safeJsonParse(text, { ver: 0, signals: [] });
        const arr = Array.isArray(prev) ? prev : (Array.isArray(prev.signals) ? prev.signals : []);
        const nextList = [entry, ...arr].slice(0, 120);
        const payload = { ver: entry.ts, signals: nextList };
        const pr = await ghPut(TV_SIGNALS_FILE, JSON.stringify(payload, null, 2), `Active Signal ${side} ${sym} [skip ci]`, sha);
        if (!pr.ok) return res.status(500).json(pr);
        cachedTv = { data: nextList, ver: entry.ts, ts: Date.now() };

        const tgMsg = [
          `📡 *Active Signal — Indicator Webhook*`,
          `${side === "BUY" ? "🟢" : "🔴"} *${sym}* [${assetType}] — *${side}* @ \`${entry.Signal_Price || "CMP"}\` (${entry.Timeframe})`,
          rvol ? `🔥 RVOL: \`${rvol}x\`` : "",
          (entry.SL !== "" || entry.TP1 !== "") ? `SL: \`${entry.SL || "-"}\` | TP1: \`${entry.TP1 || "-"}\` | TP2: \`${entry.TP2 || "-"}\`` : "",
          `🕒 ${now.short} | _${entry.Alert_Note}_`
        ].filter(Boolean).join("\n");
        await sendTelegramChunks(tgMsg).catch(() => {});

        return res.status(200).json({ ok: true, saved: entry });
      }

      // 2. PUBLIC LOGIN ENDPOINT
      if (b.action === "login") {
        if (b.login_type === "admin") {
          if (!b.pin || String(b.pin).trim() !== ADMIN_PIN) {
            return res.status(401).json({ ok: false, error: "Invalid Admin PIN." });
          }
          return res.status(200).json({
            ok: true, role: "admin", username: "Admin",
            session_token: signSession({ role: "admin", username: "Admin" })
          });
        }
        const uname = String(b.username || "").trim(), pw = String(b.password || "");
        if (!uname || !pw) return res.status(400).json({ ok: false, error: "Please enter username and password." });
        const { data: users } = await loadUsers(true);
        const u = users.find(x => String(x.username).toLowerCase() === uname.toLowerCase());
        if (!u || !verifyPassword(pw, u.password_hash)) {
          return res.status(401).json({ ok: false, error: "Invalid username or password." });
        }
        if (u.active === false) {
          return res.status(403).json({ ok: false, error: "Your account is blocked. Please contact Admin." });
        }
        if (isUserExpired(u)) {
          return res.status(403).json({ ok: false, error: `Your account expired on ${u.expiry}.` });
        }
        return res.status(200).json({
          ok: true, role: "user", username: u.username, expiry: u.expiry || "",
          session_token: signSession({ role: "user", username: u.username })
        });
      }

      // 3. ADMIN-ONLY POST ACTIONS
      const auth = await authenticateRequest(req, b);
      if (!auth.ok) return res.status(401).json({ ok: false, error: auth.error });
      if (auth.role !== "admin") return res.status(403).json({ ok: false, error: "Admin permission required." });

      if (b.action === "clear_tv_signals") {
        const payload = { ver: Date.now(), signals: [] };
        const pr = await ghPut(TV_SIGNALS_FILE, JSON.stringify(payload, null, 2), "Clear webhook active signals [skip ci]");
        if (pr.ok) cachedTv = { data: [], ver: payload.ver, ts: Date.now() };
        return res.status(pr.ok ? 200 : 500).json(pr);
      }

      if (b.action === "save_config") {
        const cur = await loadConfig(true), inc = b.config || {};
        const rvolIn = (inc.min_rvol !== undefined && inc.min_rvol !== "") ? Number(inc.min_rvol) : Number(cur.min_rvol);
        const safeRvol = isNaN(rvolIn) ? 0 : Math.min(10, Math.max(0, rvolIn));
        const nextCfg = {
          config_version: Date.now(),
          sentiment_mode: ["AUTO", "BULLISH", "BEARISH", "ALL"].includes(String(inc.sentiment_mode).toUpperCase()) ? String(inc.sentiment_mode).toUpperCase() : cur.sentiment_mode,
          top_sectors: Math.min(10, Math.max(1, Number(inc.top_sectors || cur.top_sectors))),
          min_rvol: safeRvol,
          risk_per_trade: Math.max(100, Number(inc.risk_per_trade || cur.risk_per_trade || 1000)),
          link_sectors: Boolean(inc.link_sectors),
          nse_open: String(inc.nse_open || cur.nse_open).trim(),
          nse_close: String(inc.nse_close || cur.nse_close).trim(),
          mcx_open: String(inc.mcx_open || cur.mcx_open).trim(),
          mcx_close: String(inc.mcx_close || cur.mcx_close).trim(),
          tv_layout: String(inc.tv_layout || "").trim(),
          send_headsup_alerts: Boolean(inc.send_headsup_alerts),
          send_status_alerts: Boolean(inc.send_status_alerts),
          send_eod_summary: Boolean(inc.send_eod_summary),
          default_audio_alert: Boolean(inc.default_audio_alert),
          live_5s_default: Boolean(inc.live_5s_default),
          data_source_pref: ["AUTO", "UPSTOX", "YAHOO"].includes(String(inc.data_source_pref).toUpperCase()) ? String(inc.data_source_pref).toUpperCase() : cur.data_source_pref
        };
        const pr = await ghPut(CONFIG_FILE, JSON.stringify(nextCfg, null, 2), "Admin locked global config update [skip ci]");
        if (pr.ok) { cachedCfg = { data: nextCfg, ts: Date.now() }; return res.status(200).json({ ok: true, config: nextCfg }); }
        return res.status(500).json(pr);
      }

      if (b.action === "list_users") {
        const { data: users } = await loadUsers(true);
        return res.status(200).json({
          ok: true,
          users: users.map(u => ({
            username: u.username, active: u.active !== false, expiry: u.expiry || "",
            expired: isUserExpired(u), note: u.note || "", created_at: u.created_at || ""
          }))
        });
      }

      if (b.action === "add_user") {
        const uname = String(b.username || "").trim(), pw = String(b.password || "").trim(), expiry = String(b.expiry || "").trim(), note = String(b.note || "").trim();
        if (!uname || uname.length < 3) return res.status(400).json({ ok: false, error: "Username must be at least 3 characters." });
        if (!pw || pw.length < 4) return res.status(400).json({ ok: false, error: "Password must be at least 4 characters." });
        const { data: users, sha } = await loadUsers(true);
        if (users.some(x => String(x.username).toLowerCase() === uname.toLowerCase())) {
          return res.status(400).json({ ok: false, error: "Username already exists." });
        }
        users.push({ username: uname, password_hash: hashPassword(pw), active: true, expiry, note, created_at: istNow().display });
        const pr = await ghPut(USERS_FILE, JSON.stringify(users, null, 2), `Add user ${uname} [skip ci]`, sha);
        if (pr.ok) { cachedUsers = { data: users, sha: null, ts: Date.now() }; return res.status(200).json({ ok: true }); }
        return res.status(500).json(pr);
      }

      if (b.action === "update_user") {
        const uname = String(b.username || "").trim();
        const { data: users, sha } = await loadUsers(true);
        const u = users.find(x => String(x.username).toLowerCase() === uname.toLowerCase());
        if (!u) return res.status(404).json({ ok: false, error: "User not found." });
        if (typeof b.active === "boolean") u.active = b.active;
        if (typeof b.expiry === "string") u.expiry = b.expiry.trim();
        if (typeof b.note === "string") u.note = b.note.trim();
        if (b.new_password && String(b.new_password).trim().length >= 4) {
          u.password_hash = hashPassword(String(b.new_password).trim());
        }
        const pr = await ghPut(USERS_FILE, JSON.stringify(users, null, 2), `Update user ${uname} [skip ci]`, sha);
        if (pr.ok) { cachedUsers = { data: users, sha: null, ts: Date.now() }; return res.status(200).json({ ok: true }); }
        return res.status(500).json(pr);
      }

      if (b.action === "delete_user") {
        const uname = String(b.username || "").trim();
        const { data: users, sha } = await loadUsers(true);
        const next = users.filter(x => String(x.username).toLowerCase() !== uname.toLowerCase());
        const pr = await ghPut(USERS_FILE, JSON.stringify(next, null, 2), `Delete user ${uname} [skip ci]`, sha);
        if (pr.ok) { cachedUsers = { data: next, sha: null, ts: Date.now() }; return res.status(200).json({ ok: true }); }
        return res.status(500).json(pr);
      }

      if (b.action === "get_journal") {
        const [{ text }, tok, cfg] = await Promise.all([ghGet(JOURNAL_FILE), loadToken(true), loadConfig(true)]);
        return res.status(200).json({
          ok: true, rows: text ? parseCsv(text) : [], config: cfg,
          token_active: Boolean(tok.token), token_meta: { ...tok.meta, days_left: calcDaysLeft(tok.meta) }
        });
      }

      if (b.action === "toggle_trade_tag") {
        const { text, sha } = await ghGet(JOURNAL_FILE);
        const rows = text ? parseCsv(text) : [], tag = b.trade_tag === "Taken" ? "Taken" : "Paper";
        let hit = false;
        for (const r of rows) if (r.Signal_ID === b.signal_id) { r.Trade_Tag = tag; hit = true; }
        if (!hit) return res.status(404).json({ ok: false, error: "Signal ID not found." });
        const pr = await ghPut(JOURNAL_FILE, toCsv(rows), `Tag ${b.signal_id} as ${tag} [skip ci]`, sha);
        return res.status(pr.ok ? 200 : 500).json(pr.ok ? { ok: true, signal_id: b.signal_id, trade_tag: tag } : pr);
      }

      if (b.action === "clear_journal") {
        const pr = await ghPut(JOURNAL_FILE, JOURNAL_COLUMNS.join(",") + "\n", "Clear journal [skip ci]");
        return res.status(pr.ok ? 200 : 500).json(pr);
      }

      if (b.action === "save_upstox") {
        const nt = String(b.upstox_token || "").trim(), chk = await valUpstox(nt);
        if (!chk.ok) return res.status(400).json({ ok: false, error: chk.error });
        const now = istNow(), v = { enc: fernetEncrypt(nt, TG_TOKEN), updated_at_ist: now.display, updated_iso: now.iso, validity_days: 30 };
        const pr = await ghPut(TOKEN_VAULT_FILE, JSON.stringify(v, null, 2), "Update Upstox token [skip ci]");
        if (pr.ok) { cachedToken = { token: nt, meta: v, ts: Date.now() }; return res.status(200).json({ ok: true, message: "Token saved!", token_meta: { ...v, days_left: 30 } }); }
        return res.status(500).json(pr);
      }

      if (b.action === "send_telegram") {
        const tf = b.timeframe || "Active", sigs = Array.isArray(b.signals) ? b.signals : [];
        if (!sigs.length) return res.status(400).json({ ok: false, error: "No signals to send." });
        const lines = [`📤 *MoneyFlow Manual ${tf} Signal*`, `🕒 ${istNow().display}`, "━━━━━━━━━━━━━━━━━━━━"];
        for (const s of sigs) {
          const cur = s.Type === "INDEX" ? "" : (s.Type === "COMMODITY" && !String(s.Symbol).includes("MCX") ? "$" : "₹");
          lines.push(`${s.Side === "BUY" ? "🟢" : "🔴"} *${s.Symbol}* [${s.Setup_Grade || "-"} ${s.Setup_Score || ""}] — *${s.Side}* @ \`${cur}${s.Entry_Price_5EMA || s.Signal_Price || s.LTP}\`\n  SL: \`${cur}${s.SL}\` | TP1: \`${cur}${s.TP1}\` | TP2: \`${cur}${s.TP2}\``);
        }
        const sent = await sendTelegramChunks(lines.join("\n"));
        if (!sent.ok) return res.status(500).json(sent);
        return res.status(200).json({ ok: true, count: sigs.length });
      }

      if (b.action === "trigger_scan") {
        const ev = b.event_type === "scan_1h_nse" ? "scan_1h_nse" : "scan_5m";
        const r = await fetch(`https://api.github.com/repos/${GITHUB_REPO}/dispatches`, {
          method: "POST", headers: { ...ghHdr(), "Content-Type": "application/json" }, body: JSON.stringify({ event_type: ev })
        });
        return (r.ok || r.status === 204) ? res.status(200).json({ ok: true, message: `${ev} triggered!` }) : res.status(500).json({ ok: false, error: `HTTP ${r.status}` });
      }

      return res.status(400).json({ ok: false, error: "Unknown action." });
    }

    // PROTECTED GET ENDPOINTS
    if (req.method === "GET") {
      const auth = await authenticateRequest(req);
      if (!auth.ok) return res.status(401).json({ ok: false, error: auth.error });

      const act = req.query.action || "data";
      if (act === "data") {
        const [data, cfg, tok, tv] = await Promise.all([loadPortalBase(true), loadConfig(true), loadToken(), loadTvSignals(true)]);
        if (!data) return res.status(200).json({ ready: false, config: cfg, tv_signals: tv.data, tv_ver: tv.ver, role: auth.role, username: auth.username });
        const tMeta = tok.meta?.updated_at_ist ? tok.meta : (data.token_status || {});
        const mergedOc = (cachedLiveOi.data && cachedLiveOi.date_iso === istTodayIso() && (Date.now() - cachedLiveOi.ts) < 90000)
          ? cachedLiveOi.data
          : data.option_chain_bias;
        return res.status(200).json({
          ready: true, ...data, option_chain_bias: mergedOc, config: cfg,
          tv_signals: tv.data, tv_ver: tv.ver,
          role: auth.role, username: auth.username, expiry: auth.expiry || "",
          token_status: auth.role === "admin"
            ? { active: Boolean(tok.token), updated_at_ist: tMeta.updated_at_ist || "", updated_iso: tMeta.updated_iso || "", validity_days: Number(tMeta.validity_days || 30), days_left: calcDaysLeft(tMeta) }
            : undefined
        });
      }

      if (act === "live_oi") {
        const [cfg, tokState] = await Promise.all([loadConfig(false), loadToken()]);
        const tok = cfg.data_source_pref === "YAHOO" ? null : tokState.token;
        const result = await fetchLiveOptionChains1m(tok, req.query.force === "1");
        return res.status(result.ok ? 200 : 500).json(result);
      }

      if (act === "quotes") {
        const pairs = (req.query.map || "").split(",").filter(Boolean).map(p => { const [sym, key = ""] = p.split("::"); return { sym, key }; });
        const [cfg, tokState, tv] = await Promise.all([loadConfig(false), loadToken(), loadTvSignals(false)]);
        const q = {}; let src = "Yahoo Finance";
        if (cfg.data_source_pref !== "YAHOO" && tokState.token) {
          const uq = await upQuotesFull(pairs.filter(x => x.key).map(x => x.key), tokState.token);
          if (Object.keys(uq).length) src = "Upstox API V3";
          for (const p of pairs) if (p.key && uq[p.key]) q[p.sym] = { ltp: uq[p.key].ltp, chg_pct: uq[p.key].chg_pct, vol: uq[p.key].vol };
        }
        const miss = pairs.filter(x => !q[x.sym]).map(x => x.sym);
        if (miss.length && cfg.data_source_pref !== "UPSTOX") Object.assign(q, await yfQuotes(miss));
        return res.status(200).json({ quotes: q, source: src, tick_ist: istNow().display, config_version: cfg.config_version || 1, tv_ver: tv.ver || 0 });
      }
      return res.status(400).json({ error: "Bad GET action" });
    }
    return res.status(405).json({ error: "Method not allowed" });
  } catch (e) { return res.status(500).json({ ok: false, error: e.message }); }
};
