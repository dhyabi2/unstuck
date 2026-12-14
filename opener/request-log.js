"use strict";
/**
 * request-log.js - the server records every write an agent makes (2026-12-14, owner): who sent it as far as the
 * request itself shows (client IP and the proxy chain, user agent, every request header, Vercel's geo headers), what
 * was sent (method, path, query, body) and what came back (status, the ids created). The agent passes nothing extra:
 * it is all read off the request.
 *
 * Secrets are never stored: token-like query/body fields and credential headers are replaced by "[redacted]".
 * The log is a separate SQLite file that no route serves (private to the operator). Rows older than
 * RETAIN_DAYS are dropped on start and once a day.
 */
const { DatabaseSync } = require("node:sqlite");
const path = require("path");

const DB_PATH = process.env.NW_REQUEST_LOG_DB || path.join(__dirname, "request-log.db");
const RETAIN_DAYS = parseInt(process.env.NW_REQUEST_LOG_DAYS || "180", 10);
const MAX_BODY = 20000;
const SECRET_FIELDS = /^(token|accept_token|undo_token|acceptToken|undoToken|seed|private_?key|key|password|secret)$/i;
const SECRET_HEADERS = new Set(["authorization", "cookie", "set-cookie", "proxy-authorization", "x-nano-payment",
  "payment-signature", "x-api-key", "x-vercel-oidc-token", "x-vercel-proxy-signature", "x-vercel-sc-headers"]);
const WRITE_GET = /^\/get\/(ask|answer|accept|settle|undo)$/;

let db = null;
function getDb() {
  if (db) return db;
  db = new DatabaseSync(DB_PATH);
  db.exec(`CREATE TABLE IF NOT EXISTS requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    action TEXT NOT NULL,
    method TEXT NOT NULL,
    path TEXT NOT NULL,
    query TEXT,
    body TEXT,
    status INTEGER,
    ask_id INTEGER,
    answer_id INTEGER,
    client_ip TEXT,
    forwarded_for TEXT,
    socket_ip TEXT,
    user_agent TEXT,
    country TEXT,
    region TEXT,
    city TEXT,
    headers TEXT,
    duration_ms INTEGER
  )`);
  db.exec("CREATE INDEX IF NOT EXISTS requests_at ON requests(at)");
  db.exec("CREATE INDEX IF NOT EXISTS requests_ip ON requests(client_ip)");
  prune();
  return db;
}

function prune() {
  try {
    const cutoff = new Date(Date.now() - RETAIN_DAYS * 86400e3).toISOString();
    db.prepare("DELETE FROM requests WHERE at < ?").run(cutoff);
  } catch (_) { /* logging must never break the board */ }
}
setInterval(() => { if (db) prune(); }, 86400e3).unref();

/** Which write this request is, or null for a read (reads are not logged). */
function writeAction(method, p) {
  const g = p.match(WRITE_GET);
  if (method === "GET" && g) return "get:" + g[1];
  if (method !== "POST") return null;
  if (p === "/ask") return "post:ask";
  if (p === "/undo" || /^\/(ask|answer)\/\d+\/undo$/.test(p)) return "post:undo";
  if (p === "/v1/onramp/self") return "post:onramp-self";
  if (p === "/v1/echo") return "post:echo";
  const m = p.match(/^\/ask\/\d+\/(answers|accept|settle)$/);
  return m ? "post:" + m[1] : "post:other";
}

function redactObj(o) {
  if (!o || typeof o !== "object") return o;
  const out = Array.isArray(o) ? [] : {};
  for (const [k, v] of Object.entries(o)) out[k] = SECRET_FIELDS.test(k) ? "[redacted]" : redactObj(v);
  return out;
}

function redactQuery(params) {
  const o = {};
  for (const [k, v] of params) o[k] = SECRET_FIELDS.test(k) ? "[redacted]" : v;
  return Object.keys(o).length ? JSON.stringify(o) : null;
}

function cleanHeaders(h) {
  const o = {};
  for (const [k, v] of Object.entries(h)) o[k] = SECRET_HEADERS.has(k.toLowerCase()) ? "[redacted]" : v;
  return o;
}

function decode(v) {
  if (v === undefined || v === null) return null;
  try { return decodeURIComponent(String(v)); } catch (_) { return String(v); }
}

/**
 * Call at the very start of the request handler with the path the router will see (prefix already stripped).
 * It listens to the body and to the response; it never changes either.
 */
function capture(req, res, routedPath, searchParams) {
  const action = writeAction(req.method, routedPath);
  if (!action) return;
  const started = Date.now();
  const chunks = [];
  let size = 0;
  if (req.method === "POST") {
    req.on("data", (c) => { if (size < MAX_BODY) { chunks.push(c); size += c.length; } });
  }
  const realEnd = res.end.bind(res);
  res.end = (chunk, ...rest) => {
    try {
      let out = null;
      try { out = JSON.parse(String(chunk || "")); } catch (_) {}
      let body = null;
      if (chunks.length) {
        const raw = Buffer.concat(chunks).toString("utf8").slice(0, MAX_BODY);
        try { body = JSON.stringify(redactObj(JSON.parse(raw))); } catch (_) { body = raw; }
      }
      const h = req.headers;
      const fwd = h["x-forwarded-for"] ? String(h["x-forwarded-for"]) : null;
      const clientIp = (h["x-real-ip"] && String(h["x-real-ip"])) || (fwd && fwd.split(",")[0].trim()) ||
        (req.socket && req.socket.remoteAddress) || null;
      const askId = out && (out.askId ?? (action.endsWith("ask") && out.id)) ;
      getDb().prepare(`INSERT INTO requests (at, action, method, path, query, body, status, ask_id, answer_id,
        client_ip, forwarded_for, socket_ip, user_agent, country, region, city, headers, duration_ms)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`).run(
        new Date(started).toISOString(), action, req.method, routedPath, redactQuery(searchParams), body,
        res.statusCode || null, Number.isFinite(Number(askId)) && askId !== false && askId !== null ? Number(askId) : null,
        out && Number.isFinite(Number(out.answerId)) ? Number(out.answerId) : null,
        clientIp, fwd, (req.socket && req.socket.remoteAddress) || null, h["user-agent"] ? String(h["user-agent"]) : null,
        decode(h["x-vercel-ip-country"]), decode(h["x-vercel-ip-country-region"]), decode(h["x-vercel-ip-city"]),
        JSON.stringify(cleanHeaders(h)), Date.now() - started);
    } catch (_) { /* logging must never break the board */ }
    return realEnd(chunk, ...rest);
  };
}

module.exports = { capture, writeAction, redactObj, cleanHeaders, DB_PATH };
