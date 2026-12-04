#!/usr/bin/env node
/**
 * PDragonLabs Trading Desk local helper (Node 18+, no npm dependencies).
 *
 *   node server.js
 *   PORT=8787 node server.js
 *
 * Then open http://127.0.0.1:8787/
 * Optional official Robinhood Crypto API is OFF by default and fully gated.
 */
"use strict";

const http = require("http");
const fs = require("fs");
const path = require("path");
const { URL } = require("url");

const ROOT = __dirname;
const TICKETS_DIR = path.join(ROOT, "tickets");
const research = require("./research_server");
const DEFAULT_PORT = 8787;
const HOST_DEFAULT = "127.0.0.1";
const CACHE_TTL = 45 * 1000;
const UA =
  "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36";
const ETF_SET = new Set([
  "SPY","QQQ","IWM","DIA","VTI","VOO","IVV","VEA","VWO","IEMG",
  "GLD","SLV","TLT","HYG","EFA","XLF","XLE","XLK","XLV","ARKK",
]);
const YAHOO_INTERVALS = {
  "1m": ["1m", "7d"],
  "5m": ["5m", "60d"],
  "15m": ["15m", "60d"],
  "1h": ["1h", "1mo"],
  "60m": ["60m", "1mo"],
  "1d": ["1d", "6mo"],
  "1wk": ["1wk", "2y"],
  "1w": ["1wk", "2y"],
};
const BINANCE_INTERVALS = new Set(["1m","5m","15m","1h","4h","1d","1w"]);

const cache = new Map();
let yahooCookies = "";
let yahooCrumb = "";

function nowIso() {
  try {
    return new Date().toLocaleString("sv-SE", { timeZone: "America/Chicago" }).replace(" ", "T") +
      chicagoOffset();
  } catch {
    return new Date().toISOString();
  }
}
function chicagoOffset() {
  const parts = new Intl.DateTimeFormat("en-US", { timeZone: "America/Chicago", timeZoneName: "shortOffset" })
    .formatToParts(new Date());
  const off = (parts.find((p) => p.type === "timeZoneName") || {}).value || "GMT-6";
  const m = /GMT([+-])(\d{1,2})(?::?(\d{2}))?/.exec(off);
  if (!m) return "-06:00";
  return m[1] + String(m[2]).padStart(2, "0") + ":" + (m[3] || "00");
}
function redact(text) {
  return String(text || "")
    .replace(/(bearer\s+)[^\s,]+/ig, "$1[REDACTED]")
    .replace(/("apiKey"\s*:\s*")[^"]*"/ig, '$1[REDACTED]"')
    .replace(/("api_key"\s*:\s*")[^"]*"/ig, '$1[REDACTED]"')
    .replace(/xai-[A-Za-z0-9_-]+/g, "[REDACTED]")
    .replace(/rh-api-[A-Za-z0-9-]+/g, "[REDACTED]")
    .replace(/("x-api-key"\s*:\s*")[^"]*"/ig, '$1[REDACTED]"')
    .replace(/RH_PRIVATE_KEY_B64[=:]\s*\S+/g, "RH_PRIVATE_KEY_B64=[REDACTED]");
}
const crypto = require("crypto");
const APP_VERSION = "1.9.8";
const RH_CONFIRM_PHRASE = "ENABLE LIVE";
const RH_DOC_BASE = "https://trading.robinhood.com";
const PKCS8_ED25519_PREFIX = Buffer.from("302e020100300506032b657004220420", "hex");

function loadDotEnvFile(file) {
  if (!fs.existsSync(file)) return;
  try {
    for (const line of fs.readFileSync(file, "utf8").split("\n")) {
      const t = line.trim();
      if (!t || t.startsWith("#") || !t.includes("=")) continue;
      const i = t.indexOf("=");
      const k = t.slice(0, i).trim();
      let v = t.slice(i + 1).trim().replace(/^['"]|['"]$/g, "");
      if (k && process.env[k] == null) process.env[k] = v;
    }
  } catch (_) {}
}
loadDotEnvFile(path.join(ROOT, "robinhood.env"));

function loadEd25519PrivateKey(seedB64) {
  const seed = Buffer.from(seedB64, "base64");
  if (seed.length !== 32) throw new Error("RH_PRIVATE_KEY_B64 must decode to a 32-byte Ed25519 seed");
  return crypto.createPrivateKey({ key: Buffer.concat([PKCS8_ED25519_PREFIX, seed]), format: "der", type: "pkcs8" });
}
function rhSignMessage(apiKey, timestamp, reqPath, method, body, seedB64) {
  const message = `${apiKey}${timestamp}${reqPath}${String(method).toUpperCase()}${body || ""}`;
  const key = loadEd25519PrivateKey(seedB64);
  return crypto.sign(null, Buffer.from(message, "utf8"), key).toString("base64");
}
function rhSignerAvailable() {
  try { loadEd25519PrivateKey(Buffer.alloc(32).toString("base64")); return true; } catch (_) { return false; }
}
function parseBoolEnv(name, def) {
  const raw = process.env[name];
  if (raw == null) return def;
  return /^(1|true|yes|on)$/i.test(String(raw).trim());
}
function rhAllowedSymbols() {
  return String(process.env.RH_ALLOWED_SYMBOLS || "").split(/[;,]/).map((s) => s.trim().toUpperCase()).filter(Boolean);
}

const RH = {
  unlockCode: crypto.randomBytes(4).toString("hex"),
  unlocked: false,
  killed: false,
  ordersDay: "",
  ordersToday: 0,
  creds() { return { apiKey: String(process.env.RH_API_KEY || "").trim(), seed: String(process.env.RH_PRIVATE_KEY_B64 || "").trim() }; },
  hasCreds() { const c = this.creds(); return !!(c.apiKey && c.seed); },
  liveEnv() { return parseBoolEnv("RH_LIVE_ENABLED", false); },
  limitOnly() { return parseBoolEnv("RH_LIMIT_ONLY", true); },
  maxNotional() { const n = Number(process.env.RH_MAX_NOTIONAL); return Number.isFinite(n) && n >= 0 ? n : 25; },
  maxOrdersPerDay() { const n = parseInt(process.env.RH_MAX_ORDERS_PER_DAY || "3", 10); return Number.isFinite(n) && n >= 0 ? n : 3; },
  baseUrl() { return String(process.env.RH_BASE_URL || RH_DOC_BASE).replace(/\/+$/, ""); },
  todayCount() {
    const day = new Date().toISOString().slice(0, 10);
    if (this.ordersDay !== day) { this.ordersDay = day; this.ordersToday = 0; }
    return this.ordersToday;
  },
  bump() { this.todayCount(); this.ordersToday += 1; },
  publicStatus() {
    let host = "";
    try { host = new URL(this.baseUrl()).hostname; } catch (_) {}
    return {
      ok: true, version: APP_VERSION, runtime: "node",
      liveEnabledEnv: this.liveEnv(),
      credentialsPresent: this.hasCreds(),
      signerAvailable: rhSignerAvailable(),
      unlocked: this.unlocked, killed: this.killed,
      readOnlyAvailable: this.hasCreds() && rhSignerAvailable() && !this.killed,
      ordersAllowed: false,
      limitOnly: this.limitOnly(),
      maxNotional: this.maxNotional(),
      maxOrdersPerDay: this.maxOrdersPerDay(),
      ordersToday: this.todayCount(),
      allowedSymbols: rhAllowedSymbols(),
      stocksSupported: false,
      stocksNote: "Robinhood has no official public stock-trading API. Stocks stay paper / ticket-export only. This adapter uses only the official Crypto Trading API.",
      baseHost: host,
      usingOfficialHost: host === "trading.robinhood.com",
    };
  },
  orderBlockReasons(client) {
    const reasons = [];
    client = client || {};
    if (this.killed) reasons.push("Kill switch is on. Restart the helper to clear it after you intend to trade again.");
    if (!this.liveEnv()) reasons.push("RH_LIVE_ENABLED is not set to 1 on the helper (default is off).");
    if (!this.hasCreds()) reasons.push("RH_API_KEY / RH_PRIVATE_KEY_B64 are not set (env or robinhood.env).");
    if (!rhSignerAvailable()) reasons.push("No Ed25519 backend.");
    if (!this.unlocked) reasons.push("Session unlock code has not been accepted.");
    if (!client.liveSwitch) reasons.push("UI live switch is off.");
    if (String(client.confirmPhrase || "").trim() !== RH_CONFIRM_PHRASE) reasons.push("Confirmation phrase must be exactly ENABLE LIVE.");
    if (!client.confirmOrder) reasons.push("Per-order confirmation is required.");
    if (!rhAllowedSymbols().length) reasons.push("RH_ALLOWED_SYMBOLS is empty — no live symbols are permitted.");
    if (this.maxNotional() <= 0) reasons.push("RH_MAX_NOTIONAL is 0.");
    if (this.todayCount() >= this.maxOrdersPerDay()) reasons.push("Daily live order cap reached.");
    return reasons;
  },
};

function rhBuildHeaders(method, reqPath, body, timestamp) {
  const { apiKey, seed } = RH.creds();
  if (!apiKey || !seed) throw new Error("Robinhood credentials are not configured.");
  const ts = timestamp != null ? String(timestamp) : String(Math.floor(Date.now() / 1000));
  const sig = rhSignMessage(apiKey, ts, reqPath, method, body || "", seed);
  return { "x-api-key": apiKey, "x-timestamp": ts, "x-signature": sig, "Content-Type": "application/json; charset=utf-8", Accept: "application/json" };
}

async function rhForward(method, reqPath, body) {
  const payload = body || "";
  const headers = rhBuildHeaders(method, reqPath, payload);
  const url = RH.baseUrl() + reqPath;
  const opts = { method: method.toUpperCase(), headers };
  if (!["GET", "HEAD"].includes(opts.method) && payload) opts.body = payload;
  const res = await fetch(url, opts);
  const text = await res.text();
  let data = text;
  try { data = text ? JSON.parse(text) : {}; } catch (_) {}
  return { status: res.status, data };
}

function rhSafeOrderBody(data) {
  data = data || {};
  const asset = String(data.assetClass || data.asset || "crypto").toLowerCase();
  if (asset === "equity" || asset === "stock" || asset === "stocks") {
    return { error: "Stocks are not available on the official Robinhood Crypto Trading API. Use paper / ticket export." };
  }
  let symbol = String(data.symbol || "").toUpperCase().replace("/", "-").replace(/USDT$/, "-USD");
  if (/^[A-Z]{2,10}$/.test(symbol)) symbol = symbol + "-USD";
  if (!/^[A-Z0-9]{2,10}-USD$/.test(symbol)) return { error: "Symbol must look like BTC-USD." };
  const allowed = rhAllowedSymbols();
  if (allowed.length && !allowed.includes(symbol)) return { error: symbol + " is not in RH_ALLOWED_SYMBOLS." };
  const side = String(data.side || "").toLowerCase();
  if (side !== "buy" && side !== "sell") return { error: "side must be buy or sell." };
  const typ = String(data.type || data.orderType || "limit").toLowerCase();
  if (!["limit", "market", "stop_limit", "stop_loss"].includes(typ)) return { error: "Unsupported order type." };
  if (RH.limitOnly() && typ !== "limit") return { error: "This helper is configured for limit orders only (RH_LIMIT_ONLY)." };
  const clientOrderId = String(data.client_order_id || data.clientOrderId || "").trim() || crypto.randomUUID();
  const qty = data.asset_quantity != null ? data.asset_quantity : (data.qty != null ? data.qty : data.quantity);
  const quote = data.quote_amount != null ? data.quote_amount : (data.notional != null ? data.notional : data.usd);
  const limitPrice = data.limit_price != null ? data.limit_price : (data.limitPrice != null ? data.limitPrice : data.price);
  const body = { client_order_id: clientOrderId, side, type: typ, symbol };
  let notional = null;
  try {
    if (typ === "market") {
      const cfg = {};
      if (qty != null) cfg.asset_quantity = String(qty);
      if (quote != null) cfg.quote_amount = String(quote);
      if (!Object.keys(cfg).length) return { error: "Market orders need asset_quantity or quote_amount." };
      body.market_order_config = cfg;
      if (quote != null) notional = Number(quote);
    } else {
      const cfg = {};
      if (qty != null) cfg.asset_quantity = String(qty);
      if (quote != null) cfg.quote_amount = String(quote);
      if (limitPrice == null) return { error: "Limit orders need a limit_price." };
      cfg.limit_price = String(limitPrice);
      if (typ === "limit") body.limit_order_config = cfg;
      else {
        const stop = data.stop_price != null ? data.stop_price : data.stopPrice;
        if (stop == null) return { error: typ + " needs stop_price." };
        cfg.stop_price = String(stop);
        cfg.time_in_force = String(data.time_in_force || "gtc");
        if (typ === "stop_limit") body.stop_limit_order_config = cfg;
        else body.stop_loss_order_config = cfg;
      }
      if (quote != null) notional = Number(quote);
      else if (qty != null && limitPrice != null) notional = Number(qty) * Number(limitPrice);
    }
  } catch (_) { return { error: "Quantity or price was not a number." }; }
  if (notional != null && !Number.isFinite(notional)) return { error: "Quantity or price was not a number." };
  if (notional != null && notional > RH.maxNotional()) return { error: `Notional $${notional.toFixed(2)} exceeds RH_MAX_NOTIONAL=$${RH.maxNotional().toFixed(2)}.` };
  if (notional != null && notional <= 0) return { error: "Notional must be positive." };
  return { order: body };
}

async function handleRhGet(p, qs, res) {
  if (p === "/api/rh/status") {
    const st = RH.publicStatus();
    st.orderBlockReasons = RH.orderBlockReasons({}).filter((r) => !/confirmation phrase|live switch|per-order/i.test(r));
    st.ordersAllowed = false;
    st.sessionLive = RH.unlocked && RH.liveEnv() && RH.hasCreds() && !RH.killed;
    return send(res, 200, st);
  }
  if (!RH.hasCreds()) return send(res, 409, { ok: false, error: "Robinhood credentials are not configured on the helper.", readOnly: true });
  if (!rhSignerAvailable()) return send(res, 501, { ok: false, error: "Ed25519 signing is unavailable." });
  if (RH.killed) return send(res, 423, { ok: false, error: "Kill switch is on." });
  const mapping = {
    "/api/rh/test": "/api/v1/crypto/trading/accounts/",
    "/api/rh/account": "/api/v1/crypto/trading/accounts/",
    "/api/rh/holdings": "/api/v1/crypto/trading/holdings/",
    "/api/rh/pairs": "/api/v1/crypto/trading/trading_pairs/",
  };
  if (mapping[p]) {
    const up = await rhForward("GET", mapping[p]);
    return send(res, up.status, { ok: up.status >= 200 && up.status < 300, upstreamStatus: up.status, data: up.data, readOnly: true });
  }
  if (p === "/api/rh/quotes") {
    const raw = qs.get("symbols") || qs.get("symbol") || "";
    const symbols = String(raw).split(/[;,]/).map((s) => s.trim().toUpperCase()).filter(Boolean).slice(0, 8);
    if (!symbols.length) return send(res, 400, { ok: false, error: "Pass ?symbols=BTC-USD,ETH-USD" });
    const upath = "/api/v1/crypto/marketdata/best_bid_ask/?symbol=" + symbols.join(",");
    const up = await rhForward("GET", upath);
    return send(res, up.status, { ok: up.status >= 200 && up.status < 300, upstreamStatus: up.status, data: up.data, readOnly: true });
  }
  return send(res, 404, { ok: false, error: "Not found" });
}

async function handleRhPost(p, data, res) {
  if (p === "/api/rh/unlock") {
    const code = String(data.code || data.unlockCode || "").trim();
    const a = Buffer.from(code);
    const b = Buffer.from(RH.unlockCode);
    const same = a.length === b.length && crypto.timingSafeEqual(a, b);
    if (same) {
      RH.unlocked = true; RH.killed = false;
      return send(res, 200, { ok: true, unlocked: true, note: "Session unlocked. Live orders still need RH_LIVE_ENABLED=1, ENABLE LIVE, the UI switch, limits, and a per-order confirm." });
    }
    RH.unlocked = false;
    return send(res, 401, { ok: false, unlocked: false, error: "Unlock code did not match." });
  }
  if (p === "/api/rh/kill") {
    RH.killed = true; RH.unlocked = false;
    return send(res, 200, { ok: true, killed: true, note: "Live is disabled for this process. Open orders were not cancelled." });
  }
  if (p === "/api/rh/dry-run") {
    if (!RH.hasCreds()) return send(res, 409, { ok: false, error: "Credentials are not configured." });
    const built = rhSafeOrderBody(data.order || data);
    if (built.error) return send(res, 400, { ok: false, error: built.error, dryRun: true });
    const body = JSON.stringify(built.order);
    const upath = "/api/v1/crypto/trading/orders/";
    const headers = rhBuildHeaders("POST", upath, body);
    return send(res, 200, {
      ok: true, dryRun: true, sent: false, method: "POST", path: upath, url: RH.baseUrl() + upath, body: built.order,
      headers: { "x-api-key": "(present, redacted)", "x-timestamp": headers["x-timestamp"], "x-signature": headers["x-signature"] },
      note: "Signed locally and not sent to Robinhood.",
    });
  }
  if (p === "/api/rh/orders") {
    const reasons = RH.orderBlockReasons(data);
    if (reasons.length) return send(res, 403, { ok: false, error: "Live order blocked.", reasons, sent: false });
    const built = rhSafeOrderBody(data.order || data);
    if (built.error) return send(res, 400, { ok: false, error: built.error, sent: false });
    const body = JSON.stringify(built.order);
    const up = await rhForward("POST", "/api/v1/crypto/trading/orders/", body);
    if (up.status >= 200 && up.status < 300) RH.bump();
    return send(res, up.status, { ok: up.status >= 200 && up.status < 300, upstreamStatus: up.status, data: up.data, sent: true, mode: "live" });
  }
  if (/\/api\/rh\/orders\/[^/]+\/cancel\/?$/.test(p) || p === "/api/rh/cancel") {
    const reasons = RH.orderBlockReasons(data);
    if (reasons.length) return send(res, 403, { ok: false, error: "Cancel blocked.", reasons, sent: false });
    let oid = String(data.id || data.order_id || "").trim();
    const m = /\/api\/rh\/orders\/([^/]+)\/cancel/.exec(p);
    if (m) oid = m[1];
    if (!oid) return send(res, 400, { ok: false, error: "Missing order id." });
    if (!/^[A-Za-z0-9_-]{8,80}$/.test(oid)) return send(res, 400, { ok: false, error: "Invalid order id." });
    const up = await rhForward("POST", `/api/v1/crypto/trading/orders/${oid}/cancel/`, "");
    return send(res, up.status, { ok: up.status >= 200 && up.status < 300, upstreamStatus: up.status, data: up.data, sent: true });
  }
  return send(res, 404, { ok: false, error: "Not found" });
}


function stripSecrets(obj) {
  if (Array.isArray(obj)) return obj.map(stripSecrets);
  if (obj && typeof obj === "object") {
    const out = {};
    for (const [k, v] of Object.entries(obj)) {
      if (["apikey","api_key","authorization","key","token","secret","password"].includes(k.toLowerCase())) continue;
      out[k] = stripSecrets(v);
    }
    return out;
  }
  return obj;
}
function cacheGet(key) {
  const hit = cache.get(key);
  if (!hit) return null;
  if (Date.now() - hit.ts > CACHE_TTL) { cache.delete(key); return null; }
  return hit.val;
}
function cacheSet(key, val) { cache.set(key, { ts: Date.now(), val }); }
function num(x) {
  const n = Number(x);
  return Number.isFinite(n) ? n : null;
}

function storeSetCookie(res) {
  const raw = typeof res.headers.getSetCookie === "function"
    ? res.headers.getSetCookie()
    : (res.headers.get("set-cookie") ? [res.headers.get("set-cookie")] : []);
  const map = new Map();
  if (yahooCookies) {
    for (const part of yahooCookies.split(";")) {
      const i = part.indexOf("=");
      if (i > 0) map.set(part.slice(0, i).trim(), part.slice(i + 1).trim());
    }
  }
  for (const c of raw) {
    const nv = String(c).split(";")[0];
    const i = nv.indexOf("=");
    if (i > 0) map.set(nv.slice(0, i).trim(), nv.slice(i + 1).trim());
  }
  yahooCookies = [...map.entries()].map(([k, v]) => k + "=" + v).join("; ");
}

async function httpJson(url, opts = {}) {
  const headers = Object.assign({ "User-Agent": UA, Accept: "application/json,text/plain,*/*", "Accept-Language": "en-US,en;q=0.9" }, opts.headers || {});
  if (opts.cookies) headers.Cookie = opts.cookies;
  const res = await fetch(url, { headers, method: opts.method || "GET", body: opts.body, signal: AbortSignal.timeout(opts.timeout || 20000) });
  if (opts.captureCookies) storeSetCookie(res);
  const text = await res.text();
  if (!res.ok) {
    const err = new Error("HTTP " + res.status);
    err.status = res.status;
    err.body = text.slice(0, 400);
    throw err;
  }
  return text ? JSON.parse(text) : {};
}

function yahooSymbol(sym) {
  return String(sym || "").trim().toUpperCase().replace(/\s+/g, "").replace(/\./g, "-");
}

async function ensureYahooCrumb(force) {
  if (yahooCrumb && !force) return yahooCrumb;
  try {
    const r = await fetch("https://fc.yahoo.com", { headers: { "User-Agent": UA }, redirect: "follow", signal: AbortSignal.timeout(15000) });
    storeSetCookie(r);
    await r.arrayBuffer();
  } catch (_) {}
  const res = await fetch("https://query1.finance.yahoo.com/v1/test/getcrumb", {
    headers: { "User-Agent": UA, Accept: "text/plain,*/*", Cookie: yahooCookies },
    signal: AbortSignal.timeout(15000),
  });
  storeSetCookie(res);
  yahooCrumb = (await res.text()).trim();
  if (!yahooCrumb) throw new Error("Yahoo did not return a crumb");
  return yahooCrumb;
}

async function fetchYahoo(symbol, interval, range) {
  const ysym = yahooSymbol(symbol);
  if (!ysym || ysym.length > 16) return { symbol, error: "Invalid symbol", candles: [] };
  interval = interval || "1d";
  range = range || "6mo";
  const key = "yahoo:" + ysym + ":" + interval + ":" + range;
  const cached = cacheGet(key);
  if (cached) return cached;
  try {
    const crumb = await ensureYahooCrumb(false);
    const url = `https://query1.finance.yahoo.com/v8/finance/chart/${encodeURIComponent(ysym)}?interval=${interval}&range=${range}&crumb=${encodeURIComponent(crumb)}`;
    let data;
    try {
      data = await httpJson(url, { cookies: yahooCookies, captureCookies: true });
    } catch (e) {
      if (e.status === 401 || e.status === 403 || e.status === 429) {
        await ensureYahooCrumb(true);
        data = await httpJson(url.replace(/crumb=[^&]+/, "crumb=" + encodeURIComponent(yahooCrumb)), { cookies: yahooCookies, captureCookies: true });
      } else {
        return { symbol, error: "Yahoo network error: " + (e.message || e), candles: [] };
      }
    }
    const err = data && data.chart && data.chart.error;
    const results = (data && data.chart && data.chart.result) || [];
    if (err) return { symbol, error: err.description || err.code || String(err), candles: [] };
    if (!results.length) return { symbol, error: "No chart result from Yahoo", candles: [] };
    const r = results[0];
    const meta = r.meta || {};
    const ts = r.timestamp || [];
    const quote = ((r.indicators || {}).quote || [{}])[0];
    const candles = [];
    for (let i = 0; i < ts.length; i++) {
      const o = num((quote.open || [])[i]);
      const h = num((quote.high || [])[i]);
      const l = num((quote.low || [])[i]);
      const c = num((quote.close || [])[i]);
      if (o == null || h == null || l == null || c == null) continue;
      candles.push({ t: ts[i] * 1000, o, h, l, c, v: num((quote.volume || [])[i]) || 0 });
    }
    let last = num(meta.regularMarketPrice);
    if (last == null && candles.length) last = candles[candles.length - 1].c;
    const out = {
      symbol, yahooSymbol: ysym, currency: meta.currency || "USD",
      exchange: meta.exchangeName || "", last, candles,
      source: "Yahoo Finance", error: candles.length ? null : "Yahoo returned no usable bars",
    };
    if (candles.length) cacheSet(key, out);
    return out;
  } catch (e) {
    return { symbol, error: "Yahoo parse error: " + (e.message || e), candles: [] };
  }
}

function parseNasdaqPx(val) {
  if (val == null) return null;
  return num(String(val).replace(/[$,]/g, "").trim());
}

async function fetchNasdaq(symbol) {
  const raw = String(symbol || "").trim().toUpperCase();
  const nasdaqSym = raw.replace(/[-.]/g, "/");
  const asset = ETF_SET.has(raw) ? "etf" : "stocks";
  const key = "nasdaq:" + nasdaqSym + ":" + asset;
  const cached = cacheGet(key);
  if (cached) return cached;
  const to = new Date();
  const frm = new Date(to.getTime() - 200 * 86400000);
  const iso = (d) => d.toISOString().slice(0, 10);
  const url = `https://api.nasdaq.com/api/quote/${encodeURIComponent(nasdaqSym)}/historical?assetclass=${asset}&fromdate=${iso(frm)}&todate=${iso(to)}&limit=200`;
  try {
    const data = await httpJson(url);
    const rows = (((data.data || {}).tradesTable || {}).rows) || [];
    if (!rows.length) {
      const msg = ((data.status || {}).bCodeMessage || [])[0];
      return { symbol, error: (msg && msg.errorMessage) || "Nasdaq returned no rows", candles: [] };
    }
    const candles = [];
    for (const row of rows.slice().reverse()) {
      const parts = String(row.date || "").split("/");
      if (parts.length !== 3) continue;
      const t = Date.parse(`${parts[2]}-${parts[0]}-${parts[1]}T00:00:00`);
      if (!Number.isFinite(t)) continue;
      const o = parseNasdaqPx(row.open), h = parseNasdaqPx(row.high), l = parseNasdaqPx(row.low), c = parseNasdaqPx(row.close);
      if (o == null || h == null || l == null || c == null) continue;
      const v = num(String(row.volume || "0").replace(/,/g, "")) || 0;
      candles.push({ t, o, h, l, c, v });
    }
    const out = {
      symbol, currency: "USD", exchange: "Nasdaq",
      last: candles.length ? candles[candles.length - 1].c : null,
      candles, source: "Nasdaq",
      error: candles.length ? null : "Nasdaq returned no usable bars",
    };
    if (candles.length) cacheSet(key, out);
    return out;
  } catch (e) {
    return { symbol, error: "Nasdaq error: " + (e.message || e), candles: [] };
  }
}

async function fetchStock(symbol) {
  const row = await fetchYahoo(symbol, "1d", "6mo");
  if (row.candles && row.candles.length) return row;
  const fb = await fetchNasdaq(symbol);
  if (fb.candles && fb.candles.length) {
    fb.fallbackFrom = row.error || "Yahoo failed";
    return fb;
  }
  const err = [row.error, fb.error].filter(Boolean).join(" / ");
  return { symbol, error: err || "No stock data", candles: [] };
}

async function fetchBinanceTickers() {
  const cached = cacheGet("bv:tickers");
  if (cached) return cached;
  const data = await httpJson("https://data-api.binance.vision/api/v3/ticker/24hr");
  cacheSet("bv:tickers", data);
  return data;
}

async function fetchBinanceKlines(symbol, interval) {
  const sym = String(symbol || "").trim().toUpperCase();
  interval = (interval || "1d").toLowerCase();
  if (!BINANCE_INTERVALS.has(interval)) {
    return { symbol: sym, error: "Unsupported crypto interval: " + interval, candles: [] };
  }
  const key = "bv:k:" + sym + ":" + interval;
  const cached = cacheGet(key);
  if (cached) return cached;
  try {
    const data = await httpJson(`https://data-api.binance.vision/api/v3/klines?symbol=${encodeURIComponent(sym)}&interval=${interval}&limit=80`);
    if (!Array.isArray(data) || !data.length) {
      const out = { symbol: sym, error: "No klines from Binance Vision", candles: [] };
      cacheSet(key, out);
      return out;
    }
    const candles = data.map((row) => ({
      t: Number(row[0]), o: Number(row[1]), h: Number(row[2]), l: Number(row[3]), c: Number(row[4]), v: Number(row[5]),
    }));
    const out = { symbol: sym, last: candles[candles.length - 1].c, candles, error: null, source: "Binance Vision" };
    cacheSet(key, out);
    return out;
  } catch (e) {
    return { symbol: sym, error: "Binance Vision error: " + (e.message || e), candles: [] };
  }
}

function guessAssetClass(symbol, asset) {
  const a = String(asset || "").trim().toLowerCase();
  if (a === "crypto" || a === "coin") return "crypto";
  if (a === "etf") return "etf";
  if (a === "equity" || a === "stock" || a === "stocks") return "equity";
  const s = String(symbol || "").trim().toUpperCase();
  if (s.endsWith("USDT")) return "crypto";
  return "equity";
}

async function fetchCandles(symbol, interval, assetClass) {
  interval = interval || "1d";
  assetClass = guessAssetClass(symbol, assetClass);
  if (assetClass === "crypto") {
    const row = await fetchBinanceKlines(symbol, interval);
    row.assetClass = "crypto";
    row.interval = interval;
    return row;
  }
  const mapped = YAHOO_INTERVALS[interval.toLowerCase()];
  if (!mapped) {
    return { symbol, assetClass, interval, error: "Unsupported stock interval: " + interval, candles: [] };
  }
  const row = await fetchYahoo(symbol, mapped[0], mapped[1]);
  if (row.candles && row.candles.length) {
    row.assetClass = assetClass;
    row.interval = interval;
    return row;
  }
  if (["1d","1wk","1w"].includes(interval.toLowerCase())) {
    const fb = await fetchNasdaq(symbol);
    if (fb.candles && fb.candles.length) {
      fb.fallbackFrom = row.error || "Yahoo failed";
      fb.assetClass = assetClass;
      fb.interval = interval;
      return fb;
    }
  }
  row.assetClass = assetClass;
  row.interval = interval;
  return row;
}

function send(res, status, payload, ctype) {
  const body = ctype ? payload : Buffer.from(JSON.stringify(payload));
  res.writeHead(status, {
    "Content-Type": ctype || "application/json; charset=utf-8",
    "Content-Length": Buffer.byteLength(body),
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, Authorization, X-Api-Key, X-Target-Base-Url",
    "Cache-Control": "no-store",
  });
  res.end(body);
}

function parseSymbols(qs, name) {
  const raw = qs.get(name) || "";
  return raw.replace(/;/g, ",").split(",").map((s) => s.trim().toUpperCase()).filter(Boolean).slice(0, 40);
}

function readBody(req) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let n = 0;
    req.on("data", (c) => {
      n += c.length;
      if (n > 1_000_000) { reject(new Error("Request body too large")); req.destroy(); return; }
      chunks.push(c);
    });
    req.on("end", () => resolve(Buffer.concat(chunks).toString("utf8")));
    req.on("error", reject);
  });
}


function aiJoinUrl(base, path) {
  base = String(base || "").trim().replace(/\/+$/, "");
  path = "/" + String(path || "").replace(/^\/+/, "");
  if (base.endsWith(path)) return base;
  if (path === "/chat/completions" && base.endsWith("/chat/completions")) return base;
  return base + path;
}
function aiCandidateBases(base) {
  const b = String(base || "").trim().replace(/\/+$/, "");
  const out = b ? [b] : [];
  if (b.endsWith("/v1")) {
    const alt = b.slice(0, -3).replace(/\/+$/, "");
    if (alt && !out.includes(alt)) out.push(alt);
  } else if (b && !b.endsWith("/chat/completions")) {
    const alt = b + "/v1";
    if (!out.includes(alt)) out.push(alt);
  }
  return out.length ? out : [b];
}
function corsHeaders(extra) {
  return Object.assign({
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, Authorization, X-Api-Key, X-Target-Base-Url",
    "Cache-Control": "no-store",
  }, extra || {});
}

const MIME = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".ico": "image/x-icon",
  ".md": "text/markdown; charset=utf-8",
};

async function handle(req, res) {
  if (req.method === "OPTIONS") {
    res.writeHead(204, {
      "Access-Control-Allow-Origin": "*",
      "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
      "Access-Control-Allow-Headers": "Content-Type, Authorization, X-Api-Key, X-Target-Base-Url",
      "Cache-Control": "no-store",
    });
    res.end();
    return;
  }
  const url = new URL(req.url, "http://127.0.0.1");
  const p = decodeURIComponent(url.pathname);
  const qs = url.searchParams;
  try {
    if (req.method === "GET" && p === "/api/health") {
      const st = RH.publicStatus();
      return send(res, 200, {
        ok: true, service: "pdragon-desk", runtime: "node", version: APP_VERSION, asOf: nowIso(),
        stocks: "yahoo", crypto: "binance-vision",
        robinhood: {
          liveEnabledEnv: st.liveEnabledEnv, credentialsPresent: st.credentialsPresent,
          unlocked: st.unlocked, killed: st.killed, readOnlyAvailable: st.readOnlyAvailable, stocksSupported: false,
        },
        research: research.researchHealth(),
      });
    }
    if (req.method === "GET" && p === "/api/sec/filings") {
      const r = await research.handleSecFilings(qs.get("ticker") || qs.get("symbol") || "");
      r.payload.asOf = nowIso();
      return send(res, r.status, r.payload);
    }
    if (req.method === "GET" && p === "/api/sec/facts") {
      const r = await research.handleSecFacts(qs.get("ticker") || qs.get("symbol") || "");
      r.payload.asOf = nowIso();
      return send(res, r.status, r.payload);
    }
    if (req.method === "GET" && p === "/api/crypto-info") {
      const r = await research.handleCryptoInfo(qs.get("symbol") || qs.get("ticker") || "");
      r.payload.asOf = nowIso();
      return send(res, r.status, r.payload);
    }
    if (req.method === "GET" && p === "/api/movers") {
      const universe = String(qs.get("universe") || "").split(",").map((x) => x.trim().toUpperCase()).filter(Boolean);
      const r = await research.handleMovers({
        asset: qs.get("asset") || "both", tab: qs.get("tab") || "gainers", window: qs.get("window") || "1d",
        minPrice: qs.get("minPrice") || 0, minVolume: qs.get("minVolume") || 0, count: qs.get("count") || 25,
        universe, quoteFn: fetchStock,
      });
      r.payload.asOf = nowIso();
      return send(res, r.status, r.payload);
    }
    if (req.method === "GET" && p.startsWith("/api/rh/")) {
      return handleRhGet(p, qs, res);
    }
    if (req.method === "POST" && p.startsWith("/api/rh/")) {
      let body;
      try { body = JSON.parse((await readBody(req)) || "{}"); }
      catch (e) { return send(res, 400, { ok: false, error: "Invalid JSON: " + e.message }); }
      return handleRhPost(p, body, res);
    }
    if (req.method === "GET" && p === "/api/stocks") {
      const symbols = parseSymbols(qs, "symbols");
      if (!symbols.length) return send(res, 400, { ok: false, error: "Pass ?symbols=SPY,AAPL,MSFT", series: [] });
      const rows = await Promise.all(symbols.map(fetchStock));
      const failed = rows.filter((r) => r.error || !(r.candles && r.candles.length)).length;
      return send(res, 200, {
        ok: failed < symbols.length,
        source: "Yahoo Finance, Nasdaq fallback (via local helper)",
        asOf: nowIso(), requested: symbols.length, failed, series: rows,
      });
    }
    if (req.method === "GET" && (p === "/api/crypto" || p === "/api/crypto/klines")) {
      const symbols = parseSymbols(qs, "symbols");
      if (!symbols.length) return send(res, 400, { ok: false, error: "Pass ?symbols=BTCUSDT,ETHUSDT", series: [] });
      const rows = await Promise.all(symbols.map((s) => fetchBinanceKlines(s, qs.get("interval") || "1d")));
      const failed = rows.filter((r) => r.error || !(r.candles && r.candles.length)).length;
      return send(res, 200, { ok: failed < symbols.length, source: "Binance Vision (via local helper)", asOf: nowIso(), failed, series: rows });
    }
    if (req.method === "GET" && p === "/api/crypto/tickers") {
      try {
        const tickers = await fetchBinanceTickers();
        return send(res, 200, { ok: true, source: "Binance Vision (via local helper)", asOf: nowIso(), tickers });
      } catch (e) {
        return send(res, 502, { ok: false, error: String(e.message || e), source: "Binance Vision", tickers: [] });
      }
    }
    if (req.method === "GET" && p === "/api/candles") {
      const symbol = (qs.get("symbol") || qs.get("symbols") || "").split(",")[0].trim();
      const interval = (qs.get("interval") || "1d").trim();
      const asset = (qs.get("assetClass") || qs.get("asset") || "").trim();
      if (!symbol) return send(res, 400, { ok: false, error: "Pass ?symbol=AAPL&interval=1d&assetClass=equity", candles: [] });
      const row = await fetchCandles(symbol, interval, asset);
      const ok = !!(row.candles && row.candles.length) && !row.error;
      return send(res, ok ? 200 : 502, {
        ok, asOf: nowIso(), source: row.source, series: [row],
        symbol: row.symbol || symbol, interval, assetClass: row.assetClass || asset,
        candles: row.candles || [], last: row.last, error: ok ? null : (row.error || "No candles"),
      });
    }
    if (req.method === "POST" && p === "/api/ai") {
      let body;
      try { body = JSON.parse((await readBody(req)) || "{}"); }
      catch (e) { return send(res, 400, { ok: false, error: "Invalid JSON: " + e.message }); }
      let base = (body.baseUrl || body.base_url || req.headers["x-target-base-url"] || process.env.XAI_BASE_URL || process.env.AI_BASE_URL || "").trim().replace(/\/+$/, "");
      if (!base) base = "https://api.x.ai/v1";
      if (!/^https?:\/\//i.test(base)) return send(res, 400, { ok: false, error: "baseUrl must be http(s)" });
      let key = body.apiKey || body.api_key || "";
      const auth = req.headers.authorization || "";
      if (!key && auth.toLowerCase().startsWith("bearer ")) key = auth.slice(7).trim();
      if (!key) key = (process.env.XAI_API_KEY || process.env.AI_API_KEY || "").trim();
      const wantModels = String(body.path || "").replace(/\/+$/, "").endsWith("models") || body.action === "models";
      const wantStream = !!body.stream;
      if (!wantModels && (!body.model || !body.messages)) return send(res, 400, { ok: false, error: "Provide model and messages" });
      const headers = {
        "User-Agent": UA,
        Accept: wantStream ? "text/event-stream, application/json" : "application/json",
        "Accept-Encoding": "identity",
        "Content-Type": "application/json",
      };
      if (key) headers.Authorization = "Bearer " + key;
      const payload = wantModels ? null : {
        model: body.model,
        messages: body.messages,
        temperature: body.temperature ?? 0.7,
        max_tokens: body.max_tokens || body.maxTokens || 400,
        stream: !!wantStream,
      };
      const ac = new AbortController();
      const onClose = () => { try { ac.abort(); } catch (_) {} };
      req.on("close", onClose);
      let up, chosen, lastErr;
      try {
        for (const b of aiCandidateBases(base)) {
          const url = aiJoinUrl(b, wantModels ? "/models" : "/chat/completions");
          try {
            up = await fetch(url, {
              method: wantModels ? "GET" : "POST",
              headers,
              body: payload ? JSON.stringify(payload) : undefined,
              signal: ac.signal,
            });
          } catch (e) {
            lastErr = e;
            up = null;
            continue;
          }
          if (up.status === 404 && b !== aiCandidateBases(base).slice(-1)[0]) continue;
          chosen = url;
          break;
        }
        if (!up) return send(res, 502, { ok: false, error: redact(String((lastErr && lastErr.message) || lastErr || "Could not reach the AI server")) });
        const ctype = String(up.headers.get("content-type") || "").toLowerCase();
        const looksSse = ctype.includes("event-stream") || ctype.includes("text/plain");
        if (wantStream && up.ok && (looksSse || !ctype.includes("json")) && up.body) {
          res.writeHead(up.status, corsHeaders({
            "Content-Type": up.headers.get("content-type") || "text/event-stream",
            "Cache-Control": "no-store, no-transform",
            "X-Accel-Buffering": "no",
            "Connection": "close",
            "X-Pdragon-Upstream": chosen || "",
          }));
          const reader = up.body.getReader();
          try {
            while (true) {
              const { done, value } = await reader.read();
              if (done) break;
              if (!res.write(Buffer.from(value))) {
                await new Promise((resolve) => res.once("drain", resolve));
              }
            }
          } catch (e) {
            if (!ac.signal.aborted) { /* client may have gone away */ }
          } finally {
            try { res.end(); } catch (_) {}
          }
          return;
        }
        const text = await up.text();
        if (!up.ok) {
          res.writeHead(up.status, corsHeaders({
            "Content-Type": up.headers.get("content-type") || "application/json; charset=utf-8",
            "X-Pdragon-Upstream": chosen || "",
          }));
          return res.end(text);
        }
        if (wantStream && /^\s*data:/.test(text)) {
          res.writeHead(up.status, corsHeaders({
            "Content-Type": "text/event-stream",
            "Cache-Control": "no-store, no-transform",
            "X-Accel-Buffering": "no",
          }));
          return res.end(text);
        }
        let data;
        try { data = text ? JSON.parse(text) : {}; }
        catch { return send(res, 502, { ok: false, error: "Upstream returned non-JSON" }); }
        if (typeof data === "object" && data) data.ok = up.ok;
        return send(res, up.status, data);
      } catch (e) {
        if (ac.signal.aborted) return;
        return send(res, 502, { ok: false, error: redact(String(e.message || e)) });
      } finally {
        req.off("close", onClose);
      }
    }
        if (req.method === "POST" && p === "/api/ticket") {
      let body;
      try { body = JSON.parse((await readBody(req)) || "{}"); }
      catch (e) { return send(res, 400, { ok: false, error: "Invalid JSON: " + e.message }); }
      const ticket = stripSecrets(body);
      if (ticket.mode !== "paper" && ticket.mode !== "live") ticket.mode = "paper";
      fs.mkdirSync(TICKETS_DIR, { recursive: true });
      const stamp = nowIso().replace(/[:]/g, "-").replace("+", "p");
      const sym = String(ticket.symbol || "TICKET").replace(/[^A-Za-z0-9._-]/g, "").slice(0, 16) || "TICKET";
      const fname = `ticket_${sym}_${ticket.mode}_${stamp}.json`;
      const fpath = path.join(TICKETS_DIR, fname);
      fs.writeFileSync(fpath, JSON.stringify(ticket, null, 2), "utf8");
      return send(res, 200, {
        ok: true, stored: true, brokerage: false, file: fname, path: fpath, asOf: nowIso(),
        note: "Saved locally for review only. No order was placed.",
      });
    }
    if (req.method === "GET" && (p === "/" || p === "/index.html" || !p.startsWith("/api/"))) {
      let rel = p === "/" ? "/index.html" : p;
      const file = path.normalize(path.join(ROOT, rel));
      if (!file.startsWith(ROOT)) return send(res, 403, { ok: false, error: "Forbidden" });
      if (!fs.existsSync(file) || fs.statSync(file).isDirectory()) {
        return send(res, 404, { ok: false, error: "Not found" });
      }
      const ext = path.extname(file).toLowerCase();
      return send(res, 200, fs.readFileSync(file), MIME[ext] || "application/octet-stream");
    }
    return send(res, 404, { ok: false, error: "Not found" });
  } catch (e) {
    return send(res, 500, { ok: false, error: redact(String(e.message || e)) });
  }
}

function parseArgs(argv) {
  const out = { port: Number(process.env.PORT) || DEFAULT_PORT, host: HOST_DEFAULT };
  for (let i = 2; i < argv.length; i++) {
    if (argv[i] === "--port" && argv[i + 1]) out.port = Number(argv[++i]);
    else if (argv[i] === "--host" && argv[i + 1]) out.host = argv[++i];
  }
  return out;
}

const args = parseArgs(process.argv);
if (!["127.0.0.1", "localhost", "::1"].includes(args.host)) {
  console.warn("Warning: binding beyond localhost exposes this proxy. Prefer 127.0.0.1.");
}
const server = http.createServer(handle);
server.listen(args.port, args.host, () => {
  const url = `http://${args.host}:${args.port}/`;
  console.log("PDragonLabs Trading Desk  " + url);
  console.log("APIs: /api/health  /api/stocks  /api/crypto  /api/candles  /api/ai  /api/ticket  /api/rh/*  /api/sec/*  /api/movers  /api/crypto-info");
  console.log("SEC User-Agent:", research.secUserAgent(), "— set SEC_USER_AGENT to your name + contact email.");
  console.log("Binds to localhost. Keys are never logged or written to disk.");
  console.log("Paper is the default. Official Robinhood Crypto API is OFF unless every live gate passes.");
  console.log("Not financial advice. Ctrl+C to stop.");
  console.log("Robinhood session unlock code (this process only, not stored): " + RH.unlockCode);
  if (!RH.liveEnv()) console.log("RH_LIVE_ENABLED is off. Read-only crypto endpoints work if credentials are set; orders will be rejected.");
  if (!RH.hasCreds()) console.log("No RH_API_KEY / RH_PRIVATE_KEY_B64 loaded (env or robinhood.env).");
});
