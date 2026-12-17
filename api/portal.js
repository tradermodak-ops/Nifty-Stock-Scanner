// ==============================================================================
// MoneyFlow Portal — Vercel Serverless API (Zero External Dependencies)
// Handles:
//   - GET  ?action=data    : Fresh portal_data.json from GitHub
//   - GET  ?action=quotes  : 5-Sec Live LTP via Upstox Batch API (Yahoo fallback)
//   - POST auth_check      : Admin PIN verification
//   - POST get_journal     : Admin-Only trade_journal.csv + Upstox token status
//   - POST clear_journal   : Admin-Only journal reset
//   - POST send_telegram   : Admin-Only Telegram alert dispatch + journal update
//   - POST save_upstox     : Admin-Only Upstox V3 token test + Fernet vault save
//   - POST trigger_scan    : Admin-Only instant GitHub Actions scan trigger
// Created by R.Modak, Chandrakona Town
// ==============================================================================

const crypto = require("crypto");

const TG_TOKEN     = (process.env.TELEGRAM_BOT_TOKEN || "").trim();
const TG_CHAT      = (process.env.TELEGRAM_CHAT_ID || "").trim();
const ADMIN_PIN    = (process.env.ADMIN_PIN || "9990").trim();
const GITHUB_TOKEN = (process.env.GITHUB_TOKEN || "").trim();
const GITHUB_REPO  = (process.env.GITHUB_REPO || "tradermodak-ops/Nifty-Stock-Scanner").trim();

const JOURNAL_COLUMNS = [
  "Signal_ID", "Date_IST", "Candle_Time_IST", "Logged_At_IST",
  "Timeframe", "Type", "Sector", "Symbol", "Side",
  "Signal_Price", "Entry_Status", "Entry_Price_5EMA", "Entry_Time_IST",
  "SL", "TP1", "TP2", "Max_Move_Pts", "Dist_To_TP1_Before_SL",
  "R_Factor", "ADX", "Telegram_Sent", "Alert_Note"
];
  "Timeframe", "Type", "Sector", "Symbol", "Side", "Signal_Price",
  "SL", "TP1", "TP2", "R_Factor", "ADX", "Telegram_Sent", "Alert_Note"
];

// In-memory warm cache for token (refreshed every 2 minutes)
let cachedTokenState = { token: null, meta: {}, ts: 0 };

// ------------------------------------------------------------------------------
// 1. FERNET ENCRYPT / DECRYPT (100% COMPATIBLE WITH PYTHON cryptography.fernet)
// ------------------------------------------------------------------------------
function deriveFernetKeys(secretMaterial) {
  const digest = crypto.createHash("sha256").update(secretMaterial, "utf8").digest();
  return {
    signingKey: digest.subarray(0, 16),
    encKey: digest.subarray(16, 32)
  };
}

function fernetEncrypt(plaintext, secretMaterial) {
  const { signingKey, encKey } = deriveFernetKeys(secretMaterial);
  const version = Buffer.from([0x80]);
  const ts = Buffer.alloc(8);
  ts.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 1000)));
  const iv = crypto.randomBytes(16);

  const cipher = crypto.createCipheriv("aes-128-cbc", encKey, iv);
  const ct = Buffer.concat([cipher.update(plaintext, "utf8"), cipher.final()]);
  const payload = Buffer.concat([version, ts, iv, ct]);
  const mac = crypto.createHmac("sha256", signingKey).update(payload).digest();

  return Buffer.concat([payload, mac])
    .toString("base64")
    .replace(/\+/g, "-")
    .replace(/\//g, "_");
}

function fernetDecrypt(tokenStr, secretMaterial) {
  const { signingKey, encKey } = deriveFernetKeys(secretMaterial);
  const b64 = tokenStr.replace(/-/g, "+").replace(/_/g, "/");
  const raw = Buffer.from(b64, "base64");
  if (raw.length < 57 || raw[0] !== 0x80) throw new Error("Invalid Fernet token");

  const payload = raw.subarray(0, raw.length - 32);
  const mac = raw.subarray(raw.length - 32);
  const expectedMac = crypto.createHmac("sha256", signingKey).update(payload).digest();
  if (!crypto.timingSafeEqual(mac, expectedMac)) throw new Error("Fernet HMAC mismatch");

  const iv = raw.subarray(9, 25);
  const ct = raw.subarray(25, raw.length - 32);
  const decipher = crypto.createDecipheriv("aes-128-cbc", encKey, iv);
  return Buffer.concat([decipher.update(ct), decipher.final()]).toString("utf8").trim();
}

// ------------------------------------------------------------------------------
// 2. GITHUB REST API HELPERS
// ------------------------------------------------------------------------------
function ghHeaders() {
  const h = {
    Accept: "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
    "User-Agent": "MoneyFlow-Portal-Vercel"
  };
  if (GITHUB_TOKEN) h.Authorization = `Bearer ${GITHUB_TOKEN}`;
  return h;
}

async function githubGetFile(filename) {
  const url = `https://api.github.com/repos/${GITHUB_REPO}/contents/${filename}?t=${Date.now()}`;
  const r = await fetch(url, { headers: ghHeaders() });
  if (!r.ok) return { text: null, sha: null, status: r.status };
  const data = await r.json();
  const text = Buffer.from(data.content || "", "base64").toString("utf8");
  return { text, sha: data.sha || null, status: 200 };
}

async function githubPutFile(filename, contentStr, message, sha = null) {
  if (!GITHUB_TOKEN) return { ok: false, error: "GITHUB_TOKEN missing in Vercel Environment Variables." };
  let fileSha = sha;
  if (!fileSha) {
    const existing = await githubGetFile(filename);
    fileSha = existing.sha;
  }
  const url = `https://api.github.com/repos/${GITHUB_REPO}/contents/${filename}`;
  const body = {
    message,
    content: Buffer.from(contentStr, "utf8").toString("base64"),
    branch: "main"
  };
  if (fileSha) body.sha = fileSha;

  const r = await fetch(url, {
    method: "PUT",
    headers: { ...ghHeaders(), "Content-Type": "application/json" },
    body: JSON.stringify(body)
  });
  if (r.ok) return { ok: true };
  const errTxt = await r.text();
  return { ok: false, error: `GitHub HTTP ${r.status}: ${errTxt.slice(0, 180)}` };
}

// ------------------------------------------------------------------------------
// 3. UPSTOX TOKEN LOADER, VALIDATOR & 5-SEC LIVE QUOTE ENGINE
// ------------------------------------------------------------------------------
async function loadUpstoxToken(forceFresh = false) {
  const now = Date.now();
  if (!forceFresh && cachedTokenState.token && (now - cachedTokenState.ts) < 120000) {
    return cachedTokenState;
  }
  try {
    const { text } = await githubGetFile(TOKEN_VAULT_FILE);
    if (text && TG_TOKEN) {
      const meta = JSON.parse(text);
      if (meta.enc) {
        const token = fernetDecrypt(meta.enc, TG_TOKEN);
        cachedTokenState = { token, meta, ts: now };
        return cachedTokenState;
      }
    }
  } catch (e) {
    // fallback below
  }
  const envTok = (process.env.UPSTOX_ACCESS_TOKEN || "").trim();
  if (envTok) {
    cachedTokenState = { token: envTok, meta: { updated_at_ist: "Vercel Env", validity_days: 30 }, ts: now };
    return cachedTokenState;
  }
  return { token: null, meta: {}, ts: now };
}

function getIstDateStr(offsetDays = 0) {
  const d = new Date(Date.now() + 5.5 * 3600 * 1000 + offsetDays * 86400000);
  return d.toISOString().slice(0, 10);
}

function getIstFormattedNow() {
  const d = new Date(Date.now() + 5.5 * 3600 * 1000);
  const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const dd = String(d.getUTCDate()).padStart(2, "0");
  const mon = months[d.getUTCMonth()];
  const yyyy = d.getUTCFullYear();
  let hr = d.getUTCHours();
  const min = String(d.getUTCMinutes()).padStart(2, "0");
  const ampm = hr >= 12 ? "PM" : "AM";
  hr = hr % 12 || 12;
  return {
    display: `${dd}-${mon}-${yyyy} ${String(hr).padStart(2, "0")}:${min} ${ampm} IST`,
    iso: `${yyyy}-${String(d.getUTCMonth() + 1).padStart(2, "0")}-${dd}T${String(d.getUTCHours()).padStart(2, "0")}:${min}:${String(d.getUTCSeconds()).padStart(2, "0")}+05:30`
  };
}

async function validateUpstoxToken(token) {
  if (!token || token.length < 20) return { ok: false, message: "Token format looks invalid." };
  try {
    const today = getIstDateStr(0);
    const past = getIstDateStr(-7);
    const keyEnc = encodeURIComponent("NSE_INDEX|Nifty 50");
    const url = `https://api.upstox.com/v3/historical-candle/${keyEnc}/days/1/${today}/${past}`;
    const r = await fetch(url, {
      headers: { Accept: "application/json", Authorization: `Bearer ${token}` }
    });
    const j = await r.json().catch(() => ({}));
    if (r.ok && j.status === "success") {
      return { ok: true, message: "Upstox API V3 Token Verified Successfully!" };
    }
    return { ok: false, message: `Upstox rejected token (HTTP ${r.status})` };
  } catch (e) {
    return { ok: false, message: `Upstox connection failed: ${e.message}` };
  }
}

async function fetchUpstoxQuotes(keys, token) {
  const out = {};
  if (!keys.length || !token) return out;
  for (let i = 0; i < keys.length; i += 200) {
    const chunk = keys.slice(i, i + 200);
    const url = `https://api.upstox.com/v2/market-quote/quotes?instrument_key=${encodeURIComponent(chunk.join(","))}`;
    try {
      const r = await fetch(url, {
        headers: { Accept: "application/json", Authorization: `Bearer ${token}` }
      });
      if (r.ok) {
        const j = await r.json();
        const data = j.data || {};
        for (const item of Object.values(data)) {
          const ikey = item.instrument_token;
          const ltp = Number(item.last_price || 0);
          if (!ikey || ltp <= 0) continue;
          const netChg = item.net_change != null ? Number(item.net_change) : null;
          const ohlc = item.ohlc || {};
          const prevClose = netChg != null ? (ltp - netChg) : Number(ohlc.close || ohlc.open || ltp);
          const chgPct = prevClose > 0 ? ((ltp - prevClose) / prevClose) * 100 : 0;
          out[ikey] = {
            ltp: Number(ltp.toFixed(3)),
            chg_pct: Number(chgPct.toFixed(2)),
            vol: Number(item.volume || 0)
          };
        }
      }
    } catch (e) {
      // ignore chunk error
    }
  }
  return out;
}

const YF_INDEX_MAP = {
  "NIFTY 50": "^NSEI",
  "BANK NIFTY": "^NSEBANK",
  "FIN NIFTY": "NIFTY_FIN_SERVICE.NS",
  "MIDCAP NIFTY": "NIFTY_MID_SELECT.NS",
  "GOLD FUTURE (MCX)": "GC=F",
  "GOLD FUTURE (COMEX)": "GC=F",
  "SILVER FUTURE (MCX)": "SI=F",
  "SILVER FUTURE (COMEX)": "SI=F",
  "CRUDE OIL FUTURE (MCX)": "CL=F",
  "CRUDE OIL FUTURE (NYMEX)": "CL=F",
  "NATURAL GAS FUTURE (MCX)": "NG=F",
  "NATURAL GAS FUTURE (NYMEX)": "NG=F"
};

async function fetchYahooFallbackQuotes(symbols) {
  const out = {};
  const subset = symbols.slice(0, 20);
  await Promise.all(
    subset.map(async (sym) => {
      const tk = YF_INDEX_MAP[sym] || `${sym}.NS`;
      try {
        const url = `https://query1.finance.yahoo.com/v8/finance/chart/${encodeURIComponent(tk)}?range=2d&interval=5m`;
        const r = await fetch(url, {
          headers: { "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)" }
        });
        if (!r.ok) return;
        const j = await r.json();
        const meta = j?.chart?.result?.[0]?.meta;
        if (meta && meta.regularMarketPrice) {
          const ltp = Number(meta.regularMarketPrice);
          const prev = Number(meta.chartPreviousClose || meta.previousClose || ltp);
          const chg = prev > 0 ? ((ltp - prev) / prev) * 100 : 0;
          out[sym] = { ltp: Number(ltp.toFixed(3)), chg_pct: Number(chg.toFixed(2)) };
        }
      } catch (e) {
        // skip
      }
    })
  );
  return out;
}

// ------------------------------------------------------------------------------
// 4. RFC-4180 SAFE CSV PARSER & WRITER (FOR trade_journal.csv)
// ------------------------------------------------------------------------------
function parseCsvLine(line) {
  const res = [];
  let cur = "";
  let inQuotes = false;
  for (let i = 0; i < line.length; i++) {
    const ch = line[i];
    if (inQuotes) {
      if (ch === '"' && line[i + 1] === '"') {
        cur += '"';
        i++;
      } else if (ch === '"') {
        inQuotes = false;
      } else {
        cur += ch;
      }
    } else {
      if (ch === '"') {
        inQuotes = true;
      } else if (ch === ",") {
        res.push(cur);
        cur = "";
      } else {
        cur += ch;
      }
    }
  }
  res.push(cur);
  return res;
}

function parseCsvToObjects(csvText) {
  const lines = (csvText || "").split(/\r?\n/).filter((l) => l.trim().length > 0);
  if (lines.length < 2) return [];
  const headers = parseCsvLine(lines[0]).map((h) => h.trim());
  const rows = [];
  for (let i = 1; i < lines.length; i++) {
    const vals = parseCsvLine(lines[i]);
    const obj = {};
    headers.forEach((h, idx) => {
      obj[h] = vals[idx] !== undefined ? vals[idx].trim() : "";
    });
    rows.push(obj);
  }
  return rows;
}

function csvEscape(val) {
  const s = val === null || val === undefined ? "" : String(val);
  if (s.includes(",") || s.includes('"') || s.includes("\n")) {
    return `"${s.replace(/"/g, '""')}"`;
  }
  return s;
}

function objectsToCsv(rows) {
  const headerLine = JOURNAL_COLUMNS.join(",");
  const bodyLines = rows.map((r) => JOURNAL_COLUMNS.map((c) => csvEscape(r[c] ?? "")).join(","));
  return [headerLine, ...bodyLines].join("\n") + "\n";
}

// ------------------------------------------------------------------------------
// 5. TELEGRAM CLEAN MESSAGE BUILDER (NO BRACKETS, NO NIFTY LINE, BLANK SPACING)
// ------------------------------------------------------------------------------
function cleanSym(name) {
  return String(name || "").replace(" (", " ").replace(")", "").trim();
}

function buildTelegramMessage(tf, signals, sentiment, topSectors, rvolThresh, topN) {
  const nowStr = getIstFormattedNow().display;
  const sUpper = String(sentiment || "ALL").toUpperCase();
  const sIcon = sUpper === "BULLISH" ? "🟢" : sUpper === "BEARISH" ? "🔴" : "🌐";

  const comm = signals.filter((x) => x.Type === "COMMODITY");
  const idx = signals.filter((x) => x.Type === "INDEX");
  const stocks = signals.filter((x) => x.Type === "STOCK");
  const buys = stocks.filter((x) => x.Side === "BUY");
  const sells = stocks.filter((x) => x.Side === "SELL");

  const lines = [];
  if (tf === "5M") {
    lines.push("⚡ *MoneyFlow Portal — 5M Live Alert*");
    lines.push(`🕒 ${nowStr}`);
    lines.push(`${sIcon} *Market Sentiment:* \`${sUpper}\``);
    if (topSectors && topSectors.length) {
      lines.push(`💰 *Top Money-Flow Sectors:* \`${topSectors.join(", ")}\``);
    }
    lines.push(`🔥 *Filter:* Strict RVOL > \`${rvolThresh}x\` | Top \`${topN}\` Sectors`);
  } else {
    lines.push("🚀 *MoneyFlow Portal — 1 Hour Scan*");
    lines.push(`🕒 ${nowStr}`);
    lines.push(`${sIcon} *Market Sentiment:* \`${sUpper}\``);
    lines.push("📌 Rule: 60m 30 EMA × 30m 200 EMA Crossover");
  }
  lines.push("━━━━━━━━━━━━━━━━━━━━");

  const fmtItem = (s, is1h) => {
    const icon = s.Side === "BUY" ? "🟢" : "🔴";
    const cur = s.Type === "INDEX" ? "" : (s.Type === "COMMODITY" && !String(s.Symbol).includes("MCX") ? "$" : "₹");
    if (!is1h) {
      if (s.Type === "STOCK") {
        return `• *${s.Symbol}* | \`${s.Sector || "NSE"}\` @ ₹${s.LTP} | RVOL: \`${s.R_Factor}x\`\n  SL: \`₹${s.SL}\` | TP 1: \`₹${s.TP1}\` | TP 2: \`₹${s.TP2}\` | ADX: \`${s.ADX}\``;
      }
      const rf = s.R_Factor != null ? ` | RVOL: \`${s.R_Factor}x\`` : "";
      return `${icon} *${cleanSym(s.Symbol)}* — *${s.Side}* @ \`${cur}${s.LTP}\`${rf}\n  SL: \`${cur}${s.SL}\` | TP 1: \`${cur}${s.TP1}\` | TP 2: \`${cur}${s.TP2}\` | ADX: \`${s.ADX}\``;
    } else {
      const arrow = s.Side === "BUY" ? "↑" : "↓";
      if (s.Type === "STOCK") {
        return `• *${s.Symbol}* | \`${s.Sector || "NSE"}\` @ ₹${s.LTP}\n  60m 30 EMA: \`${s.EMA30_60m}\` | 30m 200 EMA: \`${s.EMA200_30m}\` | ADX: \`${s.ADX}\`\n  SL: \`₹${s.SL}\` | TP 1: \`₹${s.TP1}\` | TP 2: \`₹${s.TP2}\``;
      }
      return `${icon} *${cleanSym(s.Symbol)}* — *${s.Side} CROSS ${arrow}* @ \`${cur}${s.LTP}\`\n  • 60m 30 EMA: \`${s.EMA30_60m}\` | 30m 200 EMA: \`${s.EMA200_30m}\` | ADX: \`${s.ADX}\`\n  • SL: \`${cur}${s.SL}\` | TP 1: \`${cur}${s.TP1}\` | TP 2: \`${cur}${s.TP2}\``;
    }
  };

  const is1h = tf === "1H";
  if (comm.length) {
    lines.push(`🛢️ *COMMODITY FUTURES — ${comm.length}*\n`);
    lines.push(comm.map((s) => fmtItem(s, is1h)).join("\n\n"));
    if (idx.length || stocks.length) lines.push("━━━━━━━━━━━━━━━━━━━━");
  }
  if (idx.length) {
    lines.push(`🏛️ *MAJOR INDICES — ${idx.length}*\n`);
    lines.push(idx.map((s) => fmtItem(s, is1h)).join("\n\n"));
    if (stocks.length) lines.push("━━━━━━━━━━━━━━━━━━━━");
  }
  if (buys.length) {
    lines.push(is1h ? `🟢 *F&O STOCKS 1H BUY CROSSOVER — ${buys.length}*\n` : `🟢 *TOP SECTOR BULLISH F&O STOCKS — ${buys.length}*\n`);
    lines.push(buys.map((s) => fmtItem(s, is1h)).join("\n\n"));
  }
  if (sells.length) {
    if (buys.length) lines.push("────────────────────");
    lines.push(is1h ? `🔴 *F&O STOCKS 1H SELL CROSSOVER — ${sells.length}*\n` : `🔴 *TOP SECTOR BEARISH F&O STOCKS — ${sells.length}*\n`);
    lines.push(sells.map((s) => fmtItem(s, is1h)).join("\n\n"));
  }
  lines.push("━━━━━━━━━━━━━━━━━━━━\n_MoneyFlow Portal — Created by R.Modak, Chandrakona Town_");
  return lines.join("\n");
}

async function sendTelegramChunks(text) {
  if (!TG_TOKEN || !TG_CHAT) return { ok: false, error: "Telegram credentials missing in Vercel Env." };
  const url = `https://api.telegram.org/bot${TG_TOKEN}/sendMessage`;
  for (let i = 0; i < text.length; i += 3800) {
    const part = text.slice(i, i + 3800);
    const r = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ chat_id: TG_CHAT, text: part, parse_mode: "Markdown" })
    });
    if (!r.ok) {
      const err = await r.text();
      return { ok: false, error: `Telegram HTTP ${r.status}: ${err.slice(0, 150)}` };
    }
  }
  return { ok: true };
}

// ------------------------------------------------------------------------------
// 6. MAIN VERCEL SERVERLESS HANDLER
// ------------------------------------------------------------------------------
module.exports = async (req, res) => {
  res.setHeader("Cache-Control", "no-store, no-cache, must-revalidate");

  try {
    // --- GET ENDPOINTS (PUBLIC DATA & 5-SECOND LIVE QUOTES) ---
    if (req.method === "GET") {
      const action = req.query.action || "data";

      if (action === "data") {
        const { text } = await githubGetFile(PORTAL_DATA_FILE);
        if (!text) {
          return res.status(200).json({
            ready: false,
            message: "portal_data.json not generated yet. Run GitHub Actions scanner once."
          });
        }
        const parsed = JSON.parse(text);
        return res.status(200).json({ ready: true, ...parsed });
      }

      if (action === "quotes") {
        const rawMap = req.query.map || ""; // format: SYM::KEY,SYM::KEY
        const pairs = rawMap
          .split(",")
          .map((p) => p.trim())
          .filter(Boolean)
          .map((p) => {
            const parts = p.split("::");
            return { sym: parts[0], key: parts[1] || "" };
          });

        if (!pairs.length) return res.status(200).json({ quotes: {}, source: "None" });

        const { token } = await loadUpstoxToken();
        const quotesBySym = {};
        let source = "Yahoo Finance";

        if (token) {
          const validKeys = pairs.filter((p) => p.key).map((p) => p.key);
          const upQuotes = await fetchUpstoxQuotes(validKeys, token);
          if (Object.keys(upQuotes).length > 0) source = "Upstox API V3";
          for (const p of pairs) {
            if (p.key && upQuotes[p.key]) {
              quotesBySym[p.sym] = upQuotes[p.key];
            }
          }
        }

        const missingSyms = pairs.filter((p) => !quotesBySym[p.sym]).map((p) => p.sym);
        if (missingSyms.length) {
          const yfQuotes = await fetchYahooFallbackQuotes(missingSyms);
          Object.assign(quotesBySym, yfQuotes);
        }

        return res.status(200).json({
          quotes: quotesBySym,
          source,
          tick_ist: getIstFormattedNow().display
        });
      }

      return res.status(400).json({ error: "Unknown GET action" });
    }

    // --- POST ENDPOINTS (ADMIN-ONLY OPERATIONS) ---
    if (req.method === "POST") {
      const body = typeof req.body === "string" ? JSON.parse(req.body || "{}") : (req.body || {});
      const { action, pin } = body;

      if (!pin || String(pin).trim() !== ADMIN_PIN) {
        return res.status(401).json({ ok: false, error: "Invalid Admin PIN" });
      }

      if (action === "auth_check") {
        const { token, meta } = await loadUpstoxToken(true);
        return res.status(200).json({
          ok: true,
          token_active: Boolean(token),
          token_meta: {
            updated_at_ist: meta.updated_at_ist || "Not Set",
            updated_iso: meta.updated_iso || "",
            validity_days: Number(meta.validity_days || 30)
          }
        });
      }

      if (action === "get_journal") {
        const [{ text }, tokState] = await Promise.all([
          githubGetFile(JOURNAL_FILE),
          loadUpstoxToken(true)
        ]);
        const rows = text ? parseCsvToObjects(text) : [];
        return res.status(200).json({
          ok: true,
          rows,
          token_active: Boolean(tokState.token),
          token_meta: {
            updated_at_ist: tokState.meta.updated_at_ist || "Not Set",
            updated_iso: tokState.meta.updated_iso || "",
            validity_days: Number(tokState.meta.validity_days || 30)
          }
        });
      }

      if (action === "clear_journal") {
        const emptyCsv = JOURNAL_COLUMNS.join(",") + "\n";
        const putRes = await githubPutFile(JOURNAL_FILE, emptyCsv, "Clear MoneyFlow trade journal from Vercel [skip ci]");
        return res.status(putRes.ok ? 200 : 500).json(putRes);
      }

      if (action === "save_upstox") {
        const newTok = String(body.upstox_token || "").trim();
        const check = await validateUpstoxToken(newTok);
        if (!check.ok) return res.status(400).json({ ok: false, error: check.message });
        if (!TG_TOKEN) return res.status(500).json({ ok: false, error: "TELEGRAM_BOT_TOKEN env missing for encryption." });

        const nowObj = getIstFormattedNow();
        const vaultObj = {
          enc: fernetEncrypt(newTok, TG_TOKEN),
          updated_at_ist: nowObj.display,
          updated_iso: nowObj.iso,
          validity_days: 30
        };
        const putRes = await githubPutFile(
          TOKEN_VAULT_FILE,
          JSON.stringify(vaultObj, null, 2),
          "Update encrypted Upstox token from MoneyFlow Portal (Vercel) [skip ci]"
        );
        if (putRes.ok) {
          cachedTokenState = { token: newTok, meta: vaultObj, ts: Date.now() };
          return res.status(200).json({ ok: true, message: "Token verified, encrypted & saved!", token_meta: vaultObj });
        }
        return res.status(500).json({ ok: false, error: putRes.error });
      }

      if (action === "send_telegram") {
        const { timeframe, signals, sentiment, top_sectors, rvol_thresh, top_n } = body;
        if (!Array.isArray(signals) || signals.length === 0) {
          return res.status(400).json({ ok: false, error: "No signals to send." });
        }
        const msg = buildTelegramMessage(timeframe || "5M", signals, sentiment, top_sectors || [], rvol_thresh || 3.0, top_n || 3);
        const sent = await sendTelegramChunks(msg);
        if (!sent.ok) return res.status(500).json(sent);

        // Update Telegram_Sent = Yes inside trade_journal.csv on GitHub
        try {
          const { text, sha } = await githubGetFile(JOURNAL_FILE);
          const rows = text ? parseCsvToObjects(text) : [];
          const sentIds = new Set(signals.map((s) => `${timeframe}|${s.Symbol}|${s.Side}|${s.Candle_IST}`));
          let changed = false;
          for (const r of rows) {
            if (sentIds.has(r.Signal_ID) && String(r.Telegram_Sent).toUpperCase() !== "YES") {
              r.Telegram_Sent = "Yes";
              r.Alert_Note = "Sent Manually from MoneyFlow Portal";
              changed = true;
            }
          }
          if (changed) {
            await githubPutFile(JOURNAL_FILE, objectsToCsv(rows), "Update Telegram sent status from MoneyFlow Portal [skip ci]", sha);
          }
        } catch (e) {
          // non-fatal
        }

        return res.status(200).json({ ok: true, count: signals.length });
      }

      if (action === "trigger_scan") {
        const eventType = body.event_type === "scan_1h_nse" ? "scan_1h_nse" : "scan_5m";
        if (!GITHUB_TOKEN) return res.status(500).json({ ok: false, error: "GITHUB_TOKEN missing." });
        const r = await fetch(`https://api.github.com/repos/${GITHUB_REPO}/dispatches`, {
          method: "POST",
          headers: { ...ghHeaders(), "Content-Type": "application/json" },
          body: JSON.stringify({ event_type: eventType })
        });
        if (r.status === 204 || r.ok) {
          return res.status(200).json({ ok: true, message: `GitHub Actions (${eventType}) triggered! Data will refresh in ~45 sec.` });
        }
        return res.status(500).json({ ok: false, error: `GitHub Dispatch HTTP ${r.status}` });
      }

      return res.status(400).json({ ok: false, error: "Unknown POST action" });
    }

    return res.status(405).json({ error: "Method not allowed" });
  } catch (err) {
    return res.status(500).json({ ok: false, error: err.message || "Internal server error" });
  }
};
