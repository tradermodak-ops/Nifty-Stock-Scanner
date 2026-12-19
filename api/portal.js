// MoneyFlow Portal v21.0 — Vercel Serverless API
// Upgrades in v21.0:
//   - Auto-Kick Single Device Login for Users (Admin PIN Exempt) + Device/Last-Login Tracking
//   - Admin 1-Click Reset Session / Force Logout Action
//   - Admin-Configurable Subscription Plans (Name, Market Access, Days, Price) & UPI ID Settings
//   - Public Self-Signup & Renewal Flow (Dynamic UPI QR + Duplicate UTR Check + Telegram Alert)
//   - Admin 1-Click Approve / Reject Requests (Auto-Creates User or Extends Expiry Date)
//   - Preserves all v20.0 features: Market Hub Permissions, Stealth AI, 4096-token Gemini,
//     NSE/MCX SL Post-Mortem, Dynamic TP1/Early BE, 1m Live OI, Live Scan Status & Webhook
// Created by R.Modak, Chandrakona Town

const crypto = require("crypto");

const TG_TOKEN       = (process.env.TELEGRAM_BOT_TOKEN || "").trim();
const TG_CHAT        = (process.env.TELEGRAM_CHAT_ID || "").trim();
const ADMIN_PIN      = (process.env.ADMIN_PIN || "9990").trim();
const WEBHOOK_SECRET = (process.env.WEBHOOK_SECRET || ADMIN_PIN).trim();
const GITHUB_TOKEN   = (process.env.GITHUB_TOKEN || "").trim();
const GITHUB_REPO    = (process.env.GITHUB_REPO || "tradermodak-ops/Nifty-Stock-Scanner").trim();
const SESSION_SECRET = (process.env.SESSION_SECRET || `${ADMIN_PIN}|${TG_TOKEN}|mf_v16_secret`).trim();
const GEMINI_API_KEY = (process.env.GEMINI_API_KEY || "").trim();

const JOURNAL_FILE     = "trade_journal.csv";
const PORTAL_DATA_FILE = "portal_data.json";
const TOKEN_VAULT_FILE = "upstox_token.enc";
const CONFIG_FILE      = "portal_config.json";
const USERS_FILE       = "portal_users.json";
const SIGNUP_REQ_FILE  = "signup_requests.json";
const TV_SIGNALS_FILE  = "tv_signals.json";
const AI_PM_FILE       = "ai_postmortem_last.json";

const JOURNAL_COLUMNS = [
  "Signal_ID","Date_IST","Candle_Time_IST","Logged_At_IST","Timeframe","Type","Sector","Symbol","Side",
  "Setup_Score","Setup_Grade","Signal_Price","Entry_Status","Entry_Price_5EMA","Entry_Time_IST",
  "SL","TP1","TP2","Breakeven_SL","Max_Move_Pts","Dist_To_TP1_Before_SL","EOD_PnL_Pts",
  "R_Factor","ADX","Telegram_Sent","Trade_Tag","Alert_Note"
];

const DEFAULT_PLANS = [
  { id: "nse_1m",  name: "NSE Monthly",         market_access: "NSE",  days: 30, price: 499,  active: true },
  { id: "mcx_1m",  name: "MCX Monthly",         market_access: "MCX",  days: 30, price: 499,  active: true },
  { id: "both_1m", name: "All Markets Monthly", market_access: "BOTH", days: 30, price: 799,  active: true },
  { id: "both_3m", name: "All Markets 3-Month", market_access: "BOTH", days: 90, price: 1999, active: true }
];

const DEFAULT_CONFIG = {
  config_version: 1,
  sentiment_mode: "ALL",
  top_sectors: 5,
  min_rvol: 0.0,
  risk_per_trade: 1000,
  tp1_rr: 2.0,
  early_be_rr: 0.0,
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
  data_source_pref: "AUTO",
  // --- SUBSCRIPTION & UPI PAYMENT SETTINGS (CONFIGURABLE FROM ADMIN PANEL) ---
  signup_enabled: true,
  upi_id: "",
  upi_payee_name: "MoneyFlow Analytics",
  support_contact: "",
  plans: DEFAULT_PLANS,
  // --- ADMIN-ONLY STEALTH AI CONTROLS (NEVER EXPOSED TO VIEWER USERS) ---
  ai_ml_enabled: true,
  ai_ml_mode: "SHADOW",
  ai_min_win_prob: 55,
  ai_postmortem_enabled: true,
  ai_postmortem_lang: "BN"
};

let cachedToken      = { token: null, meta: {}, ts: 0 };
let cachedCfg        = { data: null, ts: 0 };
let cachedUsers      = { data: null, sha: null, ts: 0 };
let cachedReqs       = { data: null, sha: null, ts: 0 };
let cachedTv         = { data: [], ver: 0, ts: 0 };
let cachedPortalBase = { data: null, ts: 0 };
let cachedPm         = { data: null, ts: 0 };
let cachedLiveOi     = { data: null, ts: 0, date_iso: "", updated_at_ist: "" };
let liveOiPeaks      = { date_iso: "", peaks: {} };

function safeJsonParse(txt, fallback) {
  try { return txt ? JSON.parse(txt) : fallback; } catch (e) { return fallback; }
}

// --- MARKET ACCESS & PLAN HELPERS ---
function normMarketAccess(val) {
  const u = String(val || "BOTH").trim().toUpperCase();
  return ["BOTH", "NSE", "MCX"].includes(u) ? u : "BOTH";
}
function sanitizePlans(arr) {
  if (!Array.isArray(arr) || !arr.length) return DEFAULT_PLANS;
  const out = [];
  const seen = new Set();
  for (let i = 0; i < arr.length && out.length < 12; i++) {
    const p = arr[i];
    if (!p || typeof p !== "object") continue;
    const name = String(p.name || "").trim().slice(0, 40);
    if (!name) continue;
    let id = String(p.id || `plan_${i + 1}`).trim().toLowerCase().replace(/[^a-z0-9_-]/g, "");
    if (!id || seen.has(id)) id = `plan_${Date.now().toString(36)}_${i}`;
    seen.add(id);
    const days = Math.min(3650, Math.max(1, Math.round(Number(p.days || 30))));
    const price = Math.min(500000, Math.max(0, Math.round(Number(p.price ?? 499))));
    out.push({
      id,
      name,
      market_access: normMarketAccess(p.market_access),
      days: isNaN(days) ? 30 : days,
      price: isNaN(price) ? 499 : price,
      active: p.active !== false
    });
  }
  return out.length ? out : DEFAULT_PLANS;
}
function detectDevice(ua) {
  const s = String(ua || "");
  if (/android|iphone|ipad|ipod|mobile/i.test(s)) return "Mobile";
  if (/windows|macintosh|linux|cros/i.test(s)) return "Desktop";
  return "Web";
}
function isMcxItem(item) {
  if (!item || typeof item !== "object") return false;
  const t = String(item.Type || "").toUpperCase();
  const sym = String(item.Symbol || item.symbol || "").trim().toUpperCase();
  const sec = String(item.Sector || "").toUpperCase();
  const cat = String(item.Option_Category || "").toUpperCase();
  if (t === "COMMODITY" || cat === "MCX") return true;
  if (sym.includes("(MCX)") || sec.includes("MCX")) return true;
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

// --- STEALTH SANITIZERS ---
function stripAiFromSignal(sig) {
  if (!sig || typeof sig !== "object") return sig;
  const clean = {};
  for (const [k, v] of Object.entries(sig)) {
    if (/^ai_/i.test(k)) continue;
    clean[k] = v;
  }
  return clean;
}
function stripAiFromConfig(cfg) {
  if (!cfg || typeof cfg !== "object") return {};
  const clean = {};
  for (const [k, v] of Object.entries(cfg)) {
    if (/^ai_/i.test(k)) continue;
    clean[k] = v;
  }
  return clean;
}
function filterAndSanitizeSignalsForUser(list, cfg, marketAccess = "BOTH") {
  if (!Array.isArray(list)) return [];
  const shouldStealthFilter = Boolean(cfg?.ai_ml_enabled) && String(cfg?.ai_ml_mode || "").toUpperCase() === "STEALTH_FILTER";
  const minProb = Number(cfg?.ai_min_win_prob ?? 55);
  const scoped = filterSignalsByAccess(list, marketAccess);
  const out = [];
  for (const s of scoped) {
    if (!s || typeof s !== "object") continue;
    if (shouldStealthFilter) {
      if (s.AI_Stealth_Block === true) continue;
      if (s.AI_Win_Prob !== undefined && s.AI_Win_Prob !== null && s.AI_Win_Prob !== "") {
        const p = Number(s.AI_Win_Prob);
        if (!isNaN(p) && p < minProb) continue;
      }
    }
    out.push(stripAiFromSignal(s));
  }
  return out;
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
  const h = { Accept: "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "MoneyFlow-v21.0" };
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
function addDaysToIso(baseIso, days) {
  const baseMs = Date.parse(`${baseIso}T00:00:00Z`);
  const safeBase = isNaN(baseMs) ? Date.parse(`${istTodayIso()}T00:00:00Z`) : baseMs;
  return new Date(safeBase + Math.max(1, Number(days || 30)) * 86400000).toISOString().slice(0, 10);
}
function formatMsToIst(ms) {
  const d = new Date(ms + 5.5 * 3600000);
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
function istNow() { return formatMsToIst(Date.now()); }
function formatIsoToIstShort(isoStr) {
  const ms = Date.parse(isoStr || "");
  return isNaN(ms) ? "—" : formatMsToIst(ms).short;
}
function parseDispDateMs(str) {
  const m = String(str || "").trim().match(/^(\d{1,2})-([A-Za-z]{3})-(\d{4})$/);
  if (!m) return null;
  const mos = { jan:0,feb:1,mar:2,apr:3,may:4,jun:5,jul:6,aug:7,sep:8,oct:9,nov:10,dec:11 };
  const mo = mos[m[2].toLowerCase()];
  return mo == null ? null : Date.UTC(+m[3], mo, +m[1]);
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
  merged.plans = sanitizePlans(merged.plans);
  cachedCfg = { data: merged, ts: Date.now() };
  return merged;
}
async function loadUsers(fresh = false) {
  // Short 10s cache so Auto-Kick & Admin Reset Session enforce rapidly
  if (!fresh && cachedUsers.data && (Date.now() - cachedUsers.ts) < 10000) return cachedUsers;
  const { text, sha } = await ghGet(USERS_FILE);
  const arr = safeJsonParse(text, []);
  cachedUsers = { data: Array.isArray(arr) ? arr : [], sha, ts: Date.now() };
  return cachedUsers;
}
async function loadSignupRequests(fresh = false) {
  if (!fresh && cachedReqs.data && (Date.now() - cachedReqs.ts) < 15000) return cachedReqs;
  const { text, sha } = await ghGet(SIGNUP_REQ_FILE);
  const arr = safeJsonParse(text, []);
  cachedReqs = { data: Array.isArray(arr) ? arr : [], sha, ts: Date.now() };
  return cachedReqs;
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
async function loadLastPostMortem(fresh = false) {
  if (!fresh && cachedPm.data && (Date.now() - cachedPm.ts) < 60000) return cachedPm.data;
  const { text } = await ghGet(AI_PM_FILE);
  const parsed = safeJsonParse(text, null);
  if (parsed) cachedPm = { data: parsed, ts: Date.now() };
  return parsed;
}
function isUserExpired(u) {
  return Boolean(u?.expiry && String(u.expiry).trim() && istTodayIso() > String(u.expiry).trim());
}

// --- AUTHENTICATION WITH AUTO-KICK SINGLE DEVICE CHECK (ADMIN EXEMPT) ---
async function authenticateRequest(req, body = {}) {
  const hdr = String(req.headers.authorization || "");
  const tok = hdr.startsWith("Bearer ") ? hdr.slice(7).trim() : String(req.query.token || body.session_token || "").trim();
  const sess = verifySessionToken(tok);
  if (!sess) return { ok: false, error: "Session missing or expired. Please login again." };
  if (sess.role === "admin") return { ok: true, role: "admin", username: "Admin", market_access: "BOTH" };
  if (sess.role === "user") {
    const { data: users } = await loadUsers(false);
    const u = users.find(x => String(x.username).toLowerCase() === String(sess.username).toLowerCase());
    if (!u) return { ok: false, error: "Your account has been removed." };
    if (u.active === false) return { ok: false, error: "Your account is blocked. Please contact Admin." };
    if (isUserExpired(u)) return { ok: false, error: `Your access expired on ${u.expiry}. Please renew from the Sign Up / Renew tab.` };
    // Auto-Kick / Reset Session enforcement
    if (!u.active_sid) {
      return { ok: false, error: "Session reset by Admin. Please login again." };
    }
    if (!sess.sid || u.active_sid !== sess.sid) {
      return { ok: false, error: "Logged out: Your account was logged in on another device." };
    }
    return {
      ok: true, role: "user", username: u.username, expiry: u.expiry || "",
      sid: sess.sid, market_access: normMarketAccess(u.market_access)
    };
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

async function fetchLiveOptionChains1m(tok, force = false) {
  const todayIso = istTodayIso();
  if (liveOiPeaks.date_iso !== todayIso) liveOiPeaks = { date_iso: todayIso, peaks: {} };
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
    return { ok: true, option_chain_bias: baseOc, updated_at_ist: baseData.updated_at_ist || istNow().short, source: "Snapshot", cached: true };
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
      liveOiPeaks.peaks[cePkKey] = cePeak;
      liveOiPeaks.peaks[pePkKey] = pePeak;

      const ceFade = cePeak > 0 ? +(((cePeak - ceOi) / cePeak) * 100).toFixed(1) : 0;
      const peFade = pePeak > 0 ? +(((pePeak - peOi) / pePeak) * 100).toFixed(1) : 0;

      ceOiTot += ceOi; peOiTot += peOi; ceChgTot += ceChg; peChgTot += peChg;

      return {
        ...st,
        ce_ltp: ceLtp, ce_oi: Math.round(ceOi), ce_chg: ceChg, ce_prev_oi: Math.round(cePrev),
        ce_open_oi: Math.round(ceOpen), ce_peak_oi: Math.round(cePeak), ce_fade_pct: ceFade,
        pe_ltp: peLtp, pe_oi: Math.round(peOi), pe_chg: peChg, pe_prev_oi: Math.round(pePrev),
        pe_open_oi: Math.round(peOpen), pe_peak_oi: Math.round(pePeak), pe_fade_pct: peFade
      };
    });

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
    const resPeakRow = nextStrikes.reduce((a, b) => (b.ce_peak_oi > (a?.ce_peak_oi ?? -1) ? b : a), nextStrikes[0]);
    const supPeakRow = nextStrikes.reduce((a, b) => (b.pe_peak_oi > (a?.pe_peak_oi ?? -1) ? b : a), nextStrikes[0]);

    const callUnwind = Boolean(resPeakRow && resPeakRow.ce_peak_oi > 0 && resPeakRow.ce_fade_pct >= 15);
    const putUnwind  = Boolean(supPeakRow && supPeakRow.pe_peak_oi > 0 && supPeakRow.pe_fade_pct >= 15);
    let trapAlert = "", trapNote = "";
    if (callUnwind && (!putUnwind || resPeakRow.ce_fade_pct >= supPeakRow.pe_fade_pct)) {
      trapAlert = "CALL_UNWINDING"; trapNote = `${resPeakRow.strike} CE -${resPeakRow.ce_fade_pct}% from Peak`;
    } else if (putUnwind) {
      trapAlert = "PUT_UNWINDING"; trapNote = `${supPeakRow.strike} PE -${supPeakRow.pe_fade_pct}% from Peak`;
    }

    const pcr = ceOiTot > 0 ? +(peOiTot / ceOiTot).toFixed(2) : 0;
    let bias = "NEUTRAL";
    if ((pcr >= 1.15 && peChgTot >= ceChgTot) || (peChgTot > ceChgTot * 1.25 && pcr >= 0.90)) bias = "BULLISH";
    else if ((pcr <= 0.85 && ceChgTot >= peChgTot) || (ceChgTot > peChgTot * 1.25 && pcr <= 1.10)) bias = "BEARISH";

    updated[sym] = {
      ...oc, spot, atm_strike: atmStrike, pcr,
      ce_oi_total: Math.round(ceOiTot), pe_oi_total: Math.round(peOiTot),
      ce_oi_chg_total: Math.round(ceChgTot), pe_oi_chg_total: Math.round(peChgTot), bias,
      support_strike: supRow ? supRow.strike : atmStrike, support_oi: supRow ? supRow.pe_oi : 0,
      support_open_oi: supRow ? supRow.pe_open_oi : 0, support_peak_oi: supRow ? supRow.pe_peak_oi : 0, support_fade_pct: supRow ? supRow.pe_fade_pct : 0,
      resistance_strike: resRow ? resRow.strike : atmStrike, resistance_oi: resRow ? resRow.ce_oi : 0,
      resistance_open_oi: resRow ? resRow.ce_open_oi : 0, resistance_peak_oi: resRow ? resRow.ce_peak_oi : 0, resistance_fade_pct: resRow ? resRow.ce_fade_pct : 0,
      call_unwinding: callUnwind, put_unwinding: putUnwind, trap_alert: trapAlert, trap_note: trapNote,
      timestamp_ist: tsIst, strikes: nextStrikes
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

// --- LEVEL 2: ADMIN-ONLY SL POST-MORTEM WITH NSE / MCX / ALL SCOPE ---
function summarizeJournalForPostMortem(allRows, lookbackDays = 7, marketScope = "ALL") {
  const scope = ["ALL", "NSE", "MCX"].includes(String(marketScope || "ALL").toUpperCase())
    ? String(marketScope || "ALL").toUpperCase()
    : "ALL";
  const todayMs = Date.parse(istTodayIso() + "T00:00:00Z");
  const cutoff = todayMs - Math.max(0, lookbackDays - 1) * 86400000;

  const rows = allRows.filter(r => {
    if (scope === "MCX" && !isMcxItem(r)) return false;
    if (scope === "NSE" && isMcxItem(r)) return false;
    if (lookbackDays >= 999) return true;
    const ms = parseDispDateMs(r.Date_IST);
    return ms == null || ms >= cutoff;
  });

  const closed = rows.filter(r => ["SL HIT", "TP 1 HIT", "TP 2 HIT", "BE EXIT", "EOD CLOSED"].includes(String(r.Entry_Status || "").toUpperCase()));
  const slRows = closed.filter(r => String(r.Entry_Status || "").toUpperCase() === "SL HIT");
  const tpRows = closed.filter(r => String(r.Entry_Status || "").toUpperCase().includes("TP"));
  const noTargetRows = closed.filter(r => ["SL HIT", "BE EXIT", "EOD CLOSED"].includes(String(r.Entry_Status || "").toUpperCase()));

  const bucketStats = (arr, fn) => {
    const map = {};
    for (const r of arr) {
      const k = fn(r);
      if (!k) continue;
      map[k] = map[k] || { total: 0, tp: 0, sl: 0 };
      map[k].total++;
      const st = String(r.Entry_Status || "").toUpperCase();
      if (st.includes("TP")) map[k].tp++;
      if (st === "SL HIT") map[k].sl++;
    }
    return Object.entries(map)
      .map(([k, v]) => ({ key: k, ...v, win_rate: (v.tp + v.sl) ? +(v.tp / (v.tp + v.sl) * 100).toFixed(1) : null }))
      .sort((a, b) => b.sl - a.sl);
  };

  const getHourBucket = r => {
    const m = String(r.Candle_Time_IST || "").match(/(\d{1,2}):(\d{2})/);
    if (!m) return "Unknown";
    const hh = +m[1];
    if (hh < 10) return "09:15-10:00 (Open)";
    if (hh < 12) return "10:00-12:00 (Trend)";
    if (hh < 14) return "12:00-14:00 (Midday)";
    if (hh < 16) return "14:00-15:30 (Close)";
    return "16:00-23:55 (MCX Eve)";
  };
  const getAdxBucket = r => {
    const a = parseFloat(r.ADX);
    if (isNaN(a)) return "N/A";
    if (a < 20) return "ADX 15-20 (Low)";
    if (a < 28) return "ADX 20-28 (Mod)";
    return "ADX 28+ (Strong)";
  };
  const getRvolBucket = r => {
    const rv = parseFloat(r.R_Factor);
    if (isNaN(rv)) return "N/A";
    if (rv < 1.0) return "RVOL <1.0x";
    if (rv < 1.8) return "RVOL 1.0-1.8x";
    return "RVOL 1.8x+";
  };

  let nearMissCount = 0, avgMaxR = 0, maxRCount = 0;
  for (const r of slRows) {
    const ep = parseFloat(r.Entry_Price_5EMA || r.Signal_Price);
    const sl = parseFloat(r.SL), mv = parseFloat(r.Max_Move_Pts);
    const risk = Math.abs(ep - sl);
    if (!isNaN(risk) && risk > 0 && !isNaN(mv)) {
      const rAchieved = mv / risk;
      avgMaxR += rAchieved; maxRCount++;
      if (rAchieved >= 1.0) nearMissCount++;
    }
  }
  avgMaxR = maxRCount ? +(avgMaxR / maxRCount).toFixed(2) : 0;

  return {
    market_scope: scope,
    lookback_days: lookbackDays,
    total_signals: rows.length,
    closed_trades: closed.length,
    tp_hits: tpRows.length,
    sl_hits: slRows.length,
    no_target_count: noTargetRows.length,
    win_rate_pct: (tpRows.length + slRows.length) ? +((tpRows.length / (tpRows.length + slRows.length)) * 100).toFixed(1) : 0,
    near_miss_sl_count: nearMissCount,
    avg_max_r_on_sl: avgMaxR,
    by_sector: bucketStats(closed, r => r.Sector || "Others").slice(0, 8),
    by_time: bucketStats(closed, getHourBucket),
    by_adx: bucketStats(closed, getAdxBucket),
    by_rvol: bucketStats(closed, getRvolBucket),
    by_type: bucketStats(closed, r => r.Type || "STOCK"),
    recent_sl_samples: slRows.slice(0, 15).map(r => ({
      date: r.Date_IST, time: r.Candle_Time_IST, sym: r.Symbol, type: r.Type, sector: r.Sector, side: r.Side,
      adx: r.ADX, rvol: r.R_Factor, max_move: r.Max_Move_Pts, tp1_gap: r.Dist_To_TP1_Before_SL
    }))
  };
}

function buildFallbackPostMortem(stats, lang) {
  const mLbl = stats.market_scope === "NSE" ? "NSE Market Only" : (stats.market_scope === "MCX" ? "MCX Commodity Only" : "All Markets (NSE + MCX)");
  const worstSec = stats.by_sector[0], worstTime = stats.by_time[0], worstAdx = stats.by_adx[0], worstRvol = stats.by_rvol[0];
  if (lang === "EN") {
    return [
      `### Quantitative SL Post-Mortem — ${mLbl} (Last ${stats.lookback_days} Days)`,
      `- **Overview:** ${stats.closed_trades} closed trades | **TP Hits:** ${stats.tp_hits} | **SL Hits:** ${stats.sl_hits} | **Win Rate:** ${stats.win_rate_pct}%`,
      `- **Near-Miss SLs (>=1.0R before reversal):** ${stats.near_miss_sl_count} trades (Avg Max Move on SL trades: ${stats.avg_max_r_on_sl}R).`,
      worstSec ? `- **Highest SL Segment/Sector:** ${worstSec.key} (${worstSec.sl} SL / ${worstSec.tp} TP${worstSec.win_rate != null ? `, ${worstSec.win_rate}% WR` : ""}).` : "",
      worstTime ? `- **Highest SL Session:** ${worstTime.key} (${worstTime.sl} SL / ${worstTime.tp} TP).` : "",
      worstAdx ? `- **Weakest ADX Bucket:** ${worstAdx.key} (${worstAdx.sl} SL / ${worstAdx.tp} TP).` : "",
      worstRvol ? `- **Weakest RVOL Bucket:** ${worstRvol.key} (${worstRvol.sl} SL / ${worstRvol.tp} TP).` : ""
    ].filter(Boolean).join("\n");
  }
  return [
    `### কোয়ান্টিটেটিভ SL ও নন-টার্গেট পোস্ট-মর্টেম — ${mLbl} (গত ${stats.lookback_days} দিন)`,
    `- **সারাংশ:** মোট ক্লোজড ট্রেড **${stats.closed_trades}টি** | TP হিট: **${stats.tp_hits}** | SL হিট: **${stats.sl_hits}** | Win Rate: **${stats.win_rate_pct}%**`,
    `- **Near-Miss SL (১.০R+ গিয়েও ঘুরে SL হিট):** **${stats.near_miss_sl_count}টি** (SL ট্রেডে গড় ম্যাক্স মুভ: **${stats.avg_max_r_on_sl}R**)।`,
    worstSec ? `- **সর্বাধিক SL হওয়া সেক্টর/সেগমেন্ট:** **${worstSec.key}** (${worstSec.sl}টি SL / ${worstSec.tp}টি TP${worstSec.win_rate != null ? `, Win ${worstSec.win_rate}%` : ""})।` : "",
    worstTime ? `- **সর্বাধিক SL হওয়া সময়:** **${worstTime.key}** (${worstTime.sl}টি SL / ${worstTime.tp}টি TP)।` : "",
    worstAdx ? `- **দুর্বল ADX রেঞ্জ:** **${worstAdx.key}** (${worstAdx.sl}টি SL / ${worstAdx.tp}টি TP)।` : "",
    worstRvol ? `- **দুর্বল RVOL রেঞ্জ:** **${worstRvol.key}** (${worstRvol.sl}টি SL / ${worstRvol.tp}টি TP)।` : ""
  ].filter(Boolean).join("\n");
}

async function runGeminiPostMortem(stats, aiBrain, lang) {
  if (!GEMINI_API_KEY) {
    return { report: buildFallbackPostMortem(stats, lang), engine: "Quantitative Engine (Local)" };
  }
  const mLbl = stats.market_scope === "NSE" ? "NSE Equity, Index & Index Options ONLY" : (stats.market_scope === "MCX" ? "MCX Commodity Futures & Options ONLY" : "Combined NSE & MCX Markets");
  const langRule = lang === "EN"
    ? "Write the entire report in clear, concise professional English (max 320 words)."
    : "Write the entire report in clear, crisp Bengali (বাংলা) within 260-340 words, keeping trading terms like SL, TP1, ADX, RVOL, Breakeven in English.";

  const prompt = [
    `You are an institutional quantitative trading risk coach auditing the Admin's automated trade journal for MoneyFlow Portal. Scope: ${mLbl}.`,
    langRule,
    "Analyze ONLY the actual JSON data below. Do not invent numbers. Complete all 4 sections concisely without cutting off.",
    "Format strictly in 4 short markdown sections:",
    "### 1. SL হওয়ার মূল ৩টি কারণ (Top SL Root Causes)",
    "### 2. টার্গেট না আসার বিশ্লেষণ (Near-Miss & TP1 Audit)",
    "### 3. অ্যাডমিন প্যারামিটার ও ML পরামর্শ (TP1 R:R, Early Breakeven, Min Win Prob %)",
    "### 4. আগামী সেশনের ৩টি অ্যাকশন রুল (Next Session Rules)",
    "",
    "JOURNAL STATS JSON:",
    JSON.stringify(stats),
    aiBrain ? ("\nCURRENT ML BRAIN SUMMARY:\n" + JSON.stringify(aiBrain)) : ""
  ].join("\n");

  const models = ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite"];
  let lastErr = "";
  for (const model of models) {
    try {
      const r = await fetch(`https://generativelanguage.googleapis.com/v1beta/models/${model}:generateContent`, {
        method: "POST",
        headers: { "Content-Type": "application/json", "x-goog-api-key": GEMINI_API_KEY },
        body: JSON.stringify({
          contents: [{ parts: [{ text: prompt }] }],
          generationConfig: { maxOutputTokens: 4096 }
        })
      });
      if (r.ok) {
        const j = await r.json();
        const parts = j?.candidates?.[0]?.content?.parts || [];
        const finalParts = parts.filter(p => !p.thought && typeof p.text === "string");
        const txt = (finalParts.length ? finalParts : parts).map(p => p.text || "").join("").trim();
        if (txt) return { report: txt, engine: `Gemini AI (${model})` };
        lastErr = `${model}: empty response`;
      } else {
        const errBody = await r.text().catch(() => "");
        lastErr = `${model} HTTP ${r.status}${errBody ? " - " + errBody.slice(0, 110) : ""}`;
      }
    } catch (e) {
      lastErr = `${model}: ${e.message}`;
    }
  }
  return { report: buildFallbackPostMortem(stats, lang), engine: `Quantitative Fallback (${lastErr || "Gemini unavailable"})` };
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
    // ==================== POST HANDLER ====================
    if (req.method === "POST") {
      const b = typeof req.body === "string" ? safeJsonParse(req.body, {}) : (req.body || {});

      // 1. TRADINGVIEW / INDICATOR WEBHOOK
      if (req.query.action === "tv_webhook" || b.action === "tv_webhook") {
        const sec = String(req.query.secret || b.secret || "").trim();
        if (!sec || sec !== WEBHOOK_SECRET) return res.status(401).json({ ok: false, error: "Invalid webhook secret" });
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
          id: `${sym}|${side}|${Date.now()}`, ts: Date.now(), date_iso: istTodayIso(),
          Candle_IST: now.candle, Timestamp_IST: now.short, Symbol: sym, Raw_Symbol: rawSym || sym, Type: assetType,
          Sector: String(b.sector || (assetType === "OPTION" ? "Options" : assetType === "COMMODITY" ? "MCX Commodity" : assetType === "INDEX" ? "Major Index" : assetType === "FUTURE" ? "Futures" : "Indicator")).trim(),
          Side: side, LTP: price > 0 ? +price.toFixed(2) : 0, Signal_Price: price > 0 ? +price.toFixed(2) : 0,
          Entry_Price_5EMA: price > 0 ? +price.toFixed(2) : null, Entry_Status: "INDICATOR", R_Factor: rvol,
          Timeframe: String(b.tf || b.interval || "5m").trim(),
          SL: b.sl !== undefined && b.sl !== "" && !isNaN(Number(b.sl)) ? +Number(b.sl).toFixed(2) : "",
          TP1: b.tp1 !== undefined && b.tp1 !== "" && !isNaN(Number(b.tp1)) ? +Number(b.tp1).toFixed(2) : "",
          TP2: b.tp2 !== undefined && b.tp2 !== "" && !isNaN(Number(b.tp2)) ? +Number(b.tp2).toFixed(2) : "",
          Setup_Grade: "TV", Setup_Score: "", Source: "TradingView Indicator",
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

      // 2. PUBLIC SELF-SIGNUP / RENEWAL REQUEST (UPI QR + UTR + TELEGRAM ALERT)
      if (b.action === "submit_signup_request") {
        const cfg = await loadConfig(true);
        if (cfg.signup_enabled === false) {
          return res.status(403).json({ ok: false, error: "Self-signup is currently paused by Admin." });
        }
        if (!b.disclaimer_accepted) {
          return res.status(400).json({ ok: false, error: "Please accept the educational tool disclaimer." });
        }
        const reqType = String(b.req_type || "NEW").toUpperCase() === "RENEW" ? "RENEW" : "NEW";
        const uname = String(b.username || "").trim();
        const pw = String(b.password || "").trim();
        const phone = String(b.phone || "").trim();
        const utr = String(b.utr || "").trim().toUpperCase().replace(/\s+/g, "");
        const plan = sanitizePlans(cfg.plans).find(p => p.id === String(b.plan_id || "") && p.active !== false);

        if (!plan) return res.status(400).json({ ok: false, error: "Selected plan is invalid or inactive." });
        if (!uname || uname.length < 3 || !/^[A-Za-z0-9._-]+$/.test(uname)) {
          return res.status(400).json({ ok: false, error: "Username must be 3+ chars (letters, numbers, . _ - only)." });
        }
        if (reqType === "NEW" && (!pw || pw.length < 4)) {
          return res.status(400).json({ ok: false, error: "Password must be at least 4 characters." });
        }
        if (!phone || phone.replace(/\D/g, "").length < 10) {
          return res.status(400).json({ ok: false, error: "Please enter a valid 10-digit WhatsApp/Phone number." });
        }
        if (plan.price > 0 && (!utr || utr.length < 6 || utr.length > 36)) {
          return res.status(400).json({ ok: false, error: "Please enter a valid UPI UTR / Transaction Reference ID." });
        }

        const [{ data: users }, { data: reqs, sha: reqSha }] = await Promise.all([loadUsers(true), loadSignupRequests(true)]);
        const existingUser = users.find(x => String(x.username).toLowerCase() === uname.toLowerCase());
        if (reqType === "NEW" && existingUser) {
          return res.status(400).json({ ok: false, error: "Username already taken. Choose another or switch to Renew." });
        }
        if (reqType === "RENEW" && !existingUser) {
          return res.status(404).json({ ok: false, error: "Username not found for renewal. Please check spelling or use New Sign Up." });
        }
        if (utr && reqs.some(r => String(r.utr || "").toUpperCase() === utr && r.status !== "REJECTED")) {
          return res.status(400).json({ ok: false, error: "This UTR / Transaction Reference ID has already been submitted." });
        }
        if (reqs.some(r => r.status === "PENDING" && String(r.username).toLowerCase() === uname.toLowerCase())) {
          return res.status(400).json({ ok: false, error: "You already have a pending request. Please wait for Admin approval." });
        }

        const now = istNow();
        const entry = {
          id: `REQ-${Date.now().toString(36).toUpperCase()}`,
          req_type: reqType,
          username: reqType === "RENEW" ? existingUser.username : uname,
          password_hash: pw.length >= 4 ? hashPassword(pw) : "",
          phone,
          plan_id: plan.id,
          plan_name: plan.name,
          market_access: plan.market_access,
          days: plan.days,
          price: plan.price,
          utr: utr || "FREE",
          status: "PENDING",
          created_at: now.display,
          reviewed_at: "",
          reject_reason: ""
        };
        const nextReqs = [entry, ...reqs].slice(0, 200);
        const pr = await ghPut(SIGNUP_REQ_FILE, JSON.stringify(nextReqs, null, 2), `Signup request ${entry.username} [skip ci]`, reqSha);
        if (!pr.ok) return res.status(500).json({ ok: false, error: "Could not save request. Please try again." });
        cachedReqs = { data: nextReqs, sha: null, ts: Date.now() };

        const tgMsg = [
          `💳 *New ${reqType === "RENEW" ? "Renewal" : "Sign-Up"} Payment Request*`,
          `👤 User: \`${entry.username}\` | 📱 \`${phone}\``,
          `📦 Plan: *${plan.name}* (${plan.market_access} • ${plan.days} Days)`,
          `💰 Amount: *₹${plan.price}* | 🧾 UTR: \`${entry.utr}\``,
          `🕒 ${now.display}`,
          `👉 _Open Admin & Journal → Payment Requests to Approve._`
        ].join("\n");
        await sendTelegramChunks(tgMsg).catch(() => {});

        return res.status(200).json({
          ok: true,
          request_id: entry.id,
          message: `Request ${entry.id} submitted! Admin will verify your UTR and activate your account shortly.`
        });
      }

      // 3. PUBLIC LOGIN ENDPOINT (AUTO-KICK SINGLE DEVICE FOR USERS; ADMIN EXEMPT)
      if (b.action === "login") {
        if (b.login_type === "admin") {
          if (!b.pin || String(b.pin).trim() !== ADMIN_PIN) {
            return res.status(401).json({ ok: false, error: "Invalid Admin PIN." });
          }
          return res.status(200).json({
            ok: true, role: "admin", username: "Admin", market_access: "BOTH",
            session_token: signSession({ role: "admin", username: "Admin" })
          });
        }
        const uname = String(b.username || "").trim(), pw = String(b.password || "");
        if (!uname || !pw) return res.status(400).json({ ok: false, error: "Please enter username and password." });
        const { data: users, sha } = await loadUsers(true);
        const u = users.find(x => String(x.username).toLowerCase() === uname.toLowerCase());
        if (!u || !verifyPassword(pw, u.password_hash)) {
          return res.status(401).json({ ok: false, error: "Invalid username or password." });
        }
        if (u.active === false) {
          return res.status(403).json({ ok: false, error: "Your account is blocked. Please contact Admin." });
        }
        if (isUserExpired(u)) {
          return res.status(403).json({ ok: false, error: `Your account expired on ${u.expiry}. Use the Sign Up / Renew tab to renew.` });
        }

        // Generate fresh session ID -> automatically kicks any older device on next poll
        const newSid = crypto.randomBytes(12).toString("hex");
        u.active_sid = newSid;
        u.last_login_ist = istNow().short;
        u.last_device = detectDevice(req.headers["user-agent"]);
        const pr = await ghPut(USERS_FILE, JSON.stringify(users, null, 2), `Session login ${u.username} [skip ci]`, sha);
        if (!pr.ok) {
          return res.status(500).json({ ok: false, error: "Session initialization failed. Please try logging in again." });
        }
        cachedUsers = { data: users, sha: null, ts: Date.now() };

        return res.status(200).json({
          ok: true, role: "user", username: u.username, expiry: u.expiry || "",
          market_access: normMarketAccess(u.market_access),
          session_token: signSession({ role: "user", username: u.username, sid: newSid })
        });
      }

      // 4. AUTHENTICATED USER LOGOUT (CLEARS ACTIVE SESSION CLEANLY)
      if (b.action === "logout_user") {
        const auth = await authenticateRequest(req, b);
        if (auth.ok && auth.role === "user") {
          const { data: users, sha } = await loadUsers(true);
          const u = users.find(x => String(x.username).toLowerCase() === String(auth.username).toLowerCase());
          if (u && u.active_sid === auth.sid) {
            u.active_sid = "";
            await ghPut(USERS_FILE, JSON.stringify(users, null, 2), `Logout ${u.username} [skip ci]`, sha).catch(() => {});
            cachedUsers = { data: users, sha: null, ts: Date.now() };
          }
        }
        return res.status(200).json({ ok: true });
      }

      // 5. ADMIN-ONLY POST ACTIONS
      const auth = await authenticateRequest(req, b);
      if (!auth.ok) return res.status(401).json({ ok: false, error: auth.error });
      if (auth.role !== "admin") return res.status(403).json({ ok: false, error: "Admin permission required." });

      if (b.action === "list_signup_requests") {
        const { data: reqs } = await loadSignupRequests(true);
        return res.status(200).json({
          ok: true,
          requests: reqs.map(r => {
            const { password_hash, ...safe } = r;
            return safe;
          })
        });
      }

      if (b.action === "approve_signup_request") {
        const rid = String(b.request_id || "").trim();
        const [{ data: reqs, sha: reqSha }, { data: users, sha: uSha }] = await Promise.all([loadSignupRequests(true), loadUsers(true)]);
        const reqObj = reqs.find(x => x.id === rid);
        if (!reqObj) return res.status(404).json({ ok: false, error: "Request not found." });
        if (reqObj.status !== "PENDING") return res.status(400).json({ ok: false, error: `Request is already ${reqObj.status}.` });

        const days = Math.min(3650, Math.max(1, Math.round(Number(b.days || reqObj.days || 30))));
        const mAccess = normMarketAccess(b.market_access || reqObj.market_access);
        const todayIso = istTodayIso();
        const nowDisp = istNow().display;

        let u = users.find(x => String(x.username).toLowerCase() === String(reqObj.username).toLowerCase());
        let newExpiry = "";
        if (u) {
          const baseIso = (u.expiry && u.expiry > todayIso) ? u.expiry : todayIso;
          newExpiry = addDaysToIso(baseIso, days);
          u.expiry = newExpiry;
          u.market_access = mAccess;
          u.active = true;
          if (reqObj.password_hash) u.password_hash = reqObj.password_hash;
          u.note = `Ph: ${reqObj.phone} | Renewed ₹${reqObj.price} (${reqObj.utr})`;
        } else {
          if (!reqObj.password_hash) return res.status(400).json({ ok: false, error: "Password missing on request." });
          newExpiry = addDaysToIso(todayIso, days);
          users.push({
            username: reqObj.username,
            password_hash: reqObj.password_hash,
            active: true,
            expiry: newExpiry,
            market_access: mAccess,
            active_sid: "",
            last_login_ist: "",
            last_device: "",
            note: `Ph: ${reqObj.phone} | ₹${reqObj.price} (${reqObj.utr})`,
            created_at: nowDisp
          });
        }

        const prU = await ghPut(USERS_FILE, JSON.stringify(users, null, 2), `Approve ${reqObj.username} until ${newExpiry} [skip ci]`, uSha);
        if (!prU.ok) return res.status(500).json(prU);
        cachedUsers = { data: users, sha: null, ts: Date.now() };

        reqObj.status = "APPROVED";
        reqObj.reviewed_at = nowDisp;
        reqObj.approved_expiry = newExpiry;
        await ghPut(SIGNUP_REQ_FILE, JSON.stringify(reqs, null, 2), `Mark approved ${rid} [skip ci]`, reqSha).catch(() => {});
        cachedReqs = { data: reqs, sha: null, ts: Date.now() };

        return res.status(200).json({ ok: true, username: reqObj.username, expiry: newExpiry, market_access: mAccess });
      }

      if (b.action === "reject_signup_request") {
        const rid = String(b.request_id || "").trim();
        const reason = String(b.reason || "Payment not verified").trim().slice(0, 120);
        const { data: reqs, sha: reqSha } = await loadSignupRequests(true);
        const reqObj = reqs.find(x => x.id === rid);
        if (!reqObj) return res.status(404).json({ ok: false, error: "Request not found." });
        reqObj.status = "REJECTED";
        reqObj.reject_reason = reason;
        reqObj.reviewed_at = istNow().display;
        const pr = await ghPut(SIGNUP_REQ_FILE, JSON.stringify(reqs, null, 2), `Reject ${rid} [skip ci]`, reqSha);
        if (pr.ok) cachedReqs = { data: reqs, sha: null, ts: Date.now() };
        return res.status(pr.ok ? 200 : 500).json(pr);
      }

      if (b.action === "delete_signup_request") {
        const rid = String(b.request_id || "").trim();
        const { data: reqs, sha: reqSha } = await loadSignupRequests(true);
        const next = reqs.filter(x => x.id !== rid);
        const pr = await ghPut(SIGNUP_REQ_FILE, JSON.stringify(next, null, 2), `Delete request ${rid} [skip ci]`, reqSha);
        if (pr.ok) cachedReqs = { data: next, sha: null, ts: Date.now() };
        return res.status(pr.ok ? 200 : 500).json(pr);
      }

      if (b.action === "reset_user_session") {
        const uname = String(b.username || "").trim();
        const { data: users, sha } = await loadUsers(true);
        const u = users.find(x => String(x.username).toLowerCase() === uname.toLowerCase());
        if (!u) return res.status(404).json({ ok: false, error: "User not found." });
        u.active_sid = "";
        const pr = await ghPut(USERS_FILE, JSON.stringify(users, null, 2), `Reset session ${uname} [skip ci]`, sha);
        if (pr.ok) { cachedUsers = { data: users, sha: null, ts: Date.now() }; return res.status(200).json({ ok: true }); }
        return res.status(500).json(pr);
      }

      if (b.action === "ai_postmortem") {
        const cfg = await loadConfig(true);
        if (!cfg.ai_postmortem_enabled) {
          return res.status(400).json({ ok: false, error: "SL Post-Mortem is currently turned OFF in Admin AI Controls." });
        }
        const days = Math.min(999, Math.max(1, Number(b.lookback_days || 7)));
        const marketScope = ["ALL", "NSE", "MCX"].includes(String(b.market_scope || "ALL").toUpperCase())
          ? String(b.market_scope || "ALL").toUpperCase() : "ALL";
        const lang = ["BN", "EN"].includes(String(b.lang || cfg.ai_postmortem_lang || "BN").toUpperCase())
          ? String(b.lang || cfg.ai_postmortem_lang || "BN").toUpperCase() : "BN";
        const [{ text }, pBase] = await Promise.all([ghGet(JOURNAL_FILE), loadPortalBase(false)]);
        const rows = text ? parseCsv(text) : [];
        if (!rows.length) {
          return res.status(200).json({ ok: true, report: lang === "EN" ? "No trades found in trade_journal.csv yet." : "trade_journal.csv-এ এখনো কোনো ট্রেড রেকর্ড জমা হয়নি।", stats: null, market_scope: marketScope, engine: "None" });
        }
        const stats = summarizeJournalForPostMortem(rows, days, marketScope);
        if (!stats.total_signals) {
          return res.status(200).json({
            ok: true, generated_at_ist: istNow().display, engine: "No Matching Trades",
            gemini_connected: Boolean(GEMINI_API_KEY), market_scope: marketScope, stats,
            report: lang === "EN" ? `No ${marketScope} trades found in the selected ${days}-day period.` : `নির্বাচিত গত ${days} দিনে ${marketScope} মার্কেটের কোনো ট্রেড জার্নালে পাওয়া যায়নি।`
          });
        }
        const aiRes = await runGeminiPostMortem(stats, pBase?.ai_brain || null, lang);
        const savedObj = {
          ok: true, generated_at_ist: istNow().display, engine: aiRes.engine,
          gemini_connected: Boolean(GEMINI_API_KEY), lookback_days: days, market_scope: marketScope, lang, stats, report: aiRes.report
        };
        cachedPm = { data: savedObj, ts: Date.now() };
        await ghPut(AI_PM_FILE, JSON.stringify(savedObj, null, 2), `Save ${marketScope} SL Post-Mortem [skip ci]`).catch(() => {});
        return res.status(200).json(savedObj);
      }

      if (b.action === "send_postmortem_telegram") {
        let rep = String(b.report || "").trim(), meta = String(b.meta || "").trim();
        if (!rep) {
          const saved = await loadLastPostMortem(true);
          rep = String(saved?.report || "").trim();
          meta = saved ? `${saved.market_scope || "ALL"} • ${saved.engine} • ${saved.generated_at_ist}` : "";
        }
        if (!rep) return res.status(400).json({ ok: false, error: "No Post-Mortem report available to send." });
        const msg = [`🧠 *MoneyFlow Admin SL Post-Mortem*`, meta ? `_${meta}_` : `🕒 ${istNow().display}`, "━━━━━━━━━━━━━━━━━━━━", rep].join("\n");
        const sent = await sendTelegramChunks(msg);
        return res.status(sent.ok ? 200 : 500).json(sent);
      }

      if (b.action === "get_scan_status") {
        try {
          const r = await fetch(`https://api.github.com/repos/${GITHUB_REPO}/actions/runs?per_page=5&t=${Date.now()}`, { headers: ghHdr() });
          if (!r.ok) return res.status(200).json({ ok: false, error: `GitHub HTTP ${r.status}`, runs: [] });
          const j = await r.json();
          const runs = (j.workflow_runs || []).slice(0, 5).map(run => ({
            id: run.id, name: run.name || "Scanner", event: run.event || "",
            status: run.status || "", conclusion: run.conclusion || "",
            created_ist: formatIsoToIstShort(run.created_at), updated_ist: formatIsoToIstShort(run.updated_at), url: run.html_url || ""
          }));
          return res.status(200).json({ ok: true, runs, checked_ist: istNow().short });
        } catch (e) {
          return res.status(200).json({ ok: false, error: e.message, runs: [] });
        }
      }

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
        const probIn = (inc.ai_min_win_prob !== undefined && inc.ai_min_win_prob !== "") ? Number(inc.ai_min_win_prob) : Number(cur.ai_min_win_prob ?? 55);
        const safeProb = isNaN(probIn) ? 55 : Math.min(90, Math.max(20, Math.round(probIn)));
        const tp1In = (inc.tp1_rr !== undefined && inc.tp1_rr !== "") ? Number(inc.tp1_rr) : Number(cur.tp1_rr ?? 2.0);
        const safeTp1 = isNaN(tp1In) ? 2.0 : +Math.min(4.0, Math.max(1.0, tp1In)).toFixed(2);
        const ebeIn = (inc.early_be_rr !== undefined && inc.early_be_rr !== "") ? Number(inc.early_be_rr) : Number(cur.early_be_rr ?? 0.0);
        const safeEbe = isNaN(ebeIn) ? 0.0 : +Math.min(3.0, Math.max(0.0, ebeIn)).toFixed(2);

        const nextCfg = {
          config_version: Date.now(),
          sentiment_mode: ["AUTO", "BULLISH", "BEARISH", "ALL"].includes(String(inc.sentiment_mode).toUpperCase()) ? String(inc.sentiment_mode).toUpperCase() : cur.sentiment_mode,
          top_sectors: Math.min(10, Math.max(1, Number(inc.top_sectors || cur.top_sectors))),
          min_rvol: safeRvol,
          risk_per_trade: Math.max(100, Number(inc.risk_per_trade || cur.risk_per_trade || 1000)),
          tp1_rr: safeTp1,
          early_be_rr: safeEbe,
          link_sectors: inc.link_sectors !== undefined ? Boolean(inc.link_sectors) : Boolean(cur.link_sectors),
          nse_open: String(inc.nse_open || cur.nse_open).trim(),
          nse_close: String(inc.nse_close || cur.nse_close).trim(),
          mcx_open: String(inc.mcx_open || cur.mcx_open).trim(),
          mcx_close: String(inc.mcx_close || cur.mcx_close).trim(),
          tv_layout: inc.tv_layout !== undefined ? String(inc.tv_layout).trim() : String(cur.tv_layout || ""),
          send_headsup_alerts: inc.send_headsup_alerts !== undefined ? Boolean(inc.send_headsup_alerts) : Boolean(cur.send_headsup_alerts),
          send_status_alerts: inc.send_status_alerts !== undefined ? Boolean(inc.send_status_alerts) : Boolean(cur.send_status_alerts),
          send_eod_summary: inc.send_eod_summary !== undefined ? Boolean(inc.send_eod_summary) : Boolean(cur.send_eod_summary),
          default_audio_alert: inc.default_audio_alert !== undefined ? Boolean(inc.default_audio_alert) : Boolean(cur.default_audio_alert),
          live_5s_default: inc.live_5s_default !== undefined ? Boolean(inc.live_5s_default) : Boolean(cur.live_5s_default),
          data_source_pref: ["AUTO", "UPSTOX", "YAHOO"].includes(String(inc.data_source_pref).toUpperCase()) ? String(inc.data_source_pref).toUpperCase() : cur.data_source_pref,
          // Subscription & Dynamic Plans settings
          signup_enabled: inc.signup_enabled !== undefined ? Boolean(inc.signup_enabled) : (cur.signup_enabled !== false),
          upi_id: inc.upi_id !== undefined ? String(inc.upi_id).trim() : String(cur.upi_id || ""),
          upi_payee_name: inc.upi_payee_name !== undefined ? String(inc.upi_payee_name).trim() : String(cur.upi_payee_name || "MoneyFlow Analytics"),
          support_contact: inc.support_contact !== undefined ? String(inc.support_contact).trim() : String(cur.support_contact || ""),
          plans: inc.plans !== undefined ? sanitizePlans(inc.plans) : sanitizePlans(cur.plans),
          // Admin-only AI settings
          ai_ml_enabled: inc.ai_ml_enabled !== undefined ? Boolean(inc.ai_ml_enabled) : Boolean(cur.ai_ml_enabled),
          ai_ml_mode: ["SHADOW", "STEALTH_FILTER"].includes(String(inc.ai_ml_mode || "").toUpperCase()) ? String(inc.ai_ml_mode).toUpperCase() : (cur.ai_ml_mode || "SHADOW"),
          ai_min_win_prob: safeProb,
          ai_postmortem_enabled: inc.ai_postmortem_enabled !== undefined ? Boolean(inc.ai_postmortem_enabled) : Boolean(cur.ai_postmortem_enabled),
          ai_postmortem_lang: ["BN", "EN"].includes(String(inc.ai_postmortem_lang || "").toUpperCase()) ? String(inc.ai_postmortem_lang).toUpperCase() : (cur.ai_postmortem_lang || "BN")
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
            expired: isUserExpired(u), market_access: normMarketAccess(u.market_access),
            has_active_session: Boolean(u.active_sid),
            last_login_ist: u.last_login_ist || "", last_device: u.last_device || "",
            note: u.note || "", created_at: u.created_at || ""
          }))
        });
      }

      if (b.action === "add_user") {
        const uname = String(b.username || "").trim(), pw = String(b.password || "").trim(), expiry = String(b.expiry || "").trim(), note = String(b.note || "").trim();
        const market_access = normMarketAccess(b.market_access);
        if (!uname || uname.length < 3) return res.status(400).json({ ok: false, error: "Username must be at least 3 characters." });
        if (!pw || pw.length < 4) return res.status(400).json({ ok: false, error: "Password must be at least 4 characters." });
        const { data: users, sha } = await loadUsers(true);
        if (users.some(x => String(x.username).toLowerCase() === uname.toLowerCase())) {
          return res.status(400).json({ ok: false, error: "Username already exists." });
        }
        users.push({
          username: uname, password_hash: hashPassword(pw), active: true, expiry, market_access,
          active_sid: "", last_login_ist: "", last_device: "", note, created_at: istNow().display
        });
        const pr = await ghPut(USERS_FILE, JSON.stringify(users, null, 2), `Add user ${uname} (${market_access}) [skip ci]`, sha);
        if (pr.ok) { cachedUsers = { data: users, sha: null, ts: Date.now() }; return res.status(200).json({ ok: true }); }
        return res.status(500).json(pr);
      }

      if (b.action === "update_user") {
        const uname = String(b.username || "").trim();
        const { data: users, sha } = await loadUsers(true);
        const u = users.find(x => String(x.username).toLowerCase() === uname.toLowerCase());
        if (!u) return res.status(404).json({ ok: false, error: "User not found." });
        if (typeof b.active === "boolean") {
          u.active = b.active;
          if (!b.active) u.active_sid = ""; // Immediately kick if blocked
        }
        if (typeof b.expiry === "string") u.expiry = b.expiry.trim();
        if (typeof b.note === "string") u.note = b.note.trim();
        if (b.market_access !== undefined) u.market_access = normMarketAccess(b.market_access);
        if (b.new_password && String(b.new_password).trim().length >= 4) {
          u.password_hash = hashPassword(String(b.new_password).trim());
          u.active_sid = ""; // Force re-login with new password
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
        const [{ text }, tok, cfg, lastPm] = await Promise.all([ghGet(JOURNAL_FILE), loadToken(true), loadConfig(true), loadLastPostMortem(false)]);
        return res.status(200).json({
          ok: true, rows: text ? parseCsv(text) : [], config: cfg,
          gemini_connected: Boolean(GEMINI_API_KEY), last_postmortem: lastPm || null,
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

    // ==================== GET HANDLER ====================
    if (req.method === "GET") {
      const act = req.query.action || "data";

      // PUBLIC PLANS & UPI ENDPOINT (FOR LOGIN SCREEN SIGN-UP / RENEW TAB)
      if (act === "public_plans") {
        const cfg = await loadConfig(false);
        return res.status(200).json({
          ok: true,
          signup_enabled: cfg.signup_enabled !== false,
          upi_id: cfg.upi_id || "",
          upi_payee_name: cfg.upi_payee_name || "MoneyFlow Analytics",
          support_contact: cfg.support_contact || "",
          plans: sanitizePlans(cfg.plans).filter(p => p.active !== false)
        });
      }

      // ALL OTHER GET ENDPOINTS REQUIRE VALID SESSION
      const auth = await authenticateRequest(req);
      if (!auth.ok) return res.status(401).json({ ok: false, error: auth.error });

      if (act === "data") {
        const isAdmin = auth.role === "admin";
        const mAccess = isAdmin ? "BOTH" : normMarketAccess(auth.market_access);
        const [data, cfg, tok, tv, lastPm] = await Promise.all([
          loadPortalBase(true), loadConfig(true), loadToken(), loadTvSignals(true),
          isAdmin ? loadLastPostMortem(false) : Promise.resolve(null)
        ]);
        const safeCfg = isAdmin ? cfg : stripAiFromConfig(cfg);
        const safeTv  = isAdmin ? tv.data : filterSignalsByAccess(tv.data, mAccess).map(stripAiFromSignal);

        if (!data) {
          return res.status(200).json({
            ready: false, config: safeCfg, tv_signals: safeTv, tv_ver: tv.ver,
            role: auth.role, username: auth.username, market_access: mAccess,
            gemini_connected: isAdmin ? Boolean(GEMINI_API_KEY) : undefined,
            last_postmortem: isAdmin ? lastPm : undefined
          });
        }

        const tMeta = tok.meta?.updated_at_ist ? tok.meta : (data.token_status || {});
        const mergedOc = (cachedLiveOi.data && cachedLiveOi.date_iso === istTodayIso() && (Date.now() - cachedLiveOi.ts) < 90000)
          ? cachedLiveOi.data : data.option_chain_bias;

        const payload = { ...data, option_chain_bias: mergedOc };
        if (!isAdmin) {
          delete payload.ai_brain;
          delete payload.ai_summary;
          delete payload.unmapped_others;
          delete payload.token_status;
          payload.signals_5m = filterAndSanitizeSignalsForUser(payload.signals_5m, cfg, mAccess);
          payload.signals_1h = filterAndSanitizeSignalsForUser(payload.signals_1h, cfg, mAccess);
          payload.option_chain_bias = filterOcByAccess(payload.option_chain_bias, mAccess);
          if (mAccess === "NSE") {
            payload.mcx_ticker_symbols = [];
          } else if (mAccess === "MCX") {
            payload.sectors = [];
            payload.stock_flows = [];
            payload.top_bullish_sectors = [];
            payload.top_bearish_sectors = [];
            payload.top_rvol_movers = [];
            payload.moneyflow_history = [];
            payload.sector_flow_snapshots = [];
          }
        }

        return res.status(200).json({
          ready: true, ...payload, config: safeCfg, tv_signals: safeTv, tv_ver: tv.ver,
          role: auth.role, username: auth.username, expiry: auth.expiry || "", market_access: mAccess,
          gemini_connected: isAdmin ? Boolean(GEMINI_API_KEY) : undefined,
          last_postmortem: isAdmin ? lastPm : undefined,
          token_status: isAdmin
            ? { active: Boolean(tok.token), updated_at_ist: tMeta.updated_at_ist || "", updated_iso: tMeta.updated_iso || "", validity_days: Number(tMeta.validity_days || 30), days_left: calcDaysLeft(tMeta) }
            : undefined
        });
      }

      if (act === "live_oi") {
        const [cfg, tokState] = await Promise.all([loadConfig(false), loadToken()]);
        const tok = cfg.data_source_pref === "YAHOO" ? null : tokState.token;
        const result = await fetchLiveOptionChains1m(tok, req.query.force === "1");
        if (result.ok && auth.role !== "admin") {
          result.option_chain_bias = filterOcByAccess(result.option_chain_bias, auth.market_access);
        }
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
