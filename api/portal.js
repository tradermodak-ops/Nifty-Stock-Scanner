// MoneyFlow Portal v15.1 — Vercel Serverless API (Created by R.Modak, Chandrakona Town)
const crypto = require("crypto");
const TG_TOKEN     = (process.env.TELEGRAM_BOT_TOKEN || "").trim();
const TG_CHAT      = (process.env.TELEGRAM_CHAT_ID || "").trim();
const ADMIN_PIN    = (process.env.ADMIN_PIN || "9990").trim();
const GITHUB_TOKEN = (process.env.GITHUB_TOKEN || "").trim();
const GITHUB_REPO  = (process.env.GITHUB_REPO || "tradermodak-ops/Nifty-Stock-Scanner").trim();
const JOURNAL_FILE = "trade_journal.csv", PORTAL_DATA_FILE = "portal_data.json", TOKEN_VAULT_FILE = "upstox_token.enc", CONFIG_FILE = "portal_config.json";

const JOURNAL_COLUMNS = [
  "Signal_ID","Date_IST","Candle_Time_IST","Logged_At_IST","Timeframe","Type","Sector","Symbol","Side",
  "Setup_Score","Setup_Grade","Signal_Price","Entry_Status","Entry_Price_5EMA","Entry_Time_IST",
  "SL","TP1","TP2","Breakeven_SL","Max_Move_Pts","Dist_To_TP1_Before_SL","EOD_PnL_Pts",
  "R_Factor","ADX","Telegram_Sent","Trade_Tag","Alert_Note"
];

let cachedToken = { token: null, meta: {}, ts: 0 };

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
function ghHdr() {
  const h = { Accept: "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "MoneyFlow-v15" };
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
function safeJsonParse(txt, fallback) {
  try { return txt ? JSON.parse(txt) : fallback; } catch (e) { return fallback; }
}
function calcDaysLeft(meta) {
  if (!meta?.updated_iso) return null;
  const days = Number(meta.validity_days || 30);
  const exp = new Date(meta.updated_iso).getTime() + days * 86400000;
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
function istNow() {
  const d = new Date(Date.now() + 5.5 * 3600000), mo = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];
  const dd = String(d.getUTCDate()).padStart(2,"0"), yy = d.getUTCFullYear();
  let hr = d.getUTCHours(); const mn = String(d.getUTCMinutes()).padStart(2,"0"), ap = hr>=12?"PM":"AM"; hr = hr%12||12;
  return { display: `${dd}-${mo[d.getUTCMonth()]}-${yy} ${String(hr).padStart(2,"0")}:${mn} ${ap} IST`, iso: `${yy}-${String(d.getUTCMonth()+1).padStart(2,"0")}-${dd}T${String(d.getUTCHours()).padStart(2,"0")}:${mn}:${String(d.getUTCSeconds()).padStart(2,"0")}+05:30` };
}
async function valUpstox(tok) {
  try {
    const d0 = new Date(Date.now()+5.5*3600000).toISOString().slice(0,10), d7 = new Date(Date.now()+5.5*3600000-7*86400000).toISOString().slice(0,10);
    const r = await fetch(`https://api.upstox.com/v3/historical-candle/${encodeURIComponent("NSE_INDEX|Nifty 50")}/days/1/${d0}/${d7}`, { headers: { Accept: "application/json", Authorization: `Bearer ${tok}` } });
    return (r.ok && (await r.json()).status === "success") ? { ok: true } : { ok: false, error: `HTTP ${r.status}` };
  } catch (e) { return { ok: false, error: e.message }; }
}
async function upQuotes(keys, tok) {
  const out = {};
  for (let i = 0; i < keys.length; i += 200) {
    try {
      const r = await fetch(`https://api.upstox.com/v2/market-quote/quotes?instrument_key=${encodeURIComponent(keys.slice(i,i+200).join(","))}`, { headers: { Accept: "application/json", Authorization: `Bearer ${tok}` } });
      if (r.ok) for (const it of Object.values((await r.json()).data || {})) {
        const ltp = Number(it.last_price || 0); if (!it.instrument_token || ltp <= 0) continue;
        const pc = it.net_change != null ? ltp - Number(it.net_change) : Number((it.ohlc||{}).close || (it.ohlc||{}).open || ltp);
        out[it.instrument_token] = { ltp: +ltp.toFixed(3), chg_pct: +(pc>0?((ltp-pc)/pc)*100:0).toFixed(2), vol: Number(it.volume||0) };
      }
    } catch (e) {}
  }
  return out;
}
const YF_MAP = {"NIFTY 50":"^NSEI","BANK NIFTY":"^NSEBANK","FIN NIFTY":"NIFTY_FIN_SERVICE.NS","MIDCAP NIFTY":"NIFTY_MID_SELECT.NS","SENSEX":"^BSESN","INDIA VIX":"^INDIAVIX","NIFTY IT":"^CNXIT","NIFTY PHARMA":"^CNXPHARMA","NIFTY AUTO":"^CNXAUTO","NIFTY METAL":"^CNXMETAL","NIFTY FMCG":"^CNXFMCG","NIFTY ENERGY":"^CNXENERGY","NIFTY PSU BANK":"^CNXPSUBANK","NIFTY REALTY":"^CNXREALTY","GOLD (COMEX)":"GC=F","SILVER (COMEX)":"SI=F","CRUDEOIL (NYMEX)":"CL=F","NATURALGAS (NYMEX)":"NG=F","COPPER (COMEX)":"HG=F"};
async function yfQuotes(syms) {
  const out = {};
  await Promise.all(syms.filter(s => YF_MAP[s] || !s.includes("(MCX)")).slice(0,28).map(async s => {
    try {
      const r = await fetch(`https://query1.finance.yahoo.com/v8/finance/chart/${encodeURIComponent(YF_MAP[s]||s+".NS")}?range=2d&interval=5m`, { headers: { "User-Agent": "Mozilla/5.0" } });
      const m = r.ok && (await r.json())?.chart?.result?.[0]?.meta;
      if (m?.regularMarketPrice) {
        const ltp = +m.regularMarketPrice, pc = +(m.chartPreviousClose || m.previousClose || ltp);
        out[s] = { ltp: +ltp.toFixed(3), chg_pct: +(pc>0?((ltp-pc)/pc)*100:0).toFixed(2) };
      }
    } catch (e) {}
  }));
  return out;
}
function parseCsvLine(ln) {
  const a = []; let cur = "", q = false;
  for (let i = 0; i < ln.length; i++) {
    const c = ln[i];
    if (q) { if (c === '"' && ln[i+1] === '"') { cur += '"'; i++; } else if (c === '"') q = false; else cur += c; }
    else { if (c === '"') q = true; else if (c === ",") { a.push(cur); cur = ""; } else cur += c; }
  }
  a.push(cur); return a;
}
function parseCsv(txt) {
  const ls = (txt||"").split(/\r?\n/).filter(l => l.trim()); if (ls.length < 2) return [];
  const hs = parseCsvLine(ls[0]).map(x => x.replace(/^\uFEFF/, "").trim());
  return ls.slice(1).map(l => { const v = parseCsvLine(l), o = {}; hs.forEach((h,i) => o[h] = (v[i]||"").trim()); if (!o.Trade_Tag) o.Trade_Tag = "Paper"; return o; });
}
const escCsv = v => { const s = v == null ? "" : String(v); return /[",\n]/.test(s) ? `"${s.replace(/"/g,'""')}"` : s; };
const toCsv = rows => [JOURNAL_COLUMNS.join(","), ...rows.map(r => JOURNAL_COLUMNS.map(c => escCsv(r[c]??"")).join(","))].join("\n") + "\n";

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

module.exports = async (req, res) => {
  res.setHeader("Cache-Control", "no-store");
  try {
    if (req.method === "GET") {
      const act = req.query.action || "data";
      if (act === "data") {
        const [{ text }, { text: cTxt }, tok] = await Promise.all([ghGet(PORTAL_DATA_FILE), ghGet(CONFIG_FILE), loadToken()]);
        if (!text) return res.status(200).json({ ready: false });
        const data = safeJsonParse(text, null);
        if (!data) return res.status(200).json({ ready: false });
        const tMeta = tok.meta?.updated_at_ist ? tok.meta : (data.token_status || {});
        return res.status(200).json({
          ready: true, ...data,
          token_status: { active: Boolean(tok.token), updated_at_ist: tMeta.updated_at_ist || "", updated_iso: tMeta.updated_iso || "", validity_days: Number(tMeta.validity_days||30), days_left: calcDaysLeft(tMeta) },
          config: safeJsonParse(cTxt, { send_headsup_alerts: false })
        });
      }
      if (act === "quotes") {
        const pairs = (req.query.map||"").split(",").filter(Boolean).map(p => { const [sym, key=""] = p.split("::"); return { sym, key }; });
        const { token } = await loadToken(), q = {}; let src = "Yahoo Finance";
        if (token) {
          const uq = await upQuotes(pairs.filter(x => x.key).map(x => x.key), token);
          if (Object.keys(uq).length) src = "Upstox API V3";
          for (const p of pairs) if (p.key && uq[p.key]) q[p.sym] = uq[p.key];
        }
        const miss = pairs.filter(x => !q[x.sym]).map(x => x.sym);
        if (miss.length) Object.assign(q, await yfQuotes(miss));
        return res.status(200).json({ quotes: q, source: src, tick_ist: istNow().display });
      }
      return res.status(400).json({ error: "Bad GET action" });
    }
    if (req.method === "POST") {
      const b = typeof req.body === "string" ? safeJsonParse(req.body, {}) : (req.body || {});
      if (!b.pin || String(b.pin).trim() !== ADMIN_PIN) return res.status(401).json({ ok: false, error: "Invalid Admin PIN" });
      if (b.action === "auth_check") {
        const [{ token, meta }, { text: cTxt }] = await Promise.all([loadToken(true), ghGet(CONFIG_FILE)]);
        return res.status(200).json({ ok: true, token_active: Boolean(token), token_meta: { ...meta, days_left: calcDaysLeft(meta) }, config: safeJsonParse(cTxt, { send_headsup_alerts: false }) });
      }
      if (b.action === "save_config") {
        const cfg = { send_headsup_alerts: Boolean(b.send_headsup_alerts) };
        const pr = await ghPut(CONFIG_FILE, JSON.stringify(cfg, null, 2), "Update portal alert config [skip ci]");
        return res.status(pr.ok?200:500).json(pr.ok ? { ok: true, config: cfg } : pr);
      }
      if (b.action === "get_journal") {
        const [{ text }, tok] = await Promise.all([ghGet(JOURNAL_FILE), loadToken(true)]);
        return res.status(200).json({ ok: true, rows: text ? parseCsv(text) : [], token_active: Boolean(tok.token), token_meta: { ...tok.meta, days_left: calcDaysLeft(tok.meta) } });
      }
      if (b.action === "toggle_trade_tag") {
        const { text, sha } = await ghGet(JOURNAL_FILE);
        const rows = text ? parseCsv(text) : [], tag = b.trade_tag === "Taken" ? "Taken" : "Paper";
        let hit = false;
        for (const r of rows) if (r.Signal_ID === b.signal_id) { r.Trade_Tag = tag; hit = true; }
        if (!hit) return res.status(404).json({ ok: false, error: "Signal ID not found" });
        const pr = await ghPut(JOURNAL_FILE, toCsv(rows), `Tag ${b.signal_id} as ${tag} [skip ci]`, sha);
        return res.status(pr.ok?200:500).json(pr.ok ? { ok: true, signal_id: b.signal_id, trade_tag: tag } : pr);
      }
      if (b.action === "clear_journal") {
        const pr = await ghPut(JOURNAL_FILE, JOURNAL_COLUMNS.join(",") + "\n", "Clear journal [skip ci]");
        return res.status(pr.ok?200:500).json(pr);
      }
      if (b.action === "save_upstox") {
        const nt = String(b.upstox_token||"").trim(), chk = await valUpstox(nt);
        if (!chk.ok) return res.status(400).json({ ok: false, error: chk.error });
        const now = istNow(), v = { enc: fernetEncrypt(nt, TG_TOKEN), updated_at_ist: now.display, updated_iso: now.iso, validity_days: 30 };
        const pr = await ghPut(TOKEN_VAULT_FILE, JSON.stringify(v, null, 2), "Update Upstox token [skip ci]");
        if (pr.ok) { cachedToken = { token: nt, meta: v, ts: Date.now() }; return res.status(200).json({ ok: true, message: "Token saved!", token_meta: { ...v, days_left: 30 } }); }
        return res.status(500).json(pr);
      }
      if (b.action === "send_telegram") {
        const tf = b.timeframe || "5M";
        const sigs = Array.isArray(b.signals) ? b.signals : [];
        if (!sigs.length) return res.status(400).json({ ok: false, error: "No signals" });
        const lines = [`📤 *MoneyFlow Manual ${tf} Alert*`, `🕒 ${istNow().display}`, "━━━━━━━━━━━━━━━━━━━━"];
        for (const s of sigs) {
          const cur = s.Type==="INDEX"?"":(s.Type==="COMMODITY"&&!String(s.Symbol).includes("MCX")?"$":"₹");
          lines.push(`${s.Side==="BUY"?"🟢":"🔴"} *${s.Symbol}* [${s.Setup_Grade||"-"} ${s.Setup_Score||""}] — *${s.Side}* @ \`${cur}${s.Entry_Price_5EMA||s.LTP}\`\n  SL: \`${cur}${s.SL}\` | TP1: \`${cur}${s.TP1}\` | TP2: \`${cur}${s.TP2}\``);
        }
        const sent = await sendTelegramChunks(lines.join("\n"));
        if (!sent.ok) return res.status(500).json(sent);
        try {
          const { text, sha } = await ghGet(JOURNAL_FILE);
          const rows = text ? parseCsv(text) : [];
          const sentIds = new Set(sigs.map(s => `${tf}|${s.Symbol}|${s.Side}|${s.Candle_IST}`));
          let changed = false;
          for (const r of rows) {
            if (sentIds.has(r.Signal_ID) && String(r.Telegram_Sent).toUpperCase() !== "YES") {
              r.Telegram_Sent = "Yes"; r.Alert_Note = "Sent Manually from Portal"; changed = true;
            }
          }
          if (changed) await ghPut(JOURNAL_FILE, toCsv(rows), "Update Telegram sent status [skip ci]", sha);
        } catch (e) {}
        return res.status(200).json({ ok: true, count: sigs.length });
      }
      if (b.action === "trigger_scan") {
        const ev = b.event_type === "scan_1h_nse" ? "scan_1h_nse" : "scan_5m";
        const r = await fetch(`https://api.github.com/repos/${GITHUB_REPO}/dispatches`, { method: "POST", headers: { ...ghHdr(), "Content-Type": "application/json" }, body: JSON.stringify({ event_type: ev }) });
        return (r.ok || r.status === 204) ? res.status(200).json({ ok: true, message: `${ev} triggered!` }) : res.status(500).json({ ok: false, error: `HTTP ${r.status}` });
      }
      return res.status(400).json({ ok: false, error: "Unknown action" });
    }
    return res.status(405).json({ error: "Method not allowed" });
  } catch (e) { return res.status(500).json({ ok: false, error: e.message }); }
};
