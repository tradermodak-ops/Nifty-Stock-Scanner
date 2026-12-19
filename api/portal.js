// MoneyFlow Portal v22.0 — Vercel Serverless API
// Upgrades in v22.0:
//   - GitHub HTTP 409 Auto-Retry Engine (Eliminates concurrent login/write conflicts)
//   - Separate NSE & MCX Risk Settings (TP1 R:R & Early Breakeven per market)
//   - Full Admin-Controlled Strategy Manager (Red Bar, Early Bird, Mid-Day + Instrument/Limit/Filter/Stealth controls)
//   - Admin Broadcast Notice Banner (ON/OFF + Text) & User Self-Service Change Password
//   - Option Chain Delta & IV Passthrough + 1m Live OI Engine
//   - Preserves all v21.0 features: Auto-Kick Single Device, Reset Session, Dynamic Plans & UPI QR Signup,
//     3D Market Hub Permissions, Stealth AI, 4096-token Gemini, NSE/MCX SL Post-Mortem & Webhook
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

const DEFAULT_STRATEGIES = {
  red_bar: {
    enabled: true,
    name: "Red Bar Strategy",
    markets: "BOTH",
    instruments: ["STOCK", "INDEX", "FUTURE", "OPTION", "COMMODITY"],
    max_per_symbol: 1,
    use_filters: false,
    show_name_to_users: true,
    be_rr: 1.0,
    ema10_exit_after_be: true,
    cutoff_ist: "12:30",
    retest_bars: 8
  },
  early_bird: {
    enabled: true,
    name: "Early Bird Strategy",
    markets: "BOTH",
    instruments: ["STOCK", "INDEX", "FUTURE", "OPTION", "COMMODITY"],
    max_per_symbol: 1,
    use_filters: false,
    show_name_to_users: true,
    be_rr: 1.0,
    ema10_exit_after_be: true,
    retest_bars: 8
  },
  mid_day: {
    enabled: true,
    name: "Mid-Day Strategy",
    markets: "NSE",
    instruments: ["STOCK", "INDEX", "FUTURE", "OPTION"],
    max_per_symbol: 1,
    use_filters: false,
    show_name_to_users: true,
    be_rr: 1.0,
    ema10_exit_after_be: true,
    ref_start: "12:45",
    ref_end: "13:15",
    retest_bars: 8
  }
};

const DEFAULT_CONFIG = {
  config_version: 1,
  sentiment_mode: "ALL",
  top_sectors: 5,
  min_rvol: 0.0,
  risk_per_trade: 1000,
  // Legacy fallback + separate NSE & MCX risk controls
  tp1_rr: 2.0,
  early_be_rr: 0.0,
  nse_tp1_rr: 2.0,
  nse_early_be_rr: 1.0,
  mcx_tp1_rr: 1.5,
  mcx_early_be_rr: 1.0,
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
  // Broadcast notice banner
  notice_enabled: false,
  notice_text: "",
  notice_type: "INFO",
  // Strategy Manager
  strategies: DEFAULT_STRATEGIES,
  // Subscription & UPI Settings
  signup_enabled: true,
  upi_id: "",
  upi_payee_name: "MoneyFlow Analytics",
  support_contact: "",
  plans: DEFAULT_PLANS,
  // Admin-only Stealth AI controls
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
const sleep = ms => new Promise(r => setTimeout(r, ms));

// --- MARKET ACCESS, PLANS & STRATEGIES HELPERS ---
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
function sanitizeStrategies(inc) {
  const validInst = new Set(["STOCK", "INDEX", "FUTURE", "OPTION", "COMMODITY"]);
  const out = {};
  for (const key of ["red_bar", "early_bird", "mid_day"]) {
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
      use_filters: src.use_filters !== undefined ? Boolean(src.use_filters) : def.use_filters,
      show_name_to_users: src.show_name_to_users !== undefined ? Boolean(src.show_name_to_users) : def.show_name_to_users,
      be_rr: Math.min(3.0, Math.max(0.5, Number(src.be_rr ?? def.be_rr) || 1.0)),
      ema10_exit_after_be: src.ema10_exit_after_be !== undefined ? Boolean(src.ema10_exit_after_be) : def.ema10_exit_after_be,
      retest_bars: Math.min(20, Math.max(2, Math.round(Number(src.retest_bars ?? def.retest_bars)) || 8))
    };
    if (key === "red_bar") out[key].cutoff_ist = String(src.cutoff_ist || def.cutoff_ist).trim();
    if (key === "mid_day") {
      out[key].ref_start = String(src.ref_start || def.ref_start).trim();
      out[key].ref_end = String(src.ref_end || def.ref_end).trim();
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
  const t = String(item.Type || "").toUpperCase();
  const sym = String(item.Symbol || item.symbol || "").trim().toUpperCase();
  const sec = String(item.Sector || "").toUpperCase();
  const cat = String(item.Option_Category || "").toUpperCase();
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

// --- STEALTH SANITIZERS (HIDES AI & OPTIONAL STRATEGY NAMES FROM USERS) ---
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
    }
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
    out.push(stripAiFromSignal(s, cfg?.strategies));
  }
  return out;
}

// --- PASSWORD HASHING & HMAC SESSION TOKENS ---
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

// --- FERNET ENCRYPTION ---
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

// --- GITHUB REST HELPERS WITH HTTP 409 AUTO-RETRY ---
function ghHdr() {
  const h = { Accept: "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "MoneyFlow-v22.0" };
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
  let fileSha = sha || (await ghGet(fn)).sha;
  for (let attempt = 1; attempt <= 3; attempt++) {
    const body = { message: msg, content: Buffer.from(str, "utf8").toString("base64"), branch: "main" };
    if (fileSha) body.sha = fileSha;
    const r = await fetch(`https://api.github.com/repos/${GITHUB_REPO}/contents/${fn}`, {
      method: "PUT", headers: { ...ghHdr(), "Content-Type": "application/json" }, body: JSON.stringify(body)
    });
    if (r.ok) return { ok: true };
    if (r.status === 409 && attempt < 3) {
      await sleep(160 * attempt + Math.floor(Math.random() * 140));
      fileSha = (await ghGet(fn)).sha;
      continue;
    }
    return { ok: false, error: `GitHub HTTP ${r.status}` };
  }
  return { ok: false, error: "GitHub write conflict after retries" };
}
// Atomic read-modify-write helper for JSON arrays (prevents losing concurrent logins/signups on HTTP 409)
async function ghMutateJsonArray(fn, mutatorFn, msg) {
  if (!GITHUB_TOKEN) return { ok: false, error: "GITHUB_TOKEN missing" };
  for (let attempt = 1; attempt <= 4; attempt++) {
    const { text, sha } = await ghGet(fn);
    const arr = safeJsonParse(text, []);
    const list = Array.isArray(arr) ? arr : [];
    const res = mutatorFn(list);
    if (res && res.abort) return res;
    const nextList = (res && Array.isArray(res.next)) ? res.next : list;
    const body = { message: msg, content: Buffer.from(JSON.stringify(nextList, null, 2), "utf8").toString("base64"), branch: "main" };
    if (sha) body.sha = sha;
    const r = await fetch(`https://api.github.com/repos/${GITHUB_REPO}/contents/${fn}`, {
      method: "PUT", headers: { ...ghHdr(), "Content-Type": "application/json" }, body: JSON.stringify(body)
    });
    if (r.ok) return { ok: true, data: nextList, meta: res };
    if (r.status === 409 && attempt < 4) {
      await sleep(140 * attempt + Math.floor(Math.random() * 180));
      continue;
    }
    return { ok: false, error: `GitHub HTTP ${r.status}` };
  }
  return { ok: false, error: "Busy, please retry in a moment." };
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
  merged.strategies = sanitizeStrategies(merged.strategies);
  if (merged.nse_tp1_rr == null) merged.nse_tp1_rr = merged.tp1_rr ?? 2.0;
  if (merged.nse_early_be_rr == null) merged.nse_early_be_rr = merged.early_be_rr ?? 1.0;
  if (merged.mcx_tp1_rr == null) merged.mcx_tp1_rr = merged.tp1_rr ?? 1.5;
  if (merged.mcx_early_be_rr == null) merged.mcx_early_be_rr = merged.early_be_rr ?? 1.0;
  cachedCfg = { data: merged, ts: Date.now() };
  return merged;
}
async function loadUsers(fresh = false) {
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
    if (!u.active_sid) return { ok: false, error: "Session reset by Admin. Please login again." };
    if (!sess.sid || u.active_sid !== sess.sid) return { ok: false, error: "Logged out: Your account was logged in on another device." };
    return {
      ok: true, role: "user", username: u.username, expiry: u.expiry || "",
      sid: sess.sid, market_access: normMarketAccess(u.market_access)
    };
  }
  return { ok: false, error: "Invalid session." };
}

// --- UPSTOX QUOTES & 1M LIVE OI (WITH DELTA & IV PASSTHROUGH) ---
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
  const out = {}, uniq = [...new Set(keys.filter(Boolean))];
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
  const baseData = await loadPortalBase(false), baseOc = baseData?.option_chain_bias;
  if (!baseOc || typeof baseOc !== "object" || !Object.keys(baseOc).length) return { ok: false, error: "Base option chain not ready yet." };
  if (!tok) return { ok: true, option_chain_bias: baseOc, updated_at_ist: baseData.updated_at_ist || istNow().short, source: "Snapshot", cached: true };

  const ikeys = [], ikMap = baseData.instrument_keys || {};
  for (const [sym, oc] of Object.entries(baseOc)) {
    if (!oc || !Array.isArray(oc.strikes)) continue;
    const spotKey = oc.spot_ikey || ikMap[sym]; if (spotKey) ikeys.push(spotKey);
    for (const st of oc.strikes) { if (st.ce_ikey) ikeys.push(st.ce_ikey); if (st.pe_ikey) ikeys.push(st.pe_ikey); }
  }
  if (!ikeys.length) return { ok: true, option_chain_bias: baseOc, updated_at_ist: baseData.updated_at_ist || istNow().short, source: "Snapshot", cached: true };

  const qmap = await upQuotesFull(ikeys, tok), tsIst = istNow().short, updated = {};
  for (const [sym, oc] of Object.entries(baseOc)) {
    if (!oc || !Array.isArray(oc.strikes)) continue;
    const sq = (oc.spot_ikey || ikMap[sym]) ? qmap[oc.spot_ikey || ikMap[sym]] : null;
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
        ce_ltp: ceLtp, ce_oi: Math.round(ceOi), ce_chg: ceChg, ce_prev_oi: Math.round(cePrev),
        ce_open_oi: Math.round(ceOpen), ce_peak_oi: Math.round(cePeak), ce_fade_pct: cePeak > 0 ? +(((cePeak - ceOi) / cePeak) * 100).toFixed(1) : 0,
        pe_ltp: peLtp, pe_oi: Math.round(peOi), pe_chg: peChg, pe_prev_oi: Math.round(pePrev),
        pe_open_oi: Math.round(peOpen), pe_peak_oi: Math.round(pePeak), pe_fade_pct: pePeak > 0 ? +(((pePeak - peOi) / pePeak) * 100).toFixed(1) : 0
      };
    });

    let atmStrike = oc.atm_strike;
    if (spot > 0 && nextStrikes.length) {
      let bestDist = Infinity;
      for (const s of nextStrikes) { const d = Math.abs(s.strike - spot); if (d < bestDist) { bestDist = d; atmStrike = s.strike; } }
      nextStrikes.forEach(s => { s.is_atm = (s.strike === atmStrike); });
    }
    const supRow = nextStrikes.reduce((a, b) => (b.pe_oi > (a?.pe_oi ?? -1) ? b : a), nextStrikes[0]);
    const resRow = nextStrikes.reduce((a, b) => (b.ce_oi > (a?.ce_oi ?? -1) ? b : a), nextStrikes[0]);
    const resPeakRow = nextStrikes.reduce((a, b) => (b.ce_peak_oi > (a?.ce_peak_oi ?? -1) ? b : a), nextStrikes[0]);
    const supPeakRow = nextStrikes.reduce((a, b) => (b.pe_peak_oi > (a?.pe_peak_oi ?? -1) ? b : a), nextStrikes[0]);
    const callUnwind = Boolean(resPeakRow && resPeakRow.ce_peak_oi > 0 && resPeakRow.ce_fade_pct >= 15);
    const putUnwind  = Boolean(supPeakRow && supPeakRow.pe_peak_oi > 0 && supPeakRow.pe_fade_pct >= 15);
    let trapAlert = "", trapNote = "";
    if (callUnwind && (!putUnwind || resPeakRow.ce_fade_pct >= supPeakRow.pe_fade_pct)) { trapAlert = "CALL_UNWINDING"; trapNote = `${resPeakRow.strike} CE -${resPeakRow.ce_fade_pct}% from Peak`; }
    else if (putUnwind) { trapAlert = "PUT_UNWINDING"; trapNote = `${supPeakRow.strike} PE -${supPeakRow.pe_fade_pct}% from Peak`; }
    const pcr = ceOiTot > 0 ? +(peOiTot / ceOiTot).toFixed(2) : 0;
    let bias = "NEUTRAL";
    if ((pcr >= 1.15 && peChgTot >= ceChgTot) || (peChgTot > ceChgTot * 1.25 && pcr >= 0.90)) bias = "BULLISH";
    else if ((pcr <= 0.85 && ceChgTot >= peChgTot) || (ceChgTot > peChgTot * 1.25 && pcr <= 1.10)) bias = "BEARISH";
    updated[sym] = {
      ...oc, spot, atm_strike: atmStrike, pcr, ce_oi_total: Math.round(ceOiTot), pe_oi_total: Math.round(peOiTot),
      ce_oi_chg_total: Math.round(ceChgTot), pe_oi_chg_total: Math.round(peChgTot), bias,
      support_strike: supRow?.strike ?? atmStrike, support_oi: supRow?.pe_oi ?? 0, support_open_oi: supRow?.pe_open_oi ?? 0, support_peak_oi: supRow?.pe_peak_oi ?? 0, support_fade_pct: supRow?.pe_fade_pct ?? 0,
      resistance_strike: resRow?.strike ?? atmStrike, resistance_oi: resRow?.ce_oi ?? 0, resistance_open_oi: resRow?.ce_open_oi ?? 0, resistance_peak_oi: resRow?.ce_peak_oi ?? 0, resistance_fade_pct: resRow?.ce_fade_pct ?? 0,
      call_unwinding: callUnwind, put_unwinding: putUnwind, trap_alert: trapAlert, trap_note: trapNote, timestamp_ist: tsIst, strikes: nextStrikes
    };
  }
  cachedLiveOi = { data: updated, ts: Date.now(), date_iso: todayIso, updated_at_ist: tsIst };
  return { ok: true, option_chain_bias: updated, updated_at_ist: tsIst, source: "Upstox Live 1m", cached: false };
}

const YF_MAP = {
  "NIFTY 50":"^NSEI","BANK NIFTY":"^NSEBANK","FIN NIFTY":"NIFTY_FIN_SERVICE.NS","MIDCAP NIFTY":"NIFTY_MID_SELECT.NS",
  "SENSEX":"^BSESN","INDIA VIX":"^INDIAVIX","NIFTY IT":"^CNXIT","NIFTY PHARMA":"^CNXPHARMA","NIFTY AUTO":"^CNXAUTO",
  "NIFTY METAL":"^CNXMETAL","NIFTY FMCG":"^CNXFMCG","NIFTY ENERGY":"^CNXENERGY","NIFTY PSU BANK":"^CNXPSUBANK","NIFTY REALTY":"^CNXREALTY",
  "GOLD (COMEX)":"GC=F","CRUDEOIL (NYMEX)":"CL=F","NATURALGAS (NYMEX)":"NG=F"
};
async function yfQuotes(syms) {
  const out = {}, valid = syms.filter(s => YF_MAP[s] || (!s.includes("(MCX)") && !/\d+(CE|PE)$/i.test(s) && !s.includes(" "))).slice(0, 28);
  await Promise.all(valid.map(async s => {
    try {
      const r = await fetch(`https://query1.finance.yahoo.com/v8/finance/chart/${encodeURIComponent(YF_MAP[s] || s + ".NS")}?range=2d&interval=5m`, { headers: { "User-Agent": "Mozilla/5.0" } });
      const m = r.ok && (await r.json())?.chart?.result?.[0]?.meta;
      if (m?.regularMarketPrice) { const ltp = +m.regularMarketPrice, pc = +(m.chartPreviousClose || m.previousClose || ltp); out[s] = { ltp: +ltp.toFixed(3), chg_pct: +(pc > 0 ? ((ltp - pc) / pc) * 100 : 0).toFixed(2) }; }
    } catch (e) {}
  }));
  return out;
}

// --- LEVEL 2 SL POST-MORTEM ---
function summarizeJournalForPostMortem(allRows, lookbackDays = 7, marketScope = "ALL") {
  const scope = ["ALL", "NSE", "MCX"].includes(String(marketScope || "ALL").toUpperCase()) ? String(marketScope || "ALL").toUpperCase() : "ALL";
  const todayMs = Date.parse(istTodayIso() + "T00:00:00Z"), cutoff = todayMs - Math.max(0, lookbackDays - 1) * 86400000;
  const rows = allRows.filter(r => {
    if (scope === "MCX" && !isMcxItem(r)) return false;
    if (scope === "NSE" && isMcxItem(r)) return false;
    if (lookbackDays >= 999) return true;
    const ms = parseDispDateMs(r.Date_IST); return ms == null || ms >= cutoff;
  });
  const closed = rows.filter(r => ["SL HIT","TP 1 HIT","TP 2 HIT","BE EXIT","EOD CLOSED"].includes(String(r.Entry_Status || "").toUpperCase()));
  const slRows = closed.filter(r => String(r.Entry_Status || "").toUpperCase() === "SL HIT");
  const tpRows = closed.filter(r => String(r.Entry_Status || "").toUpperCase().includes("TP"));
  const bucketStats = (arr, fn) => {
    const map = {};
    for (const r of arr) {
      const k = fn(r); if (!k) continue;
      map[k] = map[k] || { total: 0, tp: 0, sl: 0 }; map[k].total++;
      const st = String(r.Entry_Status || "").toUpperCase();
      if (st.includes("TP")) map[k].tp++; if (st === "SL HIT") map[k].sl++;
    }
    return Object.entries(map).map(([k, v]) => ({ key: k, ...v, win_rate: (v.tp + v.sl) ? +(v.tp / (v.tp + v.sl) * 100).toFixed(1) : null })).sort((a, b) => b.sl - a.sl);
  };
  let nearMissCount = 0, avgMaxR = 0, maxRCount = 0;
  for (const r of slRows) {
    const risk = Math.abs(parseFloat(r.Entry_Price_5EMA || r.Signal_Price) - parseFloat(r.SL)), mv = parseFloat(r.Max_Move_Pts);
    if (!isNaN(risk) && risk > 0 && !isNaN(mv)) { const ra = mv / risk; avgMaxR += ra; maxRCount++; if (ra >= 1.0) nearMissCount++; }
  }
  return {
    market_scope: scope, lookback_days: lookbackDays, total_signals: rows.length, closed_trades: closed.length,
    tp_hits: tpRows.length, sl_hits: slRows.length,
    win_rate_pct: (tpRows.length + slRows.length) ? +((tpRows.length / (tpRows.length + slRows.length)) * 100).toFixed(1) : 0,
    near_miss_sl_count: nearMissCount, avg_max_r_on_sl: maxRCount ? +(avgMaxR / maxRCount).toFixed(2) : 0,
    by_sector: bucketStats(closed, r => r.Sector || "Others").slice(0, 8),
    by_time: bucketStats(closed, r => { const m = String(r.Candle_Time_IST || "").match(/(\d{1,2}):(\d{2})/); if (!m) return "Unknown"; const hh = +m[1]; return hh < 10 ? "09:15-10:00 (Open)" : hh < 12 ? "10:00-12:00 (Trend)" : hh < 14 ? "12:00-14:00 (Midday)" : hh < 16 ? "14:00-15:30 (Close)" : "16:00-23:55 (MCX Eve)"; }),
    by_adx: bucketStats(closed, r => { const a = parseFloat(r.ADX); return isNaN(a) ? "N/A" : a < 20 ? "ADX 15-20" : a < 28 ? "ADX 20-28" : "ADX 28+"; }),
    by_rvol: bucketStats(closed, r => { const rv = parseFloat(r.R_Factor); return isNaN(rv) ? "N/A" : rv < 1 ? "RVOL <1x" : rv < 1.8 ? "RVOL 1-1.8x" : "RVOL 1.8x+"; }),
    recent_sl_samples: slRows.slice(0, 12).map(r => ({ date: r.Date_IST, time: r.Candle_Time_IST, sym: r.Symbol, sector: r.Sector, side: r.Side, adx: r.ADX, rvol: r.R_Factor, max_move: r.Max_Move_Pts }))
  };
}
function buildFallbackPostMortem(stats, lang) {
  const mLbl = stats.market_scope === "NSE" ? "NSE Only" : (stats.market_scope === "MCX" ? "MCX Only" : "All Markets");
  return lang === "EN"
    ? `### SL Post-Mortem — ${mLbl} (${stats.lookback_days}d)\n- **Closed:** ${stats.closed_trades} | **TP:** ${stats.tp_hits} | **SL:** ${stats.sl_hits} | **WR:** ${stats.win_rate_pct}%\n- **Near-Miss SLs (>=1R):** ${stats.near_miss_sl_count} (Avg Max Move: ${stats.avg_max_r_on_sl}R)`
    : `### SL পোস্ট-মর্টেম — ${mLbl} (গত ${stats.lookback_days} দিন)\n- **ক্লোজড ট্রেড:** ${stats.closed_trades} | **TP:** ${stats.tp_hits} | **SL:** ${stats.sl_hits} | **Win Rate:** ${stats.win_rate_pct}%\n- **Near-Miss SL (>=1R):** ${stats.near_miss_sl_count}টি (গড় ম্যাক্স মুভ: ${stats.avg_max_r_on_sl}R)`;
}
async function runGeminiPostMortem(stats, aiBrain, lang) {
  if (!GEMINI_API_KEY) return { report: buildFallbackPostMortem(stats, lang), engine: "Quantitative Engine (Local)" };
  const prompt = [
    `Institutional risk coach auditing MoneyFlow trade journal (${stats.market_scope}).`,
    lang === "EN" ? "Write concisely in English (max 300 words)." : "Write clearly in Bengali (বাংলা, max 320 words), keeping SL/TP1/ADX/RVOL/BE in English.",
    "Use 4 short markdown sections: ### 1. Top SL Causes, ### 2. Near-Miss & TP1 Audit, ### 3. Parameter Suggestions, ### 4. Next Session Rules.",
    JSON.stringify(stats), aiBrain ? JSON.stringify(aiBrain) : ""
  ].join("\n");
  for (const model of ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite"]) {
    try {
      const r = await fetch(`https://generativelanguage.googleapis.com/v1beta/models/${model}:generateContent`, {
        method: "POST", headers: { "Content-Type": "application/json", "x-goog-api-key": GEMINI_API_KEY },
        body: JSON.stringify({ contents: [{ parts: [{ text: prompt }] }], generationConfig: { maxOutputTokens: 4096 } })
      });
      if (r.ok) {
        const j = await r.json(), parts = j?.candidates?.[0]?.content?.parts || [];
        const txt = (parts.filter(p => !p.thought && typeof p.text === "string").length ? parts.filter(p => !p.thought && typeof p.text === "string") : parts).map(p => p.text || "").join("").trim();
        if (txt) return { report: txt, engine: `Gemini AI (${model})` };
      }
    } catch (e) {}
  }
  return { report: buildFallbackPostMortem(stats, lang), engine: "Quantitative Fallback" };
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
  return ls.slice(1).map(l => { const v = parseCsvLine(l), o = {}; hs.forEach((h, i) => o[h] = (v[i] || "").trim()); if (!o.Trade_Tag) o.Trade_Tag = "Paper"; return o; });
}
const escCsv = v => { const s = v == null ? "" : String(v); return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s; };
const toCsv = rows => [JOURNAL_COLUMNS.join(","), ...rows.map(r => JOURNAL_COLUMNS.map(c => escCsv(r[c] ?? "")).join(","))].join("\n") + "\n";

async function sendTelegramChunks(text) {
  if (!TG_TOKEN || !TG_CHAT) return { ok: false, error: "Telegram credentials missing" };
  for (let i = 0; i < text.length; i += 3800) {
    const chunk = text.slice(i, i + 3800);
    let r = await fetch(`https://api.telegram.org/bot${TG_TOKEN}/sendMessage`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ chat_id: TG_CHAT, text: chunk, parse_mode: "Markdown" }) });
    if (r.status === 400) r = await fetch(`https://api.telegram.org/bot${TG_TOKEN}/sendMessage`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ chat_id: TG_CHAT, text: chunk }) });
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

      // 1. WEBHOOK
      if (req.query.action === "tv_webhook" || b.action === "tv_webhook") {
        const sec = String(req.query.secret || b.secret || "").trim();
        if (!sec || sec !== WEBHOOK_SECRET) return res.status(401).json({ ok: false, error: "Invalid webhook secret" });
        const rawSym = String(b.symbol || b.ticker || "").trim().toUpperCase(), sym = rawSym.replace(/^[A-Z]+:/, "").replace(/1!$/, "").trim();
        if (!sym) return res.status(400).json({ ok: false, error: "Symbol required" });
        const side = String(b.side || b.signal || "BUY").trim().toUpperCase().includes("SELL") ? "SELL" : "BUY";
        const price = Number(b.price || b.ltp || b.close || 0), rvolRaw = b.rvol !== undefined && b.rvol !== "" ? Number(b.rvol) : null;
        const assetType = detectAssetType(rawSym || sym, b.type || b.asset_type), now = istNow();
        const entry = {
          id: `${sym}|${side}|${Date.now()}`, ts: Date.now(), date_iso: istTodayIso(), Candle_IST: now.candle, Timestamp_IST: now.short,
          Symbol: sym, Raw_Symbol: rawSym || sym, Type: assetType, Sector: String(b.sector || "Indicator").trim(),
          Side: side, LTP: price > 0 ? +price.toFixed(2) : 0, Signal_Price: price > 0 ? +price.toFixed(2) : 0,
          Entry_Price_5EMA: price > 0 ? +price.toFixed(2) : null, Entry_Status: "INDICATOR",
          R_Factor: (rvolRaw !== null && !isNaN(rvolRaw) && rvolRaw > 0) ? +rvolRaw.toFixed(2) : null,
          Timeframe: String(b.tf || "5m").trim(), SL: b.sl !== undefined && b.sl !== "" ? +Number(b.sl).toFixed(2) : "",
          TP1: b.tp1 !== undefined && b.tp1 !== "" ? +Number(b.tp1).toFixed(2) : "", TP2: b.tp2 !== undefined && b.tp2 !== "" ? +Number(b.tp2).toFixed(2) : "",
          Setup_Grade: "TV", Setup_Score: "", Source: "TradingView Indicator", Alert_Note: String(b.note || "Webhook").trim()
        };
        const { text, sha } = await ghGet(TV_SIGNALS_FILE);
        const prev = safeJsonParse(text, { ver: 0, signals: [] });
        const arr = Array.isArray(prev) ? prev : (Array.isArray(prev.signals) ? prev.signals : []);
        const nextList = [entry, ...arr].slice(0, 120);
        const pr = await ghPut(TV_SIGNALS_FILE, JSON.stringify({ ver: entry.ts, signals: nextList }, null, 2), `Webhook ${sym} [skip ci]`, sha);
        if (!pr.ok) return res.status(500).json(pr);
        cachedTv = { data: nextList, ver: entry.ts, ts: Date.now() };
        return res.status(200).json({ ok: true, saved: entry });
      }

      // 2. PUBLIC SELF-SIGNUP / RENEWAL (WITH 409 RETRY)
      if (b.action === "submit_signup_request") {
        const cfg = await loadConfig(true);
        if (cfg.signup_enabled === false) return res.status(403).json({ ok: false, error: "Self-signup is paused by Admin." });
        if (!b.disclaimer_accepted) return res.status(400).json({ ok: false, error: "Please accept the educational disclaimer." });
        const reqType = String(b.req_type || "NEW").toUpperCase() === "RENEW" ? "RENEW" : "NEW";
        const uname = String(b.username || "").trim(), pw = String(b.password || "").trim(), phone = String(b.phone || "").trim();
        const utr = String(b.utr || "").trim().toUpperCase().replace(/\s+/g, "");
        const plan = sanitizePlans(cfg.plans).find(p => p.id === String(b.plan_id || "") && p.active !== false);
        if (!plan) return res.status(400).json({ ok: false, error: "Invalid plan." });
        if (!uname || uname.length < 3 || !/^[A-Za-z0-9._-]+$/.test(uname)) return res.status(400).json({ ok: false, error: "Username must be 3+ chars (no spaces)." });
        if (reqType === "NEW" && pw.length < 4) return res.status(400).json({ ok: false, error: "Password must be at least 4 characters." });
        if (phone.replace(/\D/g, "").length < 10) return res.status(400).json({ ok: false, error: "Enter valid 10-digit WhatsApp/Mobile number." });
        if (plan.price > 0 && utr.length < 6) return res.status(400).json({ ok: false, error: "Enter valid UPI UTR / Ref ID." });

        const { data: users } = await loadUsers(true);
        const existingUser = users.find(x => String(x.username).toLowerCase() === uname.toLowerCase());
        if (reqType === "NEW" && existingUser) return res.status(400).json({ ok: false, error: "Username already taken." });
        if (reqType === "RENEW" && !existingUser) return res.status(404).json({ ok: false, error: "Username not found for renewal." });

        const now = istNow();
        const entry = {
          id: `REQ-${Date.now().toString(36).toUpperCase()}`, req_type: reqType,
          username: reqType === "RENEW" ? existingUser.username : uname,
          password_hash: pw.length >= 4 ? hashPassword(pw) : "",
          phone, plan_id: plan.id, plan_name: plan.name, market_access: plan.market_access,
          days: plan.days, price: plan.price, utr: utr || "FREE", status: "PENDING",
          created_at: now.display, reviewed_at: "", reject_reason: ""
        };
        const mut = await ghMutateJsonArray(SIGNUP_REQ_FILE, list => {
          if (utr && list.some(r => String(r.utr || "").toUpperCase() === utr && r.status !== "REJECTED")) {
            return { abort: true, status: 400, error: "This UTR has already been submitted." };
          }
          if (list.some(r => r.status === "PENDING" && String(r.username).toLowerCase() === uname.toLowerCase())) {
            return { abort: true, status: 400, error: "Pending request already exists for this username." };
          }
          return { next: [entry, ...list].slice(0, 200) };
        }, `Signup request ${entry.username} [skip ci]`);
        if (mut.abort) return res.status(mut.status || 400).json({ ok: false, error: mut.error });
        if (!mut.ok) return res.status(500).json(mut);
        cachedReqs = { data: mut.data, sha: null, ts: Date.now() };
        await sendTelegramChunks(`💳 *New ${reqType} Request*\n👤 \`${entry.username}\` | 📱 \`${phone}\`\n📦 *${plan.name}* (${plan.market_access} • ${plan.days}d)\n💰 *₹${plan.price}* | UTR: \`${entry.utr}\`\n🕒 ${now.display}`).catch(() => {});
        return res.status(200).json({ ok: true, request_id: entry.id, message: `Request ${entry.id} submitted! Admin will activate shortly.` });
      }

      // 3. PUBLIC LOGIN (AUTO-KICK + HTTP 409 RETRY)
      if (b.action === "login") {
        if (b.login_type === "admin") {
          if (!b.pin || String(b.pin).trim() !== ADMIN_PIN) return res.status(401).json({ ok: false, error: "Invalid Admin PIN." });
          return res.status(200).json({ ok: true, role: "admin", username: "Admin", market_access: "BOTH", session_token: signSession({ role: "admin", username: "Admin" }) });
        }
        const uname = String(b.username || "").trim(), pw = String(b.password || "");
        if (!uname || !pw) return res.status(400).json({ ok: false, error: "Enter username and password." });
        const newSid = crypto.randomBytes(12).toString("hex");
        const dev = detectDevice(req.headers["user-agent"]), loginIst = istNow().short;
        const mut = await ghMutateJsonArray(USERS_FILE, list => {
          const u = list.find(x => String(x.username).toLowerCase() === uname.toLowerCase());
          if (!u || !verifyPassword(pw, u.password_hash)) return { abort: true, status: 401, error: "Invalid username or password." };
          if (u.active === false) return { abort: true, status: 403, error: "Your account is blocked." };
          if (isUserExpired(u)) return { abort: true, status: 403, error: `Your account expired on ${u.expiry}. Please renew.` };
          u.active_sid = newSid; u.last_login_ist = loginIst; u.last_device = dev;
          return { next: list, user: { username: u.username, expiry: u.expiry || "", market_access: normMarketAccess(u.market_access) } };
        }, `Login ${uname} [skip ci]`);
        if (mut.abort) return res.status(mut.status || 401).json({ ok: false, error: mut.error });
        if (!mut.ok) return res.status(500).json({ ok: false, error: mut.error });
        cachedUsers = { data: mut.data, sha: null, ts: Date.now() };
        const info = mut.meta.user;
        return res.status(200).json({
          ok: true, role: "user", username: info.username, expiry: info.expiry,
          market_access: info.market_access,
          session_token: signSession({ role: "user", username: info.username, sid: newSid })
        });
      }

      // 4. USER SELF-SERVICE LOGOUT & CHANGE PASSWORD
      if (b.action === "logout_user") {
        const auth = await authenticateRequest(req, b);
        if (auth.ok && auth.role === "user") {
          const mut = await ghMutateJsonArray(USERS_FILE, list => {
            const u = list.find(x => String(x.username).toLowerCase() === String(auth.username).toLowerCase());
            if (u && u.active_sid === auth.sid) u.active_sid = "";
            return { next: list };
          }, `Logout ${auth.username} [skip ci]`);
          if (mut.ok) cachedUsers = { data: mut.data, sha: null, ts: Date.now() };
        }
        return res.status(200).json({ ok: true });
      }

      if (b.action === "change_password") {
        const auth = await authenticateRequest(req, b);
        if (!auth.ok) return res.status(401).json({ ok: false, error: auth.error });
        if (auth.role !== "user") return res.status(400).json({ ok: false, error: "Admin PIN is managed in Vercel Env." });
        const curPw = String(b.current_password || ""), newPw = String(b.new_password || "").trim();
        if (newPw.length < 4) return res.status(400).json({ ok: false, error: "New password must be at least 4 characters." });
        const mut = await ghMutateJsonArray(USERS_FILE, list => {
          const u = list.find(x => String(x.username).toLowerCase() === String(auth.username).toLowerCase());
          if (!u) return { abort: true, status: 404, error: "User not found." };
          if (!verifyPassword(curPw, u.password_hash)) return { abort: true, status: 400, error: "Current password is incorrect." };
          u.password_hash = hashPassword(newPw);
          return { next: list };
        }, `Change password ${auth.username} [skip ci]`);
        if (mut.abort) return res.status(mut.status || 400).json({ ok: false, error: mut.error });
        if (!mut.ok) return res.status(500).json(mut);
        cachedUsers = { data: mut.data, sha: null, ts: Date.now() };
        return res.status(200).json({ ok: true, message: "Password updated successfully!" });
      }

      // 5. ADMIN-ONLY POST ACTIONS
      const auth = await authenticateRequest(req, b);
      if (!auth.ok) return res.status(401).json({ ok: false, error: auth.error });
      if (auth.role !== "admin") return res.status(403).json({ ok: false, error: "Admin permission required." });

      if (b.action === "list_signup_requests") {
        const { data: reqs } = await loadSignupRequests(true);
        return res.status(200).json({ ok: true, requests: reqs.map(({ password_hash, ...safe }) => safe) });
      }

      if (b.action === "approve_signup_request") {
        const rid = String(b.request_id || "").trim();
        const { data: reqs } = await loadSignupRequests(true);
        const reqObj = reqs.find(x => x.id === rid);
        if (!reqObj) return res.status(404).json({ ok: false, error: "Request not found." });
        if (reqObj.status !== "PENDING") return res.status(400).json({ ok: false, error: `Already ${reqObj.status}.` });
        const days = Math.min(3650, Math.max(1, Math.round(Number(b.days || reqObj.days || 30))));
        const mAccess = normMarketAccess(b.market_access || reqObj.market_access);
        const todayIso = istTodayIso(), nowDisp = istNow().display;
        let newExpiry = "";
        const mutU = await ghMutateJsonArray(USERS_FILE, list => {
          const u = list.find(x => String(x.username).toLowerCase() === String(reqObj.username).toLowerCase());
          if (u) {
            const baseIso = (u.expiry && u.expiry > todayIso) ? u.expiry : todayIso;
            newExpiry = addDaysToIso(baseIso, days);
            u.expiry = newExpiry; u.market_access = mAccess; u.active = true; u.phone = reqObj.phone || u.phone || "";
            if (reqObj.password_hash) u.password_hash = reqObj.password_hash;
            u.note = `Ph: ${reqObj.phone} | Renewed ₹${reqObj.price} (${reqObj.utr})`;
          } else {
            if (!reqObj.password_hash) return { abort: true, status: 400, error: "Password missing." };
            newExpiry = addDaysToIso(todayIso, days);
            list.push({
              username: reqObj.username, password_hash: reqObj.password_hash, active: true, expiry: newExpiry,
              market_access: mAccess, phone: reqObj.phone || "", active_sid: "", last_login_ist: "", last_device: "",
              note: `Ph: ${reqObj.phone} | ₹${reqObj.price} (${reqObj.utr})`, created_at: nowDisp
            });
          }
          return { next: list };
        }, `Approve ${reqObj.username} [skip ci]`);
        if (mutU.abort) return res.status(mutU.status || 400).json({ ok: false, error: mutU.error });
        if (!mutU.ok) return res.status(500).json(mutU);
        cachedUsers = { data: mutU.data, sha: null, ts: Date.now() };
        const mutR = await ghMutateJsonArray(SIGNUP_REQ_FILE, list => {
          const rItem = list.find(x => x.id === rid);
          if (rItem) { rItem.status = "APPROVED"; rItem.reviewed_at = nowDisp; rItem.approved_expiry = newExpiry; }
          return { next: list };
        }, `Mark approved ${rid} [skip ci]`);
        if (mutR.ok) cachedReqs = { data: mutR.data, sha: null, ts: Date.now() };
        return res.status(200).json({ ok: true, username: reqObj.username, phone: reqObj.phone || "", expiry: newExpiry, market_access: mAccess });
      }

      if (b.action === "reject_signup_request") {
        const rid = String(b.request_id || "").trim(), reason = String(b.reason || "Payment not verified").trim().slice(0, 120);
        const mut = await ghMutateJsonArray(SIGNUP_REQ_FILE, list => {
          const rItem = list.find(x => x.id === rid);
          if (!rItem) return { abort: true, status: 404, error: "Not found." };
          rItem.status = "REJECTED"; rItem.reject_reason = reason; rItem.reviewed_at = istNow().display;
          return { next: list };
        }, `Reject ${rid} [skip ci]`);
        if (mut.abort) return res.status(404).json({ ok: false, error: mut.error });
        if (mut.ok) cachedReqs = { data: mut.data, sha: null, ts: Date.now() };
        return res.status(mut.ok ? 200 : 500).json(mut);
      }

      if (b.action === "delete_signup_request") {
        const rid = String(b.request_id || "").trim();
        const mut = await ghMutateJsonArray(SIGNUP_REQ_FILE, list => ({ next: list.filter(x => x.id !== rid) }), `Delete ${rid} [skip ci]`);
        if (mut.ok) cachedReqs = { data: mut.data, sha: null, ts: Date.now() };
        return res.status(mut.ok ? 200 : 500).json(mut);
      }

      if (b.action === "reset_user_session") {
        const uname = String(b.username || "").trim();
        const mut = await ghMutateJsonArray(USERS_FILE, list => {
          const u = list.find(x => String(x.username).toLowerCase() === uname.toLowerCase());
          if (!u) return { abort: true, status: 404, error: "User not found." };
          u.active_sid = ""; return { next: list };
        }, `Reset session ${uname} [skip ci]`);
        if (mut.abort) return res.status(404).json({ ok: false, error: mut.error });
        if (mut.ok) cachedUsers = { data: mut.data, sha: null, ts: Date.now() };
        return res.status(mut.ok ? 200 : 500).json(mut);
      }

      if (b.action === "save_config") {
        const cur = await loadConfig(true), inc = b.config || {};
        const clamp = (v, min, max, fb) => { const n = Number(v); return isNaN(n) ? fb : +Math.min(max, Math.max(min, n)).toFixed(2); };
        const nextCfg = {
          config_version: Date.now(),
          sentiment_mode: ["AUTO", "BULLISH", "BEARISH", "ALL"].includes(String(inc.sentiment_mode).toUpperCase()) ? String(inc.sentiment_mode).toUpperCase() : cur.sentiment_mode,
          top_sectors: Math.min(10, Math.max(1, Number(inc.top_sectors || cur.top_sectors))),
          min_rvol: clamp(inc.min_rvol ?? cur.min_rvol, 0, 10, 0),
          risk_per_trade: Math.max(100, Number(inc.risk_per_trade || cur.risk_per_trade || 1000)),
          tp1_rr: clamp(inc.nse_tp1_rr ?? inc.tp1_rr ?? cur.tp1_rr, 1, 4, 2.0),
          early_be_rr: clamp(inc.nse_early_be_rr ?? inc.early_be_rr ?? cur.early_be_rr, 0, 3, 1.0),
          nse_tp1_rr: clamp(inc.nse_tp1_rr ?? cur.nse_tp1_rr, 1, 4, 2.0),
          nse_early_be_rr: clamp(inc.nse_early_be_rr ?? cur.nse_early_be_rr, 0, 3, 1.0),
          mcx_tp1_rr: clamp(inc.mcx_tp1_rr ?? cur.mcx_tp1_rr, 1, 4, 1.5),
          mcx_early_be_rr: clamp(inc.mcx_early_be_rr ?? cur.mcx_early_be_rr, 0, 3, 1.0),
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
          // Notice Banner
          notice_enabled: inc.notice_enabled !== undefined ? Boolean(inc.notice_enabled) : Boolean(cur.notice_enabled),
          notice_text: inc.notice_text !== undefined ? String(inc.notice_text).trim().slice(0, 260) : String(cur.notice_text || ""),
          notice_type: ["INFO", "WARN", "ALERT"].includes(String(inc.notice_type || cur.notice_type || "INFO").toUpperCase()) ? String(inc.notice_type || cur.notice_type || "INFO").toUpperCase() : "INFO",
          // Strategy Manager
          strategies: inc.strategies !== undefined ? sanitizeStrategies(inc.strategies) : sanitizeStrategies(cur.strategies),
          // Plans & UPI
          signup_enabled: inc.signup_enabled !== undefined ? Boolean(inc.signup_enabled) : (cur.signup_enabled !== false),
          upi_id: inc.upi_id !== undefined ? String(inc.upi_id).trim() : String(cur.upi_id || ""),
          upi_payee_name: inc.upi_payee_name !== undefined ? String(inc.upi_payee_name).trim() : String(cur.upi_payee_name || "MoneyFlow Analytics"),
          support_contact: inc.support_contact !== undefined ? String(inc.support_contact).trim() : String(cur.support_contact || ""),
          plans: inc.plans !== undefined ? sanitizePlans(inc.plans) : sanitizePlans(cur.plans),
          // Stealth AI
          ai_ml_enabled: inc.ai_ml_enabled !== undefined ? Boolean(inc.ai_ml_enabled) : Boolean(cur.ai_ml_enabled),
          ai_ml_mode: ["SHADOW", "STEALTH_FILTER"].includes(String(inc.ai_ml_mode || "").toUpperCase()) ? String(inc.ai_ml_mode).toUpperCase() : (cur.ai_ml_mode || "SHADOW"),
          ai_min_win_prob: Math.min(90, Math.max(20, Math.round(Number(inc.ai_min_win_prob ?? cur.ai_min_win_prob ?? 55)))),
          ai_postmortem_enabled: inc.ai_postmortem_enabled !== undefined ? Boolean(inc.ai_postmortem_enabled) : Boolean(cur.ai_postmortem_enabled),
          ai_postmortem_lang: ["BN", "EN"].includes(String(inc.ai_postmortem_lang || "").toUpperCase()) ? String(inc.ai_postmortem_lang).toUpperCase() : (cur.ai_postmortem_lang || "BN")
        };
        const pr = await ghPut(CONFIG_FILE, JSON.stringify(nextCfg, null, 2), "Admin global v22 config update [skip ci]");
        if (pr.ok) { cachedCfg = { data: nextCfg, ts: Date.now() }; return res.status(200).json({ ok: true, config: nextCfg }); }
        return res.status(500).json(pr);
      }

      if (b.action === "list_users") {
        const { data: users } = await loadUsers(true);
        return res.status(200).json({
          ok: true,
          users: users.map(u => ({
            username: u.username, active: u.active !== false, expiry: u.expiry || "", expired: isUserExpired(u),
            market_access: normMarketAccess(u.market_access), phone: u.phone || "",
            has_active_session: Boolean(u.active_sid), last_login_ist: u.last_login_ist || "",
            last_device: u.last_device || "", note: u.note || "", created_at: u.created_at || ""
          }))
        });
      }

      if (b.action === "add_user") {
        const uname = String(b.username || "").trim(), pw = String(b.password || "").trim(), expiry = String(b.expiry || "").trim();
        if (uname.length < 3) return res.status(400).json({ ok: false, error: "Username must be 3+ chars." });
        if (pw.length < 4) return res.status(400).json({ ok: false, error: "Password must be 4+ chars." });
        const mut = await ghMutateJsonArray(USERS_FILE, list => {
          if (list.some(x => String(x.username).toLowerCase() === uname.toLowerCase())) return { abort: true, status: 400, error: "Username already exists." };
          list.push({ username: uname, password_hash: hashPassword(pw), active: true, expiry, market_access: normMarketAccess(b.market_access), phone: String(b.phone || "").trim(), active_sid: "", last_login_ist: "", last_device: "", note: String(b.note || "").trim(), created_at: istNow().display });
          return { next: list };
        }, `Add user ${uname} [skip ci]`);
        if (mut.abort) return res.status(400).json({ ok: false, error: mut.error });
        if (mut.ok) cachedUsers = { data: mut.data, sha: null, ts: Date.now() };
        return res.status(mut.ok ? 200 : 500).json(mut);
      }

      if (b.action === "update_user") {
        const uname = String(b.username || "").trim();
        const mut = await ghMutateJsonArray(USERS_FILE, list => {
          const u = list.find(x => String(x.username).toLowerCase() === uname.toLowerCase());
          if (!u) return { abort: true, status: 404, error: "User not found." };
          if (typeof b.active === "boolean") { u.active = b.active; if (!b.active) u.active_sid = ""; }
          if (typeof b.expiry === "string") u.expiry = b.expiry.trim();
          if (typeof b.note === "string") u.note = b.note.trim();
          if (typeof b.phone === "string") u.phone = b.phone.trim();
          if (b.market_access !== undefined) u.market_access = normMarketAccess(b.market_access);
          if (b.new_password && String(b.new_password).trim().length >= 4) { u.password_hash = hashPassword(String(b.new_password).trim()); u.active_sid = ""; }
          return { next: list };
        }, `Update user ${uname} [skip ci]`);
        if (mut.abort) return res.status(404).json({ ok: false, error: mut.error });
        if (mut.ok) cachedUsers = { data: mut.data, sha: null, ts: Date.now() };
        return res.status(mut.ok ? 200 : 500).json(mut);
      }

      if (b.action === "delete_user") {
        const uname = String(b.username || "").trim();
        const mut = await ghMutateJsonArray(USERS_FILE, list => ({ next: list.filter(x => String(x.username).toLowerCase() !== uname.toLowerCase()) }), `Delete ${uname} [skip ci]`);
        if (mut.ok) cachedUsers = { data: mut.data, sha: null, ts: Date.now() };
        return res.status(mut.ok ? 200 : 500).json(mut);
      }

      if (b.action === "ai_postmortem") {
        const cfg = await loadConfig(true);
        if (!cfg.ai_postmortem_enabled) return res.status(400).json({ ok: false, error: "SL Post-Mortem is OFF." });
        const days = Math.min(999, Math.max(1, Number(b.lookback_days || 7)));
        const scope = ["ALL","NSE","MCX"].includes(String(b.market_scope || "ALL").toUpperCase()) ? String(b.market_scope || "ALL").toUpperCase() : "ALL";
        const lang = ["BN","EN"].includes(String(b.lang || cfg.ai_postmortem_lang || "BN").toUpperCase()) ? String(b.lang || cfg.ai_postmortem_lang || "BN").toUpperCase() : "BN";
        const [{ text }, pBase] = await Promise.all([ghGet(JOURNAL_FILE), loadPortalBase(false)]);
        const rows = text ? parseCsv(text) : [];
        if (!rows.length) return res.status(200).json({ ok: true, report: "No trades in journal yet.", stats: null, market_scope: scope, engine: "None" });
        const stats = summarizeJournalForPostMortem(rows, days, scope);
        const aiRes = await runGeminiPostMortem(stats, pBase?.ai_brain || null, lang);
        const savedObj = { ok: true, generated_at_ist: istNow().display, engine: aiRes.engine, gemini_connected: Boolean(GEMINI_API_KEY), lookback_days: days, market_scope: scope, lang, stats, report: aiRes.report };
        cachedPm = { data: savedObj, ts: Date.now() };
        await ghPut(AI_PM_FILE, JSON.stringify(savedObj, null, 2), `Save ${scope} Post-Mortem [skip ci]`).catch(() => {});
        return res.status(200).json(savedObj);
      }

      if (b.action === "send_postmortem_telegram") {
        const rep = String(b.report || "").trim();
        if (!rep) return res.status(400).json({ ok: false, error: "No report." });
        const sent = await sendTelegramChunks(`🧠 *MoneyFlow SL Post-Mortem*\n${rep}`);
        return res.status(sent.ok ? 200 : 500).json(sent);
      }

      if (b.action === "get_scan_status") {
        try {
          const r = await fetch(`https://api.github.com/repos/${GITHUB_REPO}/actions/runs?per_page=5&t=${Date.now()}`, { headers: ghHdr() });
          if (!r.ok) return res.status(200).json({ ok: false, runs: [] });
          const j = await r.json();
          return res.status(200).json({ ok: true, runs: (j.workflow_runs || []).slice(0, 5).map(run => ({ id: run.id, name: run.name || "Scanner", event: run.event || "", status: run.status || "", conclusion: run.conclusion || "", updated_ist: formatIsoToIstShort(run.updated_at), url: run.html_url || "" })) });
        } catch (e) { return res.status(200).json({ ok: false, runs: [] }); }
      }

      if (b.action === "clear_tv_signals") {
        const payload = { ver: Date.now(), signals: [] };
        const pr = await ghPut(TV_SIGNALS_FILE, JSON.stringify(payload, null, 2), "Clear webhook [skip ci]");
        if (pr.ok) cachedTv = { data: [], ver: payload.ver, ts: Date.now() };
        return res.status(pr.ok ? 200 : 500).json(pr);
      }

      if (b.action === "get_journal") {
        const [{ text }, tok, cfg, lastPm] = await Promise.all([ghGet(JOURNAL_FILE), loadToken(true), loadConfig(true), loadLastPostMortem(false)]);
        return res.status(200).json({ ok: true, rows: text ? parseCsv(text) : [], config: cfg, gemini_connected: Boolean(GEMINI_API_KEY), last_postmortem: lastPm || null, token_active: Boolean(tok.token), token_meta: { ...tok.meta, days_left: calcDaysLeft(tok.meta) } });
      }

      if (b.action === "toggle_trade_tag") {
        const { text, sha } = await ghGet(JOURNAL_FILE);
        const rows = text ? parseCsv(text) : [], tag = b.trade_tag === "Taken" ? "Taken" : "Paper";
        for (const r of rows) if (r.Signal_ID === b.signal_id) r.Trade_Tag = tag;
        const pr = await ghPut(JOURNAL_FILE, toCsv(rows), `Tag ${b.signal_id} [skip ci]`, sha);
        return res.status(pr.ok ? 200 : 500).json(pr.ok ? { ok: true } : pr);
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
        const sigs = Array.isArray(b.signals) ? b.signals : [];
        if (!sigs.length) return res.status(400).json({ ok: false, error: "No signals." });
        const lines = [`📤 *MoneyFlow Manual ${b.timeframe || "Active"} Signal*`, `🕒 ${istNow().display}`, "━━━━━━━━━━━━━━━━━━━━"];
        for (const s of sigs) lines.push(`${s.Side === "BUY" ? "🟢" : "🔴"} *${s.Symbol}* — *${s.Side}* @ \`${s.Entry_Price_5EMA || s.Signal_Price || s.LTP}\` | SL: \`${s.SL}\` | TP1: \`${s.TP1}\``);
        const sent = await sendTelegramChunks(lines.join("\n"));
        return res.status(sent.ok ? 200 : 500).json(sent.ok ? { ok: true, count: sigs.length } : sent);
      }

      if (b.action === "trigger_scan") {
        const ev = b.event_type === "scan_1h_nse" ? "scan_1h_nse" : "scan_5m";
        const r = await fetch(`https://api.github.com/repos/${GITHUB_REPO}/dispatches`, { method: "POST", headers: { ...ghHdr(), "Content-Type": "application/json" }, body: JSON.stringify({ event_type: ev }) });
        return (r.ok || r.status === 204) ? res.status(200).json({ ok: true, message: `${ev} triggered!` }) : res.status(500).json({ ok: false, error: `HTTP ${r.status}` });
      }
      return res.status(400).json({ ok: false, error: "Unknown action." });
    }

    // ==================== GET HANDLER ====================
    if (req.method === "GET") {
      const act = req.query.action || "data";
      if (act === "public_plans") {
        const cfg = await loadConfig(false);
        return res.status(200).json({
          ok: true, signup_enabled: cfg.signup_enabled !== false,
          upi_id: cfg.upi_id || "", upi_payee_name: cfg.upi_payee_name || "MoneyFlow Analytics",
          support_contact: cfg.support_contact || "",
          plans: sanitizePlans(cfg.plans).filter(p => p.active !== false)
        });
      }

      const auth = await authenticateRequest(req);
      if (!auth.ok) return res.status(401).json({ ok: false, error: auth.error });

      if (act === "data") {
        const isAdmin = auth.role === "admin", mAccess = isAdmin ? "BOTH" : normMarketAccess(auth.market_access);
        const [data, cfg, tok, tv, lastPm] = await Promise.all([
          loadPortalBase(true), loadConfig(true), loadToken(), loadTvSignals(true),
          isAdmin ? loadLastPostMortem(false) : Promise.resolve(null)
        ]);
        const safeCfg = isAdmin ? cfg : stripAiFromConfig(cfg);
        const safeTv = isAdmin ? tv.data : filterSignalsByAccess(tv.data, mAccess).map(s => stripAiFromSignal(s, cfg.strategies));
        if (!data) {
          return res.status(200).json({ ready: false, config: safeCfg, tv_signals: safeTv, tv_ver: tv.ver, role: auth.role, username: auth.username, expiry: auth.expiry || "", market_access: mAccess });
        }
        const tMeta = tok.meta?.updated_at_ist ? tok.meta : (data.token_status || {});
        const mergedOc = (cachedLiveOi.data && cachedLiveOi.date_iso === istTodayIso() && (Date.now() - cachedLiveOi.ts) < 90000) ? cachedLiveOi.data : data.option_chain_bias;
        const payload = { ...data, option_chain_bias: mergedOc };
        if (!isAdmin) {
          delete payload.ai_brain; delete payload.ai_summary; delete payload.unmapped_others; delete payload.token_status;
          payload.signals_5m = filterAndSanitizeSignalsForUser(payload.signals_5m, cfg, mAccess);
          payload.signals_1h = filterAndSanitizeSignalsForUser(payload.signals_1h, cfg, mAccess);
          payload.option_chain_bias = filterOcByAccess(payload.option_chain_bias, mAccess);
          if (mAccess === "NSE") payload.mcx_ticker_symbols = [];
          else if (mAccess === "MCX") {
            payload.sectors = []; payload.stock_flows = []; payload.top_bullish_sectors = [];
            payload.top_bearish_sectors = []; payload.top_rvol_movers = []; payload.moneyflow_history = [];
          }
        }
        return res.status(200).json({
          ready: true, ...payload, config: safeCfg, tv_signals: safeTv, tv_ver: tv.ver,
          role: auth.role, username: auth.username, expiry: auth.expiry || "", market_access: mAccess,
          gemini_connected: isAdmin ? Boolean(GEMINI_API_KEY) : undefined,
          last_postmortem: isAdmin ? lastPm : undefined,
          token_status: isAdmin ? { active: Boolean(tok.token), updated_at_ist: tMeta.updated_at_ist || "", updated_iso: tMeta.updated_iso || "", validity_days: Number(tMeta.validity_days || 30), days_left: calcDaysLeft(tMeta) } : undefined
        });
      }

      if (act === "live_oi") {
        const [cfg, tokState] = await Promise.all([loadConfig(false), loadToken()]);
        const result = await fetchLiveOptionChains1m(cfg.data_source_pref === "YAHOO" ? null : tokState.token, req.query.force === "1");
        if (result.ok && auth.role !== "admin") result.option_chain_bias = filterOcByAccess(result.option_chain_bias, auth.market_access);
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
