// MoneyFlow Pro Portal v24.19 — User Verification (Full Name, Address, PIN) + Hybrid Exact GPS & Auto IP Location + Google Maps
// Upgrades in v22.7:
//   - Dedicated `data` Branch Persistence (DATA_BRANCH="data") -> Zero Vercel rebuilds from auto-scans or user activity!
//   - Hardened Security: No hardcoded PIN/public-channel fallbacks, timingSafeEqual, X-Telegram-Bot-Api-Secret-Token, Rate Limiting
//   - Safe GitHub Persistence: Distinguishes 404 vs API errors, >1MB raw read support, atomic 409 re-read retries
//   - Fixed 1m Live OI (negative ΔOI sign bug fixed, PCR aligned with window), NIFTY/BANKNIFTY quote aliases, Initial_SL + 0.75R Near-Miss sync
//   - New Read-Only `signal_history` endpoint for users (market_access & STEALTH_FILTER enforced, zero AI/admin leak)
//   - Renewals unblocked when new signups are paused, 6m online timeout, user_activity cleanup on delete_user
// Created by R. Modak

const crypto = require("crypto");

const TG_TOKEN        = (process.env.TELEGRAM_BOT_TOKEN || "").trim();
const TG_CHAT         = (process.env.TELEGRAM_CHAT_ID || "").trim();
const ADMIN_TG_CHAT   = (process.env.ADMIN_TELEGRAM_CHAT_ID || "").trim();
const TG_BOT_USERNAME = (process.env.TELEGRAM_BOT_USERNAME || "").trim().replace(/^@/, "");
const ADMIN_PIN       = (process.env.ADMIN_PIN || "").trim();
const WEBHOOK_SECRET  = (process.env.WEBHOOK_SECRET || "").trim();
const GITHUB_TOKEN    = (process.env.GITHUB_TOKEN || "").trim();
const GITHUB_REPO     = (process.env.GITHUB_REPO || "tradermodak-ops/Nifty-Stock-Scanner").trim();
const DATA_BRANCH     = (process.env.DATA_BRANCH || "data").trim();
const ENCRYPTION_KEY  = (process.env.ENCRYPTION_KEY || "").trim();
const SESSION_SECRET  = (process.env.SESSION_SECRET || `${ADMIN_PIN}|${WEBHOOK_SECRET}|${ENCRYPTION_KEY || TG_TOKEN}|mf_v227_secret`).trim();
const GEMINI_API_KEY  = (process.env.GEMINI_API_KEY || "").trim();
const PORTAL_VERSION  = "24.19";
const PORTAL_URL      = (process.env.PORTAL_URL || "https://moneyflowportal.vercel.app").trim().replace(/\/+$/, "");

const JOURNAL_FILE     = "trade_journal.csv";
const PORTAL_DATA_FILE = "portal_data.json";
const TOKEN_VAULT_FILE = "upstox_token.enc";
const CONFIG_FILE      = "portal_config.json";
const USERS_FILE       = "portal_users.json";
const ACTIVITY_FILE    = "user_activity.json";
const SIGNUP_REQ_FILE  = "signup_requests.json";
const TV_SIGNALS_FILE  = "tv_signals.json";
const AI_PM_FILE       = "ai_postmortem_last.json";
const AUDIT_LOG_FILE   = "audit_log.json";
const SUPPORT_FILE     = "support_tickets.json";
const MANAGERS_FILE    = "portal_managers.json";
const SENTIMENT_HIST_FILE = "sentiment_history.json";
const SECTOR_MAP_DYNAMIC_FILE = "sector_map_dynamic.json";
const SIGNALS_ARCHIVE_FILE    = "signals_archive_30d.json";
const META_MODEL_FILE         = "meta_model.json";
const WALK_FORWARD_FILE       = "walk_forward_last.json";
const VALID_SECTORS = [
  "Private Bank", "PSU Bank", "Financial Services", "IT", "Auto",
  "Pharma & Health", "Metal & Mining", "FMCG", "Energy & Power", "Oil & Gas",
  "Infra & Capital Goods", "Cement", "Consumer Durables", "Telecom", "Realty",
  "Chemicals", "Consumer & Retail"
];

const MANAGER_PERM_KEYS = [
  "approve_requests", "manage_users", "delete_users", "view_revenue",
  "support_inbox", "broadcast_notice", "trigger_scan", "view_journal", "send_telegram"
];
const DEFAULT_MANAGER_PERMS = {
  approve_requests: true, manage_users: true, delete_users: false, view_revenue: false,
  support_inbox: true, broadcast_notice: true, trigger_scan: false, view_journal: false, send_telegram: false
};
function sanitizeManagerPerms(raw) {
  const src = (raw && typeof raw === "object") ? raw : DEFAULT_MANAGER_PERMS;
  const out = {};
  for (const k of MANAGER_PERM_KEYS) out[k] = Boolean(src[k]);
  return out;
}
function hasPerm(auth, key) {
  if (!auth?.ok) return false;
  if (auth.role === "admin") return true;
  return Boolean(auth.role === "manager" && auth.permissions && auth.permissions[key]);
}
function actorLabel(auth) {
  return auth?.role === "manager" ? `Manager: ${auth.username}` : "Admin";
}

const JOURNAL_COLUMNS = [
  "Signal_ID","Date_IST","Candle_Time_IST","Logged_At_IST","Timeframe","Type","Sector","Symbol","Side",
  "Strategy","Setup_Score","Setup_Grade","Signal_Price","Entry_Status","Entry_Price_5EMA","Entry_Time_IST",
  "SL","Initial_SL","TP1","TP2","Breakeven_SL","Max_Move_Pts","Dist_To_TP1_Before_SL","EOD_PnL_Pts",
  "R_Factor","ADX","Telegram_Sent","Trade_Tag","Alert_Note",
  "TP3","Peak_TP","Exit_Time_IST","EOD_Max_Move_Pts","Trade_Open","TSL_Active",
  "Signal_Time_IST","Exit_Reason","Hold_Minutes","Hold_Duration","TP_Hits_Pts"
];

const DEFAULT_PLANS = [
  { id: "nse_1m",  name: "NSE Monthly",         market_access: "NSE",  days: 30, price: 499,  active: true },
  { id: "mcx_1m",  name: "MCX Monthly",         market_access: "MCX",  days: 30, price: 499,  active: true },
  { id: "both_1m", name: "All Markets Monthly", market_access: "BOTH", days: 30, price: 799,  active: true },
  { id: "both_3m", name: "All Markets 3-Month", market_access: "BOTH", days: 90, price: 1999, active: true }
];

const DEFAULT_COUPONS = [
  { id: "cpn_welcome", code: "WELCOME100", type: "FLAT", value: 100, min_amount: 400, max_uses: 0, used_count: 0, one_per_user: true, expiry: "", active: false }
];

const DEFAULT_STRATEGIES = {
  apex_pulse: {
    enabled: true, name: "Apex Pulse Strategy", markets: "BOTH",
    instruments: ["STOCK", "INDEX", "FUTURE", "OPTION", "COMMODITY"],
    max_per_symbol: 1, max_sl_per_symbol: 1, use_filters: true, show_name_to_users: true,
    be_rr: 1.0, ema10_exit_after_be: true,
    ref_start: "09:20", mcx_ref_start: "09:05",
    cutoff_ist: "12:00", mcx_cutoff_ist: "22:00",
    atr_mult: 1.2, min_candle_pct: 0.15, max_candle_pct: 1.5,
    skip_first_bar: true, retest_5ema_entry: true, retest_bars: 8
  },
  red_bar: {
    enabled: true, name: "Red Bar Strategy", markets: "BOTH",
    instruments: ["STOCK", "INDEX", "FUTURE", "OPTION", "COMMODITY"],
    max_per_symbol: 1, max_sl_per_symbol: 1, use_filters: true, show_name_to_users: true,
    be_rr: 1.0, ema10_exit_after_be: true, cutoff_ist: "12:30", retest_bars: 8
  }
};

const DEFAULT_CONFIG = {
  config_version: 1,
  sentiment_mode: "ALL",
  top_sectors: 5,
  min_adx: 20,
  min_rvol: 1.5,
  risk_per_trade: 1000,
  tp1_rr: 2.0,
  early_be_rr: 1.0,
  nse_tp1_rr: 2.0,
  nse_early_be_rr: 1.0,
  mcx_tp1_rr: 1.5,
  mcx_early_be_rr: 1.0,
  link_sectors: true,
  nse_open: "09:15",
  nse_close: "15:45",
  nse_no_new_entry: "14:45",
  nse_square_off: "15:15",
  apex_cutoff_ist: "12:00",
  apex_squareoff_ist: "15:15",
  apex_atr_mult: 1.2,
  apex_min_candle_pct: 0.15,
  apex_max_candle_pct: 1.5,
  apex_min_rvol: 1.2,
  apex_min_adx: 20,
  breakout_body_ratio_min: 0.55,
  retest_body_ratio_min: 0.35,
  require_adx_slope_di: true,
  apex_max_chase_mult: 1.0,
  active_max_chase_atr_mult: 1.5,
  pdh_pdl_min_r: 1.5,
  atr_retest_band_mult: 0.20,
  atr_retest_ema_mult: 0.15,
  max_per_sector_open: 2,
  oi_level_rejection_confirm: true,
  swing_require_nifty_regime: true,
  swing_require_weekly_ema20: true,
  swing_require_rs: true,
  swing_strict_eod: true,
  vix_regime_enabled: true,
  vix_block_nse_opt_buy_panic: true,
  cost_bps_nse_eq: 8.0,
  cost_bps_fut: 5.0,
  cost_bps_opt: 60.0,
  cost_bps_mcx: 6.0,
  cost_bps_swing: 25.0,
  mcx_open: "09:00",
  mcx_close: "23:55",
  mcx_no_new_entry: "23:00",
  mcx_square_off: "23:25",
  tv_layout: "",
  send_headsup_alerts: false,
  send_status_alerts: true,
  send_eod_summary: true,
  default_audio_alert: true,
  live_5s_default: true,
  show_user_pnl: true,
  show_login_stats: true,
  referral_enabled: true,
  referral_bonus_days: 5,
  event_alert_text: "",
  pat_expiry_date: "",
  downtime_alert_enabled: true,
  special_trading_date: "",
  special_trading_label: "",
  data_source_pref: "AUTO",
  geo_mode: "GPS_REQUIRED",
  notice_enabled: false,
  notice_text: "",
  notice_type: "INFO",
  strategies: DEFAULT_STRATEGIES,
  signup_enabled: true,
  upi_id: "",
  upi_payee_name: "MoneyFlow Analytics",
  support_contact: "",
  plans: DEFAULT_PLANS,
  trial_enabled: true,
  trial_mode: "MANUAL",
  trial_days: 3,
  trial_market_access: "NSE",
  trial_require_tg_otp: true,
  coupons: DEFAULT_COUPONS,
  ai_ml_enabled: true,
  ai_ml_mode: "SHADOW",
  ai_min_win_prob: 55,
  ai_min_bucket_samples: 25,
  ai_bayes_alpha: 15.0,
  meta_min_closed_trades: 200,
  meta_prob_threshold: 0.58,
  wf_max_trades: 400,
  wf_is_ratio: 0.70,
  ai_postmortem_enabled: true,
  ai_postmortem_lang: "EN"
};

const SYM_ALIASES = {
  "NIFTY": "NIFTY 50",
  "NIFTY50": "NIFTY 50",
  "NSE:NIFTY": "NIFTY 50",
  "BANKNIFTY": "BANK NIFTY",
  "NSE:BANKNIFTY": "BANK NIFTY",
  "FINNIFTY": "FIN NIFTY",
  "CNXFINANCE": "FIN NIFTY",
  "MIDCPNIFTY": "MIDCAP NIFTY",
  "NIFTY_MID_SELECT": "MIDCAP NIFTY",
  "INDIAVIX": "INDIA VIX",
  "BSE:SENSEX": "SENSEX"
};

const YF_MAP = {
  "NIFTY 50":"^NSEI","BANK NIFTY":"^NSEBANK","FIN NIFTY":"NIFTY_FIN_SERVICE.NS","MIDCAP NIFTY":"NIFTY_MID_SELECT.NS",
  "SENSEX":"^BSESN","INDIA VIX":"^INDIAVIX","NIFTY IT":"^CNXIT","NIFTY PHARMA":"^CNXPHARMA","NIFTY AUTO":"^CNXAUTO",
  "NIFTY METAL":"^CNXMETAL","NIFTY FMCG":"^CNXFMCG","NIFTY ENERGY":"^CNXENERGY","NIFTY PSU BANK":"^CNXPSUBANK","NIFTY REALTY":"^CNXREALTY",
  "NIFTY INFRA":"^CNXINFRA","NIFTY CONSUMPTION":"^CNXCONSUM"
};

const FALLBACK_INDEX_KEYS = {
  "NIFTY 50":          "NSE_INDEX|Nifty 50",
  "BANK NIFTY":        "NSE_INDEX|Nifty Bank",
  "FIN NIFTY":         "NSE_INDEX|Nifty Fin Service",
  "MIDCAP NIFTY":      "NSE_INDEX|NIFTY MID SELECT",
  "SENSEX":            "BSE_INDEX|SENSEX",
  "INDIA VIX":         "NSE_INDEX|India VIX",
  "NIFTY PVT BANK":    "NSE_INDEX|Nifty Pvt Bank",
  "NIFTY PSU BANK":    "NSE_INDEX|Nifty PSU Bank",
  "NIFTY IT":          "NSE_INDEX|Nifty IT",
  "NIFTY AUTO":        "NSE_INDEX|Nifty Auto",
  "NIFTY PHARMA":      "NSE_INDEX|Nifty Pharma",
  "NIFTY METAL":       "NSE_INDEX|Nifty Metal",
  "NIFTY FMCG":        "NSE_INDEX|Nifty FMCG",
  "NIFTY ENERGY":      "NSE_INDEX|Nifty Energy",
  "NIFTY OIL & GAS":   "NSE_INDEX|Nifty Oil and Gas",
  "NIFTY INFRA":       "NSE_INDEX|Nifty Infra",
  "NIFTY CONSR DURBL": "NSE_INDEX|Nifty Con Durables",
  "NIFTY REALTY":      "NSE_INDEX|Nifty Realty",
  "NIFTY CONSUMPTION": "NSE_INDEX|Nifty Consumption"
};

let cachedToken      = { token: null, meta: {}, ts: 0 };
let cachedCfg        = { data: null, ts: 0 };
let cachedUsers      = { data: null, sha: null, ts: 0 };
let cachedManagers   = { data: null, sha: null, ts: 0 };
let cachedActivity   = { data: null, sha: null, ts: 0 };
let cachedReqs       = { data: null, sha: null, ts: 0 };
let cachedTv         = { data: [], ver: 0, ts: 0 };
let cachedPortalBase = { data: null, ts: 0 };
let cachedPm         = { data: null, ts: 0 };
let cachedJournal    = { rows: null, ts: 0 };
let cachedSentHist   = { data: null, ts: 0 };
let cachedSigArch    = { data: null, ts: 0 };
let cachedLiveOi     = { data: null, ts: 0, date_iso: "", updated_at_ist: "" };
let cachedLiveOiSym  = { date_iso: "", map: {} };
let liveOiPeaks      = { date_iso: "", peaks: {} };
const rateBucket     = new Map();
const ghEtagCache    = new Map();
let cachedPubStats   = { data: null, ts: 0 };
let lastDowntimeTgMs = 0;
const usedPkChallenges = new Map();
const inflightMap = new Map();
let cachedQuotesResp = { key: "", data: null, ts: 0 };
function coalesceInflight(key, fn) {
  if (inflightMap.has(key)) return inflightMap.get(key);
  const p = Promise.resolve().then(fn).finally(() => inflightMap.delete(key));
  inflightMap.set(key, p);
  return p;
}

// ==================== FETCH TIMEOUT (AbortController) ====================
async function fetchWithTimeout(url, opts = {}, timeoutMs = 10000) {
  if (typeof AbortController === "undefined") return fetch(url, opts);
  const ctrl = new AbortController();
  const timer = setTimeout(() => { try { ctrl.abort(); } catch (e) {} }, timeoutMs);
  try {
    return await fetch(url, { ...opts, signal: ctrl.signal });
  } finally {
    clearTimeout(timer);
  }
}

// ==================== CORE UTILS & SECURITY ====================
function safeJsonParse(txt, fallback) {
  try { return txt ? JSON.parse(txt) : fallback; } catch (e) { return fallback; }
}
const sleep = ms => new Promise(r => setTimeout(r, ms));
function safeEq(a, b) {
  const ba = Buffer.from(String(a || ""), "utf8");
  const bb = Buffer.from(String(b || ""), "utf8");
  if (!ba.length || ba.length !== bb.length) return false;
  return crypto.timingSafeEqual(ba, bb);
}
function checkRateLimit(ipHash, bucketName, maxHits = 15, windowMs = 60000) {
  const key = `${bucketName}|${ipHash || "anon"}`, now = Date.now();
  const rec = rateBucket.get(key);
  if (!rec || now > rec.resetAt) {
    rateBucket.set(key, { count: 1, resetAt: now + windowMs });
    if (rateBucket.size > 600) {
      for (const [k, v] of rateBucket) if (now > v.resetAt) rateBucket.delete(k);
    }
    return true;
  }
  rec.count += 1;
  return rec.count <= maxHits;
}
function normPhone10(p) {
  const d = String(p || "").replace(/\D/g, "");
  return d.length >= 10 ? d.slice(-10) : d;
}
function normHHMM(val, fallback) {
  const m = String(val || "").trim().match(/^(\d{1,2}):(\d{2})$/);
  if (!m) return fallback;
  const h = Number(m[1]), mn = Number(m[2]);
  if (h < 0 || h > 23 || mn < 0 || mn > 59) return fallback;
  return `${String(h).padStart(2, "0")}:${String(mn).padStart(2, "0")}`;
}
function escMd(s) {
  return String(s || "").replace(/([_*`\[\]])/g, "\\$1");
}
function resolveSymAlias(sym) {
  const u = String(sym || "").trim().toUpperCase();
  return SYM_ALIASES[u] || String(sym || "").trim();
}
function getClientIpHash(req) {
  const raw = String(req.headers["x-forwarded-for"] || req.headers["x-real-ip"] || req.socket?.remoteAddress || "").split(",")[0].trim();
  if (!raw) return "";
  return crypto.createHash("sha256").update(`${SESSION_SECRET}|ip|${raw}`).digest("hex").slice(0, 16);
}
function normPin6(v) {
  return String(v || "").replace(/\D/g, "").slice(0, 6);
}
function safeDecHdr(v) {
  const s = String(v || "").trim();
  if (!s) return "";
  try { return decodeURIComponent(s).trim(); } catch (e) { return s; }
}
function extractGeoLocation(req, body = {}) {
  const h = req?.headers || {};
  const city = safeDecHdr(h["x-vercel-ip-city"]);
  const region = safeDecHdr(h["x-vercel-ip-country-region"]);
  const country = safeDecHdr(h["x-vercel-ip-country"]);
  const ipLoc = [city, region, country].filter(Boolean).join(", ");

  const gLat = body && body.geo_lat !== undefined && body.geo_lat !== null && body.geo_lat !== "" ? Number(body.geo_lat) : NaN;
  const gLng = body && body.geo_lng !== undefined && body.geo_lng !== null && body.geo_lng !== "" ? Number(body.geo_lng) : NaN;
  const validGps = Number.isFinite(gLat) && Number.isFinite(gLng) && gLat >= -90 && gLat <= 90 && gLng >= -180 && gLng <= 180 && !(gLat === 0 && gLng === 0);

  if (validGps) {
    const lat = +gLat.toFixed(6), lng = +gLng.toFixed(6);
    const accN = Number(body.geo_acc);
    return {
      geo_src: "GPS", lat, lng,
      geo_acc: (Number.isFinite(accN) && accN > 0) ? Math.round(accN) : null,
      loc_label: ipLoc || "",
      maps_url: `https://www.google.com/maps?q=${lat},${lng}`
    };
  }

  const vLat = h["x-vercel-ip-latitude"] !== undefined ? Number(h["x-vercel-ip-latitude"]) : NaN;
  const vLng = h["x-vercel-ip-longitude"] !== undefined ? Number(h["x-vercel-ip-longitude"]) : NaN;
  const validIp = Number.isFinite(vLat) && Number.isFinite(vLng) && vLat >= -90 && vLat <= 90 && vLng >= -180 && vLng <= 180 && !(vLat === 0 && vLng === 0);

  if (validIp) {
    const lat = +vLat.toFixed(5), lng = +vLng.toFixed(5);
    return {
      geo_src: "IP", lat, lng, geo_acc: null,
      loc_label: ipLoc || "",
      maps_url: `https://www.google.com/maps?q=${lat},${lng}`
    };
  }
  return { geo_src: ipLoc ? "IP" : "", lat: null, lng: null, geo_acc: null, loc_label: ipLoc || "", maps_url: "" };
}
function formatGeoTgLine(geo) {
  if (!geo || (!geo.loc_label && geo.lat == null)) return "";
  const badge = geo.geo_src === "GPS" ? "📍 Exact GPS" : "🌐 Auto IP";
  const coords = (geo.lat != null && geo.lng != null) ? `\`${geo.lat}, ${geo.lng}\`` : "";
  const cityPart = geo.loc_label ? ` (${escMd(geo.loc_label)})` : "";
  const mapPart = geo.maps_url ? ` • [Open Google Maps](${geo.maps_url})` : "";
  return `\n${badge}${cityPart}: ${coords}${mapPart}`;
}

// --- STATELESS 10-MINUTE HMAC PHONE OTP ---
function generatePhoneOtp(phone10, windowOffset = 0) {
  const bucket = Math.floor(Date.now() / 600000) + windowOffset;
  const mac = crypto.createHmac("sha256", SESSION_SECRET).update(`mf_tg_otp|${phone10}|${bucket}`).digest();
  return String((mac.readUInt32BE(0) % 900000) + 100000);
}
function verifyPhoneOtp(phone10, rawOtp) {
  const code = String(rawOtp || "").replace(/\D/g, "");
  if (code.length !== 6 || phone10.length !== 10) return false;
  for (const offset of [0, -1]) {
    if (safeEq(code, generatePhoneOtp(phone10, offset))) return true;
  }
  return false;
}
function generateResetOtp(phone10, windowOffset = 0) {
  const bucket = Math.floor(Date.now() / 600000) + windowOffset;
  const mac = crypto.createHmac("sha256", SESSION_SECRET).update(`mf_tg_reset_otp|${phone10}|${bucket}`).digest();
  return String((mac.readUInt32BE(0) % 900000) + 100000);
}
function verifyResetOtp(phone10, rawOtp) {
  const code = String(rawOtp || "").replace(/\D/g, "");
  if (code.length !== 6 || phone10.length !== 10) return false;
  for (const offset of [0, -1]) {
    if (safeEq(code, generateResetOtp(phone10, offset))) return true;
  }
  return false;
}

// ==================== WEBAUTHN / PASSKEY ENGINE (PURE NODE CRYPTO, ZERO NPM) ====================
function b64uToBuf(str) {
  const s = String(str || "").replace(/-/g, "+").replace(/_/g, "/");
  const pad = s + "=".repeat((4 - (s.length % 4)) % 4);
  return Buffer.from(pad, "base64");
}
function resolveWebAuthnRp(req) {
  const rawOrigin = String(req.headers.origin || "").trim();
  const fwdHost = String(req.headers["x-forwarded-host"] || req.headers.host || "").split(",")[0].trim();
  const portalUrlHost = (() => { try { return new URL(PORTAL_URL).hostname.toLowerCase(); } catch (e) { return ""; } })();
  const reqHostNoPort = fwdHost.split(":")[0].toLowerCase();
  const isLocal = h => h === "localhost" || h === "127.0.0.1";
  let origin = "", rpId = "";
  if (rawOrigin) {
    try {
      const u = new URL(rawOrigin);
      const oh = u.hostname.toLowerCase();
      if (u.protocol !== "https:" && !(u.protocol === "http:" && isLocal(oh))) return null;
      if (oh !== reqHostNoPort && oh !== portalUrlHost && !isLocal(oh)) return null;
      origin = u.origin;
      rpId = oh;
    } catch (e) { return null; }
  } else if (fwdHost) {
    const proto = isLocal(reqHostNoPort) ? "http" : "https";
    origin = `${proto}://${fwdHost}`;
    rpId = reqHostNoPort;
  } else {
    return null;
  }
  return { origin, rpId };
}
function signWebAuthnChallenge(payload) {
  const body = b64url(JSON.stringify({ ...payload, exp: Date.now() + 5 * 60000 }));
  const sig = b64url(crypto.createHmac("sha256", SESSION_SECRET).update(`wa_ch|${body}`).digest());
  return `${body}.${sig}`;
}
function verifyWebAuthnChallenge(tok, consume = true) {
  try {
    const [body, sig] = String(tok || "").split(".");
    if (!body || !sig) return null;
    const expected = b64url(crypto.createHmac("sha256", SESSION_SECRET).update(`wa_ch|${body}`).digest());
    if (!safeEq(sig, expected)) return null;
    const data = JSON.parse(b64uToBuf(body).toString("utf8"));
    if (!data?.exp || Date.now() > data.exp || !data.ch) return null;
    const now = Date.now();
    if (usedPkChallenges.size > 400) {
      for (const [k, exp] of usedPkChallenges) if (now > exp) usedPkChallenges.delete(k);
    }
    if (consume) {
      if (usedPkChallenges.has(data.ch)) return null;
      usedPkChallenges.set(data.ch, data.exp);
    }
    return data;
  } catch (e) { return null; }
}
// Minimal RFC 8949 CBOR decoder for WebAuthn attestationObject & COSE public keys
function cborDecodeAt(buf, startOffset = 0) {
  let off = startOffset;
  const need = n => { if (off + n > buf.length) throw new Error("CBOR truncated"); };
  const readLen = ai => {
    if (ai < 24) return ai;
    if (ai === 24) { need(1); return buf[off++]; }
    if (ai === 25) { need(2); const v = buf.readUInt16BE(off); off += 2; return v; }
    if (ai === 26) { need(4); const v = buf.readUInt32BE(off); off += 4; return v; }
    if (ai === 27) { need(8); const v = Number(buf.readBigUInt64BE(off)); off += 8; return v; }
    throw new Error("Unsupported CBOR length");
  };
  const decode = (depth = 0) => {
    if (depth > 8) throw new Error("CBOR depth exceeded");
    need(1);
    const b = buf[off++], mt = b >> 5, ai = b & 0x1f;
    if (mt === 0) return readLen(ai);
    if (mt === 1) return -1 - readLen(ai);
    if (mt === 2) {
      const len = readLen(ai); need(len);
      const out = buf.subarray(off, off + len); off += len;
      return Buffer.from(out);
    }
    if (mt === 3) {
      const len = readLen(ai); need(len);
      const out = buf.subarray(off, off + len).toString("utf8"); off += len;
      return out;
    }
    if (mt === 4) {
      const len = readLen(ai);
      if (len > 200) throw new Error("CBOR array too large");
      const arr = [];
      for (let i = 0; i < len; i++) arr.push(decode(depth + 1));
      return arr;
    }
    if (mt === 5) {
      const len = readLen(ai);
      if (len > 200) throw new Error("CBOR map too large");
      const mp = new Map();
      for (let i = 0; i < len; i++) {
        const k = decode(depth + 1);
        const v = decode(depth + 1);
        mp.set(k, v);
      }
      return mp;
    }
    if (mt === 7) {
      if (ai === 20) return false;
      if (ai === 21) return true;
      if (ai === 22) return null;
      if (ai === 23) return undefined;
      if (ai === 24) { need(1); return buf[off++]; }
      throw new Error("Unsupported CBOR simple value");
    }
    throw new Error("Unsupported CBOR major type");
  };
  const value = decode(0);
  return { value, endOffset: off };
}
function coseKeyToPem(coseMap) {
  if (!(coseMap instanceof Map)) throw new Error("Invalid COSE key");
  const kty = coseMap.get(1);
  const alg = coseMap.get(3);
  if (kty === 2 && alg === -7 && coseMap.get(-1) === 1) {
    const x = coseMap.get(-2), y = coseMap.get(-3);
    if (!Buffer.isBuffer(x) || !Buffer.isBuffer(y) || x.length !== 32 || y.length !== 32) {
      throw new Error("Invalid EC P-256 coordinates");
    }
    const pubObj = crypto.createPublicKey({
      key: { kty: "EC", crv: "P-256", x: b64url(x), y: b64url(y) },
      format: "jwk"
    });
    return { pem: pubObj.export({ type: "spki", format: "pem" }), alg: -7 };
  }
  if (kty === 3 && alg === -257) {
    const n = coseMap.get(-1), e = coseMap.get(-2);
    if (!Buffer.isBuffer(n) || !Buffer.isBuffer(e) || n.length < 128) {
      throw new Error("Invalid RSA key parameters");
    }
    const pubObj = crypto.createPublicKey({
      key: { kty: "RSA", n: b64url(n), e: b64url(e) },
      format: "jwk"
    });
    return { pem: pubObj.export({ type: "spki", format: "pem" }), alg: -257 };
  }
  throw new Error(`Unsupported passkey algorithm (kty=${kty}, alg=${alg})`);
}
function parseWebAuthnAuthData(buf, expectAttested = false) {
  if (!Buffer.isBuffer(buf) || buf.length < 37) throw new Error("Invalid authenticatorData length");
  const rpIdHash = buf.subarray(0, 32);
  const flags = buf[32];
  const signCount = buf.readUInt32BE(33);
  const up = Boolean(flags & 0x01);
  const uv = Boolean(flags & 0x04);
  const at = Boolean(flags & 0x40);
  if (!expectAttested) return { rpIdHash, flags, up, uv, at, signCount };
  if (!at || buf.length < 55) throw new Error("Missing attested credential data");
  const credIdLen = buf.readUInt16BE(53);
  if (buf.length < 55 + credIdLen + 2) throw new Error("Truncated credential ID");
  const credId = buf.subarray(55, 55 + credIdLen);
  const coseDecoded = cborDecodeAt(buf, 55 + credIdLen);
  return { rpIdHash, flags, up, uv, at, signCount, credId, coseKey: coseDecoded.value };
}
function verifyPasskeyRegistration({ attestationObjectB64, clientDataB64, rawIdB64, expectedChallenge, expectedOrigin, expectedRpId }) {
  const clientDataBuf = b64uToBuf(clientDataB64);
  const clientData = safeJsonParse(clientDataBuf.toString("utf8"), null);
  if (!clientData || clientData.type !== "webauthn.create") throw new Error("Invalid registration type");
  if (!safeEq(clientData.challenge, expectedChallenge)) throw new Error("Registration challenge mismatch");
  if (clientData.origin !== expectedOrigin) throw new Error("Origin mismatch");
  const attBuf = b64uToBuf(attestationObjectB64);
  const attObj = cborDecodeAt(attBuf, 0).value;
  if (!(attObj instanceof Map) || !Buffer.isBuffer(attObj.get("authData"))) throw new Error("Malformed attestation object");
  const auth = parseWebAuthnAuthData(attObj.get("authData"), true);
  const expectedRpHash = crypto.createHash("sha256").update(expectedRpId).digest();
  if (!crypto.timingSafeEqual(auth.rpIdHash, expectedRpHash)) throw new Error("RP ID hash mismatch");
  if (!auth.up || !auth.uv) throw new Error("Biometric verification required (UP/UV flag missing)");
  const credIdB64 = b64url(auth.credId);
  if (rawIdB64 && !safeEq(credIdB64, rawIdB64)) throw new Error("Credential ID mismatch");
  const { pem, alg } = coseKeyToPem(auth.coseKey);
  return { id: credIdB64, pem, alg, sign_count: auth.signCount || 0 };
}
function verifyPasskeyAssertion({ authenticatorDataB64, clientDataB64, signatureB64, expectedChallenge, expectedOrigin, expectedRpId, storedPem, storedCount }) {
  const clientDataBuf = b64uToBuf(clientDataB64);
  const clientData = safeJsonParse(clientDataBuf.toString("utf8"), null);
  if (!clientData || clientData.type !== "webauthn.get") throw new Error("Invalid assertion type");
  if (!safeEq(clientData.challenge, expectedChallenge)) throw new Error("Authentication challenge mismatch");
  if (clientData.origin !== expectedOrigin) throw new Error("Origin mismatch");
  const authDataBuf = b64uToBuf(authenticatorDataB64);
  const auth = parseWebAuthnAuthData(authDataBuf, false);
  const expectedRpHash = crypto.createHash("sha256").update(expectedRpId).digest();
  if (!crypto.timingSafeEqual(auth.rpIdHash, expectedRpHash)) throw new Error("RP ID hash mismatch");
  if (!auth.up || !auth.uv) throw new Error("Biometric verification required (UP/UV flag missing)");
  const prevCnt = Number(storedCount || 0);
  if ((prevCnt > 0 || auth.signCount > 0) && auth.signCount <= prevCnt) {
    throw new Error("Possible cloned passkey detected (signCount rollback)");
  }
  const clientHash = crypto.createHash("sha256").update(clientDataBuf).digest();
  const signedData = Buffer.concat([authDataBuf, clientHash]);
  const sigBuf = b64uToBuf(signatureB64);
  const pubKey = crypto.createPublicKey(storedPem);
  const valid = crypto.verify("sha256", signedData, pubKey, sigBuf);
  if (!valid) throw new Error("Invalid biometric signature");
  return { ok: true, signCount: auth.signCount || 0 };
}
function safePasskeySummary(list) {
  if (!Array.isArray(list)) return [];
  return list.map(pk => ({
    id: String(pk.id || ""),
    name: String(pk.name || "Passkey Device"),
    device: String(pk.device || "Mobile"),
    created_at: String(pk.created_at || ""),
    last_used_ist: String(pk.last_used_ist || "")
  }));
}

// ==================== SANITIZERS & FILTERS ====================
function normMarketAccess(val) {
  const u = String(val || "BOTH").trim().toUpperCase();
  return ["BOTH", "NSE", "MCX"].includes(u) ? u : "BOTH";
}
function sanitizePlans(arr) {
  if (!Array.isArray(arr) || !arr.length) return DEFAULT_PLANS;
  const out = [], seen = new Set();
  for (let i = 0; i < arr.length && out.length < 12; i++) {
    const p = arr[i]; if (!p || typeof p !== "object") continue;
    const name = String(p.name || "").trim().slice(0, 40); if (!name) continue;
    let id = String(p.id || `plan_${i + 1}`).trim().toLowerCase().replace(/[^a-z0-9_-]/g, "");
    if (!id || seen.has(id)) id = `plan_${Date.now().toString(36)}_${i}`;
    seen.add(id);
    out.push({
      id, name,
      market_access: normMarketAccess(p.market_access),
      days: Math.min(3650, Math.max(1, Math.round(Number(p.days || 30)) || 30)),
      price: Math.min(500000, Math.max(0, Math.round(Number(p.price ?? 499)) || 0)),
      active: p.active !== false
    });
  }
  return out.length ? out : DEFAULT_PLANS;
}
function sanitizeCoupons(arr, prevArr = null) {
  if (!Array.isArray(arr)) return [];
  const prevById = new Map(), prevByCode = new Map();
  if (Array.isArray(prevArr)) {
    for (const p of prevArr) {
      if (!p || typeof p !== "object") continue;
      if (p.id) prevById.set(String(p.id), p);
      if (p.code) prevByCode.set(String(p.code).trim().toUpperCase(), p);
    }
  }
  const out = [], seen = new Set();
  for (let i = 0; i < arr.length && out.length < 30; i++) {
    const c = arr[i]; if (!c || typeof c !== "object") continue;
    const code = String(c.code || "").trim().toUpperCase().replace(/[^A-Z0-9_-]/g, "").slice(0, 24);
    if (!code || seen.has(code)) continue;
    seen.add(code);
    const id = String(c.id || `cpn_${i + 1}_${code.toLowerCase()}`);
    const prev = prevById.get(id) || prevByCode.get(code) || null;
    const type = String(c.type || "FLAT").toUpperCase() === "PCT" ? "PCT" : "FLAT";
    const maxVal = type === "PCT" ? 100 : 100000;
    const val = Math.min(maxVal, Math.max(1, Math.round(Number(c.value || 0)) || 1));
    const minAmt = Math.min(500000, Math.max(0, Math.round(Number(c.min_amount || 0)) || 0));
    const maxUses = Math.min(100000, Math.max(0, Math.round(Number(c.max_uses || 0)) || 0));
    const prevUsed = Math.max(0, Math.round(Number(prev?.used_count || 0)) || 0);
    const incUsed = Math.max(0, Math.round(Number(c.used_count || 0)) || 0);
    const usedCount = c.reset_used === true ? 0 : Math.max(prevUsed, incUsed);
    const exp = String(c.expiry || "").trim().slice(0, 10);
    out.push({
      id, code, type, value: val, min_amount: minAmt,
      max_uses: maxUses, used_count: usedCount,
      one_per_user: c.one_per_user !== false,
      expiry: /^\d{4}-\d{2}-\d{2}$/.test(exp) ? exp : "",
      active: c.active !== false
    });
  }
  return out;
}
function getCouponUsageStats(cpn, reqs = []) {
  const code = String(cpn?.code || "").trim().toUpperCase();
  const list = Array.isArray(reqs) ? reqs : [];
  let appReqs = 0, pendReqs = 0;
  for (const r of list) {
    if (!r || String(r.coupon_code || "").trim().toUpperCase() !== code) continue;
    if (r.status === "APPROVED") appReqs++;
    else if (r.status === "PENDING") pendReqs++;
  }
  const approved = Math.max(Math.max(0, Math.round(Number(cpn?.used_count || 0)) || 0), appReqs);
  const effectiveUsed = approved + pendReqs;
  const maxUses = Math.max(0, Math.round(Number(cpn?.max_uses || 0)) || 0);
  const remaining = maxUses > 0 ? Math.max(0, maxUses - effectiveUsed) : null;
  return { approved, pending: pendReqs, effectiveUsed, maxUses, remaining, isFull: maxUses > 0 && effectiveUsed >= maxUses };
}
function enrichCouponsWithUsage(coupons, reqs = []) {
  return sanitizeCoupons(coupons).map(c => {
    const st = getCouponUsageStats(c, reqs);
    return { ...c, _used_approved: st.approved, _used_pending: st.pending, _used_total: st.effectiveUsed };
  });
}
function hasUserUsedCoupon(code, uname, phone, users = [], reqs = []) {
  const cUp = String(code || "").trim().toUpperCase();
  const uLow = String(uname || "").trim().toLowerCase();
  const p10 = normPhone10(phone);
  if (!cUp || (!uLow && p10.length !== 10)) return false;
  for (const r of (Array.isArray(reqs) ? reqs : [])) {
    if (!r || r.status === "REJECTED") continue;
    if (String(r.coupon_code || "").trim().toUpperCase() !== cUp) continue;
    if ((uLow && String(r.username || "").trim().toLowerCase() === uLow) || (p10.length === 10 && normPhone10(r.phone) === p10)) return true;
  }
  for (const u of (Array.isArray(users) ? users : [])) {
    if (!u || typeof u !== "object") continue;
    const matchId = (uLow && String(u.username || "").trim().toLowerCase() === uLow) || (p10.length === 10 && normPhone10(u.phone) === p10);
    if (!matchId) continue;
    if (Array.isArray(u.used_coupons) && u.used_coupons.some(x => String(x || "").trim().toUpperCase() === cUp)) return true;
    if (String(u.note || "").toUpperCase().includes(`(${cUp})`)) return true;
  }
  return false;
}
function evaluateCoupon(cfg, rawCode, basePrice, opts = {}) {
  const code = String(rawCode || "").trim().toUpperCase().replace(/[^A-Z0-9_-]/g, "");
  if (!code) return { ok: false, error: "Enter a coupon code." };
  const cpn = sanitizeCoupons(cfg.coupons).find(c => c.code === code);
  if (!cpn) return { ok: false, error: "Invalid coupon code." };
  if (cpn.active === false) return { ok: false, error: "This coupon code is inactive." };
  if (cpn.expiry && istTodayIso() > cpn.expiry) return { ok: false, error: `Coupon expired on ${cpn.expiry}.` };
  const usage = getCouponUsageStats(cpn, opts.reqs || []);
  if (usage.isFull) {
    return { ok: false, error: `Coupon "${cpn.code}" limit reached (${usage.maxUses}/${usage.maxUses} used).` };
  }
  if (cpn.one_per_user !== false && hasUserUsedCoupon(cpn.code, opts.username, opts.phone, opts.users || [], opts.reqs || [])) {
    return { ok: false, error: `You have already used coupon "${cpn.code}" (1 use per user/mobile).` };
  }
  const price = Math.max(0, Number(basePrice || 0));
  if (cpn.min_amount > 0 && price < cpn.min_amount) {
    return { ok: false, error: `Minimum plan price ₹${cpn.min_amount} required for ${cpn.code}.` };
  }
  let discount = cpn.type === "PCT" ? Math.round((price * cpn.value) / 100) : Math.round(cpn.value);
  discount = Math.min(price, Math.max(0, discount));
  const finalPrice = Math.max(0, price - discount);
  return {
    ok: true, code: cpn.code, type: cpn.type, value: cpn.value,
    original_price: price, discount, final_price: finalPrice,
    max_uses: usage.maxUses, used_count: usage.effectiveUsed, remaining: usage.remaining,
    one_per_user: cpn.one_per_user !== false,
    label: cpn.type === "PCT" ? `${cpn.value}% OFF (-₹${discount})` : `₹${discount} OFF`
  };
}
function sanitizeStrategies(inc) {
  const validInst = new Set(["STOCK", "INDEX", "FUTURE", "OPTION", "COMMODITY"]);
  const out = {};
  for (const key of ["apex_pulse", "red_bar"]) {
    const def = DEFAULT_STRATEGIES[key];
    const src = (inc && typeof inc[key] === "object") ? inc[key] : {};
    const insts = Array.isArray(src.instruments)
      ? src.instruments.map(x => String(x || "").toUpperCase()).filter(x => validInst.has(x))
      : def.instruments;
    out[key] = {
      ...def,
      enabled: src.enabled !== undefined ? Boolean(src.enabled) : def.enabled,
      name: String(src.name || def.name).trim().slice(0, 40),
      markets: normMarketAccess(src.markets || def.markets),
      instruments: insts.length ? [...new Set(insts)] : def.instruments,
      max_per_symbol: Math.min(10, Math.max(1, Math.round(Number(src.max_per_symbol ?? def.max_per_symbol)) || 1)),
      max_sl_per_symbol: (() => { const v = src.max_sl_per_symbol; const n = (v !== undefined && v !== null && v !== "") ? Number(v) : (def.max_sl_per_symbol ?? 1); return isNaN(n) ? 1 : Math.min(5, Math.max(0, Math.round(n))); })(),
      use_filters: src.use_filters !== undefined ? Boolean(src.use_filters) : def.use_filters,
      show_name_to_users: src.show_name_to_users !== undefined ? Boolean(src.show_name_to_users) : def.show_name_to_users,
      be_rr: Math.min(3.0, Math.max(0.5, Number(src.be_rr ?? def.be_rr) || 1.0)),
      ema10_exit_after_be: src.ema10_exit_after_be !== undefined ? Boolean(src.ema10_exit_after_be) : def.ema10_exit_after_be,
      retest_bars: Math.min(20, Math.max(2, Math.round(Number(src.retest_bars ?? def.retest_bars)) || 8))
    };
    if (key === "red_bar") out[key].cutoff_ist = normHHMM(src.cutoff_ist, def.cutoff_ist);
    if (key === "mid_day") {
      out[key].ref_start = normHHMM(src.ref_start, def.ref_start);
      out[key].ref_end   = normHHMM(src.ref_end, def.ref_end);
    }
    if (key === "apex_pulse") {
      out[key].ref_start = normHHMM(src.ref_start, def.ref_start);
      out[key].mcx_ref_start = normHHMM(src.mcx_ref_start, def.mcx_ref_start);
      out[key].cutoff_ist = normHHMM(src.cutoff_ist, def.cutoff_ist);
      out[key].mcx_cutoff_ist = normHHMM(src.mcx_cutoff_ist, def.mcx_cutoff_ist);
      out[key].skip_first_bar = src.skip_first_bar !== false;
      out[key].retest_5ema_entry = src.retest_5ema_entry !== false;
      out[key].atr_mult = Math.min(4.0, Math.max(0.5, Number(src.atr_mult ?? def.atr_mult) || 1.2));
      let minPc = Math.min(1.0, Math.max(0.05, Number(src.min_candle_pct ?? def.min_candle_pct) || 0.15));
      let maxPc = Math.min(5.0, Math.max(0.5, Number(src.max_candle_pct ?? def.max_candle_pct) || 1.5));
      if (minPc >= maxPc) { minPc = 0.15; maxPc = 1.5; }
      out[key].min_candle_pct = +minPc.toFixed(2);
      out[key].max_candle_pct = +maxPc.toFixed(2);
    }
  }
  return out;
}
function detectDevice(ua) {
  const s = String(ua || "");
  if (/android|iphone|ipad|ipod|mobile/i.test(s)) return "Mobile";
  if (/windows|macintosh|linux|cros/i.test(s)) return "Desktop";
  return "Web";
}
function isMcxItem(item) {
  if (!item || typeof item !== "object") return false;
  const t = String(item.Type || "").toUpperCase(), sym = String(item.Symbol || item.symbol || "").trim().toUpperCase(), sec = String(item.Sector || "").toUpperCase(), cat = String(item.Option_Category || "").toUpperCase();
  if (t === "COMMODITY" || cat === "MCX" || sym.includes("(MCX)") || sec.includes("MCX")) return true;
  return /^(GOLD|GOLDM|CRUDEOIL|CRUDEOILM|NATURALGAS|NATGASMINI)(\s|\(|$|\d)/.test(sym);
}
function isMcxOcEntry(key, val) {
  return String(val?.category || "").toUpperCase() === "MCX" || String(key || "").toUpperCase().includes("(MCX)");
}
function filterOcByAccess(ocMap, access) {
  if (!ocMap || typeof ocMap !== "object") return {};
  const acc = normMarketAccess(access);
  if (acc === "BOTH") return ocMap;
  const out = {};
  for (const [k, v] of Object.entries(ocMap)) {
    const mcx = isMcxOcEntry(k, v);
    if ((acc === "MCX" && mcx) || (acc === "NSE" && !mcx)) out[k] = v;
  }
  return out;
}
function filterSignalsByAccess(list, access) {
  if (!Array.isArray(list)) return [];
  const acc = normMarketAccess(access);
  if (acc === "BOTH") return list;
  return list.filter(s => (acc === "MCX" ? isMcxItem(s) : !isMcxItem(s)));
}
function stripAiFromSignal(sig, strategies) {
  if (!sig || typeof sig !== "object") return sig;
  const clean = {};
  for (const [k, v] of Object.entries(sig)) {
    if (/^ai_/i.test(k)) continue;
    clean[k] = v;
  }
  if (clean.Strategy && strategies) {
    const sk = String(clean.Strategy_Key || "").toLowerCase();
    if (sk && strategies[sk] && strategies[sk].show_name_to_users === false) {
      clean.Strategy = "Active Signal";
      clean.Source = "Scanner 5M";
      clean.Alert_Note = "5M Setup";
      delete clean.Strategy_Key;
    }
  }
  return clean;
}
const ADMIN_ONLY_CFG_KEYS = new Set([
  "coupons", "apex_min_rvol", "apex_min_adx",
  "breakout_body_ratio_min", "retest_body_ratio_min", "require_adx_slope_di",
  "apex_max_chase_mult", "active_max_chase_atr_mult",
  "pdh_pdl_min_r", "atr_retest_band_mult", "atr_retest_ema_mult",
  "max_per_sector_open", "oi_level_rejection_confirm",
  "swing_require_nifty_regime", "swing_require_weekly_ema20", "swing_require_rs", "swing_strict_eod",
  "vix_regime_enabled", "vix_block_nse_opt_buy_panic"
]);
function stripAiFromConfig(cfg) {
  if (!cfg || typeof cfg !== "object") return {};
  const clean = {};
  for (const [k, v] of Object.entries(cfg)) {
    if (/^(ai_|meta_|wf_|cost_bps_)/i.test(k) || ADMIN_ONLY_CFG_KEYS.has(k)) continue;
    clean[k] = v;
  }
  return clean;
}
function passesGlobalQualityFilters(s, cfg) {
  if (!s || typeof s !== "object") return false;
  if (String(s.Entry_Status || "").toUpperCase() === "INDICATOR") return true;
  const minAdx = Number(cfg?.min_adx ?? 20);
  if (minAdx > 0 && s.ADX !== undefined && s.ADX !== null && s.ADX !== "") {
    const av = Number(s.ADX);
    if (!isNaN(av) && av < minAdx) return false;
  }
  const minRv = Number(cfg?.min_rvol ?? 1.5);
  if (minRv > 0 && String(s.Type || "").toUpperCase() === "STOCK" && s.R_Factor !== undefined && s.R_Factor !== null && s.R_Factor !== "") {
    const rv = Number(s.R_Factor);
    if (!isNaN(rv) && rv < minRv) return false;
  }
  return true;
}
function filterAndSanitizeSignalsForUser(list, cfg, marketAccess = "BOTH") {
  if (!Array.isArray(list)) return [];
  const shouldStealthFilter = Boolean(cfg?.ai_ml_enabled) && String(cfg?.ai_ml_mode || "").toUpperCase() === "STEALTH_FILTER";
  const minProb = Number(cfg?.ai_min_win_prob ?? 55);
  const scoped = filterSignalsByAccess(list, marketAccess);
  const out = [];
  for (const s of scoped) {
    if (!passesGlobalQualityFilters(s, cfg)) continue;
    if (shouldStealthFilter) {
      if (s.AI_Stealth_Block === true) continue;
      if (s.AI_Win_Prob !== undefined && s.AI_Win_Prob !== null && s.AI_Win_Prob !== "") {
        const p = Number(s.AI_Win_Prob);
        if (!isNaN(p) && p < minProb) continue;
      }
    }
    out.push(stripAiFromSignal(s, cfg?.strategies));
  }
  return out;
}
function sanitizeJournalRowForUser(r, strategies) {
  const stratRaw = String(r.Strategy || "");
  let stratOut = stratRaw;
  const sidPrefix = String(r.Signal_ID || "").split("|")[0].toLowerCase();
  if (strategies && sidPrefix && strategies[sidPrefix] && strategies[sidPrefix].show_name_to_users === false) {
    stratOut = "Active Signal";
  }
  return {
    Signal_ID: r.Signal_ID || "",
    Date_IST: r.Date_IST || "",
    Candle_Time_IST: r.Candle_Time_IST || "",
    Timeframe: r.Timeframe || "5M",
    Type: r.Type || "STOCK",
    Sector: r.Sector || "",
    Symbol: r.Symbol || "",
    Side: r.Side || "",
    Strategy: stratOut || (r.Timeframe === "1D" ? "MoneyFlow Pro 1D" : "Active Signal"),
    Setup_Score: r.Setup_Score || "",
    Setup_Grade: r.Setup_Grade || "",
    Signal_Price: r.Signal_Price || "",
    Entry_Status: r.Entry_Status || "",
    Entry_Price_5EMA: r.Entry_Price_5EMA || "",
    Entry_Time_IST: r.Entry_Time_IST || "",
    SL: r.SL || "",
    Initial_SL: r.Initial_SL || r.SL || "",
    TP1: r.TP1 || "",
    TP2: r.TP2 || "",
    TP3: r.TP3 || "",
    Peak_TP: r.Peak_TP || "",
    Signal_Time_IST: r.Signal_Time_IST || r.Candle_Time_IST || "",
    Exit_Time_IST: r.Exit_Time_IST || "",
    Exit_Reason: r.Exit_Reason || "",
    Hold_Minutes: r.Hold_Minutes || "",
    Hold_Duration: r.Hold_Duration || "",
    TP_Hits_Pts: r.TP_Hits_Pts || "",
    Trade_Open: r.Trade_Open || "",
    TSL_Active: r.TSL_Active || "No",
    Breakeven_SL: r.Breakeven_SL || "No",
    Max_Move_Pts: r.Max_Move_Pts || "",
    EOD_Max_Move_Pts: r.EOD_Max_Move_Pts || r.Max_Move_Pts || "",
    EOD_PnL_Pts: r.EOD_PnL_Pts || "",
    R_Factor: r.R_Factor || "",
    ADX: r.ADX || ""
  };
}

// ==================== PASSWORD, SESSIONS & FERNET VAULT ====================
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
    if (!safeEq(sig, expected)) return null;
    const data = JSON.parse(Buffer.from(body.replace(/-/g, "+").replace(/_/g, "/"), "base64").toString("utf8"));
    if (!data?.exp || Date.now() > data.exp) return null;
    return data;
  } catch (e) { return null; }
}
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
function decryptUpstoxVault(encStr) {
  const secrets = [ENCRYPTION_KEY, TG_TOKEN].filter(Boolean);
  for (const sec of secrets) {
    try {
      const dec = fernetDecrypt(encStr, sec);
      if (dec) return dec;
    } catch (e) {}
  }
  return null;
}

// ==================== GITHUB PERSISTENCE (DATA BRANCH + SAFE 404 / 409 / >1MB RAW) ====================
function ghHdr(extra = {}) {
  const h = { Accept: "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "MoneyFlow-v24.19", ...extra };
  if (GITHUB_TOKEN) h.Authorization = `Bearer ${GITHUB_TOKEN}`;
  return h;
}
async function ghGet(fn, skipEtag = false) {
  try {
    const url = `https://api.github.com/repos/${GITHUB_REPO}/contents/${fn}?ref=${encodeURIComponent(DATA_BRANCH)}`;
    const cached = !skipEtag ? ghEtagCache.get(fn) : null;
    const extraHdr = { "Cache-Control": "no-cache" };
    if (cached?.etag) extraHdr["If-None-Match"] = cached.etag;
    const r = await fetchWithTimeout(url, { headers: ghHdr(extraHdr) }, 9000);
    if (r.status === 304 && cached) {
      return { ok: true, status: 304, notFound: false, text: cached.text, sha: cached.sha, unchanged: true };
    }
    if (r.status === 404) {
      ghEtagCache.delete(fn);
      return { ok: true, status: 404, notFound: true, text: null, sha: null };
    }
    if (!r.ok) return { ok: false, status: r.status, error: `GitHub HTTP ${r.status}`, text: null, sha: null };
    const j = await r.json();
    let text = "";
    let rawOk = true;
    if (j.content) {
      text = Buffer.from(j.content, "base64").toString("utf8");
    } else if (Number(j.size || 0) > 0) {
      const rawR = await fetchWithTimeout(url, { headers: ghHdr({ Accept: "application/vnd.github.raw", "Cache-Control": "no-cache" }) }, 12000);
      if (rawR.ok) text = await rawR.text();
      else rawOk = false;
    }
    const etag = r.headers.get("etag") || "";
    if (etag && rawOk && j.sha) {
      ghEtagCache.set(fn, { etag, text, sha: j.sha });
    }
    return { ok: true, status: 200, notFound: false, text, sha: j.sha || null };
  } catch (e) {
    return { ok: false, status: 0, error: e.message || "GitHub network error", text: null, sha: null };
  }
}
async function ghPut(fn, str, msg, sha = null) {
  if (!GITHUB_TOKEN) return { ok: false, error: "GITHUB_TOKEN missing" };
  let fileSha = sha;
  if (!fileSha) {
    const got = await ghGet(fn);
    if (!got.ok) return { ok: false, error: got.error };
    fileSha = got.sha;
  }
  for (let attempt = 1; attempt <= 3; attempt++) {
    const body = { message: msg, content: Buffer.from(str, "utf8").toString("base64"), branch: DATA_BRANCH };
    if (fileSha) body.sha = fileSha;
    const r = await fetchWithTimeout(`https://api.github.com/repos/${GITHUB_REPO}/contents/${fn}`, {
      method: "PUT", headers: ghHdr({ "Content-Type": "application/json" }), body: JSON.stringify(body)
    });
    if (r.ok) { ghEtagCache.delete(fn); return { ok: true }; }
    if (r.status === 409 && attempt < 3) {
      await sleep(180 * attempt + Math.floor(Math.random() * 140));
      ghEtagCache.delete(fn);
      const got = await ghGet(fn, true);
      if (!got.ok) return { ok: false, error: got.error };
      fileSha = got.sha;
      continue;
    }
    return { ok: false, error: `GitHub HTTP ${r.status}` };
  }
  return { ok: false, error: "GitHub write conflict" };
}
async function ghMutateText(fn, mutatorFn, msg) {
  if (!GITHUB_TOKEN) return { ok: false, error: "GITHUB_TOKEN missing" };
  for (let attempt = 1; attempt <= 4; attempt++) {
    const got = await ghGet(fn);
    if (!got.ok) return { ok: false, error: got.error };
    const res = mutatorFn(got.text || "");
    if (res && res.abort) return res;
    const nextText = typeof res === "string" ? res : String(res?.next ?? "");
    const body = { message: msg, content: Buffer.from(nextText, "utf8").toString("base64"), branch: DATA_BRANCH };
    if (got.sha) body.sha = got.sha;
    const r = await fetchWithTimeout(`https://api.github.com/repos/${GITHUB_REPO}/contents/${fn}`, {
      method: "PUT", headers: ghHdr({ "Content-Type": "application/json" }), body: JSON.stringify(body)
    });
    if (r.ok) { ghEtagCache.delete(fn); return { ok: true, text: nextText, meta: res }; }
    if (r.status === 409 && attempt < 4) { ghEtagCache.delete(fn); await sleep(150 * attempt + Math.floor(Math.random() * 180)); continue; }
    return { ok: false, error: `GitHub HTTP ${r.status}` };
  }
  return { ok: false, error: "Busy, please retry." };
}
async function ghMutateJsonArray(fn, mutatorFn, msg) {
  if (!GITHUB_TOKEN) return { ok: false, error: "GITHUB_TOKEN missing" };
  for (let attempt = 1; attempt <= 4; attempt++) {
    const got = await ghGet(fn);
    if (!got.ok) return { ok: false, error: got.error };
    const arr = safeJsonParse(got.text, []);
    const list = Array.isArray(arr) ? arr : [];
    const res = mutatorFn(list);
    if (res && res.abort) return res;
    const nextList = (res && Array.isArray(res.next)) ? res.next : list;
    const body = { message: msg, content: Buffer.from(JSON.stringify(nextList, null, 2), "utf8").toString("base64"), branch: DATA_BRANCH };
    if (got.sha) body.sha = got.sha;
    const r = await fetchWithTimeout(`https://api.github.com/repos/${GITHUB_REPO}/contents/${fn}`, {
      method: "PUT", headers: ghHdr({ "Content-Type": "application/json" }), body: JSON.stringify(body)
    });
    if (r.ok) { ghEtagCache.delete(fn); return { ok: true, data: nextList, meta: res }; }
    if (r.status === 409 && attempt < 4) { ghEtagCache.delete(fn); await sleep(150 * attempt + Math.floor(Math.random() * 180)); continue; }
    return { ok: false, error: `GitHub HTTP ${r.status}` };
  }
  return { ok: false, error: "Busy, please retry." };
}
async function ghMutateJsonObject(fn, mutatorFn, msg) {
  if (!GITHUB_TOKEN) return { ok: false, error: "GITHUB_TOKEN missing" };
  for (let attempt = 1; attempt <= 4; attempt++) {
    const got = await ghGet(fn);
    if (!got.ok) return { ok: false, error: got.error };
    const parsed = safeJsonParse(got.text, {});
    const obj = (parsed && typeof parsed === "object" && !Array.isArray(parsed)) ? parsed : {};
    const res = mutatorFn(obj);
    if (res && res.abort) return res;
    const nextObj = (res && res.next && typeof res.next === "object") ? res.next : obj;
    const body = { message: msg, content: Buffer.from(JSON.stringify(nextObj, null, 2), "utf8").toString("base64"), branch: DATA_BRANCH };
    if (got.sha) body.sha = got.sha;
    const r = await fetchWithTimeout(`https://api.github.com/repos/${GITHUB_REPO}/contents/${fn}`, {
      method: "PUT", headers: ghHdr({ "Content-Type": "application/json" }), body: JSON.stringify(body)
    });
    if (r.ok) { ghEtagCache.delete(fn); return { ok: true, data: nextObj, meta: res }; }
    if (r.status === 409 && attempt < 4) { ghEtagCache.delete(fn); await sleep(150 * attempt + Math.floor(Math.random() * 180)); continue; }
    return { ok: false, error: `GitHub HTTP ${r.status}` };
  }
  return { ok: false, error: "Busy, please retry." };
}

// ==================== IST TIME & ASSET HELPERS ====================
function istTodayIso() { return new Date(Date.now() + 5.5 * 3600000).toISOString().slice(0, 10); }
function addDaysToIso(baseIso, days) {
  const baseMs = Date.parse(`${baseIso}T00:00:00Z`);
  const safeBase = isNaN(baseMs) ? Date.parse(`${istTodayIso()}T00:00:00Z`) : baseMs;
  return new Date(safeBase + Math.max(1, Number(days || 30)) * 86400000).toISOString().slice(0, 10);
}
function formatMsToIst(ms) {
  const d = new Date(ms + 5.5 * 3600000);
  const mo = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];
  const dd = String(d.getUTCDate()).padStart(2, "0"), yy = d.getUTCFullYear();
  let hr = d.getUTCHours(); const mn = String(d.getUTCMinutes()).padStart(2, "0"), sc = String(d.getUTCSeconds()).padStart(2, "0"), ap = hr >= 12 ? "PM" : "AM"; hr = hr % 12 || 12;
  return {
    display: `${dd}-${mo[d.getUTCMonth()]}-${yy} ${String(hr).padStart(2, "0")}:${mn} ${ap} IST`,
    short: `${dd}-${mo[d.getUTCMonth()]} ${String(hr).padStart(2, "0")}:${mn} ${ap} IST`,
    shortSec: `${dd}-${mo[d.getUTCMonth()]} ${String(hr).padStart(2, "0")}:${mn}:${sc} ${ap} IST`,
    candle: `${dd}-${mo[d.getUTCMonth()]} ${String(d.getUTCHours()).padStart(2, "0")}:${mn}`,
    iso: `${yy}-${String(d.getUTCMonth() + 1).padStart(2, "0")}-${dd}T${String(d.getUTCHours()).padStart(2, "0")}:${mn}:${sc}+05:30`
  };
}
function istNow() { return formatMsToIst(Date.now()); }
function formatIsoToIstShort(isoStr) { const ms = Date.parse(isoStr || ""); return isNaN(ms) ? "—" : formatMsToIst(ms).short; }
function parseDispDateMs(str) {
  const m = String(str || "").trim().match(/^(\d{1,2})-([A-Za-z]{3})-(\d{4})$/);
  if (!m) return null;
  const mos = { jan:0,feb:1,mar:2,apr:3,may:4,jun:5,jul:6,aug:7,sep:8,oct:9,nov:10,dec:11 };
  const mo = mos[m[2].toLowerCase()];
  return mo == null ? null : Date.UTC(+m[3], mo, +m[1]);
}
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

// ==================== TELEGRAM HELPERS (STRICT PRIVATE ADMIN ISOLATION) ====================
async function sendTelegramMsg(chatId, text, extra = {}) {
  if (!TG_TOKEN || !chatId) return { ok: false, error: "Telegram credentials missing" };
  let r = await fetchWithTimeout(`https://api.telegram.org/bot${TG_TOKEN}/sendMessage`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ chat_id: chatId, text, parse_mode: "Markdown", ...extra })
  });
  if (r.status === 400 && !extra.reply_markup) {
    r = await fetchWithTimeout(`https://api.telegram.org/bot${TG_TOKEN}/sendMessage`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ chat_id: chatId, text, ...extra })
    });
  }
  if (!r.ok) {
    const errTxt = await r.text().catch(() => "");
    return { ok: false, error: `TG HTTP ${r.status}${errTxt ? ": " + errTxt.slice(0, 120) : ""}` };
  }
  return { ok: true };
}
async function sendTelegramChunks(text, targetChatId = TG_CHAT, extra = {}) {
  if (!TG_TOKEN || !targetChatId) return { ok: false, error: "Telegram credentials missing" };
  const chunks = [];
  for (let i = 0; i < text.length; i += 3800) chunks.push(text.slice(i, i + 3800));
  for (let idx = 0; idx < chunks.length; idx++) {
    const isLast = idx === chunks.length - 1;
    const opts = { ...(extra.disable_web_page_preview ? { disable_web_page_preview: true } : {}) };
    if (isLast && extra.reply_markup) opts.reply_markup = extra.reply_markup;
    const res = await sendTelegramMsg(targetChatId, chunks[idx], opts);
    if (!res.ok) return res;
  }
  return { ok: true };
}
async function sendAdminTelegram(text) {
  if (!ADMIN_TG_CHAT) return { ok: false, error: "ADMIN_TELEGRAM_CHAT_ID not configured in Vercel" };
  return sendTelegramChunks(text, ADMIN_TG_CHAT);
}
async function sendAdminDocument(contentStr, filename, caption = "") {
  if (!TG_TOKEN || !ADMIN_TG_CHAT) return { ok: false, error: "Telegram Admin credentials missing" };
  try {
    const fd = new FormData();
    fd.append("chat_id", ADMIN_TG_CHAT);
    if (caption) fd.append("caption", caption.slice(0, 900));
    fd.append("document", new Blob([contentStr], { type: "application/json" }), filename);
    const r = await fetchWithTimeout(`https://api.telegram.org/bot${TG_TOKEN}/sendDocument`, { method: "POST", body: fd }, 20000);
    return r.ok ? { ok: true } : { ok: false, error: `TG Doc HTTP ${r.status}` };
  } catch (e) { return { ok: false, error: e.message || "Backup send failed" }; }
}
function makeRefCode(username) {
  const clean = String(username || "").toUpperCase().replace(/[^A-Z0-9]/g, "").slice(0, 12);
  return clean ? `MF-${clean}` : "";
}
async function appendAuditLog(action, target = "", detail = "", actor = "Admin") {
  try {
    const now = istNow();
    const actStr = String(actor || "Admin").slice(0, 40);
    const detStr = String(detail || "").slice(0, 180);
    await ghMutateJsonArray(AUDIT_LOG_FILE, list => {
      const entry = {
        id: `AUD-${Date.now().toString(36).toUpperCase()}`,
        ts: Date.now(),
        at_ist: now.short,
        actor: actStr,
        action: String(action || "").slice(0, 40),
        target: String(target || "").slice(0, 50),
        detail: detStr
      };
      return { next: [entry, ...list].slice(0, 250) };
    }, `Audit ${action} [skip ci]`);
  } catch (e) {}
}
async function notifyManagerAction(auth, actionLabel, target = "", detail = "") {
  if (!auth || auth.role !== "manager") return;
  const now = istNow().display;
  const txt = `👮 *Manager Action Alert*\n👤 *Manager:* \`${escMd(auth.username)}\`\n⚡ *Action:* ${escMd(actionLabel)}${target ? `\n🎯 *Target:* \`${escMd(target)}\`` : ""}${detail ? `\n📝 ${escMd(detail)}` : ""}\n🕒 ${now}`;
  await sendAdminTelegram(txt).catch(() => {});
}
async function computePublicVerifiedStats(cfg) {
  if (cfg.show_login_stats === false) return null;
  if (cachedPubStats.data && (Date.now() - cachedPubStats.ts) < 120000) return cachedPubStats.data;
  try {
    const [rows, pBase] = await Promise.all([loadJournalCached(false), loadPortalBase(false).catch(() => null)]);
    const todayMs = Date.parse(istTodayIso() + "T00:00:00Z");
    const cutoff = todayMs - 6 * 86400000;
    const recent = rows.filter(r => {
      if (String(r.Alert_Note || "").includes("[STEALTH_BLOCK]")) return false;
      if (!String(r.Telegram_Sent || "").trim().toUpperCase().startsWith("SENT:")) return false;
      const ms = parseDispDateMs(r.Date_IST);
      return ms == null || ms >= cutoff;
    });
    let tp = 0, sl = 0, netR = 0, rCnt = 0;
    for (const r of recent) {
      const st = String(r.Entry_Status || "").toUpperCase();
      if (st.includes("TP") || st === "EMA10 EXIT" || st === "TSL EXIT") tp++;
      else if (st === "SL HIT") sl++;
      const pnl = r.EOD_PnL_Pts !== "" && r.EOD_PnL_Pts != null ? Number(r.EOD_PnL_Pts) : NaN;
      const ep = Number(r.Entry_Price_5EMA || r.Signal_Price || 0);
      const slBase = Number(r.Initial_SL || r.SL || 0);
      const rk = Math.abs(ep - slBase);
      if (!isNaN(pnl) && rk > 0) {
        const rv = pnl / rk;
        if (rv >= -10 && rv <= 50) { netR += rv; rCnt++; }
      }
    }
    const dec = tp + sl;
    const stats = {
      days: 7,
      total_signals: recent.length,
      decided: dec,
      tp_hits: tp,
      sl_hits: sl,
      win_rate: dec ? +((tp / dec) * 100).toFixed(1) : 0,
      net_r: +netR.toFixed(1),
      stocks_tracked: (pBase?.stock_flows?.length || 218)
    };
    cachedPubStats = { data: stats, ts: Date.now() };
    return stats;
  } catch (e) { return null; }
}
const MARKET_HOLIDAYS = {
  "2026-01-26": { name: "Republic Day", type: "FULL" },
  "2026-03-03": { name: "Holi", type: "NSE_ONLY" },
  "2026-03-26": { name: "Shri Ram Navami", type: "NSE_ONLY" },
  "2026-03-31": { name: "Shri Mahavir Jayanti", type: "NSE_ONLY" },
  "2026-04-03": { name: "Good Friday", type: "FULL" },
  "2026-04-14": { name: "Dr. Baba Saheb Ambedkar Jayanti", type: "NSE_ONLY" },
  "2026-05-01": { name: "Maharashtra Day", type: "NSE_ONLY" },
  "2026-05-28": { name: "Bakri Id", type: "NSE_ONLY" },
  "2026-06-26": { name: "Muharram", type: "NSE_ONLY" },
  "2026-09-14": { name: "Ganesh Chaturthi", type: "NSE_ONLY" },
  "2026-10-02": { name: "Mahatma Gandhi Jayanti", type: "FULL" },
  "2026-10-20": { name: "Dussehra", type: "NSE_ONLY" },
  "2026-11-10": { name: "Diwali Balipratipada", type: "NSE_ONLY" },
  "2026-11-24": { name: "Prakash Gurpurb Sri Guru Nanak Dev", type: "NSE_ONLY" },
  "2026-12-25": { name: "Christmas", type: "FULL" },
  "2027-01-26": { name: "Republic Day", type: "FULL" },
  "2027-03-22": { name: "Holi", type: "NSE_ONLY" },
  "2027-03-26": { name: "Good Friday", type: "FULL" },
  "2027-04-14": { name: "Dr. Baba Saheb Ambedkar Jayanti", type: "NSE_ONLY" },
  "2027-04-15": { name: "Shri Ram Navami", type: "NSE_ONLY" },
  "2027-04-19": { name: "Shri Mahavir Jayanti", type: "NSE_ONLY" },
  "2027-05-17": { name: "Bakri Id", type: "NSE_ONLY" },
  "2027-06-15": { name: "Muharram", type: "NSE_ONLY" },
  "2027-10-02": { name: "Mahatma Gandhi Jayanti", type: "FULL" },
  "2027-10-11": { name: "Dussehra", type: "NSE_ONLY" },
  "2027-10-29": { name: "Diwali Balipratipada", type: "NSE_ONLY" },
  "2027-11-15": { name: "Guru Nanak Jayanti", type: "NSE_ONLY" },
  "2027-12-25": { name: "Christmas", type: "FULL" }
};
function getTodayHolidayInfo(cfg) {
  const todayIso = istTodayIso();
  const spDate = String(cfg?.special_trading_date || "").trim();
  const spLbl = String(cfg?.special_trading_label || "").trim();
  if (spDate && spDate === todayIso) {
    return { date: todayIso, is_holiday: false, type: "SPECIAL", name: spLbl || "Special Trading Session", mcx_evening_open: true, special_override: true };
  }
  const hol = MARKET_HOLIDAYS[todayIso];
  if (hol) {
    return { date: todayIso, is_holiday: true, type: hol.type, name: hol.name, mcx_evening_open: hol.type === "NSE_ONLY", special_override: false };
  }
  return { date: todayIso, is_holiday: false, type: "NONE", name: "", mcx_evening_open: false, special_override: false };
}
function maybeTriggerDowntimeAlert(data, cfg) {
  try {
    if (!ADMIN_TG_CHAT || !TG_TOKEN || cfg?.downtime_alert_enabled === false || !data?.updated_ms) return;
    if (Date.now() - lastDowntimeTgMs < 30 * 60000) return;
    const hol = getTodayHolidayInfo(cfg);
    const d = new Date(Date.now() + 5.5 * 3600000);
    const wd = d.getUTCDay();
    if (!hol.special_override && (wd === 0 || wd === 6 || hol.type === "FULL")) return;
    const hhmm = `${String(d.getUTCHours()).padStart(2, "0")}:${String(d.getUTCMinutes()).padStart(2, "0")}`;
    const inNse = !hol.is_holiday && hhmm >= "09:22" && hhmm <= "15:25";
    const inMcx = hol.type === "NSE_ONLY" ? (hhmm >= "17:08" && hhmm <= "23:45") : (hhmm >= "09:08" && hhmm <= "23:45");
    if (!inNse && !inMcx) return;
    const ageMin = Math.floor((Date.now() - Number(data.updated_ms)) / 60000);
    if (ageMin >= 15) {
      lastDowntimeTgMs = Date.now();
      sendAdminTelegram(`🚨 *MoneyFlow Pro v24.19 Scanner Downtime Alert*\n⏳ Last scan was *${ageMin} minutes ago* (\`${data.updated_at_ist || "Unknown"}\`)!\nPlease check GitHub Actions & cron-job.org immediately.`).catch(() => {});
    }
  } catch (e) {}
}

// ==================== LOADERS & AUTH ====================
async function loadConfig(fresh = false) {
  if (!fresh && cachedCfg.data && (Date.now() - cachedCfg.ts) < 15000) return cachedCfg.data;
  const got = await ghGet(CONFIG_FILE);
  if (!got.ok && cachedCfg.data) return cachedCfg.data;
  const parsed = safeJsonParse(got.text, {});
  const merged = { ...DEFAULT_CONFIG, ...(parsed && typeof parsed === "object" ? parsed : {}) };
  merged.plans = sanitizePlans(merged.plans);
  merged.coupons = sanitizeCoupons(merged.coupons !== undefined ? merged.coupons : DEFAULT_COUPONS);
  merged.strategies = sanitizeStrategies(merged.strategies);
  merged.trial_enabled = merged.trial_enabled !== false;
  merged.show_user_pnl = merged.show_user_pnl !== false;
  merged.show_login_stats = merged.show_login_stats !== false;
  merged.referral_enabled = merged.referral_enabled !== false;
  merged.referral_bonus_days = Math.min(60, Math.max(1, Math.round(Number(merged.referral_bonus_days ?? 5)) || 5));
  merged.downtime_alert_enabled = merged.downtime_alert_enabled !== false;
  merged.trial_mode = String(merged.trial_mode || "MANUAL").toUpperCase() === "AUTO" ? "AUTO" : "MANUAL";
  merged.trial_days = Math.min(30, Math.max(1, Math.round(Number(merged.trial_days || 3)) || 3));
  merged.trial_market_access = normMarketAccess(merged.trial_market_access || "NSE");
  merged.trial_require_tg_otp = merged.trial_require_tg_otp !== false;
  const _gmLoad = String(merged.geo_mode || "GPS_REQUIRED").toUpperCase();
  merged.geo_mode = ["GPS_REQUIRED", "GPS_IP", "IP_ONLY"].includes(_gmLoad) ? _gmLoad : "GPS_REQUIRED";
  merged.nse_open         = normHHMM(merged.nse_open, "09:15");
  merged.nse_close        = normHHMM(merged.nse_close, "15:45");
  merged.nse_no_new_entry = normHHMM(merged.nse_no_new_entry, "14:45");
  merged.nse_square_off   = normHHMM(merged.nse_square_off, "15:15");
  let apCut = normHHMM(merged.apex_cutoff_ist, "12:00");
  let apSq  = normHHMM(merged.apex_squareoff_ist, "15:15");
  if (!(apCut < apSq && apSq <= merged.nse_close)) {
    apCut = "12:00";
    apSq = "15:15" <= merged.nse_close ? "15:15" : merged.nse_close;
  }
  merged.apex_cutoff_ist     = apCut;
  merged.apex_squareoff_ist  = apSq;
  merged.apex_atr_mult       = Math.min(4.0, Math.max(0.5, Number(merged.apex_atr_mult ?? 1.2) || 1.2));
  let apMinPc = Math.min(1.0, Math.max(0.05, Number(merged.apex_min_candle_pct ?? 0.15) || 0.15));
  let apMaxPc = Math.min(5.0, Math.max(0.5, Number(merged.apex_max_candle_pct ?? 1.5) || 1.5));
  if (apMinPc >= apMaxPc) { apMinPc = 0.15; apMaxPc = 1.5; }
  merged.apex_min_candle_pct = apMinPc;
  merged.apex_max_candle_pct = apMaxPc;
  const _nClamp = (v, mn, mx, fb) => { const n = (v !== undefined && v !== null && v !== "") ? Number(v) : NaN; return isNaN(n) ? fb : +Math.min(mx, Math.max(mn, n)).toFixed(2); };
  const _iClamp = (v, mn, mx, fb) => { const n = (v !== undefined && v !== null && v !== "") ? Number(v) : NaN; return isNaN(n) ? fb : Math.min(mx, Math.max(mn, Math.round(n))); };
  merged.apex_min_rvol       = _nClamp(parsed?.apex_min_rvol ?? merged.min_rvol, 0.0, 10.0, 1.2);
  merged.apex_min_adx        = _nClamp(parsed?.apex_min_adx ?? merged.min_adx, 0.0, 60.0, 20);
  merged.breakout_body_ratio_min    = _nClamp(merged.breakout_body_ratio_min, 0.10, 1.0, 0.55);
  merged.retest_body_ratio_min      = _nClamp(merged.retest_body_ratio_min, 0.0, 1.0, 0.35);
  merged.require_adx_slope_di       = merged.require_adx_slope_di !== false;
  merged.apex_max_chase_mult        = _nClamp(merged.apex_max_chase_mult, 0.0, 5.0, 1.0);
  merged.active_max_chase_atr_mult  = _nClamp(merged.active_max_chase_atr_mult, 0.0, 6.0, 1.5);
  merged.pdh_pdl_min_r              = _nClamp(merged.pdh_pdl_min_r, 0.0, 5.0, 1.5);
  merged.atr_retest_band_mult       = _nClamp(merged.atr_retest_band_mult, 0.0, 1.5, 0.20);
  merged.atr_retest_ema_mult        = _nClamp(merged.atr_retest_ema_mult, 0.0, 1.5, 0.15);
  merged.max_per_sector_open        = _iClamp(merged.max_per_sector_open, 0, 10, 2);
  merged.oi_level_rejection_confirm = merged.oi_level_rejection_confirm !== false;
  merged.swing_require_nifty_regime = merged.swing_require_nifty_regime !== false;
  merged.swing_require_weekly_ema20 = merged.swing_require_weekly_ema20 !== false;
  merged.swing_require_rs           = merged.swing_require_rs !== false;
  merged.swing_strict_eod           = merged.swing_strict_eod !== false;
  merged.vix_regime_enabled         = merged.vix_regime_enabled !== false;
  merged.vix_block_nse_opt_buy_panic = merged.vix_block_nse_opt_buy_panic !== false;
  merged.cost_bps_nse_eq            = _nClamp(merged.cost_bps_nse_eq, 0.0, 100.0, 8.0);
  merged.cost_bps_fut               = _nClamp(merged.cost_bps_fut, 0.0, 100.0, 5.0);
  merged.cost_bps_opt               = _nClamp(merged.cost_bps_opt, 0.0, 500.0, 60.0);
  merged.cost_bps_mcx               = _nClamp(merged.cost_bps_mcx, 0.0, 100.0, 6.0);
  merged.cost_bps_swing             = _nClamp(merged.cost_bps_swing, 0.0, 200.0, 25.0);
  merged.ai_min_bucket_samples      = _iClamp(merged.ai_min_bucket_samples, 5, 200, 25);
  merged.ai_bayes_alpha             = _nClamp(merged.ai_bayes_alpha, 1.0, 100.0, 15.0);
  merged.meta_min_closed_trades     = _iClamp(merged.meta_min_closed_trades, 30, 1000, 200);
  merged.meta_prob_threshold        = _nClamp(merged.meta_prob_threshold, 0.30, 0.90, 0.58);
  merged.wf_max_trades              = _iClamp(merged.wf_max_trades, 20, 2000, 400);
  merged.wf_is_ratio                = _nClamp(merged.wf_is_ratio, 0.50, 0.85, 0.70);
  merged.mcx_open         = normHHMM(merged.mcx_open, "09:00");
  merged.mcx_close        = normHHMM(merged.mcx_close, "23:55");
  merged.mcx_no_new_entry = normHHMM(merged.mcx_no_new_entry, "23:00");
  merged.mcx_square_off   = normHHMM(merged.mcx_square_off, "23:25");
  if (merged.nse_tp1_rr == null) merged.nse_tp1_rr = merged.tp1_rr ?? 2.0;
  if (merged.nse_early_be_rr == null) merged.nse_early_be_rr = merged.early_be_rr ?? 1.0;
  if (merged.mcx_tp1_rr == null) merged.mcx_tp1_rr = merged.tp1_rr ?? 1.5;
  if (merged.mcx_early_be_rr == null) merged.mcx_early_be_rr = merged.early_be_rr ?? 1.0;
  cachedCfg = { data: merged, ts: Date.now() };
  return merged;
}
async function loadUsers(fresh = false) {
  if (!fresh && cachedUsers.data && (Date.now() - cachedUsers.ts) < 12000) return cachedUsers;
  const got = await ghGet(USERS_FILE);
  if (!got.ok) return cachedUsers.data ? cachedUsers : { data: [], sha: null, ts: 0, error: got.error };
  const arr = safeJsonParse(got.text, []);
  cachedUsers = { data: Array.isArray(arr) ? arr : [], sha: got.sha, ts: Date.now() };
  return cachedUsers;
}
async function loadManagers(fresh = false) {
  if (!fresh && cachedManagers.data && (Date.now() - cachedManagers.ts) < 12000) return cachedManagers;
  const got = await ghGet(MANAGERS_FILE);
  if (!got.ok) return cachedManagers.data ? cachedManagers : { data: [], sha: null, ts: 0, error: got.error };
  const arr = safeJsonParse(got.text, []);
  cachedManagers = { data: Array.isArray(arr) ? arr : [], sha: got.sha, ts: Date.now() };
  return cachedManagers;
}
async function loadActivity(fresh = false) {
  if (!fresh && cachedActivity.data && (Date.now() - cachedActivity.ts) < 12000) return cachedActivity;
  const got = await ghGet(ACTIVITY_FILE);
  if (!got.ok && cachedActivity.data) return cachedActivity;
  const parsed = safeJsonParse(got.text, {});
  cachedActivity = { data: (parsed && typeof parsed === "object" && !Array.isArray(parsed)) ? parsed : {}, sha: got.sha, ts: Date.now() };
  return cachedActivity;
}
async function recordUserActivity(username, eventType, device = "", geo = null) {
  if (!username) return;
  const key = String(username).toLowerCase(), now = Date.now(), todayIso = istTodayIso(), nowShort = istNow().short;
  try {
    const mut = await ghMutateJsonObject(ACTIVITY_FILE, map => {
      const cur = (map[key] && typeof map[key] === "object") ? { ...map[key] } : {
        username, today_iso: todayIso, today_min: 0, last_session_min: 0
      };
      if (cur.today_iso !== todayIso) { cur.today_iso = todayIso; cur.today_min = 0; }
      if (eventType === "login") {
        cur.username = username; cur.session_start_ts = now; cur.last_ping_ts = now;
        cur.last_seen_ts = now; cur.last_seen_ist = nowShort; cur.last_session_min = 0; cur.online = true;
        if (device) cur.device = device;
      } else {
        const refTs = Number(cur.last_ping_ts || cur.last_seen_ts || now);
        const deltaMin = Math.min(10, Math.max(0, Math.round((now - refTs) / 60000)));
        cur.username = username;
        cur.today_min = Math.min(1440, Number(cur.today_min || 0) + deltaMin);
        cur.last_session_min = Math.min(1440, Number(cur.last_session_min || 0) + deltaMin);
        cur.last_ping_ts = now; cur.last_seen_ts = now; cur.last_seen_ist = nowShort;
        cur.online = (eventType === "ping");
        if (device) cur.device = device;
      }
      if (geo && (geo.lat != null || geo.loc_label)) {
        if (geo.loc_label) cur.last_loc = geo.loc_label;
        const canOverwriteCoords = (eventType === "login") || (geo.geo_src === "GPS") || (cur.last_lat == null) || (cur.last_geo_src !== "GPS");
        if (canOverwriteCoords && geo.lat != null && geo.lng != null) {
          cur.last_lat = geo.lat; cur.last_lng = geo.lng;
          cur.last_geo_src = geo.geo_src || "IP";
          cur.last_geo_acc = geo.geo_acc ?? null;
          cur.last_maps_url = geo.maps_url || `https://www.google.com/maps?q=${geo.lat},${geo.lng}`;
        }
      }
      map[key] = cur;
      return { next: map };
    }, `Activity ${eventType} ${username} [skip ci]`);
    if (mut.ok) cachedActivity = { data: mut.data, sha: null, ts: Date.now() };
  } catch (e) {}
}
async function loadSignupRequests(fresh = false) {
  if (!fresh && cachedReqs.data && (Date.now() - cachedReqs.ts) < 15000) return cachedReqs;
  const got = await ghGet(SIGNUP_REQ_FILE);
  if (!got.ok && cachedReqs.data) return cachedReqs;
  const arr = safeJsonParse(got.text, []);
  cachedReqs = { data: Array.isArray(arr) ? arr : [], sha: got.sha, ts: Date.now() };
  return cachedReqs;
}
async function loadTvSignals(fresh = false) {
  if (!fresh && (Date.now() - cachedTv.ts) < 10000) return cachedTv;
  const got = await ghGet(TV_SIGNALS_FILE);
  if (!got.ok) return cachedTv;
  const parsed = safeJsonParse(got.text, { ver: 0, signals: [] });
  const arr = Array.isArray(parsed) ? parsed : (Array.isArray(parsed.signals) ? parsed.signals : []);
  const ver = Number(parsed.ver || (arr[0]?.ts || 0));
  cachedTv = { data: arr, ver, ts: Date.now() };
  return cachedTv;
}
function getPortalDataVer(data) {
  if (!data || typeof data !== "object") return "";
  return String(data.updated_ms || data.updated_at_ist || "");
}
async function loadPortalBase(fresh = false) {
  if (!fresh && cachedPortalBase.data && (Date.now() - cachedPortalBase.ts) < 6000) return cachedPortalBase.data;
  const got = await ghGet(PORTAL_DATA_FILE);
  if (!got.ok && cachedPortalBase.data) return cachedPortalBase.data;
  if (got.unchanged && cachedPortalBase.data) {
    cachedPortalBase.ts = Date.now();
    return cachedPortalBase.data;
  }
  const parsed = safeJsonParse(got.text, null);
  if (parsed) cachedPortalBase = { data: parsed, ts: Date.now() };
  return parsed;
}
async function loadLastPostMortem(fresh = false) {
  if (!fresh && cachedPm.data && (Date.now() - cachedPm.ts) < 60000) return cachedPm.data;
  const got = await ghGet(AI_PM_FILE);
  if (!got.ok && cachedPm.data) return cachedPm.data;
  const parsed = safeJsonParse(got.text, null);
  if (parsed) cachedPm = { data: parsed, ts: Date.now() };
  return parsed;
}
async function loadJournalCached(fresh = false) {
  if (!fresh && cachedJournal.rows && (Date.now() - cachedJournal.ts) < 30000) return cachedJournal.rows;
  const got = await ghGet(JOURNAL_FILE);
  if (!got.ok && cachedJournal.rows) return cachedJournal.rows;
  const rows = got.text ? parseCsv(got.text) : [];
  cachedJournal = { rows, ts: Date.now() };
  return rows;
}
async function loadSentimentHistory(fresh = false) {
  if (!fresh && cachedSentHist.data && (Date.now() - cachedSentHist.ts) < 20000) return cachedSentHist.data;
  const got = await ghGet(SENTIMENT_HIST_FILE, fresh);
  if (!got.ok && cachedSentHist.data) return cachedSentHist.data;
  if (got.unchanged && cachedSentHist.data) {
    cachedSentHist.ts = Date.now();
    return cachedSentHist.data;
  }
  const parsed = safeJsonParse(got.text, null);
  const out = (parsed && typeof parsed === "object" && parsed.days && typeof parsed.days === "object")
    ? parsed
    : { version: PORTAL_VERSION, max_days: 30, days: {} };
  cachedSentHist = { data: out, ts: Date.now() };
  return out;
}
function normTabDateMeta(raw) {
  const s = String(raw || "").trim();
  const mos = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];
  const mIso = s.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (mIso) {
    const ms = Date.UTC(+mIso[1], +mIso[2] - 1, +mIso[3]);
    const d = new Date(ms);
    if (!isNaN(ms)) return { iso: s, disp: `${String(d.getUTCDate()).padStart(2, "0")}-${mos[d.getUTCMonth()]}-${d.getUTCFullYear()}`, ms };
  }
  const ms = parseDispDateMs(s);
  if (ms != null && !isNaN(ms)) {
    const d = new Date(ms);
    const iso = `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, "0")}-${String(d.getUTCDate()).padStart(2, "0")}`;
    return { iso, disp: `${String(d.getUTCDate()).padStart(2, "0")}-${mos[d.getUTCMonth()]}-${d.getUTCFullYear()}`, ms };
  }
  return null;
}
async function loadSignalsArchive(fresh = false) {
  if (!fresh && cachedSigArch.data && (Date.now() - cachedSigArch.ts) < 20000) return cachedSigArch.data;
  const got = await ghGet(SIGNALS_ARCHIVE_FILE, fresh);
  if (!got.ok && cachedSigArch.data) return cachedSigArch.data;
  if (got.unchanged && cachedSigArch.data) {
    cachedSigArch.ts = Date.now();
    return cachedSigArch.data;
  }
  const parsed = safeJsonParse(got.text, null);
  const out = (parsed && typeof parsed === "object" && parsed.days && typeof parsed.days === "object")
    ? parsed
    : { version: PORTAL_VERSION, max_days: 30, days: {} };
  cachedSigArch = { data: out, ts: Date.now() };
  return out;
}
function isUserExpired(u) { return Boolean(u?.expiry && String(u.expiry).trim() && istTodayIso() > String(u.expiry).trim()); }

async function authenticateRequest(req, body = {}) {
  const hdr = String(req.headers.authorization || "");
  const tok = hdr.startsWith("Bearer ") ? hdr.slice(7).trim() : String(req.query.token || body.session_token || "").trim();
  const sess = verifySessionToken(tok);
  if (!sess) return { ok: false, error: "Session missing or expired. Please login again." };
  if (sess.role === "admin") {
    const allPerms = {};
    for (const k of MANAGER_PERM_KEYS) allPerms[k] = true;
    return { ok: true, role: "admin", username: "Admin", market_access: "BOTH", permissions: allPerms };
  }
  if (sess.role === "manager") {
    const mState = await loadManagers(false);
    if (mState.error && !mState.data.length) return { ok: false, error: "Temporary auth service issue. Retry shortly." };
    const m = mState.data.find(x => String(x.username).toLowerCase() === String(sess.username).toLowerCase());
    if (!m) return { ok: false, error: "Manager account has been removed." };
    if (m.active === false) return { ok: false, error: "Manager account is blocked by Master Admin." };
    if (isUserExpired(m)) return { ok: false, error: `Manager access expired on ${m.expiry}.` };
    if (!m.active_sid) return { ok: false, error: "Session reset by Master Admin. Please login again." };
    if (!sess.sid || !safeEq(m.active_sid, sess.sid)) return { ok: false, error: "Logged out: Manager account was logged in on another device." };
    return {
      ok: true, role: "manager", username: m.username, expiry: m.expiry || "",
      sid: sess.sid, market_access: "BOTH",
      permissions: sanitizeManagerPerms(m.permissions)
    };
  }
  if (sess.role === "user") {
    const uState = await loadUsers(false);
    if (uState.error && !uState.data.length) return { ok: false, error: "Temporary auth service issue. Retry shortly." };
    const u = uState.data.find(x => String(x.username).toLowerCase() === String(sess.username).toLowerCase());
    if (!u) return { ok: false, error: "Your account has been removed." };
    if (u.active === false) return { ok: false, error: "Your account is blocked. Please contact Admin." };
    if (isUserExpired(u)) return { ok: false, error: `Your access expired on ${u.expiry}. Please renew.` };
    if (!u.active_sid) return { ok: false, error: "Session reset by Admin. Please login again." };
    if (!sess.sid || !safeEq(u.active_sid, sess.sid)) return { ok: false, error: "Logged out: Your account was logged in on another device." };
    return {
      ok: true, role: "user", username: u.username, expiry: u.expiry || "",
      sid: sess.sid, market_access: normMarketAccess(u.market_access),
      referral_code: u.referral_code || makeRefCode(u.username),
      referral_count: Number(u.referral_count || 0),
      referral_bonus_days: Number(u.referral_bonus_days || 0)
    };
  }
  return { ok: false, error: "Invalid session." };
}

// ==================== UPSTOX QUOTES & FIXED 1M LIVE OI ====================
function jwtExpDaysLeft(tok) {
  try {
    const parts = String(tok || "").split(".");
    if (parts.length !== 3) return null;
    const b64 = parts[1].replace(/-/g, "+").replace(/_/g, "/");
    const pad = b64 + "=".repeat((4 - (b64.length % 4)) % 4);
    const payload = JSON.parse(Buffer.from(pad, "base64").toString("utf8"));
    if (!payload || typeof payload.exp !== "number") return null;
    return Math.max(0, Math.ceil((payload.exp * 1000 - Date.now()) / 86400000));
  } catch (e) { return null; }
}
function calcDaysLeft(meta, rawToken = "") {
  const jwtDays = jwtExpDaysLeft(rawToken || cachedToken?.token || "");
  if (jwtDays !== null) return jwtDays;
  if (!meta?.updated_iso) return null;
  const exp = new Date(meta.updated_iso).getTime() + Number(meta.validity_days || 365) * 86400000;
  return Math.max(0, Math.ceil((exp - Date.now()) / 86400000));
}
async function loadToken(fresh = false) {
  if (!fresh && cachedToken.token && (Date.now() - cachedToken.ts) < 120000) return cachedToken;
  try {
    const got = await ghGet(TOKEN_VAULT_FILE);
    if (got.ok && got.text) {
      const m = safeJsonParse(got.text, {});
      if (m.enc) {
        const dec = decryptUpstoxVault(m.enc);
        if (dec) { cachedToken = { token: dec, meta: m, ts: Date.now() }; return cachedToken; }
      }
    }
  } catch (e) {}
  const envT = (process.env.UPSTOX_ACCESS_TOKEN || "").trim();
  if (envT) { cachedToken = { token: envT, meta: { updated_at_ist: "Vercel Env", validity_days: 365 }, ts: Date.now() }; return cachedToken; }
  return { token: null, meta: {}, ts: Date.now() };
}
async function valUpstox(tok) {
  try {
    const d0 = istTodayIso(), d7 = new Date(Date.now() + 5.5 * 3600000 - 7 * 86400000).toISOString().slice(0, 10);
    const r = await fetchWithTimeout(`https://api.upstox.com/v3/historical-candle/${encodeURIComponent("NSE_INDEX|Nifty 50")}/days/1/${d0}/${d7}`, {
      headers: { Accept: "application/json", Authorization: `Bearer ${tok}` }
    });
    return (r.ok && (await r.json()).status === "success") ? { ok: true } : { ok: false, error: `HTTP ${r.status}` };
  } catch (e) { return { ok: false, error: e.message }; }
}
async function upQuotesFull(keys, tok) {
  const out = {}, uniq = [...new Set(keys.filter(Boolean))];
  for (let i = 0; i < uniq.length; i += 200) {
    try {
      const r = await fetchWithTimeout(`https://api.upstox.com/v2/market-quote/quotes?instrument_key=${encodeURIComponent(uniq.slice(i, i + 200).join(","))}`, {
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
            prev_close: pc > 0 ? +pc.toFixed(2) : null,
            net_change: it.net_change != null ? +Number(it.net_change).toFixed(2) : (pc > 0 && ltp > 0 ? +(ltp - pc).toFixed(2) : null),
            chg_pct: +(pc > 0 && ltp > 0 ? ((ltp - pc) / pc) * 100 : 0).toFixed(2),
            vol: Number(it.volume || 0), oi: Number(it.oi || 0),
            oi_day_high: Number(it.oi_day_high || 0), oi_day_low: Number(it.oi_day_low || 0)
          };
        }
      }
    } catch (e) {}
  }
  return out;
}
function calcMaxPainJs(rows) {
  if (!rows || !rows.length) return 0;
  let best = rows[0].strike, minPain = Infinity;
  for (let i = 0; i < rows.length; i++) {
    const cand = rows[i].strike;
    let pain = 0;
    for (let j = 0; j < rows.length; j++) {
      const r = rows[j];
      if (cand > r.strike) pain += (cand - r.strike) * r.ce_oi;
      else if (cand < r.strike) pain += (r.strike - cand) * r.pe_oi;
    }
    if (pain < minPain) { minPain = pain; best = cand; }
  }
  return best;
}
function calcDualSrLevelsJs(rows, atmIdx, spot) {
  if (!Array.isArray(rows) || !rows.length) {
    return { supRow: null, resRow: null, intraSupRow: null, intraResRow: null, supPeakRow: null, resPeakRow: null };
  }
  const safeAtm = (atmIdx >= 0 && atmIdx < rows.length) ? atmIdx : Math.floor(rows.length / 2);
  const srWin = rows.slice(Math.max(0, safeAtm - 10), Math.min(rows.length, safeAtm + 11));
  const resPool = spot > 0 ? srWin.filter(r => Number(r.strike) >= spot) : srWin;
  const supPool = spot > 0 ? srWin.filter(r => Number(r.strike) <= spot) : srWin;
  const rP = resPool.length ? resPool : srWin;
  const sP = supPool.length ? supPool : srWin;

  // Method 1: Standard Broker Total OI (R >= spot, S <= spot)
  let resRow = rP.reduce((a, b) => (Number(b.ce_oi || 0) > Number(a?.ce_oi ?? -1) ? b : a), rP[0]);
  let supRow = sP.reduce((a, b) => (Number(b.pe_oi || 0) > Number(a?.pe_oi ?? -1) ? b : a), sP[0]);
  if (resRow && supRow && resRow.strike === supRow.strike && spot > 0 && srWin.length >= 2) {
    const strictSup = sP.filter(r => Number(r.strike) < spot);
    const strictRes = rP.filter(r => Number(r.strike) > spot);
    if (Number(resRow.ce_oi || 0) >= Number(supRow.pe_oi || 0) && strictSup.length) {
      supRow = strictSup.reduce((a, b) => (Number(b.pe_oi || 0) > Number(a?.pe_oi ?? -1) ? b : a), strictSup[0]);
    } else if (strictRes.length) {
      resRow = strictRes.reduce((a, b) => (Number(b.ce_oi || 0) > Number(a?.ce_oi ?? -1) ? b : a), strictRes[0]);
    }
  }

  // Method 2: Intraday OI Change / Today's Writing (R >= spot max +ce_chg, S <= spot max +pe_chg)
  const posCe = rP.filter(r => Number(r.ce_chg || 0) > 0);
  const posPe = sP.filter(r => Number(r.pe_chg || 0) > 0);
  const cPool = posCe.length ? posCe : rP;
  const pPool = posPe.length ? posPe : sP;
  let intraResRow = cPool.reduce((a, b) => (Number(b.ce_chg || 0) > Number(a?.ce_chg ?? -Infinity) ? b : a), cPool[0]);
  let intraSupRow = pPool.reduce((a, b) => (Number(b.pe_chg || 0) > Number(a?.pe_chg ?? -Infinity) ? b : a), pPool[0]);
  if (intraResRow && intraSupRow && intraResRow.strike === intraSupRow.strike && spot > 0 && srWin.length >= 2) {
    const strictSup = pPool.filter(r => Number(r.strike) < spot);
    const strictRes = cPool.filter(r => Number(r.strike) > spot);
    if (Number(intraResRow.ce_chg || 0) >= Number(intraSupRow.pe_chg || 0) && strictSup.length) {
      intraSupRow = strictSup.reduce((a, b) => (Number(b.pe_chg || 0) > Number(a?.pe_chg ?? -Infinity) ? b : a), strictSup[0]);
    } else if (strictRes.length) {
      intraResRow = strictRes.reduce((a, b) => (Number(b.ce_chg || 0) > Number(a?.ce_chg ?? -Infinity) ? b : a), strictRes[0]);
    }
  }

  // Unwinding trap peak check across ATM +-5 (catches ATM/ITM unwinding too)
  const trapWin = rows.slice(Math.max(0, safeAtm - 5), Math.min(rows.length, safeAtm + 6));
  const tW = trapWin.length ? trapWin : srWin;
  const resPeakRow = tW.reduce((a, b) => (Number(b.ce_peak_oi || 0) > Number(a?.ce_peak_oi ?? -1) ? b : a), tW[0]);
  const supPeakRow = tW.reduce((a, b) => (Number(b.pe_peak_oi || 0) > Number(a?.pe_peak_oi ?? -1) ? b : a), tW[0]);
  return { supRow, resRow, intraSupRow, intraResRow, supPeakRow, resPeakRow };
}

function evaluateOcTrapAndBiasJs({ resPeakRow, supPeakRow, intraResRow, intraSupRow, totalPcr, ceChgTot, peChgTot, spotChgPct, expiry }) {
  const ist = new Date(Date.now() + 5.5 * 3600000);
  const todayIso = ist.toISOString().slice(0, 10);
  const hhmm = ist.toISOString().slice(11, 16);
  const isExpiryToday = Boolean(expiry && String(expiry).slice(0, 10) === todayIso);
  const isExpLate = isExpiryToday && hhmm >= "13:30";
  const fadeMin = isExpLate ? 25 : 15;

  const spChg = Number(spotChgPct || 0);
  const ceTot = Number(ceChgTot || 0), peTot = Number(peChgTot || 0);
  const pcr = Number(totalPcr ?? 1.0);

  const rawCallFade = Boolean(resPeakRow && resPeakRow.ce_peak_oi > 0 && Number(resPeakRow.ce_fade_pct || 0) >= fadeMin);
  const rawPutFade  = Boolean(supPeakRow && supPeakRow.pe_peak_oi > 0 && Number(supPeakRow.pe_fade_pct || 0) >= fadeMin);

  const ceWritingDom = ceTot > 0 && (peTot <= 0 || ceTot >= peTot * 1.5);
  const peWritingDom = peTot > 0 && (ceTot <= 0 || peTot >= ceTot * 1.5);

  const callRollDown = Boolean(resPeakRow && intraResRow && Number(intraResRow.strike) < Number(resPeakRow.strike) && Number(intraResRow.ce_chg || 0) > 0);
  const putRollUp    = Boolean(supPeakRow && intraSupRow && Number(intraSupRow.strike) > Number(supPeakRow.strike) && Number(intraSupRow.pe_chg || 0) > 0);

  const ceLtpChg = (resPeakRow?.ce_ltp_chg != null && resPeakRow.ce_ltp_chg !== "" && !isNaN(Number(resPeakRow.ce_ltp_chg))) ? Number(resPeakRow.ce_ltp_chg) : null;
  const peLtpChg = (supPeakRow?.pe_ltp_chg != null && supPeakRow.pe_ltp_chg !== "" && !isNaN(Number(supPeakRow.pe_ltp_chg))) ? Number(supPeakRow.pe_ltp_chg) : null;
  const ceLtpFalling = ceLtpChg !== null && ceLtpChg < 0;
  const ceLtpRising  = ceLtpChg !== null && ceLtpChg > 0;
  const peLtpFalling = peLtpChg !== null && peLtpChg < 0;
  const peLtpRising  = peLtpChg !== null && peLtpChg > 0;

  let callCand = null;
  if (rawCallFade) {
    const falseCallTrap =
      (ceWritingDom && spChg <= -0.25) ||
      (ceLtpFalling && (ceWritingDom || callRollDown || spChg <= -0.15 || pcr <= 0.85 || isExpiryToday)) ||
      (isExpLate && callRollDown && pcr <= 0.90);
    if (falseCallTrap) {
      const note = callRollDown
        ? `${resPeakRow.strike} CE -${resPeakRow.ce_fade_pct}% → Roll ${intraResRow.strike} CE`
        : `${resPeakRow.strike} CE -${resPeakRow.ce_fade_pct}% (Profit Book)`;
      callCand = { type: "CALL_SHIFT", genuine: false, fade: Number(resPeakRow.ce_fade_pct || 0), note };
    } else {
      callCand = { type: "CALL_UNWINDING", genuine: true, fade: Number(resPeakRow.ce_fade_pct || 0), note: `${resPeakRow.strike} CE -${resPeakRow.ce_fade_pct}% from Peak${ceLtpRising ? " (LTP ▲)" : ""}` };
    }
  }

  let putCand = null;
  if (rawPutFade) {
    const falsePutTrap =
      (peWritingDom && spChg >= 0.25) ||
      (peLtpFalling && (peWritingDom || putRollUp || spChg >= 0.15 || pcr >= 1.15 || isExpiryToday)) ||
      (isExpLate && putRollUp && pcr >= 1.10);
    if (falsePutTrap) {
      const note = putRollUp
        ? `${supPeakRow.strike} PE -${supPeakRow.pe_fade_pct}% → Roll ${intraSupRow.strike} PE`
        : `${supPeakRow.strike} PE -${supPeakRow.pe_fade_pct}% (Profit Book)`;
      putCand = { type: "PUT_SHIFT", genuine: false, fade: Number(supPeakRow.pe_fade_pct || 0), note };
    } else {
      putCand = { type: "PUT_UNWINDING", genuine: true, fade: Number(supPeakRow.pe_fade_pct || 0), note: `${supPeakRow.strike} PE -${supPeakRow.pe_fade_pct}% from Peak${peLtpRising ? " (LTP ▲)" : ""}` };
    }
  }

  let chosen = null;
  if (callCand && putCand) {
    if (callCand.genuine && !putCand.genuine) chosen = callCand;
    else if (putCand.genuine && !callCand.genuine) chosen = putCand;
    else chosen = callCand.fade >= putCand.fade ? callCand : putCand;
  } else {
    chosen = callCand || putCand;
  }

  const trapAlert = chosen ? chosen.type : "";
  const trapNote  = chosen ? chosen.note : "";
  const callUnwind = Boolean(callCand && callCand.genuine);
  const putUnwind  = Boolean(putCand && putCand.genuine);

  // Confluence Guard + Extreme Delta Veto
  const extremeBearVeto = ceTot > 0 && ceTot >= Math.max(1, peTot) * 1.5 && pcr <= 0.80 && spChg <= -0.25;
  const extremeBullVeto = peTot > 0 && peTot >= Math.max(1, ceTot) * 1.5 && pcr >= 1.25 && spChg >= 0.25;
  const bullTrapOk = trapAlert === "CALL_UNWINDING" && !extremeBearVeto && (pcr >= 0.85 || peTot >= ceTot || spChg >= 0.15);
  const bearTrapOk = trapAlert === "PUT_UNWINDING"  && !extremeBullVeto && (pcr <= 1.15 || ceTot >= peTot || spChg <= -0.15);

  const peStrong = peTot > 0 && (ceTot <= 0 || peTot > ceTot * 1.25);
  const ceStrong = ceTot > 0 && (peTot <= 0 || ceTot > peTot * 1.25);
  let bias = "NEUTRAL";
  if (bullTrapOk || (pcr >= 1.15 && peTot >= ceTot) || (peStrong && pcr >= 0.90)) bias = "BULLISH";
  else if (bearTrapOk || (pcr <= 0.85 && ceTot >= peTot) || (ceStrong && pcr <= 1.10)) bias = "BEARISH";

  return { callUnwind, putUnwind, trapAlert, trapNote, bias };
}
async function fetchUpstoxOptionChainFull(ukey, exp, tok, retries = 3) {
  if (!ukey || !exp || !tok) return null;
  const url = `https://api.upstox.com/v2/option/chain?instrument_key=${encodeURIComponent(ukey)}&expiry_date=${encodeURIComponent(exp)}`;
  for (let attempt = 0; attempt < retries; attempt++) {
    try {
      const r = await fetchWithTimeout(url, { headers: { Accept: "application/json", Authorization: `Bearer ${tok}` } }, 9000);
      if (r.ok) {
        const j = await r.json();
        return Array.isArray(j?.data) && j.data.length ? j.data : null;
      }
      if ((r.status === 429 || r.status >= 500) && attempt < retries - 1) {
        const ra = Number(r.headers.get("retry-after") || 0);
        const waitMs = ra > 0 ? Math.min(3500, ra * 1000) : (420 * (attempt + 1) + Math.floor(Math.random() * 180));
        await sleep(waitMs);
        continue;
      }
      return null;
    } catch (e) {
      if (attempt < retries - 1) await sleep(350 * (attempt + 1));
    }
  }
  return null;
}
async function fetchLiveOptionChains1m(tok, force = false, prioritySym = "", fastSymsRaw = "", marketScope = "ALL") {
  const todayIso = istTodayIso();
  if (liveOiPeaks.date_iso !== todayIso) liveOiPeaks = { date_iso: todayIso, peaks: {}, opens: {}, openPcr: {}, pcrHist: {} };
  if (cachedLiveOiSym.date_iso !== todayIso) cachedLiveOiSym = { date_iso: todayIso, map: {} };
  if (!liveOiPeaks.opens) liveOiPeaks.opens = {};
  if (!liveOiPeaks.openPcr) liveOiPeaks.openPcr = {};
  if (!liveOiPeaks.pcrHist) liveOiPeaks.pcrHist = {};
  const nowHhmmOi = (() => { const d = new Date(Date.now() + 5.5 * 3600000); return `${String(d.getUTCHours()).padStart(2, "0")}:${String(d.getUTCMinutes()).padStart(2, "0")}`; })();
  const mergePcrHist = (symKey, baseArr, spotVal, pcrVal) => {
    const byTime = new Map();
    for (const srcArr of [Array.isArray(baseArr) ? baseArr : [], Array.isArray(liveOiPeaks.pcrHist[symKey]) ? liveOiPeaks.pcrHist[symKey] : []]) {
      for (const it of srcArr) { if (it && it.time) byTime.set(String(it.time), { time: String(it.time), spot: Number(it.spot || 0), pcr: Number(it.pcr || 0) }); }
    }
    if (spotVal > 0) byTime.set(nowHhmmOi, { time: nowHhmmOi, spot: +Number(spotVal).toFixed(2), pcr: +Number(pcrVal).toFixed(2) });
    const merged = Array.from(byTime.values()).sort((a, b) => a.time.localeCompare(b.time)).slice(-120);
    liveOiPeaks.pcrHist[symKey] = merged;
    return merged;
  };

  const scope = ["NSE", "MCX"].includes(String(marketScope || "ALL").trim().toUpperCase()) ? String(marketScope).trim().toUpperCase() : "ALL";
  const fastSyms = String(fastSymsRaw || "").split(",").map(s => s.trim()).filter(Boolean).slice(0, 6);
  const isPartial = fastSyms.length > 0 || scope !== "ALL";
  const nowMs = Date.now();
  const CACHE_TTL_MS = 12000;

  const baseData = await loadPortalBase(false), baseOc = baseData?.option_chain_bias;
  if (!baseOc || typeof baseOc !== "object" || !Object.keys(baseOc).length) return { ok: false, error: "Base option chain not ready." };

  let targetEntries = Object.entries(baseOc).filter(([, oc]) => oc && typeof oc === "object");
  if (scope === "NSE") targetEntries = targetEntries.filter(([sym, oc]) => !isMcxOcEntry(sym, oc));
  else if (scope === "MCX") targetEntries = targetEntries.filter(([sym, oc]) => isMcxOcEntry(sym, oc));
  if (fastSyms.length) {
    const fastSet = new Set(fastSyms);
    targetEntries = targetEntries.filter(([sym]) => fastSet.has(sym));
  }
  if (!targetEntries.length) return { ok: false, error: "No option chain symbols matched scope." };

  if (!tok) {
    const sub = {};
    for (const [sym, oc] of targetEntries) sub[sym] = oc;
    return { ok: true, fast: true, partial: isPartial, option_chain_bias: sub, updated_at_ist: baseData.updated_at_ist || istNow().shortSec, full_ok_count: Object.keys(sub).length, source: "Snapshot", cached: true };
  }

  const ikMap = baseData.instrument_keys || {}, tsIst = istNow().shortSec, updated = {};
  const toFetch = [];
  let cachedHitCount = 0, latestCachedTs = "";
  for (const [sym, oc] of targetEntries) {
    const rec = cachedLiveOiSym.map[sym];
    if (!force && rec && (nowMs - rec.ts) < CACHE_TTL_MS && rec.data) {
      updated[sym] = rec.data;
      cachedHitCount++;
      latestCachedTs = rec.updated_at_ist || latestCachedTs;
    } else {
      toFetch.push([sym, oc]);
    }
  }
  if (!toFetch.length && cachedHitCount > 0) {
    return {
      ok: true, fast: true, partial: isPartial,
      option_chain_bias: updated, updated_at_ist: latestCachedTs || tsIst,
      full_ok_count: cachedHitCount, fallback_count: 0,
      source: `Upstox 15s Cache (${cachedHitCount})`, cached: true
    };
  }

  // Step 1: Rate-limit protected throttled fetch (selected index FIRST, micro-batches of 2 with 180ms stagger -> zero HTTP 429)
  const orderedEntries = [...toFetch];
  if (prioritySym) {
    orderedEntries.sort((a, b) => (a[0] === prioritySym ? -1 : (b[0] === prioritySym ? 1 : 0)));
  }
  const fullResults = [];
  let fullOkCount = cachedHitCount;
  for (let i = 0; i < orderedEntries.length; i += 2) {
    const chunk = orderedEntries.slice(i, i + 2);
    const batchRes = await Promise.all(chunk.map(async ([sym, oc]) => {
      const spotKey = oc.spot_ikey || ikMap[sym] || FALLBACK_INDEX_KEYS[sym] || "";
      const rows = (spotKey && oc.expiry) ? await fetchUpstoxOptionChainFull(spotKey, oc.expiry, tok, 3) : null;
      if (rows && rows.length) fullOkCount++;
      return [sym, oc, spotKey, rows];
    }));
    fullResults.push(...batchRes);
    if (i + 2 < orderedEntries.length) await sleep(180);
  }

  const fallbackList = [], fallbackKeys = [];
  for (const [sym, oc, spotKey, rows] of fullResults) {
    if (!rows || !rows.length) {
      fallbackList.push([sym, oc, spotKey]);
      if (spotKey) fallbackKeys.push(spotKey);
      for (const st of (oc.strikes || [])) { if (st.ce_ikey) fallbackKeys.push(st.ce_ikey); if (st.pe_ikey) fallbackKeys.push(st.pe_ikey); }
      continue;
    }

    const oldMap = {};
    for (const s of (oc.strikes || [])) oldMap[String(s.strike)] = s;

    let spot = Number(rows[0]?.underlying_spot_price || oc.spot || 0);
    let allCeOi = 0, allPeOi = 0, allCeChg = 0, allPeChg = 0;
    const parsed = [];

    for (const it of rows) {
      const strike = Number(it.strike_price || 0);
      if (!strike) continue;
      if (spot <= 0 && it.underlying_spot_price) spot = Number(it.underlying_spot_price);
      const co = it.call_options || {}, po = it.put_options || {};
      const cm = co.market_data || {}, cg = co.option_greeks || {};
      const pm = po.market_data || {}, pg = po.option_greeks || {};
      const ceOi = Number(cm.oi || 0), peOi = Number(pm.oi || 0);
      const cePrev = cm.prev_oi != null ? Number(cm.prev_oi) : ceOi;
      const pePrev = pm.prev_oi != null ? Number(pm.prev_oi) : peOi;
      const ceChg = Math.round(ceOi - cePrev), peChg = Math.round(peOi - pePrev);
      const dispK = Number.isInteger(strike) ? strike : +strike.toFixed(2);
      const oldSt = oldMap[String(dispK)] || null;
      const cePkKey = `${sym}|${dispK}|CE`, pePkKey = `${sym}|${dispK}|PE`;
      const ceInitOpen = (oldSt?.ce_open_oi > 0) ? Number(oldSt.ce_open_oi) : (Number(liveOiPeaks.opens[cePkKey] || 0) || (cePrev > 0 ? cePrev : ceOi));
      const peInitOpen = (oldSt?.pe_open_oi > 0) ? Number(oldSt.pe_open_oi) : (Number(liveOiPeaks.opens[pePkKey] || 0) || (pePrev > 0 ? pePrev : peOi));
      const ceOpen = ceInitOpen;
      const peOpen = peInitOpen;
      if (ceOpen > 0 && !liveOiPeaks.opens[cePkKey]) liveOiPeaks.opens[cePkKey] = ceOpen;
      if (peOpen > 0 && !liveOiPeaks.opens[pePkKey]) liveOiPeaks.opens[pePkKey] = peOpen;
      const cePeak = Math.max(Number(oldSt?.ce_peak_oi || 0), Number(liveOiPeaks.peaks[cePkKey] || 0), ceOi, ceOpen, Number(cm.oi_day_high || 0));
      const pePeak = Math.max(Number(oldSt?.pe_peak_oi || 0), Number(liveOiPeaks.peaks[pePkKey] || 0), peOi, peOpen, Number(pm.oi_day_high || 0));
      liveOiPeaks.peaks[cePkKey] = cePeak; liveOiPeaks.peaks[pePkKey] = pePeak;

      const ceLtpV = +Number(cm.ltp || 0).toFixed(2), peLtpV = +Number(pm.ltp || 0).toFixed(2);
      const ceCloseV = Number(cm.close_price || 0), peCloseV = Number(pm.close_price || 0);
      const ceLtpChg = (ceCloseV > 0 && ceLtpV > 0) ? +(ceLtpV - ceCloseV).toFixed(2) : (oldSt?.ce_ltp_chg ?? null);
      const peLtpChg = (peCloseV > 0 && peLtpV > 0) ? +(peLtpV - peCloseV).toFixed(2) : (oldSt?.pe_ltp_chg ?? null);

      allCeOi += ceOi; allPeOi += peOi; allCeChg += ceChg; allPeChg += peChg;
      parsed.push({
        strike: dispK, is_atm: false,
        strike_pcr: ceOi > 0 ? +(peOi / ceOi).toFixed(2) : null,
        ce_ikey: String(co.instrument_key || oldSt?.ce_ikey || ""),
        pe_ikey: String(po.instrument_key || oldSt?.pe_ikey || ""),
        ce_ltp: ceLtpV, ce_ltp_chg: ceLtpChg,
        pe_ltp: peLtpV, pe_ltp_chg: peLtpChg,
        ce_oi: Math.round(ceOi), ce_prev_oi: Math.round(cePrev), ce_chg: ceChg,
        ce_open_oi: Math.round(ceOpen), ce_peak_oi: Math.round(cePeak), ce_fade_pct: cePeak > 0 ? +(((cePeak - ceOi) / cePeak) * 100).toFixed(1) : 0,
        ce_delta: cg.delta != null && cg.delta !== "" ? +Number(cg.delta).toFixed(2) : null,
        ce_iv: cg.iv != null && cg.iv !== "" ? +Number(cg.iv).toFixed(1) : null,
        pe_oi: Math.round(peOi), pe_prev_oi: Math.round(pePrev), pe_chg: peChg,
        pe_open_oi: Math.round(peOpen), pe_peak_oi: Math.round(pePeak), pe_fade_pct: pePeak > 0 ? +(((pePeak - peOi) / pePeak) * 100).toFixed(1) : 0,
        pe_delta: pg.delta != null && pg.delta !== "" ? +Number(pg.delta).toFixed(2) : null,
        pe_iv: pg.iv != null && pg.iv !== "" ? +Number(pg.iv).toFixed(1) : null
      });
    }

    if (!parsed.length) { updated[sym] = oc; continue; }
    parsed.sort((a, b) => a.strike - b.strike);
    let atmIdx = 0, bestDist = Infinity;
    for (let i = 0; i < parsed.length; i++) {
      const d = Math.abs(parsed[i].strike - spot);
      if (d < bestDist) { bestDist = d; atmIdx = i; }
    }
    parsed[atmIdx].is_atm = true;
    const atmStrike = parsed[atmIdx].strike;
    const win = parsed.slice(Math.max(0, atmIdx - 5), Math.min(parsed.length, atmIdx + 6));
    const winCeOi = win.reduce((a, r) => a + r.ce_oi, 0);
    const winPeOi = win.reduce((a, r) => a + r.pe_oi, 0);

    const totalPcr = allCeOi > 0 ? +(allPeOi / allCeOi).toFixed(2) : 1.0;
    const atmPcr = winCeOi > 0 ? +(winPeOi / winCeOi).toFixed(2) : totalPcr;
    if (!liveOiPeaks.openPcr[sym]) liveOiPeaks.openPcr[sym] = Number(oc.open_pcr || totalPcr);
    const openPcr = Number(oc.open_pcr || liveOiPeaks.openPcr[sym] || totalPcr);
    const pcrChg = +(totalPcr - openPcr).toFixed(2);

    const maxPain = calcMaxPainJs(parsed) || Number(oc.max_pain || atmStrike);
    const openMp = Number(oc.open_max_pain || maxPain);
    const mpShift = openMp > 0 ? +(maxPain - openMp).toFixed(2) : 0;

    const atmRow = parsed[atmIdx];
    const ivs = [atmRow.ce_iv, atmRow.pe_iv].filter(v => v != null && v > 0);
    const atmIv = ivs.length ? +(ivs.reduce((a, b) => a + b, 0) / ivs.length).toFixed(1) : (oc.atm_iv ?? null);
    const openIv = oc.open_atm_iv ?? atmIv;
    const atmIvChgPct = (atmIv != null && openIv && openIv > 0) ? +(((atmIv - openIv) / openIv) * 100).toFixed(1) : (oc.atm_iv_chg_pct ?? null);
    const ivAlert = atmIvChgPct != null && atmIvChgPct >= 12 ? "IV_SPIKE" : (atmIvChgPct != null && atmIvChgPct <= -12 ? "IV_CRUSH" : "");

    const { supRow, resRow, intraSupRow, intraResRow, supPeakRow, resPeakRow } = calcDualSrLevelsJs(parsed, atmIdx, spot);
    const spotChgPct = (spot > 0 && Number(oc.prev_close || 0) > 0) ? +(((spot - Number(oc.prev_close)) / Number(oc.prev_close)) * 100).toFixed(2) : Number(oc.chg_pct || 0);
    const { callUnwind, putUnwind, trapAlert, trapNote, bias } = evaluateOcTrapAndBiasJs({
      resPeakRow, supPeakRow, intraResRow, intraSupRow,
      totalPcr, ceChgTot: allCeChg, peChgTot: allPeChg, spotChgPct, expiry: oc.expiry
    });

    updated[sym] = {
      ...oc, spot: +spot.toFixed(2), prev_close: oc.prev_close ?? null, net_change: (spot > 0 && Number(oc.prev_close || 0) > 0) ? +(spot - Number(oc.prev_close)).toFixed(2) : (oc.net_change ?? null), chg_pct: (spot > 0 && Number(oc.prev_close || 0) > 0) ? +(((spot - Number(oc.prev_close)) / Number(oc.prev_close)) * 100).toFixed(2) : (oc.chg_pct ?? null), atm_strike: atmStrike,
      pcr: totalPcr, total_pcr: totalPcr, atm_pcr: atmPcr, open_pcr: +openPcr.toFixed(2), pcr_chg: pcrChg, pcr_history: mergePcrHist(sym, oc.pcr_history, spot, totalPcr), total_strikes: parsed.length,
      max_pain: maxPain, open_max_pain: openMp, max_pain_shift: Number.isInteger(mpShift) ? mpShift : +mpShift.toFixed(2),
      atm_iv: atmIv, open_atm_iv: openIv, atm_iv_chg_pct: atmIvChgPct, iv_alert: ivAlert,
      ce_oi_total: Math.round(allCeOi), pe_oi_total: Math.round(allPeOi),
      ce_oi_chg_total: Math.round(allCeChg), pe_oi_chg_total: Math.round(allPeChg), bias,
      support_strike: supRow?.strike ?? atmStrike, support_oi: supRow?.pe_oi ?? 0, support_open_oi: supRow?.pe_open_oi ?? 0, support_peak_oi: supRow?.pe_peak_oi ?? 0, support_fade_pct: supRow?.pe_fade_pct ?? 0,
      resistance_strike: resRow?.strike ?? atmStrike, resistance_oi: resRow?.ce_oi ?? 0, resistance_open_oi: resRow?.ce_open_oi ?? 0, resistance_peak_oi: resRow?.ce_peak_oi ?? 0, resistance_fade_pct: resRow?.ce_fade_pct ?? 0,
      intraday_support_strike: intraSupRow?.strike ?? atmStrike, intraday_support_chg: intraSupRow?.pe_chg ?? 0, intraday_support_oi: intraSupRow?.pe_oi ?? 0,
      intraday_resistance_strike: intraResRow?.strike ?? atmStrike, intraday_resistance_chg: intraResRow?.ce_chg ?? 0, intraday_resistance_oi: intraResRow?.ce_oi ?? 0,
      call_unwinding: callUnwind, put_unwinding: putUnwind, trap_alert: trapAlert, trap_note: trapNote, timestamp_ist: tsIst, strikes: parsed.filter((r, i) => r.ce_oi > 0 || r.pe_oi > 0 || r.ce_ltp > 0 || r.pe_ltp > 0 || Math.abs(i - atmIdx) <= 10)
    };
  }

  // Step 2: Quote fallback for contracts whose full chain endpoint returned empty (e.g. some MCX commodities)
  if (fallbackList.length && fallbackKeys.length) {
    const qmap = await upQuotesFull(fallbackKeys, tok);
    for (const [sym, oc, spotKey] of fallbackList) {
      if (!Array.isArray(oc.strikes)) { updated[sym] = oc; continue; }
      const sq = spotKey ? qmap[spotKey] : null;
      const spot = (sq && sq.ltp > 0) ? +sq.ltp.toFixed(2) : Number(oc.spot || 0);
      let ceOiTot = 0, peOiTot = 0, ceChgTot = 0, peChgTot = 0;

      const nextStrikes = oc.strikes.map(st => {
        const cq = st.ce_ikey ? qmap[st.ce_ikey] : null, pq = st.pe_ikey ? qmap[st.pe_ikey] : null;
        const oldCeOi = Number(st.ce_oi || 0), oldPeOi = Number(st.pe_oi || 0);
        const ceOi = (cq && cq.oi >= 0 && (cq.oi > 0 || cq.ltp > 0)) ? cq.oi : oldCeOi;
        const peOi = (pq && pq.oi >= 0 && (pq.oi > 0 || pq.ltp > 0)) ? pq.oi : oldPeOi;
        const ceLtp = (cq && cq.ltp > 0) ? +cq.ltp.toFixed(2) : Number(st.ce_ltp || 0);
        const peLtp = (pq && pq.ltp > 0) ? +pq.ltp.toFixed(2) : Number(st.pe_ltp || 0);
        const cePrev = (st.ce_prev_oi != null) ? Number(st.ce_prev_oi) : (oldCeOi - Number(st.ce_chg || 0));
        const pePrev = (st.pe_prev_oi != null) ? Number(st.pe_prev_oi) : (oldPeOi - Number(st.pe_chg || 0));
        const ceChg = Math.round(ceOi - cePrev), peChg = Math.round(peOi - pePrev);
        const ceOpen = Number(st.ce_open_oi != null ? st.ce_open_oi : (oldCeOi || ceOi));
        const peOpen = Number(st.pe_open_oi != null ? st.pe_open_oi : (oldPeOi || peOi));
        const cePkKey = `${sym}|${st.strike}|CE`, pePkKey = `${sym}|${st.strike}|PE`;
        const cePeak = Math.max(Number(st.ce_peak_oi || 0), Number(liveOiPeaks.peaks[cePkKey] || 0), ceOi, ceOpen, Number(cq?.oi_day_high || 0));
        const pePeak = Math.max(Number(st.pe_peak_oi || 0), Number(liveOiPeaks.peaks[pePkKey] || 0), peOi, peOpen, Number(pq?.oi_day_high || 0));
        liveOiPeaks.peaks[cePkKey] = cePeak; liveOiPeaks.peaks[pePkKey] = pePeak;
        ceOiTot += ceOi; peOiTot += peOi; ceChgTot += ceChg; peChgTot += peChg;
        return {
          ...st,
          strike_pcr: ceOi > 0 ? +(peOi / ceOi).toFixed(2) : null,
          ce_ltp: ceLtp, ce_ltp_chg: (cq && cq.net_change != null) ? cq.net_change : (st.ce_ltp_chg ?? null),
          ce_oi: Math.round(ceOi), ce_chg: ceChg, ce_prev_oi: Math.round(cePrev),
          ce_open_oi: Math.round(ceOpen), ce_peak_oi: Math.round(cePeak), ce_fade_pct: cePeak > 0 ? +(((cePeak - ceOi) / cePeak) * 100).toFixed(1) : 0,
          pe_ltp: peLtp, pe_ltp_chg: (pq && pq.net_change != null) ? pq.net_change : (st.pe_ltp_chg ?? null),
          pe_oi: Math.round(peOi), pe_chg: peChg, pe_prev_oi: Math.round(pePrev),
          pe_open_oi: Math.round(peOpen), pe_peak_oi: Math.round(pePeak), pe_fade_pct: pePeak > 0 ? +(((pePeak - peOi) / pePeak) * 100).toFixed(1) : 0
        };
      });

      let atmStrike = oc.atm_strike;
      if (spot > 0 && nextStrikes.length) {
        let bestDist = Infinity;
        for (const s of nextStrikes) { const d = Math.abs(s.strike - spot); if (d < bestDist) { bestDist = d; atmStrike = s.strike; } }
        nextStrikes.forEach(s => { s.is_atm = (s.strike === atmStrike); });
      }
      const atmIdxFb = Math.max(0, nextStrikes.findIndex(s => s.is_atm));
      const { supRow, resRow, intraSupRow, intraResRow, supPeakRow, resPeakRow } = calcDualSrLevelsJs(nextStrikes, atmIdxFb, spot);
      const atmPcr = ceOiTot > 0 ? +(peOiTot / ceOiTot).toFixed(2) : 1.0;
      const totalPcr = oc.total_pcr != null && Number(oc.total_strikes || 0) > nextStrikes.length ? Number(oc.total_pcr) : atmPcr;
      const openPcr = Number(oc.open_pcr || totalPcr);
      const pcrChg = +(totalPcr - openPcr).toFixed(2);
      const spotChgPctFb = (sq && sq.chg_pct != null) ? Number(sq.chg_pct) : ((spot > 0 && Number(oc.prev_close || 0) > 0) ? +(((spot - Number(oc.prev_close)) / Number(oc.prev_close)) * 100).toFixed(2) : Number(oc.chg_pct || 0));
      const { callUnwind, putUnwind, trapAlert, trapNote, bias } = evaluateOcTrapAndBiasJs({
        resPeakRow, supPeakRow, intraResRow, intraSupRow,
        totalPcr, ceChgTot, peChgTot, spotChgPct: spotChgPctFb, expiry: oc.expiry
      });

      updated[sym] = {
        ...oc, spot, prev_close: oc.prev_close ?? null, chg_pct: (sq && sq.chg_pct != null) ? sq.chg_pct : ((spot > 0 && Number(oc.prev_close || 0) > 0) ? +(((spot - Number(oc.prev_close)) / Number(oc.prev_close)) * 100).toFixed(2) : (oc.chg_pct ?? null)), atm_strike: atmStrike, pcr: totalPcr, total_pcr: totalPcr, atm_pcr: atmPcr, open_pcr: +openPcr.toFixed(2), pcr_chg: pcrChg, pcr_history: mergePcrHist(sym, oc.pcr_history, spot, totalPcr),
        ce_oi_total: Math.round(ceOiTot), pe_oi_total: Math.round(peOiTot),
        ce_oi_chg_total: Math.round(ceChgTot), pe_oi_chg_total: Math.round(peChgTot), bias,
        support_strike: supRow?.strike ?? atmStrike, support_oi: supRow?.pe_oi ?? 0, support_open_oi: supRow?.pe_open_oi ?? 0, support_peak_oi: supRow?.pe_peak_oi ?? 0, support_fade_pct: supRow?.pe_fade_pct ?? 0,
        resistance_strike: resRow?.strike ?? atmStrike, resistance_oi: resRow?.ce_oi ?? 0, resistance_open_oi: resRow?.ce_open_oi ?? 0, resistance_peak_oi: resRow?.ce_peak_oi ?? 0, resistance_fade_pct: resRow?.ce_fade_pct ?? 0,
        intraday_support_strike: intraSupRow?.strike ?? atmStrike, intraday_support_chg: intraSupRow?.pe_chg ?? 0, intraday_support_oi: intraSupRow?.pe_oi ?? 0,
        intraday_resistance_strike: intraResRow?.strike ?? atmStrike, intraday_resistance_chg: intraResRow?.ce_chg ?? 0, intraday_resistance_oi: intraResRow?.ce_oi ?? 0,
        call_unwinding: callUnwind, put_unwinding: putUnwind, trap_alert: trapAlert, trap_note: trapNote, timestamp_ist: tsIst, strikes: nextStrikes
      };
    }
  }

  const saveTs = Date.now();
  for (const [symKey, ocObj] of Object.entries(updated)) {
    cachedLiveOiSym.map[symKey] = { data: ocObj, ts: saveTs, updated_at_ist: tsIst };
  }
  if (!cachedLiveOi.data || cachedLiveOi.date_iso !== todayIso) {
    cachedLiveOi = { data: { ...baseOc, ...updated }, ts: saveTs, date_iso: todayIso, updated_at_ist: tsIst };
  } else {
    Object.assign(cachedLiveOi.data, updated);
    cachedLiveOi.ts = saveTs;
    cachedLiveOi.updated_at_ist = tsIst;
  }
  return {
    ok: true, fast: true, partial: isPartial,
    option_chain_bias: updated, updated_at_ist: tsIst,
    full_ok_count: fullOkCount, fallback_count: fallbackList.length,
    source: `Upstox 15s Live (${fullOkCount}/${targetEntries.length} Full)`, cached: false
  };
}

async function yfQuotes(syms) {
  const out = {}, valid = syms.filter(s => {
    const al = resolveSymAlias(s);
    return YF_MAP[al] || (!al.includes("(MCX)") && !/\d+(CE|PE)$/i.test(al) && !al.includes(" "));
  }).slice(0, 40);
  await Promise.all(valid.map(async s => {
    try {
      const al = resolveSymAlias(s);
      const r = await fetchWithTimeout(`https://query1.finance.yahoo.com/v8/finance/chart/${encodeURIComponent(YF_MAP[al] || al + ".NS")}?range=2d&interval=5m`, { headers: { "User-Agent": "Mozilla/5.0" } }, 7500);
      const m = r.ok && (await r.json())?.chart?.result?.[0]?.meta;
      if (m?.regularMarketPrice) { const ltp = +m.regularMarketPrice, pc = +(m.chartPreviousClose || m.previousClose || ltp); out[s] = { ltp: +ltp.toFixed(3), prev_close: pc > 0 ? +pc.toFixed(2) : null, net_change: pc > 0 ? +(ltp - pc).toFixed(2) : 0, chg_pct: +(pc > 0 ? ((ltp - pc) / pc) * 100 : 0).toFixed(2) }; }
    } catch (e) {}
  }));
  return out;
}

// ==================== LEVEL 2 SL POST-MORTEM & CSV HELPERS ====================
function summarizeJournalForPostMortem(allRows, lookbackDays = 7, marketScope = "ALL") {
  const scope = ["ALL", "NSE", "MCX"].includes(String(marketScope || "ALL").toUpperCase()) ? String(marketScope || "ALL").toUpperCase() : "ALL";
  const todayMs = Date.parse(istTodayIso() + "T00:00:00Z"), cutoff = todayMs - Math.max(0, lookbackDays - 1) * 86400000;
  const rows = allRows.filter(r => {
    if (scope === "MCX" && !isMcxItem(r)) return false;
    if (scope === "NSE" && isMcxItem(r)) return false;
    if (lookbackDays >= 999) return true;
    const ms = parseDispDateMs(r.Date_IST); return ms == null || ms >= cutoff;
  });
  const closed = rows.filter(r => { const u = String(r.Entry_Status || "").toUpperCase(); return u.startsWith("TP ") || ["SL HIT","BE EXIT","TSL EXIT","EMA10 EXIT","EOD CLOSED"].includes(u); });
  const slRows = closed.filter(r => String(r.Entry_Status || "").toUpperCase() === "SL HIT");
  const tpRows = closed.filter(r => { const u = String(r.Entry_Status || "").toUpperCase(); return u.includes("TP") || u === "EMA10 EXIT" || u === "TSL EXIT"; });
  let nearMissCount = 0, avgMaxR = 0, maxRCount = 0;
  for (const r of slRows) {
    const ep = parseFloat(r.Entry_Price_5EMA || r.Signal_Price), slBase = parseFloat(r.Initial_SL || r.SL);
    const risk = Math.abs(ep - slBase), mv = parseFloat(r.Max_Move_Pts);
    if (!isNaN(risk) && risk > 0 && !isNaN(mv)) { const ra = mv / risk; avgMaxR += ra; maxRCount++; if (ra >= 0.75) nearMissCount++; }
  }
  return {
    market_scope: scope, lookback_days: lookbackDays, total_signals: rows.length, closed_trades: closed.length,
    tp_hits: tpRows.length, sl_hits: slRows.length,
    win_rate_pct: (tpRows.length + slRows.length) ? +((tpRows.length / (tpRows.length + slRows.length)) * 100).toFixed(1) : 0,
    near_miss_sl_count: nearMissCount, avg_max_r_on_sl: maxRCount ? +(avgMaxR / maxRCount).toFixed(2) : 0,
    recent_sl_samples: slRows.slice(0, 12).map(r => ({ date: r.Date_IST, time: r.Candle_Time_IST, sym: r.Symbol, sector: r.Sector, side: r.Side, adx: r.ADX, rvol: r.R_Factor, max_move: r.Max_Move_Pts }))
  };
}
function buildFallbackPostMortem(stats) {
  const mLbl = stats.market_scope === "NSE" ? "NSE Only" : (stats.market_scope === "MCX" ? "MCX Only" : "All Markets");
  return `### SL Post-Mortem — ${mLbl} (${stats.lookback_days}d)\n- **Closed:** ${stats.closed_trades} | **TP:** ${stats.tp_hits} | **SL:** ${stats.sl_hits} | **WR:** ${stats.win_rate_pct}%\n- **Near-Miss SLs (>=0.75R):** ${stats.near_miss_sl_count} | **Avg Max R on SL:** ${stats.avg_max_r_on_sl}R`;
}
async function runGeminiPostMortem(stats, aiBrain, lang) {
  if (!GEMINI_API_KEY) return { report: buildFallbackPostMortem(stats), engine: "Quantitative Engine (Local)" };
  const prompt = [
    `Institutional risk coach auditing MoneyFlow Pro v24.19 trade journal (${stats.market_scope}).`,
    "Write concisely in clear English (max 300 words).",
    "Use 4 short markdown sections: ### 1. Top SL Causes, ### 2. Near-Miss & TP1 Audit, ### 3. Parameter Suggestions, ### 4. Next Session Rules.",
    JSON.stringify(stats), aiBrain ? JSON.stringify(aiBrain) : ""
  ].join("\n");
  for (const model of ["gemini-3.8-flash", "gemini-2.5-flash", "gemini-2.0-flash"]) {
    try {
      const r = await fetchWithTimeout(`https://generativelanguage.googleapis.com/v1beta/models/${model}:generateContent`, {
        method: "POST", headers: { "Content-Type": "application/json", "x-goog-api-key": GEMINI_API_KEY },
        body: JSON.stringify({ contents: [{ parts: [{ text: prompt }] }], generationConfig: { maxOutputTokens: 2048 } })
      }, 25000);
      if (r.ok) {
        const j = await r.json(), parts = j?.candidates?.[0]?.content?.parts || [];
        const txt = (parts.filter(p => !p.thought && typeof p.text === "string").length ? parts.filter(p => !p.thought && typeof p.text === "string") : parts).map(p => p.text || "").join("").trim();
        if (txt) return { report: txt, engine: `Gemini AI (${model})` };
      }
    } catch (e) {}
  }
  return { report: buildFallbackPostMortem(stats), engine: "Quantitative Fallback" };
}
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
  return ls.slice(1).map(l => {
    const v = parseCsvLine(l), o = {};
    hs.forEach((h, i) => o[h] = (v[i] || "").trim());
    if (!o.Trade_Tag) o.Trade_Tag = "Paper";
    if (!o.Initial_SL) o.Initial_SL = o.SL || "";
    const _t1 = Number(o.TP1), _t2 = Number(o.TP2);
    if (!o.TP3 && _t1 > 0 && _t2 > 0) o.TP3 = String(+(_t2 + (_t2 - _t1)).toFixed(2));
    if (!o.EOD_Max_Move_Pts) o.EOD_Max_Move_Pts = o.Max_Move_Pts || "";
    if (!o.TSL_Active) o.TSL_Active = "No";
    if (!o.Signal_Time_IST) o.Signal_Time_IST = o.Candle_Time_IST || "";
    if (!o.Exit_Reason) {
      const _stU = String(o.Entry_Status || "").toUpperCase();
      const _pN = o.EOD_PnL_Pts !== "" && o.EOD_PnL_Pts != null ? Number(o.EOD_PnL_Pts) : NaN;
      const _isOp = String(o.Trade_Open || "").toLowerCase() !== "no" && !["SL HIT","BE EXIT","TSL EXIT","EMA10 EXIT","EOD CLOSED","EXPIRED"].includes(_stU);
      if (_stU === "WAIT 5 EMA" || _stU === "PENDING_5EMA") o.Exit_Reason = "Waiting Entry";
      else if (_stU === "EXPIRED") o.Exit_Reason = "Expired (No Fill)";
      else if (_isOp) o.Exit_Reason = _stU.startsWith("TP ") ? "Running (TSL)" : (o.Breakeven_SL === "Yes" ? "Running (BE)" : "Running");
      else if (_stU === "EOD CLOSED") o.Exit_Reason = !isNaN(_pN) && _pN > 0 ? "EOD Profit Booked" : (!isNaN(_pN) && _pN < 0 ? "EOD Loss Booked" : "EOD Flat (0 pts)");
      else if (_stU === "SL HIT") o.Exit_Reason = "SL Loss Booked";
      else if (_stU === "BE EXIT") o.Exit_Reason = "BE Exit (0 pts)";
      else if (_stU.startsWith("TP ") || _stU === "TSL EXIT" || _stU === "EMA10 EXIT") o.Exit_Reason = !isNaN(_pN) && _pN > 0 ? `${_stU.startsWith("TP ") ? _stU.replace(" HIT","") + " • " : ""}TSL Profit Booked` : "BE Exit (0 pts)";
    }
    return o;
  });
}
const escCsv = v => { const s = v == null ? "" : String(v); return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s; };
const toCsv = rows => [JOURNAL_COLUMNS.join(","), ...rows.map(r => JOURNAL_COLUMNS.map(c => escCsv(r[c] ?? "")).join(","))].join("\n") + "\n";

function tgHookToken() {
  if (!WEBHOOK_SECRET) return "";
  return crypto.createHmac("sha256", WEBHOOK_SECRET).update("mf_tg_hook_v227").digest("hex").slice(0, 48);
}

// ==================== MAIN VERCEL SERVERLESS HANDLER ====================
module.exports = async (req, res) => {
  res.setHeader("Cache-Control", "no-store");
  res.setHeader("X-Content-Type-Options", "nosniff");
  res.setHeader("X-Frame-Options", "DENY");
  res.setHeader("Referrer-Policy", "strict-origin-when-cross-origin");
  res.setHeader("Permissions-Policy", "geolocation=(self), publickey-credentials-get=(self), publickey-credentials-create=(self)");
  const ipHash = getClientIpHash(req);

  try {
    // ==================== POST HANDLER ====================
    if (req.method === "POST") {
      const b = typeof req.body === "string" ? safeJsonParse(req.body, {}) : (req.body || {});

      // 0. TELEGRAM BOT PRIVATE DM OTP WEBHOOK (HEADER SECRET + ANTI-FORWARD)
      if (req.query.action === "tg_bot_webhook") {
        if (!WEBHOOK_SECRET) return res.status(503).json({ ok: false, error: "WEBHOOK_SECRET not configured" });
        const hdrSec = String(req.headers["x-telegram-bot-api-secret-token"] || "").trim();
        const qrySec = String(req.query.secret || "").trim();
        const expectedHdr = tgHookToken();
        const valid = (hdrSec && expectedHdr && safeEq(hdrSec, expectedHdr)) || (qrySec && safeEq(qrySec, WEBHOOK_SECRET));
        if (!valid) return res.status(401).json({ ok: false });

        const msg = b.message;
        if (!msg || msg.chat?.type !== "private") return res.status(200).json({ ok: true });
        const chatId = msg.chat.id;

        if (msg.contact) {
          if (!msg.contact.user_id || !msg.from?.id || String(msg.contact.user_id) !== String(msg.from.id)) {
            await sendTelegramMsg(chatId, "❌ Forwarded contacts are not allowed. Tap the button below to share your own verified phone number.").catch(() => {});
            return res.status(200).json({ ok: true });
          }
          const ph10 = normPhone10(msg.contact.phone_number);
          if (ph10.length !== 10) {
            await sendTelegramMsg(chatId, "❌ Invalid phone number. Please share a valid 10-digit Indian mobile number.").catch(() => {});
            return res.status(200).json({ ok: true });
          }
          const [{ data: users }, { data: mgrs }, { data: reqs }] = await Promise.all([loadUsers(false), loadManagers(false), loadSignupRequests(false)]);
          const regAcct = users.find(u => normPhone10(u.phone) === ph10) || mgrs.find(m => normPhone10(m.phone) === ph10) || null;
          if (regAcct) {
            const rstOtp = generateResetOtp(ph10, 0);
            await sendTelegramMsg(
              chatId,
              `🔐 *Password Reset OTP — MoneyFlow Pro*\n\n👤 Account: \`${escMd(regAcct.username)}\`\n📱 Verified Mobile: \`${ph10}\`\n🔑 *6-Digit Reset OTP:* \`${rstOtp}\`\n⏳ Valid for: 10 minutes\n\nReturn to the portal, open *Forgot Password*, and enter your username, mobile number, this OTP, and your new password.\n_(If you did not request this, ignore this message.)_`,
              { reply_markup: { remove_keyboard: true } }
            ).catch(() => {});
            return res.status(200).json({ ok: true });
          }
          const trialUsed = users.some(u => String(u.note || "").includes(ph10))
            || reqs.some(r => r.req_type === "TRIAL" && r.status !== "REJECTED" && normPhone10(r.phone) === ph10);
          if (trialUsed) {
            await sendTelegramMsg(
              chatId,
              `⚠️ *${ph10}* has already been used for a Free Trial.\nPlease open the *Sign Up / Renew* tab on the portal to choose a plan.`,
              { reply_markup: { remove_keyboard: true } }
            ).catch(() => {});
            return res.status(200).json({ ok: true });
          }
          const otp = generatePhoneOtp(ph10, 0);
          await sendTelegramMsg(
            chatId,
            `✅ *Verified Mobile:* \`${ph10}\`\n\n🔐 *Your 6-Digit Free Trial OTP:* \`${otp}\`\n⏳ Valid for: 10 minutes\n\nReturn to the MoneyFlow Pro portal and enter *${ph10}* with this OTP to activate your Free Trial.`,
            { reply_markup: { remove_keyboard: true } }
          ).catch(() => {});
          return res.status(200).json({ ok: true });
        }

        const txt = String(msg.text || "").trim();
        const isResetReq = txt.toLowerCase().includes("reset") || txt.toLowerCase().includes("forgot");
        if (txt.startsWith("/start") || txt.toLowerCase().includes("otp") || txt.toLowerCase().includes("verify") || isResetReq) {
          const hdrTxt = isResetReq ? "MoneyFlow Pro — Password Reset OTP" : "MoneyFlow Pro — Phone Verification";
          const descTxt = isResetReq
            ? "Tap *Share My Verified Phone Number* below to receive your 6-digit *Password Reset OTP*."
            : "Tap *Share My Verified Phone Number* below to receive your 6-digit OTP *(Free Trial for new users, Password Reset for registered accounts)*.";
          await sendTelegramMsg(
            chatId,
            `👋 *${hdrTxt}*\n\n${descTxt}\n_(Your number stays private and is never posted to any channel.)_`,
            {
              reply_markup: {
                keyboard: [[{ text: "📱 Share My Verified Phone Number", request_contact: true }]],
                one_time_keyboard: true,
                resize_keyboard: true
              }
            }
          ).catch(() => {});
        }
        return res.status(200).json({ ok: true });
      }

      // 1. TRADINGVIEW WEBHOOK (ATOMIC WRITE + ALIAS NORMALIZATION)
      if (req.query.action === "tv_webhook" || b.action === "tv_webhook") {
        if (!WEBHOOK_SECRET) return res.status(503).json({ ok: false, error: "WEBHOOK_SECRET not configured in Vercel Env." });
        const sec = String(req.headers["x-webhook-secret"] || req.query.secret || b.secret || "").trim();
        if (!safeEq(sec, WEBHOOK_SECRET)) return res.status(401).json({ ok: false, error: "Invalid webhook secret" });

        const rawSym = String(b.symbol || b.ticker || "").trim().toUpperCase();
        const cleaned = rawSym.replace(/^[A-Z]+:/, "").replace(/1!$/, "").trim();
        const sym = resolveSymAlias(cleaned);
        if (!sym) return res.status(400).json({ ok: false, error: "Symbol required" });

        const side = String(b.side || b.signal || "BUY").trim().toUpperCase().includes("SELL") ? "SELL" : "BUY";
        const price = Number(b.price || b.ltp || b.close || 0);
        const rvolRaw = b.rvol !== undefined && b.rvol !== "" ? Number(b.rvol) : null;
        const assetType = detectAssetType(rawSym || sym, b.type || b.asset_type);
        const now = istNow();

        const entry = {
          id: `${sym}|${side}|${Date.now()}`, ts: Date.now(), date_iso: istTodayIso(),
          Candle_IST: now.candle, Timestamp_IST: now.short,
          Symbol: sym, Raw_Symbol: rawSym || sym, Type: assetType,
          Sector: String(b.sector || "Indicator").trim(), Side: side,
          LTP: price > 0 ? +price.toFixed(2) : 0, Signal_Price: price > 0 ? +price.toFixed(2) : 0,
          Entry_Price_5EMA: price > 0 ? +price.toFixed(2) : null, Entry_Status: "INDICATOR",
          R_Factor: (rvolRaw !== null && !isNaN(rvolRaw) && rvolRaw > 0) ? +rvolRaw.toFixed(2) : null,
          Timeframe: String(b.tf || "5m").trim(),
          SL: b.sl !== undefined && b.sl !== "" ? +Number(b.sl).toFixed(2) : "",
          TP1: b.tp1 !== undefined && b.tp1 !== "" ? +Number(b.tp1).toFixed(2) : "",
          TP2: b.tp2 !== undefined && b.tp2 !== "" ? +Number(b.tp2).toFixed(2) : "",
          Setup_Grade: "TV", Setup_Score: "", Source: "TradingView Indicator",
          Alert_Note: String(b.note || "Webhook").trim()
        };

        const mut = await ghMutateJsonObject(TV_SIGNALS_FILE, prev => {
          const arr = Array.isArray(prev.signals) ? prev.signals : [];
          return { next: { ver: entry.ts, signals: [entry, ...arr].slice(0, 120) } };
        }, `Webhook ${sym} [skip ci]`);
        if (!mut.ok) return res.status(500).json(mut);
        cachedTv = { data: mut.data.signals || [], ver: entry.ts, ts: Date.now() };
        return res.status(200).json({ ok: true, saved: entry });
      }

      // 2. PUBLIC COUPON VALIDATION (LIMIT + 1 USE PER USER/MOBILE)
      if (b.action === "validate_coupon") {
        if (!checkRateLimit(ipHash, "coupon", 15, 60000)) return res.status(429).json({ ok: false, error: "Too many coupon attempts. Try again in 1 minute." });
        const [cfg, { data: reqs }, { data: users }] = await Promise.all([loadConfig(false), loadSignupRequests(false), loadUsers(false)]);
        const plan = sanitizePlans(cfg.plans).find(p => p.id === String(b.plan_id || "") && p.active !== false);
        if (!plan) return res.status(400).json({ ok: false, error: "Select a valid plan first." });
        const chk = evaluateCoupon(cfg, b.coupon_code, plan.price, { reqs, users, username: b.username, phone: b.phone });
        return res.status(chk.ok ? 200 : 400).json(chk);
      }

      // 3. PUBLIC SELF-SIGNUP / RENEWAL / FREE TRIAL
      if (b.action === "submit_signup_request") {
        if (!checkRateLimit(ipHash, "signup", 8, 60000)) return res.status(429).json({ ok: false, error: "Too many requests. Please wait 1 minute." });
        const cfg = await loadConfig(true);
        const rawType = String(b.req_type || "NEW").toUpperCase();
        const reqType = ["NEW", "RENEW", "TRIAL"].includes(rawType) ? rawType : "NEW";

        if (cfg.signup_enabled === false && reqType !== "RENEW") {
          return res.status(403).json({ ok: false, error: "New sign-ups are currently paused by Admin. Existing users can still renew." });
        }
        if (!b.disclaimer_accepted) return res.status(400).json({ ok: false, error: "Please accept the educational disclaimer." });

        const uname = String(b.username || "").trim(), pw = String(b.password || "").trim();
        const phone = String(b.phone || "").trim(), phone10 = normPhone10(phone);
        const fullName = String(b.full_name || "").trim().slice(0, 80);
        const address = String(b.address || "").trim().slice(0, 220);
        const pincode = normPin6(b.pincode);
        const geo = extractGeoLocation(req, b);
        const geoTgLine = formatGeoTgLine(geo);
        if (cfg.geo_mode === "GPS_REQUIRED" && geo.geo_src !== "GPS") {
          return res.status(403).json({ ok: false, gps_required: true, error: "📍 GPS Location permission is required to sign up or claim Free Trial. Please allow Location access in your browser and try again." });
        }

        if (!uname || uname.length < 3 || !/^[A-Za-z0-9._-]+$/.test(uname)) return res.status(400).json({ ok: false, error: "Username must be 3+ chars (letters/numbers, no spaces)." });
        if ((reqType === "NEW" || reqType === "TRIAL") && pw.length < 4) return res.status(400).json({ ok: false, error: "Password must be at least 4 characters." });
        if (phone10.length !== 10) return res.status(400).json({ ok: false, error: "Enter valid 10-digit WhatsApp/Mobile number." });
        if (reqType === "NEW" || reqType === "TRIAL") {
          if (fullName.length < 2) return res.status(400).json({ ok: false, error: "Please enter your Full Name." });
          if (address.length < 5) return res.status(400).json({ ok: false, error: "Please enter your Full Address (City, District, State)." });
          if (pincode.length !== 6) return res.status(400).json({ ok: false, error: "Please enter a valid 6-digit PIN Code." });
        }

        const [{ data: users }, { data: existingReqs }, { data: managersList }] = await Promise.all([loadUsers(true), loadSignupRequests(true), loadManagers(false)]);
        if (reqType !== "RENEW" && managersList.some(m => String(m.username).toLowerCase() === uname.toLowerCase())) {
          return res.status(400).json({ ok: false, error: "Username already taken. Choose another." });
        }
        const existingUser = users.find(x => String(x.username).toLowerCase() === uname.toLowerCase());

        if (reqType === "TRIAL") {
          if (cfg.trial_enabled === false) return res.status(403).json({ ok: false, error: "Free Trial is currently paused by Admin." });
          if (existingUser) return res.status(400).json({ ok: false, error: "Username already taken. Please choose another." });

          if (cfg.trial_require_tg_otp) {
            if (!TG_BOT_USERNAME) {
              return res.status(503).json({ ok: false, error: "Telegram OTP Bot is not configured by Admin yet. Please contact support." });
            }
            if (!verifyPhoneOtp(phone10, b.tg_otp)) {
              return res.status(400).json({ ok: false, error: "Invalid or expired Telegram OTP. Tap 'Get Free OTP on Telegram' and enter the 6-digit code for this number." });
            }
          }

          const devId = String(b.device_id || "").trim().replace(/[^A-Za-z0-9_-]/g, "").slice(0, 48);
          const phoneUsed = users.some(u => normPhone10(u.phone) === phone10 || String(u.note || "").includes(phone10))
            || existingReqs.some(r => r.req_type === "TRIAL" && r.status !== "REJECTED" && normPhone10(r.phone) === phone10);
          if (phoneUsed) return res.status(400).json({ ok: false, error: "This mobile number has already registered or used a Free Trial." });

          const deviceOrIpUsed = existingReqs.some(r => {
            if (r.req_type !== "TRIAL" || r.status === "REJECTED") return false;
            if (devId && r.device_id && r.device_id === devId) return true;
            if (ipHash && r.ip_hash && r.ip_hash === ipHash && (Date.now() - Number(r.created_ts || 0)) < 24 * 3600000) return true;
            return false;
          });
          if (deviceOrIpUsed) return res.status(400).json({ ok: false, error: "A Free Trial was already claimed from this device/network. Please choose a paid plan." });

          const tDays = cfg.trial_days || 3, tAccess = normMarketAccess(cfg.trial_market_access || "NSE");
          const now = istNow(), expIso = addDaysToIso(istTodayIso(), tDays), pwHash = hashPassword(pw);
          const otpTag = cfg.trial_require_tg_otp ? " [TG OTP Verified]" : "";

          if (cfg.trial_mode === "AUTO") {
            const mutU = await ghMutateJsonArray(USERS_FILE, list => {
              if (list.some(x => String(x.username).toLowerCase() === uname.toLowerCase())) return { abort: true, status: 400, error: "Username already taken." };
              list.push({
                username: uname, password_hash: pwHash, active: true, expiry: expIso,
                market_access: tAccess, phone: phone10, full_name: fullName, address, pincode,
                last_loc: geo.loc_label, last_lat: geo.lat, last_lng: geo.lng, last_geo_src: geo.geo_src, last_geo_acc: geo.geo_acc, last_maps_url: geo.maps_url,
                is_trial: true, active_sid: "",
                last_login_ist: "", last_device: "", note: `Free Trial (${tDays}d Auto${otpTag}) | Ph: ${phone10}`,
                created_at: now.display
              });
              return { next: list };
            }, `Auto Trial ${uname} [skip ci]`);
            if (mutU.abort) return res.status(400).json({ ok: false, error: mutU.error });
            if (!mutU.ok) return res.status(500).json(mutU);
            cachedUsers = { data: mutU.data, sha: null, ts: Date.now() };

            const entry = {
              id: `TRL-${Date.now().toString(36).toUpperCase()}`, req_type: "TRIAL",
              username: uname, password_hash: "", phone: phone10, full_name: fullName, address, pincode,
              geo_loc: geo.loc_label, geo_lat: geo.lat, geo_lng: geo.lng, geo_src: geo.geo_src, geo_acc: geo.geo_acc, maps_url: geo.maps_url,
              plan_id: "free_trial",
              plan_name: `${tDays}-Day Free Trial (Auto)`, market_access: tAccess, days: tDays,
              original_price: 0, coupon_code: "", discount: 0, price: 0,
              utr: cfg.trial_require_tg_otp ? "TG-OTP-VERIFIED" : "FREE-TRIAL",
              ip_hash: ipHash, device_id: devId, created_ts: Date.now(),
              status: "APPROVED", created_at: now.display, reviewed_at: now.display,
              approved_expiry: expIso, approved_month_iso: istTodayIso().slice(0, 7), reject_reason: ""
            };
            const mutR = await ghMutateJsonArray(SIGNUP_REQ_FILE, list => ({ next: [entry, ...list].slice(0, 250) }), `Log Auto Trial ${uname} [skip ci]`);
            if (mutR.ok) cachedReqs = { data: mutR.data, sha: null, ts: Date.now() };

            await sendAdminTelegram(`🎁 *Free Trial Auto-Activated${otpTag}*\n👤 *${escMd(fullName)}* (\`${escMd(uname)}\`) | 📱 \`${phone10}\`\n🏠 ${escMd(address)} — PIN: \`${pincode}\`${geoTgLine}\n📦 *${tDays} Days (${tAccess})* | Valid till: \`${expIso}\`\n🕒 ${now.display}`).catch(() => {});
            return res.status(200).json({
              ok: true, auto_activated: true, username: uname, expiry: expIso,
              message: `Your ${tDays}-Day Free Trial (${tAccess}) is ACTIVE till ${expIso}! You can log in immediately.`
            });
          } else {
            const entry = {
              id: `TRL-${Date.now().toString(36).toUpperCase()}`, req_type: "TRIAL",
              username: uname, password_hash: pwHash, phone: phone10, full_name: fullName, address, pincode,
              geo_loc: geo.loc_label, geo_lat: geo.lat, geo_lng: geo.lng, geo_src: geo.geo_src, geo_acc: geo.geo_acc, maps_url: geo.maps_url,
              plan_id: "free_trial",
              plan_name: `${tDays}-Day Free Trial`, market_access: tAccess, days: tDays,
              original_price: 0, coupon_code: "", discount: 0, price: 0,
              utr: cfg.trial_require_tg_otp ? "TG-OTP-VERIFIED" : "FREE-TRIAL",
              ip_hash: ipHash, device_id: devId, created_ts: Date.now(),
              status: "PENDING", created_at: now.display, reviewed_at: "", reject_reason: ""
            };
            const mutR = await ghMutateJsonArray(SIGNUP_REQ_FILE, list => {
              if (list.some(r => r.status === "PENDING" && String(r.username).toLowerCase() === uname.toLowerCase())) return { abort: true, status: 400, error: "Pending request already exists." };
              return { next: [entry, ...list].slice(0, 250) };
            }, `Trial request ${uname} [skip ci]`);
            if (mutR.abort) return res.status(400).json({ ok: false, error: mutR.error });
            if (!mutR.ok) return res.status(500).json(mutR);
            cachedReqs = { data: mutR.data, sha: null, ts: Date.now() };

            await sendAdminTelegram(`🎁 *New Free Trial Request${otpTag}*\n👤 *${escMd(fullName)}* (\`${escMd(uname)}\`) | 📱 \`${phone10}\`\n🏠 ${escMd(address)} — PIN: \`${pincode}\`${geoTgLine}\n📦 *${tDays} Days (${tAccess})*\n🕒 ${now.display}`).catch(() => {});
            return res.status(200).json({
              ok: true, auto_activated: false, request_id: entry.id,
              message: `Trial request ${entry.id} submitted! Admin will approve shortly.`
            });
          }
        }

        const plan = sanitizePlans(cfg.plans).find(p => p.id === String(b.plan_id || "") && p.active !== false);
        if (!plan) return res.status(400).json({ ok: false, error: "Invalid plan." });
        if (reqType === "NEW" && existingUser) return res.status(400).json({ ok: false, error: "Username already taken." });
        if (reqType === "RENEW" && !existingUser) return res.status(404).json({ ok: false, error: "Username not found for renewal." });

        let finalPrice = plan.price, discount = 0, appliedCoupon = "";
        if (b.coupon_code && String(b.coupon_code).trim()) {
          const cChk = evaluateCoupon(cfg, b.coupon_code, plan.price, { reqs: existingReqs, users, username: reqType === "RENEW" ? existingUser.username : uname, phone: phone10 });
          if (!cChk.ok) return res.status(400).json({ ok: false, error: cChk.error });
          finalPrice = cChk.final_price; discount = cChk.discount; appliedCoupon = cChk.code;
        }

        const utr = String(b.utr || "").trim().toUpperCase().replace(/\s+/g, "");
        if (finalPrice > 0 && utr.length < 6) return res.status(400).json({ ok: false, error: "Enter valid UPI UTR / Ref ID." });

        let refCode = "", referredBy = "";
        if (reqType === "NEW" && cfg.referral_enabled !== false && b.referral_code && String(b.referral_code).trim()) {
          const rawRef = String(b.referral_code).trim().toUpperCase().replace(/[^A-Z0-9_-]/g, "");
          const refOwner = users.find(u =>
            (u.referral_code && String(u.referral_code).toUpperCase() === rawRef) ||
            makeRefCode(u.username) === rawRef ||
            String(u.username).toUpperCase() === rawRef
          );
          if (!refOwner) return res.status(400).json({ ok: false, error: "Invalid Referral Code." });
          if (String(refOwner.username).toLowerCase() === uname.toLowerCase()) return res.status(400).json({ ok: false, error: "You cannot refer yourself." });
          refCode = refOwner.referral_code || makeRefCode(refOwner.username);
          referredBy = refOwner.username;
        }

        const now = istNow();
        const entry = {
          id: `REQ-${Date.now().toString(36).toUpperCase()}`, req_type: reqType,
          username: reqType === "RENEW" ? existingUser.username : uname,
          password_hash: pw.length >= 4 ? hashPassword(pw) : "",
          phone: phone10, full_name: fullName || existingUser?.full_name || "", address: address || existingUser?.address || "", pincode: pincode || existingUser?.pincode || "",
          geo_loc: geo.loc_label, geo_lat: geo.lat, geo_lng: geo.lng, geo_src: geo.geo_src, geo_acc: geo.geo_acc, maps_url: geo.maps_url,
          plan_id: plan.id, plan_name: plan.name, market_access: plan.market_access,
          days: plan.days, original_price: plan.price, coupon_code: appliedCoupon, discount,
          referral_code: refCode, referred_by: referredBy,
          price: finalPrice, utr: utr || (appliedCoupon ? `COUPON-${appliedCoupon}` : "FREE"),
          created_ts: Date.now(), status: "PENDING", created_at: now.display, reviewed_at: "", reject_reason: ""
        };
        const mut = await ghMutateJsonArray(SIGNUP_REQ_FILE, list => {
          if (finalPrice > 0 && utr && list.some(r => String(r.utr || "").toUpperCase() === utr && r.status !== "REJECTED")) {
            return { abort: true, status: 400, error: "This UTR has already been submitted." };
          }
          if (list.some(r => r.status === "PENDING" && String(r.username).toLowerCase() === uname.toLowerCase())) {
            return { abort: true, status: 400, error: "Pending request already exists for this username." };
          }
          if (appliedCoupon) {
            const cReChk = evaluateCoupon(cfg, appliedCoupon, plan.price, { reqs: list, users, username: entry.username, phone: phone10 });
            if (!cReChk.ok) return { abort: true, status: 400, error: cReChk.error };
          }
          return { next: [entry, ...list].slice(0, 250) };
        }, `Signup request ${entry.username} [skip ci]`);
        if (mut.abort) return res.status(mut.status || 400).json({ ok: false, error: mut.error });
        if (!mut.ok) return res.status(500).json(mut);
        cachedReqs = { data: mut.data, sha: null, ts: Date.now() };
        const cpnTxt = (appliedCoupon ? ` (Coupon \`${appliedCoupon}\` -₹${discount})` : "") + (referredBy ? ` | 🎁 Ref: \`${escMd(referredBy)}\`` : "");
        const addrLine = entry.address ? `\n🏠 ${escMd(entry.address)}${entry.pincode ? ` — PIN: \`${entry.pincode}\`` : ""}` : "";
        const nmPart = entry.full_name ? `*${escMd(entry.full_name)}* (` : "";
        const nmEnd = entry.full_name ? ")" : "";
        await sendAdminTelegram(`💳 *New ${reqType} Request*\n👤 ${nmPart}\`${escMd(entry.username)}\`${nmEnd} | 📱 \`${phone10}\`${addrLine}${geoTgLine}\n📦 *${escMd(plan.name)}* (${plan.market_access} • ${plan.days}d)\n💰 *₹${finalPrice}*${cpnTxt} | UTR: \`${entry.utr}\`\n🕒 ${now.display}`).catch(() => {});
        return res.status(200).json({ ok: true, request_id: entry.id, message: `Request ${entry.id} submitted! Admin will activate shortly.` });
      }

      // 4. PUBLIC LOGIN (RATE LIMITED + NO HARDCODED PIN)
      // 3B. PUBLIC FORGOT PASSWORD RESET (TELEGRAM VERIFIED PHONE OTP)
      if (b.action === "forgot_password_reset") {
        if (!checkRateLimit(ipHash, "forgot_pw", 5, 60000)) return res.status(429).json({ ok: false, error: "Too many reset attempts. Please wait 1 minute." });
        if (!TG_BOT_USERNAME) return res.status(503).json({ ok: false, error: "Telegram OTP Bot is not configured by Admin yet." });
        const uname = String(b.username || "").trim();
        const ph10 = normPhone10(b.phone);
        const otp = String(b.tg_otp || "").replace(/\D/g, "");
        const newPw = String(b.new_password || "").trim();
        const revokePk = b.revoke_passkeys !== false;
        if (uname.length < 3 || ph10.length !== 10 || otp.length !== 6) {
          return res.status(400).json({ ok: false, error: "Enter valid username, 10-digit registered mobile, and 6-digit Telegram OTP." });
        }
        if (newPw.length < 4) return res.status(400).json({ ok: false, error: "New password must be at least 4 characters." });
        if (!verifyResetOtp(ph10, otp)) {
          return res.status(400).json({ ok: false, error: "Invalid or expired Password Reset OTP. Request a fresh OTP from Telegram." });
        }
        const mgrListRes = await loadManagers(false);
        const isMgrMatch = (mgrListRes.data || []).some(m => String(m.username).toLowerCase() === uname.toLowerCase() && normPhone10(m.phone) === ph10);
        const targetFile = isMgrMatch ? MANAGERS_FILE : USERS_FILE;
        const mut = await ghMutateJsonArray(targetFile, list => {
          const acc = list.find(x => String(x.username).toLowerCase() === uname.toLowerCase());
          if (!acc || normPhone10(acc.phone) !== ph10) {
            return { abort: true, status: 400, error: "Username and registered mobile number do not match." };
          }
          acc.password_hash = hashPassword(newPw);
          acc.active_sid = "";
          if (revokePk) acc.passkeys = [];
          return { next: list, username: acc.username };
        }, `Forgot PW reset ${uname} [skip ci]`);
        if (mut.abort) return res.status(mut.status || 400).json({ ok: false, error: mut.error });
        if (!mut.ok) return res.status(500).json({ ok: false, error: mut.error });
        if (isMgrMatch) cachedManagers = { data: mut.data, sha: null, ts: Date.now() };
        else cachedUsers = { data: mut.data, sha: null, ts: Date.now() };
        const actUser = mut.meta.username || uname;
        await recordUserActivity(actUser, "logout");
        await appendAuditLog("FORGOT_PW_RESET", actUser, `TG OTP verified${revokePk ? " | Passkeys cleared" : ""}`, isMgrMatch ? `Manager: ${actUser}` : actUser);
        await sendAdminTelegram(`🔑 *Password Reset via Telegram OTP*\n👤 Account: \`${escMd(actUser)}\`${isMgrMatch ? " (Manager)" : ""}\n📱 Mobile: \`${ph10}\`${revokePk ? "\n🔒 Saved Passkeys revoked" : ""}\n🕒 ${istNow().display}`).catch(() => {});
        return res.status(200).json({ ok: true, message: `Password reset for ${actUser}! Please log in with your new password.` });
      }

      // 3C. PUBLIC PASSKEY / FINGERPRINT LOGIN (WEBAUTHN ASSERTION)
      if (b.action === "passkey_auth_options") {
        if (!checkRateLimit(ipHash, "login", 15, 60000)) return res.status(429).json({ ok: false, error: "Too many login attempts. Please wait 1 minute." });
        const rp = resolveWebAuthnRp(req);
        if (!rp) return res.status(400).json({ ok: false, error: "Cannot verify domain for Passkey login." });
        const uname = String(b.username || "").trim();
        if (!uname) return res.status(400).json({ ok: false, error: "Enter your username first to use Fingerprint / Passkey." });
        const [{ data: users }, { data: mgrs }] = await Promise.all([loadUsers(false), loadManagers(false)]);
        const mAcc = mgrs.find(x => String(x.username).toLowerCase() === uname.toLowerCase());
        const uAcc = mAcc || users.find(x => String(x.username).toLowerCase() === uname.toLowerCase());
        const role = mAcc ? "manager" : "user";
        if (!uAcc) return res.status(404).json({ ok: false, error: "Account not found. Log in with password first." });
        if (uAcc.active === false) return res.status(403).json({ ok: false, error: "Your account is blocked. Please contact Admin." });
        if (isUserExpired(uAcc)) return res.status(403).json({ ok: false, error: `Your account expired on ${uAcc.expiry}. Please renew.` });
        const pks = Array.isArray(uAcc.passkeys) ? uAcc.passkeys.filter(pk => pk && pk.id && pk.pem) : [];
        if (!pks.length) return res.status(400).json({ ok: false, error: "No Passkey enabled yet. Log in with password and enable Fingerprint in My Profile." });
        const ch = b64url(crypto.randomBytes(32));
        const challengeToken = signWebAuthnChallenge({ ch, type: "auth", un: uAcc.username, role, origin: rp.origin, rpId: rp.rpId });
        return res.status(200).json({
          ok: true,
          challenge_token: challengeToken,
          publicKey: {
            challenge: ch,
            rpId: rp.rpId,
            timeout: 60000,
            userVerification: "required",
            allowCredentials: pks.map(pk => ({ type: "public-key", id: pk.id }))
          }
        });
      }

      if (b.action === "passkey_auth_verify") {
        if (!checkRateLimit(ipHash, "login", 15, 60000)) return res.status(429).json({ ok: false, error: "Too many login attempts. Please wait 1 minute." });
        const chData = verifyWebAuthnChallenge(b.challenge_token, true);
        if (!chData || chData.type !== "auth") return res.status(400).json({ ok: false, error: "Passkey prompt expired or already used. Please tap again." });
        const geo = extractGeoLocation(req, b);
        const loginCfg = await loadConfig(false);
        if (loginCfg.geo_mode === "GPS_REQUIRED" && geo.geo_src !== "GPS") {
          return res.status(403).json({ ok: false, gps_required: true, error: "GPS Location permission is required to log in. Please allow Location access and try again." });
        }
        const cred = b.credential || {};
        const credId = String(cred.id || cred.rawId || "").trim();
        const resp = cred.response || {};
        if (!credId || !resp.authenticatorData || !resp.clientDataJSON || !resp.signature) {
          return res.status(400).json({ ok: false, error: "Incomplete Passkey response." });
        }
        const newSid = crypto.randomBytes(12).toString("hex");
        const dev = detectDevice(req.headers["user-agent"]), loginIst = istNow().short;
        const isMgr = chData.role === "manager";
        const targetFile = isMgr ? MANAGERS_FILE : USERS_FILE;
        const mut = await ghMutateJsonArray(targetFile, list => {
          const u = list.find(x => String(x.username).toLowerCase() === String(chData.un).toLowerCase());
          if (!u) return { abort: true, status: 404, error: "Account not found." };
          if (u.active === false) return { abort: true, status: 403, error: "Your account is blocked." };
          if (isUserExpired(u)) return { abort: true, status: 403, error: `Your account expired on ${u.expiry}. Please renew.` };
          const pkRec = (Array.isArray(u.passkeys) ? u.passkeys : []).find(pk => pk && pk.id === credId);
          if (!pkRec || !pkRec.pem) return { abort: true, status: 401, error: "This device Passkey is not registered or was revoked." };
          let vRes;
          try {
            vRes = verifyPasskeyAssertion({
              authenticatorDataB64: resp.authenticatorData,
              clientDataB64: resp.clientDataJSON,
              signatureB64: resp.signature,
              expectedChallenge: chData.ch,
              expectedOrigin: chData.origin,
              expectedRpId: chData.rpId,
              storedPem: pkRec.pem,
              storedCount: pkRec.sign_count || 0
            });
          } catch (ve) {
            return { abort: true, status: 401, error: ve.message || "Passkey verification failed." };
          }
          pkRec.sign_count = vRes.signCount;
          pkRec.last_used_ist = loginIst;
          u.active_sid = newSid; u.last_login_ist = loginIst; u.last_device = dev;
          if (geo.loc_label) u.last_loc = geo.loc_label;
          if (geo.lat != null && geo.lng != null) {
            u.last_lat = geo.lat; u.last_lng = geo.lng; u.last_geo_src = geo.geo_src || "IP";
            u.last_geo_acc = geo.geo_acc ?? null; u.last_maps_url = geo.maps_url;
          }
          return {
            next: list,
            info: isMgr
              ? { username: u.username, expiry: u.expiry || "", market_access: "BOTH", permissions: sanitizeManagerPerms(u.permissions) }
              : { username: u.username, expiry: u.expiry || "", market_access: normMarketAccess(u.market_access) }
          };
        }, `Passkey login ${chData.un} [skip ci]`);
        if (mut.abort) return res.status(mut.status || 401).json({ ok: false, error: mut.error });
        if (!mut.ok) return res.status(500).json({ ok: false, error: mut.error });
        if (isMgr) cachedManagers = { data: mut.data, sha: null, ts: Date.now() };
        else cachedUsers = { data: mut.data, sha: null, ts: Date.now() };
        const info = mut.meta.info;
        await recordUserActivity(info.username, "login", dev, geo);
        if (isMgr) {
          await sendAdminTelegram(`👮 *Manager Logged In (Passkey):* \`${escMd(info.username)}\` (${escMd(dev)})${geo.loc_label ? ` • ${escMd(geo.loc_label)}` : ""}\n🕒 ${istNow().display}`).catch(() => {});
        }
        return res.status(200).json({
          ok: true, role: chData.role, username: info.username, expiry: info.expiry,
          market_access: info.market_access,
          ...(isMgr ? { permissions: info.permissions } : {}),
          session_token: signSession({ role: chData.role, username: info.username, sid: newSid })
        });
      }

      if (b.action === "login") {
        if (b.login_type === "admin") {
          if (!checkRateLimit(ipHash, "admin_login", 5, 60000)) {
            await sendAdminTelegram(`🚨 *Admin Login Rate-Limited*\nIP Hash: \`${ipHash || "anon"}\`\n🕒 ${istNow().display}`).catch(() => {});
            return res.status(429).json({ ok: false, error: "Too many Admin PIN attempts. Please wait 1 minute." });
          }
          if (!ADMIN_PIN) return res.status(503).json({ ok: false, error: "ADMIN_PIN is not configured in Vercel Env." });
          if (!b.pin || !safeEq(String(b.pin).trim(), ADMIN_PIN)) {
            await appendAuditLog("ADMIN_LOGIN_FAIL", "Admin", `Bad PIN | IP:${ipHash || "anon"}`, "Security");
            return res.status(401).json({ ok: false, error: "Invalid Admin PIN." });
          }
          const devA = detectDevice(req.headers["user-agent"]);
          const geoA = extractGeoLocation(req, b);
          await appendAuditLog("ADMIN_LOGIN", "Admin", `${devA}${geoA.loc_label ? " | " + geoA.loc_label : ""}`, "Admin");
          await sendAdminTelegram(`🔐 *Master Admin Logged In* (${escMd(devA)})${geoA.loc_label ? ` • ${escMd(geoA.loc_label)}` : ""}\n🕒 ${istNow().display}`).catch(() => {});
          return res.status(200).json({ ok: true, role: "admin", username: "Admin", market_access: "BOTH", session_token: signSession({ role: "admin", username: "Admin" }) });
        }
        if (!checkRateLimit(ipHash, "login", 15, 60000)) return res.status(429).json({ ok: false, error: "Too many login attempts. Please wait 1 minute." });
        const uname = String(b.username || "").trim(), pw = String(b.password || "");
        if (!uname || !pw) return res.status(400).json({ ok: false, error: "Enter username and password." });
        const newSid = crypto.randomBytes(12).toString("hex");
        const dev = detectDevice(req.headers["user-agent"]), loginIst = istNow().short;
        const geo = extractGeoLocation(req, b);
        const loginCfg = await loadConfig(false);
        if (loginCfg.geo_mode === "GPS_REQUIRED" && geo.geo_src !== "GPS") {
          return res.status(403).json({ ok: false, gps_required: true, error: "📍 GPS Location permission is required to log in. Please allow Location access in your browser and try again." });
        }

        // Check Manager (Sub-Admin) accounts first (seamless unified login)
        const mgrCheck = await loadManagers(false);
        const isMgrCandidate = (mgrCheck.data || []).some(x => String(x.username).toLowerCase() === uname.toLowerCase());
        if (isMgrCandidate) {
          const mutM = await ghMutateJsonArray(MANAGERS_FILE, list => {
            const m = list.find(x => String(x.username).toLowerCase() === uname.toLowerCase());
            if (!m || !verifyPassword(pw, m.password_hash)) return { abort: true, status: 401, error: "Invalid username or password." };
            if (m.active === false) return { abort: true, status: 403, error: "Manager account is blocked by Master Admin." };
            if (isUserExpired(m)) return { abort: true, status: 403, error: `Manager access expired on ${m.expiry}.` };
            m.active_sid = newSid; m.last_login_ist = loginIst; m.last_device = dev;
            if (geo.loc_label) m.last_loc = geo.loc_label;
            if (geo.lat != null && geo.lng != null) {
              m.last_lat = geo.lat; m.last_lng = geo.lng; m.last_geo_src = geo.geo_src || "IP";
              m.last_geo_acc = geo.geo_acc ?? null; m.last_maps_url = geo.maps_url;
            }
            return { next: list, mgr: { username: m.username, expiry: m.expiry || "", permissions: sanitizeManagerPerms(m.permissions) } };
          }, `Manager login ${uname} [skip ci]`);
          if (mutM.abort) return res.status(mutM.status || 401).json({ ok: false, error: mutM.error });
          if (!mutM.ok) return res.status(500).json({ ok: false, error: mutM.error });
          cachedManagers = { data: mutM.data, sha: null, ts: Date.now() };
          const infoM = mutM.meta.mgr;
          await recordUserActivity(infoM.username, "login", dev, geo);
          await sendAdminTelegram(`👮 *Manager Logged In:* \`${escMd(infoM.username)}\` (${escMd(dev)})${geo.loc_label ? ` • ${escMd(geo.loc_label)}` : ""}\n🕒 ${istNow().display}`).catch(() => {});
          return res.status(200).json({
            ok: true, role: "manager", username: infoM.username, expiry: infoM.expiry,
            market_access: "BOTH", permissions: infoM.permissions,
            session_token: signSession({ role: "manager", username: infoM.username, sid: newSid })
          });
        }

        const mut = await ghMutateJsonArray(USERS_FILE, list => {
          const u = list.find(x => String(x.username).toLowerCase() === uname.toLowerCase());
          if (!u || !verifyPassword(pw, u.password_hash)) return { abort: true, status: 401, error: "Invalid username or password." };
          if (u.active === false) return { abort: true, status: 403, error: "Your account is blocked." };
          if (isUserExpired(u)) return { abort: true, status: 403, error: `Your account expired on ${u.expiry}. Please renew.` };
          u.active_sid = newSid; u.last_login_ist = loginIst; u.last_device = dev;
          if (geo.loc_label) u.last_loc = geo.loc_label;
          if (geo.lat != null && geo.lng != null) {
            u.last_lat = geo.lat; u.last_lng = geo.lng; u.last_geo_src = geo.geo_src || "IP";
            u.last_geo_acc = geo.geo_acc ?? null; u.last_maps_url = geo.maps_url;
          }
          return { next: list, user: { username: u.username, expiry: u.expiry || "", market_access: normMarketAccess(u.market_access) } };
        }, `Login ${uname} [skip ci]`);
        if (mut.abort) return res.status(mut.status || 401).json({ ok: false, error: mut.error });
        if (!mut.ok) return res.status(500).json({ ok: false, error: mut.error });
        cachedUsers = { data: mut.data, sha: null, ts: Date.now() };
        const info = mut.meta.user;
        await recordUserActivity(info.username, "login", dev, geo);
        return res.status(200).json({
          ok: true, role: "user", username: info.username, expiry: info.expiry,
          market_access: info.market_access,
          session_token: signSession({ role: "user", username: info.username, sid: newSid })
        });
      }

      // 5. USER & MANAGER HEARTBEAT, LOGOUT & CHANGE PASSWORD
      if (b.action === "heartbeat") {
        const auth = await authenticateRequest(req, b);
        if (!auth.ok || (auth.role !== "user" && auth.role !== "manager")) return res.status(200).json({ ok: false });
        const ev = String(b.event || "ping").toLowerCase() === "unload" ? "unload" : "ping";
        await recordUserActivity(auth.username, ev, detectDevice(req.headers["user-agent"]), extractGeoLocation(req, b));
        return res.status(200).json({ ok: true });
      }
      if (b.action === "logout_user") {
        const auth = await authenticateRequest(req, b);
        if (auth.ok && (auth.role === "user" || auth.role === "manager")) {
          const targetFile = auth.role === "manager" ? MANAGERS_FILE : USERS_FILE;
          const mut = await ghMutateJsonArray(targetFile, list => {
            const u = list.find(x => String(x.username).toLowerCase() === String(auth.username).toLowerCase());
            if (u && u.active_sid === auth.sid) u.active_sid = "";
            return { next: list };
          }, `Logout ${auth.username} [skip ci]`);
          if (mut.ok) {
            if (auth.role === "manager") cachedManagers = { data: mut.data, sha: null, ts: Date.now() };
            else cachedUsers = { data: mut.data, sha: null, ts: Date.now() };
          }
          await recordUserActivity(auth.username, "logout");
        }
        return res.status(200).json({ ok: true });
      }
      if (b.action === "change_password") {
        const auth = await authenticateRequest(req, b);
        if (!auth.ok) return res.status(401).json({ ok: false, error: auth.error });
        if (auth.role !== "user" && auth.role !== "manager") return res.status(400).json({ ok: false, error: "Admin PIN is managed in Vercel Env." });
        const curPw = String(b.current_password || ""), newPw = String(b.new_password || "").trim();
        if (newPw.length < 4) return res.status(400).json({ ok: false, error: "New password must be at least 4 characters." });
        const targetFile = auth.role === "manager" ? MANAGERS_FILE : USERS_FILE;
        const mut = await ghMutateJsonArray(targetFile, list => {
          const u = list.find(x => String(x.username).toLowerCase() === String(auth.username).toLowerCase());
          if (!u) return { abort: true, status: 404, error: "Account not found." };
          if (!verifyPassword(curPw, u.password_hash)) return { abort: true, status: 400, error: "Current password is incorrect." };
          u.password_hash = hashPassword(newPw);
          return { next: list };
        }, `Change password ${auth.username} [skip ci]`);
        if (mut.abort) return res.status(mut.status || 400).json({ ok: false, error: mut.error });
        if (!mut.ok) return res.status(500).json(mut);
        if (auth.role === "manager") cachedManagers = { data: mut.data, sha: null, ts: Date.now() };
        else cachedUsers = { data: mut.data, sha: null, ts: Date.now() };
        return res.status(200).json({ ok: true, message: "Password updated successfully!" });
      }
      if (b.action === "submit_support") {
        const auth = await authenticateRequest(req, b);
        if (!auth.ok) return res.status(401).json({ ok: false, error: auth.error });
        if (!checkRateLimit(ipHash, "support", 4, 300000)) return res.status(429).json({ ok: false, error: "Please wait a few minutes before sending another ticket." });
        const cat = String(b.category || "Bug Report").trim().slice(0, 32);
        const msgTxt = String(b.message || "").trim().slice(0, 600);
        if (msgTxt.length < 5) return res.status(400).json({ ok: false, error: "Please describe your issue (min 5 characters)." });
        const now = istNow();
        const ticket = {
          id: `SUP-${Date.now().toString(36).toUpperCase()}`,
          username: auth.username,
          role: auth.role,
          category: cat,
          message: msgTxt,
          status: "OPEN",
          created_at: now.display,
          resolved_at: ""
        };
        const mut = await ghMutateJsonArray(SUPPORT_FILE, list => ({ next: [ticket, ...list].slice(0, 150) }), `Support ${ticket.id} [skip ci]`);
        if (!mut.ok) return res.status(500).json(mut);
        await sendAdminTelegram(`🆘 *New Support Ticket (${escMd(cat)})*\n🆔 \`${ticket.id}\` | 👤 \`${escMd(auth.username)}\`\n💬 ${escMd(msgTxt)}\n🕒 ${now.display}`).catch(() => {});
        return res.status(200).json({ ok: true, ticket_id: ticket.id, message: `Ticket ${ticket.id} sent to Admin! We'll respond soon.` });
      }

      // 5B. AUTHENTICATED USER / MANAGER PASSKEY MANAGEMENT (UP TO 3 DEVICES)
      if (b.action === "list_my_passkeys") {
        const authPk = await authenticateRequest(req, b);
        if (!authPk.ok) return res.status(401).json({ ok: false, error: authPk.error });
        if (authPk.role !== "user" && authPk.role !== "manager") return res.status(200).json({ ok: true, passkeys: [], supported: false });
        const st = authPk.role === "manager" ? await loadManagers(true) : await loadUsers(true);
        const acc = (st.data || []).find(x => String(x.username).toLowerCase() === String(authPk.username).toLowerCase());
        return res.status(200).json({ ok: true, supported: true, max_count: 3, passkeys: safePasskeySummary(acc?.passkeys) });
      }
      if (b.action === "passkey_reg_options") {
        const authPk = await authenticateRequest(req, b);
        if (!authPk.ok) return res.status(401).json({ ok: false, error: authPk.error });
        if (authPk.role !== "user" && authPk.role !== "manager") return res.status(400).json({ ok: false, error: "Passkeys are available for User and Manager accounts." });
        const rp = resolveWebAuthnRp(req);
        if (!rp) return res.status(400).json({ ok: false, error: "Cannot verify HTTPS domain for Passkey registration." });
        const st = authPk.role === "manager" ? await loadManagers(true) : await loadUsers(true);
        const acc = (st.data || []).find(x => String(x.username).toLowerCase() === String(authPk.username).toLowerCase());
        if (!acc) return res.status(404).json({ ok: false, error: "Account not found." });
        const existingPks = Array.isArray(acc.passkeys) ? acc.passkeys : [];
        if (existingPks.length >= 3) return res.status(400).json({ ok: false, error: "Maximum 3 Passkey devices allowed. Remove an old device first." });
        const ch = b64url(crypto.randomBytes(32));
        const uid = b64url(crypto.createHash("sha256").update(`${authPk.role}:${acc.username}`).digest().subarray(0, 24));
        const challengeToken = signWebAuthnChallenge({ ch, type: "reg", un: acc.username, role: authPk.role, origin: rp.origin, rpId: rp.rpId });
        return res.status(200).json({
          ok: true,
          challenge_token: challengeToken,
          publicKey: {
            challenge: ch,
            rp: { name: "MoneyFlow Pro", id: rp.rpId },
            user: { id: uid, name: acc.username, displayName: acc.full_name || acc.username },
            pubKeyCredParams: [{ type: "public-key", alg: -7 }, { type: "public-key", alg: -257 }],
            authenticatorSelection: { authenticatorAttachment: "platform", residentKey: "preferred", userVerification: "required" },
            timeout: 60000,
            attestation: "none",
            excludeCredentials: existingPks.filter(pk => pk?.id).map(pk => ({ type: "public-key", id: pk.id }))
          }
        });
      }
      if (b.action === "passkey_reg_verify") {
        const authPk = await authenticateRequest(req, b);
        if (!authPk.ok) return res.status(401).json({ ok: false, error: authPk.error });
        if (authPk.role !== "user" && authPk.role !== "manager") return res.status(400).json({ ok: false, error: "Passkeys are available for User and Manager accounts." });
        const chData = verifyWebAuthnChallenge(b.challenge_token, true);
        if (!chData || chData.type !== "reg" || chData.role !== authPk.role || String(chData.un).toLowerCase() !== String(authPk.username).toLowerCase()) {
          return res.status(400).json({ ok: false, error: "Registration prompt expired or invalid. Please try again." });
        }
        const cred = b.credential || {}, resp = cred.response || {};
        if (!resp.attestationObject || !resp.clientDataJSON) return res.status(400).json({ ok: false, error: "Incomplete Passkey registration data." });
        let verified;
        try {
          verified = verifyPasskeyRegistration({
            attestationObjectB64: resp.attestationObject,
            clientDataB64: resp.clientDataJSON,
            rawIdB64: String(cred.rawId || cred.id || "").trim(),
            expectedChallenge: chData.ch,
            expectedOrigin: chData.origin,
            expectedRpId: chData.rpId
          });
        } catch (ve) {
          return res.status(400).json({ ok: false, error: ve.message || "Could not verify Passkey." });
        }
        const devLabel = String(b.device_name || "").trim().slice(0, 32) || `${detectDevice(req.headers["user-agent"])} Fingerprint`;
        const devType = detectDevice(req.headers["user-agent"]);
        const isMgr = authPk.role === "manager";
        const targetFile = isMgr ? MANAGERS_FILE : USERS_FILE;
        const nowStr = istNow().short;
        const mut = await ghMutateJsonArray(targetFile, list => {
          const acc = list.find(x => String(x.username).toLowerCase() === String(authPk.username).toLowerCase());
          if (!acc) return { abort: true, status: 404, error: "Account not found." };
          const arr = Array.isArray(acc.passkeys) ? acc.passkeys : [];
          if (arr.some(pk => pk.id === verified.id)) return { abort: true, status: 400, error: "This device is already registered." };
          if (arr.length >= 3) return { abort: true, status: 400, error: "Maximum 3 Passkeys allowed. Remove an old device first." };
          arr.push({ id: verified.id, name: devLabel, pem: verified.pem, alg: verified.alg, sign_count: verified.sign_count, device: devType, created_at: nowStr, last_used_ist: "" });
          acc.passkeys = arr;
          return { next: list, passkeys: safePasskeySummary(arr) };
        }, `Add passkey ${authPk.username} [skip ci]`);
        if (mut.abort) return res.status(mut.status || 400).json({ ok: false, error: mut.error });
        if (!mut.ok) return res.status(500).json({ ok: false, error: mut.error });
        if (isMgr) cachedManagers = { data: mut.data, sha: null, ts: Date.now() };
        else cachedUsers = { data: mut.data, sha: null, ts: Date.now() };
        await appendAuditLog("ADD_PASSKEY", authPk.username, `Device: ${devLabel} (${devType})`, actorLabel(authPk));
        return res.status(200).json({ ok: true, message: `Fingerprint / Passkey enabled for "${devLabel}"!`, passkeys: mut.meta.passkeys });
      }
      if (b.action === "delete_my_passkey") {
        const authPk = await authenticateRequest(req, b);
        if (!authPk.ok) return res.status(401).json({ ok: false, error: authPk.error });
        if (authPk.role !== "user" && authPk.role !== "manager") return res.status(400).json({ ok: false, error: "Not applicable." });
        const cid = String(b.credential_id || "").trim();
        if (!cid) return res.status(400).json({ ok: false, error: "Credential ID required." });
        const isMgr = authPk.role === "manager";
        const targetFile = isMgr ? MANAGERS_FILE : USERS_FILE;
        const mut = await ghMutateJsonArray(targetFile, list => {
          const acc = list.find(x => String(x.username).toLowerCase() === String(authPk.username).toLowerCase());
          if (!acc) return { abort: true, status: 404, error: "Account not found." };
          acc.passkeys = (Array.isArray(acc.passkeys) ? acc.passkeys : []).filter(pk => pk.id !== cid);
          return { next: list, passkeys: safePasskeySummary(acc.passkeys) };
        }, `Remove passkey ${authPk.username} [skip ci]`);
        if (mut.abort) return res.status(404).json({ ok: false, error: mut.error });
        if (!mut.ok) return res.status(500).json({ ok: false, error: mut.error });
        if (isMgr) cachedManagers = { data: mut.data, sha: null, ts: Date.now() };
        else cachedUsers = { data: mut.data, sha: null, ts: Date.now() };
        await appendAuditLog("DEL_PASSKEY", authPk.username, "Removed device passkey", actorLabel(authPk));
        return res.status(200).json({ ok: true, message: "Passkey removed.", passkeys: mut.meta.passkeys });
      }

      // 6. ADMIN & PERMISSION-SCOPED MANAGER POST ACTIONS
      const auth = await authenticateRequest(req, b);
      if (!auth.ok) return res.status(401).json({ ok: false, error: auth.error });
      if (auth.role !== "admin" && auth.role !== "manager") return res.status(403).json({ ok: false, error: "Admin/Manager permission required." });
      const isMaster = auth.role === "admin";
      const actActor = actorLabel(auth);
      const deny = msg => res.status(403).json({ ok: false, error: msg || "Permission denied." });

      // 6A. MASTER-ADMIN ONLY: MANAGER (SUB-ADMIN) MANAGEMENT
      if (b.action === "list_managers") {
        if (!isMaster) return deny("Master Admin permission required.");
        const [{ data: mgrs }, { data: actMap }] = await Promise.all([loadManagers(true), loadActivity(true)]);
        const todayIso = istTodayIso(), nowMs = Date.now();
        return res.status(200).json({
          ok: true,
          managers: mgrs.map(m => {
            const act = actMap[String(m.username).toLowerCase()] || null;
            const isOnline = Boolean(m.active_sid && act?.online && (nowMs - Number(act.last_seen_ts || 0)) < 6 * 60000);
            return {
              username: m.username, full_name: m.full_name || "", phone: m.phone || "",
              active: m.active !== false, expiry: m.expiry || "", expired: isUserExpired(m),
              permissions: sanitizeManagerPerms(m.permissions),
              has_active_session: Boolean(m.active_sid), is_online: isOnline,
              passkey_count: Array.isArray(m.passkeys) ? m.passkeys.length : 0,
              last_login_ist: m.last_login_ist || "", last_device: act?.device || m.last_device || "",
              last_seen_ist: act?.last_seen_ist || m.last_login_ist || "",
              last_loc: act?.last_loc || m.last_loc || "",
              last_lat: act?.last_lat ?? m.last_lat ?? null, last_lng: act?.last_lng ?? m.last_lng ?? null,
              last_geo_src: act?.last_geo_src || m.last_geo_src || "",
              last_maps_url: act?.last_maps_url || m.last_maps_url || "",
              today_min: (act && act.today_iso === todayIso) ? Number(act.today_min || 0) : 0,
              note: m.note || "", created_at: m.created_at || ""
            };
          })
        });
      }
      if (b.action === "add_manager") {
        if (!isMaster) return deny("Master Admin permission required.");
        const uname = String(b.username || "").trim().replace(/\s+/g, "");
        const pw = String(b.password || "").trim();
        if (uname.length < 3 || uname.length > 24 || !/^[A-Za-z0-9_.-]+$/.test(uname)) return res.status(400).json({ ok: false, error: "Username must be 3-24 chars (letters, numbers, _ . -)." });
        if (uname.toLowerCase() === "admin") return res.status(400).json({ ok: false, error: "Cannot use reserved username 'admin'." });
        if (pw.length < 4) return res.status(400).json({ ok: false, error: "Password must be at least 4 characters." });
        const { data: users } = await loadUsers(true);
        if (users.some(u => String(u.username).toLowerCase() === uname.toLowerCase())) return res.status(400).json({ ok: false, error: "Username already exists as a regular subscriber." });
        const perms = sanitizeManagerPerms(b.permissions);
        const fullName = String(b.full_name || "").trim().slice(0, 80);
        const ph = normPhone10(b.phone);
        const expiry = String(b.expiry || "").trim();
        const note = String(b.note || "").trim().slice(0, 140);
        const mut = await ghMutateJsonArray(MANAGERS_FILE, list => {
          if (list.some(x => String(x.username).toLowerCase() === uname.toLowerCase())) return { abort: true, status: 400, error: "Manager username already exists." };
          list.push({
            username: uname, full_name: fullName, phone: ph, password_hash: hashPassword(pw),
            active: true, expiry, permissions: perms, active_sid: "",
            last_login_ist: "", last_device: "", last_loc: "", last_lat: null, last_lng: null, last_geo_src: "", last_maps_url: "",
            note, created_at: istNow().display
          });
          return { next: list };
        }, `Add manager ${uname} [skip ci]`);
        if (mut.abort) return res.status(400).json({ ok: false, error: mut.error });
        if (mut.ok) {
          cachedManagers = { data: mut.data, sha: null, ts: Date.now() };
          const enabledPerms = MANAGER_PERM_KEYS.filter(k => perms[k]).join(", ") || "None";
          await appendAuditLog("ADD_MANAGER", uname, `Perms: ${enabledPerms}`, "Admin");
          await sendAdminTelegram(`👮 *New Manager Created*\n👤 \`${escMd(uname)}\`${fullName ? ` (${escMd(fullName)})` : ""}\n🔑 Perms: \`${escMd(enabledPerms)}\`\n⏳ Expiry: \`${expiry || "Unlimited"}\``).catch(() => {});
        }
        return res.status(mut.ok ? 200 : 500).json(mut);
      }
      if (b.action === "update_manager") {
        if (!isMaster) return deny("Master Admin permission required.");
        const uname = String(b.username || "").trim();
        const mut = await ghMutateJsonArray(MANAGERS_FILE, list => {
          const m = list.find(x => String(x.username).toLowerCase() === uname.toLowerCase());
          if (!m) return { abort: true, status: 404, error: "Manager not found." };
          if (typeof b.active === "boolean") { m.active = b.active; if (!b.active) m.active_sid = ""; }
          if (typeof b.expiry === "string") m.expiry = b.expiry.trim();
          if (typeof b.full_name === "string") m.full_name = b.full_name.trim().slice(0, 80);
          if (typeof b.phone === "string") m.phone = normPhone10(b.phone);
          if (typeof b.note === "string") m.note = b.note.trim().slice(0, 140);
          if (b.permissions && typeof b.permissions === "object") m.permissions = sanitizeManagerPerms(b.permissions);
          if (b.new_password && String(b.new_password).trim().length >= 4) { m.password_hash = hashPassword(String(b.new_password).trim()); m.active_sid = ""; }
          return { next: list };
        }, `Update manager ${uname} [skip ci]`);
        if (mut.abort) return res.status(404).json({ ok: false, error: mut.error });
        if (mut.ok) {
          cachedManagers = { data: mut.data, sha: null, ts: Date.now() };
          const pTxt = b.permissions ? "Perms updated" : `active=${b.active ?? "-"} exp=${b.expiry ?? "-"}`;
          await appendAuditLog("UPDATE_MANAGER", uname, pTxt, "Admin");
        }
        return res.status(mut.ok ? 200 : 500).json(mut);
      }
      if (b.action === "reset_manager_session") {
        if (!isMaster) return deny("Master Admin permission required.");
        const uname = String(b.username || "").trim();
        const mut = await ghMutateJsonArray(MANAGERS_FILE, list => {
          const m = list.find(x => String(x.username).toLowerCase() === uname.toLowerCase());
          if (!m) return { abort: true, status: 404, error: "Manager not found." };
          m.active_sid = ""; return { next: list };
        }, `Reset manager session ${uname} [skip ci]`);
        if (mut.abort) return res.status(404).json({ ok: false, error: mut.error });
        if (mut.ok) { cachedManagers = { data: mut.data, sha: null, ts: Date.now() }; await recordUserActivity(uname, "logout"); await appendAuditLog("RESET_MGR_SESS", uname, "Session cleared", "Admin"); }
        return res.status(mut.ok ? 200 : 500).json(mut);
      }
      if (b.action === "delete_manager") {
        if (!isMaster) return deny("Master Admin permission required.");
        const uname = String(b.username || "").trim();
        const mut = await ghMutateJsonArray(MANAGERS_FILE, list => ({ next: list.filter(x => String(x.username).toLowerCase() !== uname.toLowerCase()) }), `Delete manager ${uname} [skip ci]`);
        if (mut.ok) {
          cachedManagers = { data: mut.data, sha: null, ts: Date.now() };
          await ghMutateJsonObject(ACTIVITY_FILE, map => { delete map[uname.toLowerCase()]; return { next: map }; }, `Cleanup mgr activity ${uname} [skip ci]`).catch(() => {});
          cachedActivity = { data: null, sha: null, ts: 0 };
          await appendAuditLog("DELETE_MANAGER", uname, "Removed manager account", "Admin");
        }
        return res.status(mut.ok ? 200 : 500).json(mut);
      }

      // 6B. DEDICATED BROADCAST NOTICE ENDPOINT (SAFE FOR MANAGERS WITH broadcast_notice PERMISSION)
      if (b.action === "save_notice") {
        if (!hasPerm(auth, "broadcast_notice")) return deny("Broadcast Notice permission required.");
        const cur = await loadConfig(true);
        const nType = ["INFO", "WARN", "ALERT"].includes(String(b.notice_type || "").toUpperCase()) ? String(b.notice_type).toUpperCase() : (cur.notice_type || "INFO");
        const nextCfg = {
          ...cur,
          config_version: Date.now(),
          notice_enabled: Boolean(b.notice_enabled),
          notice_type: nType,
          notice_text: String(b.notice_text || "").trim().slice(0, 260)
        };
        const pr = await ghPut(CONFIG_FILE, JSON.stringify(nextCfg, null, 2), `Broadcast notice update by ${actActor} [skip ci]`);
        if (pr.ok) {
          cachedCfg = { data: nextCfg, ts: Date.now() };
          const det = `${nextCfg.notice_enabled ? "ON" : "OFF"} [${nextCfg.notice_type}] ${nextCfg.notice_text.slice(0, 90)}`;
          await appendAuditLog("SAVE_NOTICE", "Banner", det, actActor);
          await notifyManagerAction(auth, "Updated Broadcast Notice", "Notice Banner", det);
          return res.status(200).json({ ok: true, config: isMaster ? nextCfg : stripAiFromConfig(nextCfg) });
        }
        return res.status(500).json(pr);
      }

      if (b.action === "test_admin_tg") {
        if (!isMaster) return deny("Master Admin permission required.");
        if (!ADMIN_TG_CHAT) return res.status(400).json({ ok: false, error: "ADMIN_TELEGRAM_CHAT_ID missing in Vercel Env." });
        const sent = await sendAdminTelegram(`✅ *MoneyFlow Pro v24.19 Private Admin Channel Connected!*\n🔒 Chat ID: \`${ADMIN_TG_CHAT}\`\n🕒 ${istNow().display}\n\nNew sign-ups, free trials, approvals, security alerts, and SL Post-Mortem reports will arrive strictly in this private channel.`);
        return res.status(sent.ok ? 200 : 500).json(sent.ok ? { ok: true, message: `Test sent to ${ADMIN_TG_CHAT}!` } : sent);
      }

      if (b.action === "setup_tg_webhook") {
        if (!isMaster) return deny("Master Admin permission required.");
        if (!TG_TOKEN) return res.status(400).json({ ok: false, error: "TELEGRAM_BOT_TOKEN missing in Vercel Env." });
        if (!WEBHOOK_SECRET) return res.status(400).json({ ok: false, error: "WEBHOOK_SECRET missing in Vercel Env." });
        const host = String(req.headers["x-forwarded-host"] || req.headers.host || "").replace(/\/$/, "");
        if (!host) return res.status(400).json({ ok: false, error: "Cannot determine deployment host." });
        const hookUrl = `https://${host}/api/portal?action=tg_bot_webhook`;
        const r = await fetchWithTimeout(`https://api.telegram.org/bot${TG_TOKEN}/setWebhook`, {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ url: hookUrl, secret_token: tgHookToken(), allowed_updates: ["message"] })
        });
        const j = await r.json().catch(() => ({}));
        return res.status(r.ok && j.ok ? 200 : 500).json({
          ok: Boolean(r.ok && j.ok),
          message: j.ok ? `✅ Telegram OTP Webhook Activated (Header Auth)! (${TG_BOT_USERNAME ? "@" + TG_BOT_USERNAME : "Add TELEGRAM_BOT_USERNAME in Vercel"})` : (j.description || "Webhook failed")
        });
      }

      if (b.action === "list_signup_requests") {
        if (!hasPerm(auth, "approve_requests") && !hasPerm(auth, "view_revenue")) return deny("Approve Requests or View Revenue permission required.");
        const { data: reqs } = await loadSignupRequests(true);
        const canRev = hasPerm(auth, "view_revenue");
        const safeList = reqs.map(({ password_hash, ...safe }) => {
          if (!canRev && safe.status !== "PENDING") return { ...safe, price: null, original_price: null, discount: null, _rev_hidden: true };
          return safe;
        });
        return res.status(200).json({ ok: true, requests: safeList });
      }

      if (b.action === "approve_signup_request") {
        if (!hasPerm(auth, "approve_requests")) return deny("Approve Requests permission required.");
        const rid = String(b.request_id || "").trim();
        const { data: reqs } = await loadSignupRequests(true);
        const reqObj = reqs.find(x => x.id === rid);
        if (!reqObj) return res.status(404).json({ ok: false, error: "Request not found." });
        if (reqObj.status !== "PENDING") return res.status(400).json({ ok: false, error: `Already ${reqObj.status}.` });
        const cfg = await loadConfig(false);
        const days = Math.min(3650, Math.max(1, Math.round(Number(b.days || reqObj.days || 30))));
        const refBonus = (reqObj.req_type === "NEW" && reqObj.referred_by && cfg.referral_enabled !== false) ? (cfg.referral_bonus_days || 5) : 0;
        const mAccess = normMarketAccess(b.market_access || reqObj.market_access);
        const todayIso = istTodayIso(), nowDisp = istNow().display;
        let newExpiry = "", referrerAwarded = "";
        const mutU = await ghMutateJsonArray(USERS_FILE, list => {
          const u = list.find(x => String(x.username).toLowerCase() === String(reqObj.username).toLowerCase());
          if (u) {
            const baseIso = (u.expiry && u.expiry > todayIso) ? u.expiry : todayIso;
            newExpiry = addDaysToIso(baseIso, days);
            u.expiry = newExpiry; u.market_access = mAccess; u.active = true; u.is_trial = (reqObj.req_type === "TRIAL");
            u.phone = normPhone10(reqObj.phone || u.phone);
            if (reqObj.full_name) u.full_name = reqObj.full_name;
            if (reqObj.address) u.address = reqObj.address;
            if (reqObj.pincode) u.pincode = reqObj.pincode;
            if (reqObj.geo_loc) u.last_loc = reqObj.geo_loc;
            if (reqObj.geo_lat != null && reqObj.geo_lng != null) {
              u.last_lat = reqObj.geo_lat; u.last_lng = reqObj.geo_lng;
              u.last_geo_src = reqObj.geo_src || "IP"; u.last_maps_url = reqObj.maps_url || `https://www.google.com/maps?q=${reqObj.geo_lat},${reqObj.geo_lng}`;
            }
            if (!u.referral_code) u.referral_code = makeRefCode(u.username);
            if (reqObj.coupon_code) {
              const cUp = String(reqObj.coupon_code).trim().toUpperCase();
              const prevList = Array.isArray(u.used_coupons) ? u.used_coupons : [];
              if (!prevList.includes(cUp)) u.used_coupons = [...prevList, cUp];
            }
            if (reqObj.password_hash) u.password_hash = reqObj.password_hash;
            u.note = `Ph: ${u.phone} | Renewed ₹${reqObj.price}${reqObj.coupon_code ? ` (${reqObj.coupon_code})` : ""} | ${reqObj.utr}`;
          } else {
            if (!reqObj.password_hash) return { abort: true, status: 400, error: "Password missing." };
            newExpiry = addDaysToIso(todayIso, days + refBonus);
            const ph = normPhone10(reqObj.phone);
            list.push({
              username: reqObj.username, password_hash: reqObj.password_hash, active: true, expiry: newExpiry,
              market_access: mAccess, phone: ph, full_name: reqObj.full_name || "", address: reqObj.address || "", pincode: reqObj.pincode || "",
              last_loc: reqObj.geo_loc || "", last_lat: reqObj.geo_lat ?? null, last_lng: reqObj.geo_lng ?? null, last_geo_src: reqObj.geo_src || "", last_geo_acc: reqObj.geo_acc ?? null, last_maps_url: reqObj.maps_url || "",
              is_trial: (reqObj.req_type === "TRIAL"), active_sid: "",
              referral_code: makeRefCode(reqObj.username), referred_by: reqObj.referred_by || "",
              referral_count: 0, referral_bonus_days: refBonus,
              used_coupons: reqObj.coupon_code ? [String(reqObj.coupon_code).trim().toUpperCase()] : [],
              last_login_ist: "", last_device: "",
              note: reqObj.req_type === "TRIAL" ? `Free Trial (${days}d) | Ph: ${ph}` : `Ph: ${ph} | ₹${reqObj.price}${reqObj.coupon_code ? ` (${reqObj.coupon_code})` : ""}${refBonus ? ` (+${refBonus}d Ref)` : ""} | ${reqObj.utr}`,
              created_at: nowDisp
            });
            if (refBonus > 0 && reqObj.referred_by) {
              const refU = list.find(x => String(x.username).toLowerCase() === String(reqObj.referred_by).toLowerCase());
              if (refU) {
                const refBase = (refU.expiry && refU.expiry > todayIso) ? refU.expiry : todayIso;
                refU.expiry = addDaysToIso(refBase, refBonus);
                refU.referral_count = Number(refU.referral_count || 0) + 1;
                refU.referral_bonus_days = Number(refU.referral_bonus_days || 0) + refBonus;
                referrerAwarded = `${refU.username} (+${refBonus}d -> ${refU.expiry})`;
              }
            }
          }
          return { next: list };
        }, `Approve ${reqObj.username} [skip ci]`);
        if (mutU.abort) return res.status(mutU.status || 400).json({ ok: false, error: mutU.error });
        if (!mutU.ok) return res.status(500).json(mutU);
        cachedUsers = { data: mutU.data, sha: null, ts: Date.now() };
        const mutR = await ghMutateJsonArray(SIGNUP_REQ_FILE, list => {
          const rItem = list.find(x => x.id === rid);
          if (rItem) { rItem.status = "APPROVED"; rItem.reviewed_at = nowDisp; rItem.approved_expiry = newExpiry; rItem.approved_month_iso = todayIso.slice(0, 7); }
          return { next: list };
        }, `Mark approved ${rid} [skip ci]`);
        if (mutR.ok) cachedReqs = { data: mutR.data, sha: null, ts: Date.now() };
        if (reqObj.coupon_code) {
          const cUp = String(reqObj.coupon_code).trim().toUpperCase();
          const appInList = (mutR.data || []).filter(r => r.status === "APPROVED" && String(r.coupon_code || "").trim().toUpperCase() === cUp).length;
          const mutC = await ghMutateJsonObject(CONFIG_FILE, cfgObj => {
            if (!Array.isArray(cfgObj.coupons)) return { abort: true };
            const target = cfgObj.coupons.find(c => String(c.code || "").trim().toUpperCase() === cUp);
            if (!target) return { abort: true };
            target.used_count = Math.max((Math.round(Number(target.used_count || 0)) || 0) + 1, appInList);
            return { next: cfgObj };
          }, `Coupon use ${cUp} (${reqObj.username}) [skip ci]`).catch(() => ({ ok: false }));
          if (mutC?.ok) cachedCfg = { data: null, ts: 0 };
        }
        const refMsg = referrerAwarded ? `\n🎁 Referral Bonus: Both got +${refBonus}d (Referrer: \`${escMd(referrerAwarded)}\`)` : "";
        const byLine = isMaster ? "" : `\n👮 *Approved By:* Manager \`${escMd(auth.username)}\``;
        await sendAdminTelegram(`✅ *Approved:* \`${escMd(reqObj.username)}\` (${mAccess}) | Valid till: \`${newExpiry}\` | ₹${reqObj.price}${refMsg}${byLine}`).catch(() => {});
        await appendAuditLog("APPROVE_REQ", reqObj.username, `${reqObj.req_type} ${mAccess} ${days}d ₹${reqObj.price}${referrerAwarded ? " | Ref: " + referrerAwarded : ""}`, actActor);
        return res.status(200).json({ ok: true, username: reqObj.username, phone: reqObj.phone || "", expiry: newExpiry, market_access: mAccess, referrer_awarded: referrerAwarded });
      }

      if (b.action === "reject_signup_request") {
        if (!hasPerm(auth, "approve_requests")) return deny("Approve Requests permission required.");
        const rid = String(b.request_id || "").trim(), reason = String(b.reason || "Payment not verified").trim().slice(0, 120);
        const mut = await ghMutateJsonArray(SIGNUP_REQ_FILE, list => {
          const rItem = list.find(x => x.id === rid);
          if (!rItem) return { abort: true, status: 404, error: "Not found." };
          rItem.status = "REJECTED"; rItem.reject_reason = reason; rItem.reviewed_at = istNow().display;
          return { next: list };
        }, `Reject ${rid} [skip ci]`);
        if (mut.abort) return res.status(404).json({ ok: false, error: mut.error });
        if (mut.ok) { cachedReqs = { data: mut.data, sha: null, ts: Date.now() }; await appendAuditLog("REJECT_REQ", rid, reason, actActor); await notifyManagerAction(auth, "Rejected Signup Request", rid, reason); }
        return res.status(mut.ok ? 200 : 500).json(mut);
      }

      if (b.action === "delete_signup_request") {
        if (!isMaster) return deny("Only Master Admin can delete payment history.");
        const rid = String(b.request_id || "").trim();
        const mut = await ghMutateJsonArray(SIGNUP_REQ_FILE, list => ({ next: list.filter(x => x.id !== rid) }), `Delete ${rid} [skip ci]`);
        if (mut.ok) cachedReqs = { data: mut.data, sha: null, ts: Date.now() };
        return res.status(mut.ok ? 200 : 500).json(mut);
      }

      if (b.action === "reset_user_passkeys") {
        if (!hasPerm(auth, "manage_users")) return deny("Manage Users permission required.");
        const uname = String(b.username || "").trim();
        const mut = await ghMutateJsonArray(USERS_FILE, list => {
          const u = list.find(x => String(x.username).toLowerCase() === uname.toLowerCase());
          if (!u) return { abort: true, status: 404, error: "User not found." };
          const prevC = Array.isArray(u.passkeys) ? u.passkeys.length : 0;
          u.passkeys = [];
          return { next: list, cleared: prevC };
        }, `Reset passkeys ${uname} [skip ci]`);
        if (mut.abort) return res.status(404).json({ ok: false, error: mut.error });
        if (mut.ok) {
          cachedUsers = { data: mut.data, sha: null, ts: Date.now() };
          await appendAuditLog("RESET_USER_PASSKEYS", uname, `Cleared ${mut.meta.cleared} passkey(s)`, actActor);
          await notifyManagerAction(auth, "Cleared User Passkeys", uname, `${mut.meta.cleared} removed`);
        }
        return res.status(mut.ok ? 200 : 500).json(mut.ok ? { ok: true, cleared: mut.meta.cleared } : mut);
      }
      if (b.action === "reset_manager_passkeys") {
        if (!isMaster) return deny("Master Admin permission required.");
        const uname = String(b.username || "").trim();
        const mut = await ghMutateJsonArray(MANAGERS_FILE, list => {
          const m = list.find(x => String(x.username).toLowerCase() === uname.toLowerCase());
          if (!m) return { abort: true, status: 404, error: "Manager not found." };
          const prevC = Array.isArray(m.passkeys) ? m.passkeys.length : 0;
          m.passkeys = [];
          return { next: list, cleared: prevC };
        }, `Reset manager passkeys ${uname} [skip ci]`);
        if (mut.abort) return res.status(404).json({ ok: false, error: mut.error });
        if (mut.ok) {
          cachedManagers = { data: mut.data, sha: null, ts: Date.now() };
          await appendAuditLog("RESET_MGR_PASSKEYS", uname, `Cleared ${mut.meta.cleared} passkey(s)`, "Admin");
        }
        return res.status(mut.ok ? 200 : 500).json(mut.ok ? { ok: true, cleared: mut.meta.cleared } : mut);
      }

      if (b.action === "reset_user_session") {
        if (!hasPerm(auth, "manage_users")) return deny("Manage Users permission required.");
        const uname = String(b.username || "").trim();
        const mut = await ghMutateJsonArray(USERS_FILE, list => {
          const u = list.find(x => String(x.username).toLowerCase() === uname.toLowerCase());
          if (!u) return { abort: true, status: 404, error: "User not found." };
          u.active_sid = ""; return { next: list };
        }, `Reset session ${uname} [skip ci]`);
        if (mut.abort) return res.status(404).json({ ok: false, error: mut.error });
        if (mut.ok) { cachedUsers = { data: mut.data, sha: null, ts: Date.now() }; await recordUserActivity(uname, "logout"); await appendAuditLog("RESET_USER_SESS", uname, "Forced logout", actActor); await notifyManagerAction(auth, "Reset User Session", uname, "Cleared active session"); }
        return res.status(mut.ok ? 200 : 500).json(mut);
      }

      if (b.action === "save_config") {
        if (!isMaster) return deny("Only Master Admin can edit global config, UPI, plans or strategies.");
        const cur = await loadConfig(true), inc = b.config || {};
        const clamp = (v, min, max, fb) => { const n = (v !== undefined && v !== null && v !== "") ? Number(v) : NaN; return isNaN(n) ? fb : +Math.min(max, Math.max(min, n)).toFixed(2); };
        const clampInt = (v, min, max, fb) => { const n = (v !== undefined && v !== null && v !== "") ? Number(v) : NaN; return isNaN(n) ? fb : Math.min(max, Math.max(min, Math.round(n))); };
        const nseCloseSave = normHHMM(inc.nse_close, "15:45");
        const apCutSave = normHHMM(inc.apex_cutoff_ist, cur.apex_cutoff_ist || "12:00");
        const apSqSave  = normHHMM(inc.apex_squareoff_ist, cur.apex_squareoff_ist || "15:15");
        if (!(apCutSave < apSqSave && apSqSave <= nseCloseSave)) {
          return res.status(400).json({ ok: false, error: `Invalid Apex Pulse times: Cutoff (${apCutSave}) must be before Square-Off (${apSqSave}) and <= NSE Close (${nseCloseSave}).` });
        }
        const apMinSave = clamp(inc.apex_min_candle_pct ?? cur.apex_min_candle_pct, 0.05, 1.0, 0.15);
        const apMaxSave = clamp(inc.apex_max_candle_pct ?? cur.apex_max_candle_pct, 0.5, 5.0, 1.5);
        if (apMinSave >= apMaxSave) {
          return res.status(400).json({ ok: false, error: `Invalid Apex Pulse Candle Range: Min % (${apMinSave}) must be less than Max % (${apMaxSave}).` });
        }
        const nextCfg = {
          config_version: Date.now(),
          sentiment_mode: ["AUTO", "BULLISH", "BEARISH", "ALL"].includes(String(inc.sentiment_mode).toUpperCase()) ? String(inc.sentiment_mode).toUpperCase() : cur.sentiment_mode,
          top_sectors: Math.min(10, Math.max(1, Number(inc.top_sectors || cur.top_sectors))),
          min_adx: clamp(inc.min_adx ?? cur.min_adx, 0, 60, 20),
          min_rvol: clamp(inc.min_rvol ?? cur.min_rvol, 0, 10, 1.5),
          risk_per_trade: Math.max(100, Number(inc.risk_per_trade || cur.risk_per_trade || 1000)),
          tp1_rr: clamp(inc.nse_tp1_rr ?? inc.tp1_rr ?? cur.tp1_rr, 1, 4, 2.0),
          early_be_rr: clamp(inc.nse_early_be_rr ?? inc.early_be_rr ?? cur.early_be_rr, 0, 3, 1.0),
          nse_tp1_rr: clamp(inc.nse_tp1_rr ?? cur.nse_tp1_rr, 1, 4, 2.0),
          nse_early_be_rr: clamp(inc.nse_early_be_rr ?? cur.nse_early_be_rr, 0, 3, 1.0),
          mcx_tp1_rr: clamp(inc.mcx_tp1_rr ?? cur.mcx_tp1_rr, 1, 4, 1.5),
          mcx_early_be_rr: clamp(inc.mcx_early_be_rr ?? cur.mcx_early_be_rr, 0, 3, 1.0),
          link_sectors: inc.link_sectors !== undefined ? Boolean(inc.link_sectors) : Boolean(cur.link_sectors),
          nse_open: normHHMM(inc.nse_open, cur.nse_open),
          nse_close: normHHMM(inc.nse_close, "15:45"),
          nse_no_new_entry: normHHMM(inc.nse_no_new_entry, cur.nse_no_new_entry || "14:45"),
          nse_square_off: normHHMM(inc.nse_square_off, cur.nse_square_off || "15:15"),
          apex_cutoff_ist: apCutSave,
          apex_squareoff_ist: apSqSave,
          apex_atr_mult: clamp(inc.apex_atr_mult ?? cur.apex_atr_mult, 0.5, 4.0, 1.2),
          apex_min_candle_pct: apMinSave,
          apex_max_candle_pct: apMaxSave,
          apex_min_rvol: clamp(inc.apex_min_rvol ?? cur.apex_min_rvol, 0.0, 10.0, 1.2),
          apex_min_adx: clamp(inc.apex_min_adx ?? cur.apex_min_adx, 0.0, 60.0, 20),
          breakout_body_ratio_min: clamp(inc.breakout_body_ratio_min ?? cur.breakout_body_ratio_min, 0.10, 1.0, 0.55),
          retest_body_ratio_min: clamp(inc.retest_body_ratio_min ?? cur.retest_body_ratio_min, 0.0, 1.0, 0.35),
          require_adx_slope_di: inc.require_adx_slope_di !== undefined ? Boolean(inc.require_adx_slope_di) : (cur.require_adx_slope_di !== false),
          apex_max_chase_mult: clamp(inc.apex_max_chase_mult ?? cur.apex_max_chase_mult, 0.0, 5.0, 1.0),
          active_max_chase_atr_mult: clamp(inc.active_max_chase_atr_mult ?? cur.active_max_chase_atr_mult, 0.0, 6.0, 1.5),
          pdh_pdl_min_r: clamp(inc.pdh_pdl_min_r ?? cur.pdh_pdl_min_r, 0.0, 5.0, 1.5),
          atr_retest_band_mult: clamp(inc.atr_retest_band_mult ?? cur.atr_retest_band_mult, 0.0, 1.5, 0.20),
          atr_retest_ema_mult: clamp(inc.atr_retest_ema_mult ?? cur.atr_retest_ema_mult, 0.0, 1.5, 0.15),
          max_per_sector_open: clampInt(inc.max_per_sector_open ?? cur.max_per_sector_open, 0, 10, 2),
          oi_level_rejection_confirm: inc.oi_level_rejection_confirm !== undefined ? Boolean(inc.oi_level_rejection_confirm) : (cur.oi_level_rejection_confirm !== false),
          swing_require_nifty_regime: inc.swing_require_nifty_regime !== undefined ? Boolean(inc.swing_require_nifty_regime) : (cur.swing_require_nifty_regime !== false),
          swing_require_weekly_ema20: inc.swing_require_weekly_ema20 !== undefined ? Boolean(inc.swing_require_weekly_ema20) : (cur.swing_require_weekly_ema20 !== false),
          swing_require_rs: inc.swing_require_rs !== undefined ? Boolean(inc.swing_require_rs) : (cur.swing_require_rs !== false),
          swing_strict_eod: inc.swing_strict_eod !== undefined ? Boolean(inc.swing_strict_eod) : (cur.swing_strict_eod !== false),
          vix_regime_enabled: inc.vix_regime_enabled !== undefined ? Boolean(inc.vix_regime_enabled) : (cur.vix_regime_enabled !== false),
          vix_block_nse_opt_buy_panic: inc.vix_block_nse_opt_buy_panic !== undefined ? Boolean(inc.vix_block_nse_opt_buy_panic) : (cur.vix_block_nse_opt_buy_panic !== false),
          cost_bps_nse_eq: clamp(inc.cost_bps_nse_eq ?? cur.cost_bps_nse_eq, 0.0, 100.0, 8.0),
          cost_bps_fut: clamp(inc.cost_bps_fut ?? cur.cost_bps_fut, 0.0, 100.0, 5.0),
          cost_bps_opt: clamp(inc.cost_bps_opt ?? cur.cost_bps_opt, 0.0, 500.0, 60.0),
          cost_bps_mcx: clamp(inc.cost_bps_mcx ?? cur.cost_bps_mcx, 0.0, 100.0, 6.0),
          cost_bps_swing: clamp(inc.cost_bps_swing ?? cur.cost_bps_swing, 0.0, 200.0, 25.0),
          mcx_open: normHHMM(inc.mcx_open, cur.mcx_open),
          mcx_close: normHHMM(inc.mcx_close, cur.mcx_close),
          mcx_no_new_entry: normHHMM(inc.mcx_no_new_entry, cur.mcx_no_new_entry || "23:00"),
          mcx_square_off: normHHMM(inc.mcx_square_off, cur.mcx_square_off || "23:25"),
          tv_layout: inc.tv_layout !== undefined ? String(inc.tv_layout).trim() : String(cur.tv_layout || ""),
          send_headsup_alerts: inc.send_headsup_alerts !== undefined ? Boolean(inc.send_headsup_alerts) : Boolean(cur.send_headsup_alerts),
          send_status_alerts: inc.send_status_alerts !== undefined ? Boolean(inc.send_status_alerts) : Boolean(cur.send_status_alerts),
          send_eod_summary: inc.send_eod_summary !== undefined ? Boolean(inc.send_eod_summary) : Boolean(cur.send_eod_summary),
          default_audio_alert: inc.default_audio_alert !== undefined ? Boolean(inc.default_audio_alert) : Boolean(cur.default_audio_alert),
          live_5s_default: inc.live_5s_default !== undefined ? Boolean(inc.live_5s_default) : Boolean(cur.live_5s_default),
          show_user_pnl: inc.show_user_pnl !== undefined ? Boolean(inc.show_user_pnl) : (cur.show_user_pnl !== false),
          show_login_stats: inc.show_login_stats !== undefined ? Boolean(inc.show_login_stats) : (cur.show_login_stats !== false),
          referral_enabled: inc.referral_enabled !== undefined ? Boolean(inc.referral_enabled) : (cur.referral_enabled !== false),
          referral_bonus_days: Math.min(60, Math.max(1, Math.round(Number(inc.referral_bonus_days ?? cur.referral_bonus_days ?? 5)) || 5)),
          event_alert_text: inc.event_alert_text !== undefined ? String(inc.event_alert_text).trim().slice(0, 220) : String(cur.event_alert_text || ""),
          pat_expiry_date: inc.pat_expiry_date !== undefined ? (/^\d{4}-\d{2}-\d{2}$/.test(String(inc.pat_expiry_date).trim()) ? String(inc.pat_expiry_date).trim() : "") : String(cur.pat_expiry_date || ""),
          downtime_alert_enabled: inc.downtime_alert_enabled !== undefined ? Boolean(inc.downtime_alert_enabled) : (cur.downtime_alert_enabled !== false),
          special_trading_date: inc.special_trading_date !== undefined ? (/^\d{4}-\d{2}-\d{2}$/.test(String(inc.special_trading_date).trim()) ? String(inc.special_trading_date).trim() : "") : String(cur.special_trading_date || ""),
          special_trading_label: inc.special_trading_label !== undefined ? String(inc.special_trading_label).trim().slice(0, 60) : String(cur.special_trading_label || ""),
          data_source_pref: ["AUTO", "UPSTOX", "YAHOO"].includes(String(inc.data_source_pref).toUpperCase()) ? String(inc.data_source_pref).toUpperCase() : cur.data_source_pref,
          geo_mode: ["GPS_REQUIRED", "GPS_IP", "IP_ONLY"].includes(String(inc.geo_mode || "").toUpperCase()) ? String(inc.geo_mode).toUpperCase() : (cur.geo_mode || "GPS_REQUIRED"),
          notice_enabled: inc.notice_enabled !== undefined ? Boolean(inc.notice_enabled) : Boolean(cur.notice_enabled),
          notice_text: inc.notice_text !== undefined ? String(inc.notice_text).trim().slice(0, 260) : String(cur.notice_text || ""),
          notice_type: ["INFO", "WARN", "ALERT"].includes(String(inc.notice_type || cur.notice_type || "INFO").toUpperCase()) ? String(inc.notice_type || cur.notice_type || "INFO").toUpperCase() : "INFO",
          strategies: inc.strategies !== undefined ? sanitizeStrategies(inc.strategies) : sanitizeStrategies(cur.strategies),
          signup_enabled: inc.signup_enabled !== undefined ? Boolean(inc.signup_enabled) : (cur.signup_enabled !== false),
          upi_id: inc.upi_id !== undefined ? String(inc.upi_id).trim() : String(cur.upi_id || ""),
          upi_payee_name: inc.upi_payee_name !== undefined ? String(inc.upi_payee_name).trim() : String(cur.upi_payee_name || "MoneyFlow Analytics"),
          support_contact: inc.support_contact !== undefined ? String(inc.support_contact).trim() : String(cur.support_contact || ""),
          plans: inc.plans !== undefined ? sanitizePlans(inc.plans) : sanitizePlans(cur.plans),
          trial_enabled: inc.trial_enabled !== undefined ? Boolean(inc.trial_enabled) : (cur.trial_enabled !== false),
          trial_mode: String(inc.trial_mode || cur.trial_mode || "MANUAL").toUpperCase() === "AUTO" ? "AUTO" : "MANUAL",
          trial_days: Math.min(30, Math.max(1, Math.round(Number(inc.trial_days ?? cur.trial_days ?? 3)) || 3)),
          trial_market_access: normMarketAccess(inc.trial_market_access ?? cur.trial_market_access ?? "NSE"),
          trial_require_tg_otp: inc.trial_require_tg_otp !== undefined ? Boolean(inc.trial_require_tg_otp) : (cur.trial_require_tg_otp !== false),
          coupons: inc.coupons !== undefined ? sanitizeCoupons(inc.coupons, cur.coupons) : sanitizeCoupons(cur.coupons),
          ai_ml_enabled: inc.ai_ml_enabled !== undefined ? Boolean(inc.ai_ml_enabled) : Boolean(cur.ai_ml_enabled),
          ai_ml_mode: ["SHADOW", "STEALTH_FILTER"].includes(String(inc.ai_ml_mode || "").toUpperCase()) ? String(inc.ai_ml_mode).toUpperCase() : (cur.ai_ml_mode || "SHADOW"),
          ai_min_win_prob: clampInt(inc.ai_min_win_prob ?? cur.ai_min_win_prob, 20, 90, 55),
          ai_min_bucket_samples: clampInt(inc.ai_min_bucket_samples ?? cur.ai_min_bucket_samples, 5, 200, 25),
          ai_bayes_alpha: clamp(inc.ai_bayes_alpha ?? cur.ai_bayes_alpha, 1.0, 100.0, 15.0),
          meta_min_closed_trades: clampInt(inc.meta_min_closed_trades ?? cur.meta_min_closed_trades, 30, 1000, 200),
          meta_prob_threshold: clamp(inc.meta_prob_threshold ?? cur.meta_prob_threshold, 0.30, 0.90, 0.58),
          wf_max_trades: clampInt(inc.wf_max_trades ?? cur.wf_max_trades, 20, 2000, 400),
          wf_is_ratio: clamp(inc.wf_is_ratio ?? cur.wf_is_ratio, 0.50, 0.85, 0.70),
          ai_postmortem_enabled: inc.ai_postmortem_enabled !== undefined ? Boolean(inc.ai_postmortem_enabled) : Boolean(cur.ai_postmortem_enabled),
          ai_postmortem_lang: "EN"
        };
        const pr = await ghPut(CONFIG_FILE, JSON.stringify(nextCfg, null, 2), "Admin global v24.0 config update [skip ci]");
        if (pr.ok) { cachedCfg = { data: nextCfg, ts: Date.now() }; cachedPubStats = { data: null, ts: 0 }; const { data: rNow } = await loadSignupRequests(false); await appendAuditLog("SAVE_CONFIG", "Global", `Mode=${nextCfg.sentiment_mode} ADX>=${nextCfg.min_adx} RVOL>=${nextCfg.min_rvol} ApRV>=${nextCfg.apex_min_rvol} ApADX>=${nextCfg.apex_min_adx} BoB=${nextCfg.breakout_body_ratio_min} PDH=${nextCfg.pdh_pdl_min_r}R Cap=${nextCfg.max_per_sector_open} VIX=${nextCfg.vix_regime_enabled?"ON":"OFF"} Meta=${nextCfg.meta_min_closed_trades} WF=${nextCfg.wf_max_trades}`); return res.status(200).json({ ok: true, config: { ...nextCfg, coupons: enrichCouponsWithUsage(nextCfg.coupons, rNow) } }); }
        return res.status(500).json(pr);
      }

      if (b.action === "list_users") {
        if (!hasPerm(auth, "manage_users") && !hasPerm(auth, "approve_requests") && !hasPerm(auth, "view_revenue")) return deny("User management permission required.");
        const [{ data: users }, { data: actMap }] = await Promise.all([loadUsers(true), loadActivity(true)]);
        const todayIso = istTodayIso(), nowMs = Date.now();
        return res.status(200).json({
          ok: true,
          users: users.map(u => {
            const act = actMap[String(u.username).toLowerCase()] || null;
            const isOnline = Boolean(u.active_sid && act?.online && (nowMs - Number(act.last_seen_ts || 0)) < 6 * 60000);
            return {
              username: u.username, active: u.active !== false, expiry: u.expiry || "", expired: isUserExpired(u),
              market_access: normMarketAccess(u.market_access), phone: u.phone || "",
              full_name: u.full_name || "", address: u.address || "", pincode: u.pincode || "",
              last_loc: act?.last_loc || u.last_loc || "",
              last_lat: act?.last_lat ?? u.last_lat ?? null,
              last_lng: act?.last_lng ?? u.last_lng ?? null,
              last_geo_src: act?.last_geo_src || u.last_geo_src || "",
              last_geo_acc: act?.last_geo_acc ?? u.last_geo_acc ?? null,
              last_maps_url: act?.last_maps_url || u.last_maps_url || ((act?.last_lat ?? u.last_lat) != null && (act?.last_lng ?? u.last_lng) != null ? `https://www.google.com/maps?q=${act?.last_lat ?? u.last_lat},${act?.last_lng ?? u.last_lng}` : ""),
              is_trial: Boolean(u.is_trial),
              referral_code: u.referral_code || makeRefCode(u.username), referral_count: Number(u.referral_count || 0),
              has_active_session: Boolean(u.active_sid), is_online: isOnline,
              passkey_count: Array.isArray(u.passkeys) ? u.passkeys.length : 0,
              last_login_ist: u.last_login_ist || "", last_device: act?.device || u.last_device || "",
              last_seen_ist: act?.last_seen_ist || u.last_login_ist || "",
              last_session_min: Number(act?.last_session_min || 0),
              today_min: (act && act.today_iso === todayIso) ? Number(act.today_min || 0) : 0,
              note: u.note || "", created_at: u.created_at || ""
            };
          })
        });
      }

      if (b.action === "add_user") {
        if (!hasPerm(auth, "manage_users")) return deny("Manage Users permission required.");
        const uname = String(b.username || "").trim(), pw = String(b.password || "").trim(), expiry = String(b.expiry || "").trim();
        if (uname.length < 3) return res.status(400).json({ ok: false, error: "Username must be 3+ chars." });
        if (pw.length < 4) return res.status(400).json({ ok: false, error: "Password must be 4+ chars." });
        const ph = normPhone10(b.phone), ma = normMarketAccess(b.market_access);
        const fullName = String(b.full_name || "").trim().slice(0, 80);
        const address = String(b.address || "").trim().slice(0, 220);
        const pincode = normPin6(b.pincode);
        const { data: mgrsExist } = await loadManagers(false);
        if (mgrsExist.some(x => String(x.username).toLowerCase() === uname.toLowerCase())) return res.status(400).json({ ok: false, error: "Username is reserved by a Manager account." });
        const mut = await ghMutateJsonArray(USERS_FILE, list => {
          if (list.some(x => String(x.username).toLowerCase() === uname.toLowerCase())) return { abort: true, status: 400, error: "Username already exists." };
          list.push({ username: uname, password_hash: hashPassword(pw), active: true, expiry, market_access: ma, phone: ph, full_name: fullName, address, pincode, last_loc: "", last_lat: null, last_lng: null, last_geo_src: "", last_maps_url: "", is_trial: false, active_sid: "", last_login_ist: "", last_device: "", note: String(b.note || "").trim(), created_at: istNow().display });
          return { next: list };
        }, `Add user ${uname} [skip ci]`);
        if (mut.abort) return res.status(400).json({ ok: false, error: mut.error });
        if (mut.ok) {
          cachedUsers = { data: mut.data, sha: null, ts: Date.now() };
          await sendAdminTelegram(`👤 *New User Added by ${escMd(actActor)}*\nUser: \`${escMd(uname)}\` | 📱 \`${ph || "N/A"}\`\nAccess: *${ma}* | Expiry: \`${expiry || "Unlimited"}\``).catch(() => {});
          await appendAuditLog("ADD_USER", uname, `${ma} exp=${expiry || "Unlimited"}`, actActor);
        }
        return res.status(mut.ok ? 200 : 500).json(mut);
      }

      if (b.action === "update_user") {
        if (!hasPerm(auth, "manage_users")) return deny("Manage Users permission required.");
        const uname = String(b.username || "").trim();
        const mut = await ghMutateJsonArray(USERS_FILE, list => {
          const u = list.find(x => String(x.username).toLowerCase() === uname.toLowerCase());
          if (!u) return { abort: true, status: 404, error: "User not found." };
          if (typeof b.active === "boolean") { u.active = b.active; if (!b.active) u.active_sid = ""; }
          if (typeof b.expiry === "string") u.expiry = b.expiry.trim();
          if (typeof b.note === "string") u.note = b.note.trim();
          if (typeof b.phone === "string") u.phone = normPhone10(b.phone);
          if (typeof b.full_name === "string") u.full_name = b.full_name.trim().slice(0, 80);
          if (typeof b.address === "string") u.address = b.address.trim().slice(0, 220);
          if (typeof b.pincode === "string") u.pincode = normPin6(b.pincode);
          if (b.market_access !== undefined) u.market_access = normMarketAccess(b.market_access);
          if (b.new_password && String(b.new_password).trim().length >= 4) { u.password_hash = hashPassword(String(b.new_password).trim()); u.active_sid = ""; }
          return { next: list };
        }, `Update user ${uname} [skip ci]`);
        if (mut.abort) return res.status(404).json({ ok: false, error: mut.error });
        if (mut.ok) { cachedUsers = { data: mut.data, sha: null, ts: Date.now() }; const uDet = `active=${b.active ?? "-"} exp=${b.expiry ?? "-"} mkt=${b.market_access ?? "-"}${b.new_password ? " pw=RESET" : ""}`; await appendAuditLog("UPDATE_USER", uname, uDet, actActor); await notifyManagerAction(auth, "Updated User", uname, uDet); }
        return res.status(mut.ok ? 200 : 500).json(mut);
      }

      if (b.action === "delete_user") {
        if (!hasPerm(auth, "delete_users")) return deny("Delete Users permission required.");
        const uname = String(b.username || "").trim();
        const mut = await ghMutateJsonArray(USERS_FILE, list => ({ next: list.filter(x => String(x.username).toLowerCase() !== uname.toLowerCase()) }), `Delete ${uname} [skip ci]`);
        if (mut.ok) {
          cachedUsers = { data: mut.data, sha: null, ts: Date.now() };
          await ghMutateJsonObject(ACTIVITY_FILE, map => { delete map[uname.toLowerCase()]; return { next: map }; }, `Cleanup activity ${uname} [skip ci]`).catch(() => {});
          cachedActivity = { data: null, sha: null, ts: 0 };
          await appendAuditLog("DELETE_USER", uname, "Removed user & activity", actActor);
          await notifyManagerAction(auth, "Deleted User Permanently", uname, "User & activity removed");
        }
        return res.status(mut.ok ? 200 : 500).json(mut);
      }

      if (b.action === "ai_postmortem") {
        if (!isMaster) return deny("Master Admin permission required.");
        const cfg = await loadConfig(true);
        if (!cfg.ai_postmortem_enabled) return res.status(400).json({ ok: false, error: "SL Post-Mortem is OFF." });
        const days = Math.min(999, Math.max(1, Number(b.lookback_days || 7)));
        const scope = ["ALL","NSE","MCX"].includes(String(b.market_scope || "ALL").toUpperCase()) ? String(b.market_scope || "ALL").toUpperCase() : "ALL";
        const lang = "EN";
        const [rows, pBase] = await Promise.all([loadJournalCached(true), loadPortalBase(false)]);
        if (!rows.length) return res.status(200).json({ ok: true, report: "No trades in journal yet.", stats: null, market_scope: scope, engine: "None" });
        const stats = summarizeJournalForPostMortem(rows, days, scope);
        const aiRes = await runGeminiPostMortem(stats, pBase?.ai_brain || null, lang);
        const savedObj = { ok: true, generated_at_ist: istNow().display, engine: aiRes.engine, gemini_connected: Boolean(GEMINI_API_KEY), lookback_days: days, market_scope: scope, lang, stats, report: aiRes.report };
        cachedPm = { data: savedObj, ts: Date.now() };
        await ghPut(AI_PM_FILE, JSON.stringify(savedObj, null, 2), `Save ${scope} Post-Mortem [skip ci]`).catch(() => {});
        return res.status(200).json(savedObj);
      }

      if (b.action === "send_postmortem_telegram") {
        if (!isMaster) return deny("Master Admin permission required.");
        const rep = String(b.report || "").trim();
        if (!rep) return res.status(400).json({ ok: false, error: "No report." });
        const sent = await sendAdminTelegram(`🧠 *MoneyFlow SL Post-Mortem*\n${rep}`);
        return res.status(sent.ok ? 200 : 500).json(sent);
      }

      if (b.action === "get_scan_status") {
        if (!hasPerm(auth, "trigger_scan")) return deny("Trigger Scan permission required.");
        try {
          const r = await fetchWithTimeout(`https://api.github.com/repos/${GITHUB_REPO}/actions/workflows/auto_scan.yml/runs?per_page=5&t=${Date.now()}`, { headers: ghHdr() }, 9000);
          if (!r.ok) return res.status(200).json({ ok: false, runs: [] });
          const j = await r.json();
          return res.status(200).json({
            ok: true,
            runs: (j.workflow_runs || []).slice(0, 5).map(run => ({
              id: run.id, name: run.name || "Scanner", event: run.event || "",
              status: run.status || "", conclusion: run.conclusion || "",
              updated_ist: formatIsoToIstShort(run.updated_at), url: run.html_url || ""
            }))
          });
        } catch (e) { return res.status(200).json({ ok: false, runs: [] }); }
      }

      if (b.action === "clear_tv_signals") {
        if (!isMaster) return deny("Master Admin permission required.");
        const payload = { ver: Date.now(), signals: [] };
        const pr = await ghPut(TV_SIGNALS_FILE, JSON.stringify(payload, null, 2), "Clear webhook [skip ci]");
        if (pr.ok) cachedTv = { data: [], ver: payload.ver, ts: Date.now() };
        return res.status(pr.ok ? 200 : 500).json(pr);
      }

      if (b.action === "get_journal") {
        if (!hasPerm(auth, "view_journal")) return deny("View Trade Journal permission required.");
        const wantFresh = Boolean(b.force);
        if (!isMaster) {
          const [rows, cfg] = await Promise.all([loadJournalCached(wantFresh), loadConfig(false)]);
          const safeRows = rows.filter(r => !String(r.Alert_Note || "").includes("[STEALTH_BLOCK]")).map(r => sanitizeJournalRowForUser(r, cfg.strategies));
          return res.status(200).json({ ok: true, rows: safeRows, read_only: true });
        }
        const [rows, tok, cfg, lastPm, archGot] = await Promise.all([loadJournalCached(wantFresh), loadToken(false), loadConfig(false), loadLastPostMortem(false), ghGet("monthly_journals_archive.json", false).catch(() => ({ text: "" }))]);
        const archObj = safeJsonParse(archGot?.text, { months: {} });
        const monthsList = Object.keys(archObj?.months || {}).sort().reverse();
        return res.status(200).json({ ok: true, rows, months_archive: monthsList, monthly_archive_data: archObj?.months || {}, config: cfg, gemini_connected: Boolean(GEMINI_API_KEY), last_postmortem: lastPm || null, token_active: Boolean(tok.token), token_meta: { ...tok.meta, days_left: calcDaysLeft(tok.meta, tok.token) } });
      }

      if (b.action === "toggle_trade_tag") {
        if (!isMaster) return deny("Master Admin permission required.");
        const tag = b.trade_tag === "Taken" ? "Taken" : "Paper";
        const mut = await ghMutateText(JOURNAL_FILE, txt => {
          const rows = txt ? parseCsv(txt) : [];
          for (const r of rows) if (r.Signal_ID === b.signal_id) r.Trade_Tag = tag;
          return { next: toCsv(rows) };
        }, `Tag ${b.signal_id} [skip ci]`);
        if (mut.ok) cachedJournal = { rows: null, ts: 0 };
        return res.status(mut.ok ? 200 : 500).json(mut.ok ? { ok: true } : mut);
      }

      if (b.action === "clear_today_user_signals") {
        if (!isMaster) return deny("Only Master Admin can clear today's user-visible signals.");
        const todayIso = istTodayIso();
        const mos = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];
        const dObj = new Date(Date.now() + 5.5 * 3600000);
        const todayDisp = `${String(dObj.getUTCDate()).padStart(2, "0")}-${mos[dObj.getUTCMonth()]}-${dObj.getUTCFullYear()}`;
        let clearedJournal = 0;

        // 1. Clear today's live signals from portal_data.json
        const pMut = await ghMutateJsonObject(PORTAL_DATA_FILE, pObj => {
          if (!pObj || typeof pObj !== "object") return { abort: true };
          pObj.signals_5m = (Array.isArray(pObj.signals_5m) ? pObj.signals_5m : []).filter(s => String(s?.Date_IST || "") !== todayDisp);
          pObj.oi_signals = (Array.isArray(pObj.oi_signals) ? pObj.oi_signals : []).filter(s => String(s?.Date_IST || "") !== todayDisp);
          pObj.apex_pulse_signals = (Array.isArray(pObj.apex_pulse_signals) ? pObj.apex_pulse_signals : []).filter(s => String(s?.Date_IST || "") !== todayDisp);
          return { next: pObj };
        }, `Clear today live signals (${todayIso}) [skip ci]`).catch(() => ({ ok: false }));
        if (pMut?.ok) cachedPortalBase = { data: pMut.data, ts: Date.now() };

        // 2. Remove today's block from signals_archive_30d.json
        await ghMutateJsonObject(SIGNALS_ARCHIVE_FILE, aObj => {
          if (aObj && aObj.days && typeof aObj.days === "object") {
            delete aObj.days[todayIso];
          }
          return { next: aObj };
        }, `Clear today archive (${todayIso}) [skip ci]`).catch(() => {});
        cachedSigArch = { data: null, ts: 0 };

        // 3. Remove SENT: flag from today's rows in trade_journal.csv so users never see today's signals (Admin keeps history intact!)
        const jMut = await ghMutateText(JOURNAL_FILE, txt => {
          const rows = txt ? parseCsv(txt) : [];
          for (const r of rows) {
            if (String(r.Date_IST || "").trim() === todayDisp && String(r.Telegram_Sent || "").trim().toUpperCase().startsWith("SENT:")) {
              r.Telegram_Sent = "CLEARED_BY_ADMIN";
              clearedJournal++;
            }
          }
          return { next: toCsv(rows) };
        }, `Hide today user signals (${todayIso}) [skip ci]`).catch(() => ({ ok: false }));
        if (jMut?.ok) cachedJournal = { rows: null, ts: 0 };

        await appendAuditLog("CLEAR_TODAY_USER_SIGS", todayDisp, `Cleared live & hid ${clearedJournal} journal row(s) from users`, actActor);
        return res.status(200).json({ ok: true, date_disp: todayDisp, cleared_journal: clearedJournal, message: `Today's (${todayDisp}) user-visible signals cleared! Past days remain untouched.` });
      }

      if (b.action === "clear_journal") {
        if (!isMaster) return deny("Master Admin permission required.");
        const pr = await ghPut(JOURNAL_FILE, JOURNAL_COLUMNS.join(",") + "\n", "Clear journal [skip ci]");
        if (pr.ok) { cachedJournal = { rows: [], ts: Date.now() }; await appendAuditLog("CLEAR_JOURNAL", "trade_journal.csv", "Journal cleared"); }
        return res.status(pr.ok ? 200 : 500).json(pr);
      }

      if (b.action === "save_upstox") {
        if (!isMaster) return deny("Master Admin permission required.");
        const encSecret = ENCRYPTION_KEY || TG_TOKEN;
        if (!encSecret) return res.status(500).json({ ok: false, error: "ENCRYPTION_KEY or TELEGRAM_BOT_TOKEN missing in Vercel Env." });
        const nt = String(b.upstox_token || "").trim(), chk = await valUpstox(nt);
        if (!chk.ok) return res.status(400).json({ ok: false, error: chk.error });
        const now = istNow(), v = { enc: fernetEncrypt(nt, encSecret), updated_at_ist: now.display, updated_iso: now.iso, validity_days: 365 };
        const pr = await ghPut(TOKEN_VAULT_FILE, JSON.stringify(v, null, 2), "Update Upstox token [skip ci]");
        if (pr.ok) { cachedToken = { token: nt, meta: v, ts: Date.now() }; await appendAuditLog("UPDATE_TOKEN", "Upstox", "Updated 1-year vault"); return res.status(200).json({ ok: true, message: "Token saved!", token_meta: { ...v, days_left: calcDaysLeft(v, nt) ?? 365 } }); }
        return res.status(500).json(pr);
      }

      if (b.action === "send_telegram") {
        if (!hasPerm(auth, "send_telegram")) return deny("Send Telegram permission required.");
        const sigs = Array.isArray(b.signals) ? b.signals : [];
        if (!sigs.length) return res.status(400).json({ ok: false, error: "No signals." });
        const tfLbl = String(b.timeframe || "Active");
        const tabSlug = /swing|1d/i.test(tfLbl) ? "swing" : "active";
        const mktSlug = /mcx/i.test(tfLbl) ? "MCX" : "NSE";
        const lines = [`📤 *MoneyFlow Pro v${PORTAL_VERSION} Manual ${escMd(tfLbl)} Signal*`, `🕒 ${istNow().display}`, "━━━━━━━━━━━━━━━━━━━━"];
        for (const s of sigs) {
          lines.push(`${s.Side === "BUY" ? "🟢" : "🔴"} *${escMd(s.Symbol)}* — *${escMd(s.Side)}* @ \`${s.Entry_Price_5EMA || s.Signal_Price || s.LTP}\` | SL: \`${s.SL}\` | TP1: \`${s.TP1}\``);
        }
        lines.push("", "━━━━━━━━━━━━━━━━━━━━", `🌐 Live Terminal: ${PORTAL_URL}`);
        const deepUrl = sigs.length === 1 && sigs[0]?.Symbol
          ? `${PORTAL_URL}/?tab=${tabSlug}&mkt=${mktSlug}&sym=${encodeURIComponent(sigs[0].Symbol)}`
          : `${PORTAL_URL}/?tab=${tabSlug}&mkt=${mktSlug}`;
        const btnText = sigs.length === 1 && sigs[0]?.Symbol
          ? `🚀 View ${String(sigs[0].Symbol).slice(0, 18)} Live`
          : "🚀 Open MoneyFlow Pro Terminal";
        const sent = await sendTelegramChunks(lines.join("\n"), TG_CHAT, {
          disable_web_page_preview: true,
          reply_markup: { inline_keyboard: [[{ text: btnText, url: deepUrl }]] }
        });
        if (sent.ok && !isMaster) { await appendAuditLog("SEND_TG", tfLbl, `${sigs.length} signals`, actActor); await notifyManagerAction(auth, "Sent Manual Telegram Signals", tfLbl, `${sigs.length} signal(s) posted`); }
        return res.status(sent.ok ? 200 : 500).json(sent.ok ? { ok: true, count: sigs.length } : sent);
      }

      if (b.action === "trigger_scan") {
        if (!hasPerm(auth, "trigger_scan")) return deny("Trigger Scan permission required.");
        const ev = b.event_type === "scan_1h_nse" ? "scan_1h_nse" : "scan_5m";
        const forceRun = Boolean(b.force);
        const r = await fetchWithTimeout(`https://api.github.com/repos/${GITHUB_REPO}/dispatches`, {
          method: "POST", headers: ghHdr({ "Content-Type": "application/json" }),
          body: JSON.stringify({ event_type: ev, client_payload: { force: forceRun } })
        });
        if (r.ok || r.status === 204) { if (!isMaster) { await appendAuditLog("TRIGGER_SCAN", ev, forceRun ? "force" : "normal", actActor); await notifyManagerAction(auth, "Triggered Manual Scan", ev, forceRun ? "--force" : ""); } return res.status(200).json({ ok: true, message: `${ev}${forceRun ? " (--force)" : ""} triggered!` }); }
        return res.status(500).json({ ok: false, error: `HTTP ${r.status}` });
      }
      if (b.action === "trigger_apex_backtest") {
        if (!hasPerm(auth, "trigger_scan")) return deny("Trigger Scan permission required.");
        const btDate = String(b.backtest_date || "").trim();
        if (btDate && !/^\d{4}-\d{2}-\d{2}$/.test(btDate)) {
          return res.status(400).json({ ok: false, error: "Invalid date format. Use YYYY-MM-DD (e.g. 2026-12-30)." });
        }
        const sendPub = Boolean(b.send_public);
        const r = await fetchWithTimeout(`https://api.github.com/repos/${GITHUB_REPO}/dispatches`, {
          method: "POST", headers: ghHdr({ "Content-Type": "application/json" }),
          body: JSON.stringify({ event_type: "apex_backtest", client_payload: { backtest_date: btDate, send_public: sendPub } })
        });
        if (r.ok || r.status === 204) {
          const dLbl = btDate || "Prev Trading Day";
          await appendAuditLog("APEX_BACKTEST", dLbl, sendPub ? "Admin + Public TG" : "Private Admin TG", actActor);
          if (!isMaster) await notifyManagerAction(auth, "Triggered Apex Backtest", dLbl, sendPub ? "Public+Admin TG" : "Admin TG");
          return res.status(200).json({ ok: true, message: `📊 Apex Pulse Backtest (${dLbl}) started! Report + CSV will arrive on Telegram in ~25–40s.` });
        }
        return res.status(500).json({ ok: false, error: `GitHub Dispatch HTTP ${r.status}` });
      }
      if (b.action === "list_audit_log") {
        if (!isMaster) return deny("Master Admin permission required.");
        const got = await ghGet(AUDIT_LOG_FILE, true);
        const logs = safeJsonParse(got.text, []);
        return res.status(200).json({ ok: true, logs: Array.isArray(logs) ? logs : [] });
      }

      if (b.action === "list_support_tickets") {
        if (!hasPerm(auth, "support_inbox")) return deny("Support Inbox permission required.");
        const got = await ghGet(SUPPORT_FILE, true);
        const tickets = safeJsonParse(got.text, []);
        return res.status(200).json({ ok: true, tickets: Array.isArray(tickets) ? tickets : [] });
      }

      if (b.action === "resolve_support_ticket") {
        if (!hasPerm(auth, "support_inbox")) return deny("Support Inbox permission required.");
        const tid = String(b.ticket_id || "").trim();
        const del = Boolean(b.delete);
        if (del && !isMaster) return deny("Only Master Admin can delete support tickets.");
        const mut = await ghMutateJsonArray(SUPPORT_FILE, list => {
          if (del) return { next: list.filter(x => x.id !== tid) };
          const item = list.find(x => x.id === tid);
          if (!item) return { abort: true, status: 404, error: "Ticket not found." };
          item.status = item.status === "RESOLVED" ? "OPEN" : "RESOLVED";
          item.resolved_at = item.status === "RESOLVED" ? istNow().short : "";
          return { next: list };
        }, `Support ${del ? "delete" : "resolve"} ${tid} [skip ci]`);
        if (mut.abort) return res.status(404).json({ ok: false, error: mut.error });
        if (mut.ok) { await appendAuditLog(del ? "DELETE_TICKET" : "RESOLVE_TICKET", tid, "", actActor); await notifyManagerAction(auth, del ? "Deleted Support Ticket" : "Updated Support Ticket", tid, "Toggled Resolved/Open"); }
        return res.status(mut.ok ? 200 : 500).json(mut);
      }

      if (b.action === "list_sector_map") {
        if (!isMaster) return deny("Master Admin permission required.");
        const [gotDyn, pBase] = await Promise.all([ghGet(SECTOR_MAP_DYNAMIC_FILE, true), loadPortalBase(false)]);
        const dyn = safeJsonParse(gotDyn.text, {});
        const symbols = (dyn && typeof dyn.symbols === "object" && !Array.isArray(dyn.symbols)) ? dyn.symbols : {};
        const stockSectors = {};
        for (const sf of (pBase?.stock_flows || [])) {
          if (sf && sf.Symbol) stockSectors[String(sf.Symbol).toUpperCase()] = sf.Sector || "Others";
        }
        return res.status(200).json({
          ok: true,
          valid_sectors: VALID_SECTORS,
          updated_at_ist: dyn?.updated_at_ist || "",
          symbols,
          unmapped_others: Array.isArray(pBase?.unmapped_others) ? pBase.unmapped_others : [],
          stock_sectors: stockSectors
        });
      }

      if (b.action === "save_sector_override") {
        if (!isMaster) return deny("Master Admin permission required.");
        const sym = String(b.symbol || "").trim().toUpperCase().replace(/[^A-Z0-9&-]/g, "").slice(0, 24);
        const remove = Boolean(b.remove);
        const sector = String(b.sector || "").trim();
        if (!sym) return res.status(400).json({ ok: false, error: "Valid symbol is required." });
        if (!remove && !VALID_SECTORS.includes(sector)) return res.status(400).json({ ok: false, error: "Select a valid sector from the 17 portal sectors." });

        const pBase = await loadPortalBase(false).catch(() => null);
        const ikey = String((pBase?.instrument_keys || {})[sym] || "");
        const isin = (ikey.includes("|") && ikey.split("|")[1].startsWith("INE")) ? ikey.split("|")[1].trim().toUpperCase() : "";
        const nowStr = istNow().short;

        const mut = await ghMutateJsonObject(SECTOR_MAP_DYNAMIC_FILE, obj => {
          const symbols = (obj.symbols && typeof obj.symbols === "object" && !Array.isArray(obj.symbols)) ? { ...obj.symbols } : {};
          const isinMap = (obj.isin_map && typeof obj.isin_map === "object" && !Array.isArray(obj.isin_map)) ? { ...obj.isin_map } : {};
          if (remove) {
            delete symbols[sym];
          } else {
            const prev = symbols[sym] || {};
            const finalIsin = isin || prev.isin || "";
            symbols[sym] = {
              sector,
              source: "ADMIN",
              locked: b.locked !== false,
              isin: finalIsin,
              company_name: prev.company_name || "",
              updated_at_ist: nowStr
            };
            if (finalIsin) isinMap[finalIsin] = sector;
          }
          return { next: { version: PORTAL_VERSION, updated_at_ist: nowStr, symbols, isin_map: isinMap } };
        }, `Sector ${remove ? "unlock" : "map"} ${sym} [skip ci]`);
        if (!mut.ok) return res.status(500).json(mut);

        // Immediately reflect change in portal_data.json so Admin & Users see updated mapping without waiting 5 mins
        if (!remove) {
          const pMut = await ghMutateJsonObject(PORTAL_DATA_FILE, pObj => {
            if (!pObj || !pObj.ready) return { abort: true };
            if (Array.isArray(pObj.unmapped_others)) {
              pObj.unmapped_others = pObj.unmapped_others.filter(x => String(x).toUpperCase() !== sym);
            }
            if (Array.isArray(pObj.stock_flows)) {
              for (const sf of pObj.stock_flows) {
                if (sf && String(sf.Symbol || "").toUpperCase() === sym) sf.Sector = sector;
              }
            }
            pObj.dynamic_sector_map = mut.data?.symbols || {};
            return { next: pObj };
          }, `Sync sector ${sym} -> ${sector} [skip ci]`).catch(() => ({ ok: false }));
          if (pMut?.ok) cachedPortalBase = { data: pMut.data, ts: Date.now() };
        }

        await appendAuditLog(remove ? "SECTOR_UNLOCK" : "SECTOR_OVERRIDE", sym, remove ? "Removed override (Auto-detect enabled)" : `Locked -> ${sector}`, actActor);
        return res.status(200).json({
          ok: true,
          symbol: sym,
          sector: remove ? "" : sector,
          symbols: mut.data?.symbols || {},
          message: remove ? `🔓 Removed override for ${sym}. Scanner will auto-detect on next scan.` : `✅ Locked ${sym} → ${sector}!`
        });
      }

      if (b.action === "backup_now") {
        if (!isMaster) return deny("Master Admin permission required.");
        const [uGot, mGot, cGot, jGot, rGot, aGot, sGot, dGot, arGot, shGot, mmGot, wfGot] = await Promise.all([
          ghGet(USERS_FILE, true), ghGet(MANAGERS_FILE, true), ghGet(CONFIG_FILE, true), ghGet(JOURNAL_FILE, true),
          ghGet(SIGNUP_REQ_FILE, true), ghGet(AUDIT_LOG_FILE, true), ghGet(SUPPORT_FILE, true), ghGet(SECTOR_MAP_DYNAMIC_FILE, true),
          ghGet(SIGNALS_ARCHIVE_FILE, true), ghGet(SENTIMENT_HIST_FILE, true),
          ghGet(META_MODEL_FILE, true), ghGet(WALK_FORWARD_FILE, true)
        ]);
        const bundle = {
          exported_at_ist: istNow().display,
          version: "24.19",
          portal_users: safeJsonParse(uGot.text, []),
          portal_managers: safeJsonParse(mGot.text, []),
          portal_config: safeJsonParse(cGot.text, {}),
          signup_requests: safeJsonParse(rGot.text, []),
          audit_log: safeJsonParse(aGot.text, []),
          support_tickets: safeJsonParse(sGot.text, []),
          sector_map_dynamic: safeJsonParse(dGot.text, {}),
          signals_archive_30d: safeJsonParse(arGot.text, {}),
          sentiment_history: safeJsonParse(shGot.text, {}),
          meta_model: safeJsonParse(mmGot.text, {}),
          walk_forward_last: safeJsonParse(wfGot.text, {}),
          trade_journal_csv: jGot.text || ""
        };
        const fname = `MoneyFlowPro_Backup_${istTodayIso()}.json`;
        const sent = await sendAdminDocument(
          JSON.stringify(bundle, null, 2),
          fname,
          `💾 MoneyFlow Pro v24.19 Manual Full Backup (${istNow().display})\nUsers: ${bundle.portal_users.length} • Reqs: ${bundle.signup_requests.length}`
        );
        if (sent.ok) await appendAuditLog("MANUAL_BACKUP", fname, "Sent to Private Admin TG");
        return res.status(sent.ok ? 200 : 500).json(sent.ok ? { ok: true, message: `✅ Backup ${fname} sent to Private Admin Telegram!` } : sent);
      }

      return res.status(400).json({ ok: false, error: "Unknown action." });
    }

    // ==================== GET HANDLER ====================
    if (req.method === "GET") {
      const act = req.query.action || "data";

      if (act === "public_plans") {
        const [cfg, { data: reqs }] = await Promise.all([loadConfig(false), loadSignupRequests(false)]);
        const hasActiveCoupons = sanitizeCoupons(cfg.coupons).some(c => c.active !== false && (!c.expiry || istTodayIso() <= c.expiry) && !getCouponUsageStats(c, reqs).isFull);
        const verifiedStats = await computePublicVerifiedStats(cfg);
        return res.status(200).json({
          ok: true, signup_enabled: cfg.signup_enabled !== false,
          upi_id: cfg.upi_id || "", upi_payee_name: cfg.upi_payee_name || "MoneyFlow Analytics",
          support_contact: cfg.support_contact || "",
          plans: sanitizePlans(cfg.plans).filter(p => p.active !== false),
          trial_enabled: cfg.trial_enabled !== false,
          trial_mode: cfg.trial_mode || "MANUAL",
          trial_days: cfg.trial_days || 3,
          trial_market_access: cfg.trial_market_access || "NSE",
          trial_require_tg_otp: Boolean(cfg.trial_require_tg_otp),
          referral_enabled: cfg.referral_enabled !== false,
          referral_bonus_days: cfg.referral_bonus_days || 5,
          tg_bot_username: TG_BOT_USERNAME,
          has_active_coupons: hasActiveCoupons,
          geo_mode: cfg.geo_mode || "GPS_REQUIRED",
          verified_stats: verifiedStats
        });
      }

      const auth = await authenticateRequest(req);
      if (!auth.ok) return res.status(401).json({ ok: false, error: auth.error });

      if (act === "data") {
        const isAdmin = auth.role === "admin", mAccess = isAdmin ? "BOTH" : normMarketAccess(auth.market_access);
        const wantFresh = req.query.force === "1";
        const [data, cfg, tok, tv, lastPm, reqState] = await Promise.all([
          loadPortalBase(wantFresh), loadConfig(wantFresh), loadToken(), loadTvSignals(wantFresh),
          isAdmin ? loadLastPostMortem(false) : Promise.resolve(null),
          isAdmin ? loadSignupRequests(wantFresh) : Promise.resolve({ data: [] })
        ]);
        const safeCfg = isAdmin ? { ...cfg, coupons: enrichCouponsWithUsage(cfg.coupons, reqState?.data || []) } : stripAiFromConfig(cfg);
        const activeDateIso = data?.date_iso || istTodayIso();
        const tvScopedDate = (tv.data || []).filter(s => !s.date_iso || s.date_iso === istTodayIso() || s.date_iso === activeDateIso);
        const safeTv = isAdmin ? tvScopedDate : filterSignalsByAccess(tvScopedDate, mAccess).map(s => stripAiFromSignal(s, cfg.strategies));

        if (!data) {
          return res.status(200).json({
            ready: false, portal_version: PORTAL_VERSION, holiday_info: getTodayHolidayInfo(cfg), config: safeCfg, tv_signals: safeTv, tv_ver: tv.ver,
            role: auth.role, username: auth.username, expiry: auth.expiry || "", market_access: mAccess, permissions: auth.role === "manager" ? auth.permissions : undefined,
            tg_bot_username: isAdmin ? TG_BOT_USERNAME : undefined,
            admin_tg_separate: isAdmin ? Boolean(ADMIN_TG_CHAT && ADMIN_TG_CHAT !== TG_CHAT) : undefined,
            admin_tg_configured: isAdmin ? Boolean(ADMIN_TG_CHAT) : undefined,
            webhook_secret_set: isAdmin ? Boolean(WEBHOOK_SECRET) : undefined
          });
        }

        const tMeta = tok.meta?.updated_at_ist ? tok.meta : (data.token_status || {});
        const mergedOc = (cachedLiveOi.data && cachedLiveOi.date_iso === istTodayIso() && (Date.now() - cachedLiveOi.ts) < 90000) ? cachedLiveOi.data : data.option_chain_bias;
        const payload = {
          ...data,
          option_chain_bias: mergedOc,
          signals_5m: Array.isArray(data.signals_5m) ? data.signals_5m.filter(s => passesGlobalQualityFilters(s, cfg)) : [],
          signals_1h: Array.isArray(data.signals_1h) ? data.signals_1h.filter(s => passesGlobalQualityFilters(s, cfg)) : [],
          apex_pulse_signals: Array.isArray(data.apex_pulse_signals) ? data.apex_pulse_signals : [],
          apex_pulse_meta: data.apex_pulse_meta && typeof data.apex_pulse_meta === "object" ? data.apex_pulse_meta : null,
          oi_signals: Array.isArray(data.oi_signals) ? data.oi_signals : []
        };
        if (!isAdmin) {
          delete payload.ai_brain; delete payload.ai_summary; delete payload.vix_regime; delete payload.unmapped_others; delete payload.dynamic_sector_map; delete payload.token_status; delete payload.health;
          payload.signals_5m = filterAndSanitizeSignalsForUser(payload.signals_5m, cfg, mAccess);
          payload.signals_1h = filterAndSanitizeSignalsForUser(payload.signals_1h, cfg, mAccess);
          payload.option_chain_bias = filterOcByAccess(payload.option_chain_bias, mAccess);
          if (mAccess === "NSE") {
            payload.mcx_ticker_symbols = []; payload.mcx_history = {};
            payload.apex_pulse_signals = payload.apex_pulse_signals.map(s => stripAiFromSignal(s, null));
            payload.oi_signals = payload.oi_signals.map(s => stripAiFromSignal(s, null));
          } else if (mAccess === "MCX") {
            payload.sectors = []; payload.stock_flows = []; payload.top_bullish_sectors = [];
            payload.top_bearish_sectors = []; payload.top_rvol_movers = []; payload.moneyflow_history = [];
            payload.apex_pulse_signals = []; payload.apex_pulse_meta = null; payload.oi_signals = [];
          } else {
            payload.apex_pulse_signals = payload.apex_pulse_signals.map(s => stripAiFromSignal(s, null));
            payload.oi_signals = payload.oi_signals.map(s => stripAiFromSignal(s, null));
          }
        }
        maybeTriggerDowntimeAlert(data, cfg);
        return res.status(200).json({
          ready: true, ...payload, portal_version: PORTAL_VERSION, holiday_info: getTodayHolidayInfo(cfg), data_ver: getPortalDataVer(payload), config: safeCfg, tv_signals: safeTv, tv_ver: tv.ver,
          role: auth.role, username: auth.username, expiry: auth.expiry || "", market_access: mAccess, permissions: auth.role === "manager" ? auth.permissions : undefined,
          referral_code: auth.referral_code || "", referral_count: auth.referral_count || 0, referral_bonus_days: auth.referral_bonus_days || 0,
          gemini_connected: isAdmin ? Boolean(GEMINI_API_KEY) : undefined,
          tg_bot_username: isAdmin ? TG_BOT_USERNAME : undefined,
          admin_tg_separate: isAdmin ? Boolean(ADMIN_TG_CHAT && ADMIN_TG_CHAT !== TG_CHAT) : undefined,
          admin_tg_configured: isAdmin ? Boolean(ADMIN_TG_CHAT) : undefined,
          webhook_secret_set: isAdmin ? Boolean(WEBHOOK_SECRET) : undefined,
          last_postmortem: isAdmin ? lastPm : undefined,
          token_status: isAdmin ? { active: Boolean(tok.token), updated_at_ist: tMeta.updated_at_ist || "", updated_iso: tMeta.updated_iso || "", validity_days: Number(tMeta.validity_days || 365), days_left: calcDaysLeft(tMeta, tok.token) } : undefined
        });
      }

      if (act === "signal_history") {
        const isAdmin = auth.role === "admin";
        const mAccess = isAdmin ? "BOTH" : normMarketAccess(auth.market_access);
        const reqMkt = String(req.query.market || "ALL").toUpperCase();
        const reqTf  = String(req.query.tf || "ALL").toUpperCase();
        const days   = Math.min(999, Math.max(1, Number(req.query.days || 30)));
        const [allRows, cfg] = await Promise.all([loadJournalCached(req.query.force === "1"), loadConfig(false)]);

        const todayMs = Date.parse(istTodayIso() + "T00:00:00Z");
        const cutoff = todayMs - Math.max(0, days - 1) * 86400000;
        const stealthOn = !isAdmin && Boolean(cfg.ai_ml_enabled) && String(cfg.ai_ml_mode || "").toUpperCase() === "STEALTH_FILTER";

        let rows = allRows.filter(r => {
          const isMcx = isMcxItem(r);
          if (mAccess === "NSE" && isMcx) return false;
          if (mAccess === "MCX" && !isMcx) return false;
          if (reqMkt === "NSE" && isMcx) return false;
          if (reqMkt === "MCX" && !isMcx) return false;
          if (reqTf !== "ALL" && String(r.Timeframe || "").toUpperCase() !== reqTf) return false;
          if (stealthOn && String(r.Alert_Note || "").includes("[STEALTH_BLOCK]")) return false;
          if (!isAdmin && !String(r.Telegram_Sent || "").trim().toUpperCase().startsWith("SENT:")) return false;
          if (days < 999) {
            const ms = parseDispDateMs(r.Date_IST);
            if (ms != null && ms < cutoff) return false;
          }
          return true;
        });

        const total = rows.length;
        rows = rows.slice(0, isAdmin ? 2500 : 1200).map(r => sanitizeJournalRowForUser(r, isAdmin ? null : cfg.strategies));
        return res.status(200).json({ ok: true, total, rows });
      }

      if (act === "sentiment_history") {
        const isAdmin = auth.role === "admin";
        const mAccess = isAdmin ? "BOTH" : normMarketAccess(auth.market_access);
        if (mAccess === "MCX") return res.status(403).json({ ok: false, error: "NSE access required for Sentiment Replay." });
        const hist = await loadSentimentHistory(req.query.force === "1");
        const daysObj = (hist && hist.days && typeof hist.days === "object") ? hist.days : {};
        const dates = Object.keys(daysObj).filter(d => Array.isArray(daysObj[d]) && daysObj[d].length > 0).sort().slice(-30);
        const tf = String(req.query.tf || "5M").trim().toUpperCase();
        if (tf === "1D") {
          const daily = dates.map(d => {
            const arr = daysObj[d];
            const lastSnap = arr[arr.length - 1];
            return { d, t: lastSnap.t || "15:30", i: lastSnap.i || {}, s: lastSnap.s || {}, snaps: arr.length };
          });
          return res.status(200).json({ ok: true, tf: "1D", dates, daily, max_days: 30, updated_at_ist: hist.updated_at_ist || "" });
        }
        const reqDate = String(req.query.date || "").trim();
        const targetDate = (reqDate && daysObj[reqDate]) ? reqDate : (dates[dates.length - 1] || istTodayIso());
        const snapshots = Array.isArray(daysObj[targetDate]) ? daysObj[targetDate] : [];
        return res.status(200).json({ ok: true, tf, date: targetDate, dates, snapshots, max_days: 30, updated_at_ist: hist.updated_at_ist || "" });
      }

      if (act === "tab_history") {
        const isAdmin = auth.role === "admin";
        const mAccess = isAdmin ? "BOTH" : normMarketAccess(auth.market_access);
        const tab = String(req.query.tab || "active").trim().toLowerCase();
        if (!["active", "apex", "swing"].includes(tab)) {
          return res.status(400).json({ ok: false, error: "Invalid tab parameter." });
        }
        if (tab === "apex" && mAccess === "MCX") {
          return res.status(403).json({ ok: false, error: "NSE access required for Apex Pulse history." });
        }
        let reqMkt = String(req.query.market || (tab === "apex" ? "NSE" : "ALL")).trim().toUpperCase();
        if (tab === "apex") reqMkt = "NSE";
        if (mAccess === "NSE") reqMkt = "NSE";
        else if (mAccess === "MCX") reqMkt = "MCX";
        const reqDate = String(req.query.date || "DATES").trim();
        const days = Math.min(30, Math.max(1, Number(req.query.days || 30)));
        const force = req.query.force === "1";

        const [arch, allJournal, cfg] = await Promise.all([
          loadSignalsArchive(force),
          tab === "apex" ? Promise.resolve([]) : loadJournalCached(force),
          loadConfig(false)
        ]);

        const todayIso = istTodayIso();
        const todayMs = Date.parse(todayIso + "T00:00:00Z");
        const cutoffMs = todayMs - (days - 1) * 86400000;
        const stealthOn = !isAdmin && Boolean(cfg.ai_ml_enabled) && String(cfg.ai_ml_mode || "").toUpperCase() === "STEALTH_FILTER";

        const byDate = new Map();
        const archDays = (arch && arch.days && typeof arch.days === "object") ? arch.days : {};

        for (const [isoKey, dObj] of Object.entries(archDays)) {
          if (!dObj || typeof dObj !== "object") continue;
          const dm = normTabDateMeta(isoKey);
          if (!dm || dm.ms < cutoffMs) continue;
          let rawRows = [];
          if (tab === "active") {
            if (reqMkt === "NSE") rawRows = Array.isArray(dObj.active_nse) ? dObj.active_nse : [];
            else if (reqMkt === "MCX") rawRows = Array.isArray(dObj.active_mcx) ? dObj.active_mcx : [];
            else rawRows = [...(Array.isArray(dObj.active_nse) ? dObj.active_nse : []), ...(Array.isArray(dObj.active_mcx) ? dObj.active_mcx : [])];
          } else if (tab === "apex") {
            rawRows = Array.isArray(dObj.apex_pulse) ? dObj.apex_pulse : [];
          } else if (tab === "swing") {
            if (reqMkt === "NSE") rawRows = Array.isArray(dObj.swing_nse) ? dObj.swing_nse : [];
            else if (reqMkt === "MCX") rawRows = Array.isArray(dObj.swing_mcx) ? dObj.swing_mcx : [];
            else rawRows = [...(Array.isArray(dObj.swing_nse) ? dObj.swing_nse : []), ...(Array.isArray(dObj.swing_mcx) ? dObj.swing_mcx : [])];
          }
          if (!rawRows.length) continue;

          let cleanRows;
          if (tab === "apex") {
            cleanRows = isAdmin ? rawRows.slice() : rawRows.map(s => stripAiFromSignal(s, null));
          } else if (isAdmin) {
            cleanRows = filterSignalsByAccess(rawRows, reqMkt === "ALL" ? "BOTH" : reqMkt);
          } else {
            cleanRows = filterAndSanitizeSignalsForUser(rawRows, cfg, mAccess);
            if (reqMkt !== "ALL") cleanRows = filterSignalsByAccess(cleanRows, reqMkt);
          }
          cleanRows = cleanRows.map(r => ({ ...r, Date_IST: r.Date_IST || dm.disp, _histSrc: "archive" }));
          if (cleanRows.length) {
            byDate.set(dm.iso, { iso: dm.iso, disp: dObj.date_disp || dm.disp, ms: dm.ms, rows: cleanRows, src: "archive" });
          }
        }

        // Fallback from trade_journal.csv for older dates missing from signals_archive_30d.json
        if (tab !== "apex" && Array.isArray(allJournal) && allJournal.length) {
          const wantTf = tab === "swing" ? "1D" : "5M";
          const jBuckets = new Map();
          for (const r of allJournal) {
            const tfU = String(r.Timeframe || "").toUpperCase();
            if (tfU !== wantTf) continue;
            const dm = normTabDateMeta(r.Date_IST);
            if (!dm || dm.ms < cutoffMs) continue;
            if (byDate.has(dm.iso)) continue;
            const isMcx = isMcxItem(r);
            if (mAccess === "NSE" && isMcx) continue;
            if (mAccess === "MCX" && !isMcx) continue;
            if (reqMkt === "NSE" && isMcx) continue;
            if (reqMkt === "MCX" && !isMcx) continue;
            if (stealthOn && String(r.Alert_Note || "").includes("[STEALTH_BLOCK]")) continue;
            if (!isAdmin && !String(r.Telegram_Sent || "").trim().toUpperCase().startsWith("SENT:")) continue;
            const rowOut = isAdmin ? { ...r, _histSrc: "journal" } : { ...sanitizeJournalRowForUser(r, cfg.strategies), _histSrc: "journal" };
            if (!jBuckets.has(dm.iso)) jBuckets.set(dm.iso, { iso: dm.iso, disp: dm.disp, ms: dm.ms, rows: [], src: "journal" });
            jBuckets.get(dm.iso).rows.push(rowOut);
          }
          for (const [k, v] of jBuckets.entries()) {
            if (v.rows.length) byDate.set(k, v);
          }
        }

        const datesList = Array.from(byDate.values())
          .sort((a, b) => b.ms - a.ms)
          .slice(0, 30);
        const dates = datesList.map(d => ({ iso: d.iso, disp: d.disp, count: d.rows.length, src: d.src }));

        let outRows = [];
        let dateOut = reqDate;
        if (reqDate === "DATES") {
          outRows = [];
        } else if (reqDate === "ALL") {
          const seenIds = new Set();
          for (const d of datesList) {
            for (const r of d.rows) {
              const sid = String(r.Signal_ID || "").trim() || `${d.iso}|${r.Symbol || ""}|${r.Side || ""}|${r.Candle_Time_IST || r.Candle_IST || ""}`;
              if (seenIds.has(sid)) continue;
              seenIds.add(sid);
              outRows.push(r);
            }
          }
          outRows = outRows.slice(0, isAdmin ? 2500 : 1500);
        } else {
          const dmReq = normTabDateMeta(reqDate);
          const targetIso = dmReq ? dmReq.iso : reqDate;
          dateOut = targetIso;
          const hit = byDate.get(targetIso);
          outRows = hit ? hit.rows.slice(0, isAdmin ? 1000 : 600) : [];
        }

        return res.status(200).json({
          ok: true, tab, market: reqMkt, date: dateOut, max_days: 30,
          dates, total: outRows.length, rows: outRows,
          updated_at_ist: arch.updated_at_ist || ""
        });
      }

      if (act === "live_oi") {
        const [cfg, tokState] = await Promise.all([loadConfig(false), loadToken()]);
        const fastSymsRaw = String(req.query.syms || "").trim();
        const reqMkt = String(req.query.market || "ALL").trim().toUpperCase();
        const result = await fetchLiveOptionChains1m(cfg.data_source_pref === "YAHOO" ? null : tokState.token, req.query.force === "1", String(req.query.sym || "").trim(), fastSymsRaw, reqMkt);
        if (result.ok && auth.role !== "admin") result.option_chain_bias = filterOcByAccess(result.option_chain_bias, auth.market_access);
        return res.status(result.ok ? 200 : 500).json(result);
      }

      if (act === "quotes") {
        const rawMap = String(req.query.map || "");
        const pairs = rawMap.split(",").filter(Boolean).map(p => { const [sym, key = ""] = p.split("::"); return { sym, key }; });
        const [cfg, tokState, tv, pBase] = await Promise.all([loadConfig(false), loadToken(), loadTvSignals(false), loadPortalBase(false).catch(() => null)]);
        const qKey = `${cfg.data_source_pref || "AUTO"}|${rawMap}`;
        if (cachedQuotesResp.key === qKey && cachedQuotesResp.data && (Date.now() - cachedQuotesResp.ts) < 4000) {
          return res.status(200).json({
            ...cachedQuotesResp.data,
            config_version: cfg.config_version || 1, tv_ver: tv.ver || 0,
            data_ver: getPortalDataVer(pBase), portal_version: PORTAL_VERSION
          });
        }
        const ikMap = pBase?.instrument_keys || {};
        for (const p of pairs) {
          if (!p.key) {
            const al = resolveSymAlias(p.sym);
            p.key = ikMap[p.sym] || ikMap[al] || FALLBACK_INDEX_KEYS[p.sym] || FALLBACK_INDEX_KEYS[al] || "";
          }
        }
        const q = {}; let src = "Yahoo Finance";
        if (cfg.data_source_pref !== "YAHOO" && tokState.token) {
          const uq = await upQuotesFull(pairs.filter(x => x.key).map(x => x.key), tokState.token);
          if (Object.keys(uq).length) src = "Upstox API V3";
          for (const p of pairs) if (p.key && uq[p.key]) q[p.sym] = { ltp: uq[p.key].ltp, prev_close: uq[p.key].prev_close ?? null, net_change: uq[p.key].net_change ?? null, chg_pct: uq[p.key].chg_pct, vol: uq[p.key].vol };
        }
        const miss = pairs.filter(x => !q[x.sym]).map(x => x.sym);
        if (miss.length && cfg.data_source_pref !== "UPSTOX") Object.assign(q, await yfQuotes(miss));
        const qPay = { quotes: q, source: src, tick_ist: istNow().display };
        cachedQuotesResp = { key: qKey, data: qPay, ts: Date.now() };
        return res.status(200).json({
          ...qPay,
          config_version: cfg.config_version || 1, tv_ver: tv.ver || 0,
          data_ver: getPortalDataVer(pBase), portal_version: PORTAL_VERSION
        });
      }
      return res.status(400).json({ error: "Bad GET action" });
    }
    return res.status(405).json({ error: "Method not allowed" });
  } catch (e) {
    return res.status(500).json({ ok: false, error: e.message });
  }
};
