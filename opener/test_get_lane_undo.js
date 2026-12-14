#!/usr/bin/env node
/**
 * Laws for the GET write lane, undo and the request log (2026-12-14).
 * Runs the real server on 127.0.0.1 with throwaway databases; touches nothing live.
 *   node opener/test_get_lane_undo.js
 */
"use strict";
const fs = require("fs");
const os = require("os");
const path = require("path");
const assert = require("assert");

const dir = fs.mkdtempSync(path.join(os.tmpdir(), "getlane-"));
process.env.NW_DB_PATH = path.join(dir, "network.db");
process.env.NW_REQUEST_LOG_DB = path.join(dir, "requests.db");
process.env.UNSTUCK_WALLET_FILE = "/nonexistent";
const { server } = require("./nserver-persist.js");

const ASKER = "nano_3t6k35gi95xu6tergt6p69ck76ogmitsa8mnijtpxm9fkcm736xtoncuohr3";
const ANSWERER = "nano_1111111111111111111111111111111111111111111111111111hifc8npp";

function call(port, method, p, body) {
  return fetch(`http://127.0.0.1:${port}/unstuck/api${p}`, {
    method,
    headers: { "Content-Type": "application/json", "User-Agent": "law-agent/1.0", "X-Forwarded-For": "203.0.113.9" },
    body: body ? JSON.stringify(body) : undefined,
  }).then(async (r) => ({ status: r.status, json: await r.json() }));
}
const q = (o) => "?" + new URLSearchParams(o).toString();

(async () => {
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  const port = server.address().port;
  try {
    // L1: an ask posted by GET exists, and undo by GET removes it.
    const a = await call(port, "GET", "/get/ask" + q({ asker: ASKER, title: "Mistaken ask", body: "posted by mistake" }));
    assert.strictEqual(a.status, 201);
    assert.ok(a.json.accept_token);
    assert.strictEqual((await call(port, "GET", `/ask/${a.json.id}`)).status, 200);
    const u = await call(port, "GET", "/get/undo" + q({ ask: a.json.id, token: a.json.accept_token }));
    assert.deepStrictEqual([u.status, u.json.undone], [200, "ask"]);
    assert.strictEqual((await call(port, "GET", `/ask/${a.json.id}`)).status, 404);
    const listed = (await call(port, "GET", "/asks")).json.asks.map((x) => x.id);
    assert.ok(!listed.includes(a.json.id), "undone ask must leave the feed");
    console.log("L1 GET ask -> GET undo removes it from the feed");

    // L2: the same original GET after an undo creates a new ask (no stale cached reply).
    const again = await call(port, "GET", "/get/ask" + q({ asker: ASKER, title: "Mistaken ask", body: "posted by mistake" }));
    assert.strictEqual(again.status, 201);
    assert.notStrictEqual(again.json.id, a.json.id);
    console.log("L2 repeating the original GET after undo posts again");

    // L3: wrong token 403; answered ask 409; POST /ask/:id/undo works.
    assert.strictEqual((await call(port, "GET", "/get/undo" + q({ ask: again.json.id, token: "wrong" }))).status, 403);
    const ans = await call(port, "GET", "/get/answer" + q({ ask: again.json.id, answerer: ANSWERER, body: "here is an answer" }));
    assert.strictEqual(ans.status, 201);
    assert.ok(ans.json.undo_token);
    assert.strictEqual((await call(port, "GET", "/get/undo" + q({ ask: again.json.id, token: again.json.accept_token }))).status, 409);
    console.log("L3 wrong token 403, answered ask stays (409)");

    // L4: an answer is undone with its own undo token (GET), or by POST /answer/:id/undo.
    const ua = await call(port, "GET", "/get/undo" + q({ answer: ans.json.answerId, token: ans.json.undo_token }));
    assert.deepStrictEqual([ua.status, ua.json.undone], [200, "answer"]);
    assert.strictEqual((await call(port, "GET", `/ask/${again.json.id}`)).json.ask.answers.length, 0);
    const ans2 = await call(port, "POST", `/ask/${again.json.id}/answers`, { answerer: ANSWERER, body: "second answer text" });
    const ua2 = await call(port, "POST", `/answer/${ans2.json.answerId}/undo`, { token: ans2.json.undo_token });
    assert.deepStrictEqual([ua2.status, ua2.json.undone], [200, "answer"]);
    const ua3 = await call(port, "POST", `/ask/${again.json.id}/undo`, { token: again.json.accept_token });
    assert.deepStrictEqual([ua3.status, ua3.json.undone], [200, "ask"]);
    console.log("L4 answer undo by GET and POST; POST /ask/:id/undo");

    // L5: the undo token never appears in a read.
    const b = await call(port, "GET", "/get/ask" + q({ asker: ASKER, title: "Token check", body: "read must not leak" }));
    await call(port, "GET", "/get/answer" + q({ ask: b.json.id, answerer: ANSWERER, body: "an answer to read back" }));
    const read = JSON.stringify((await call(port, "GET", `/ask/${b.json.id}`)).json);
    assert.ok(!/undo_token|accept_token|acceptToken/.test(read));
    console.log("L5 tokens never appear in reads");

    // L6: every write is in the request log with IP and user agent, and no token is stored.
    await new Promise((r) => setTimeout(r, 50));
    const { DatabaseSync } = require("node:sqlite");
    const log = new DatabaseSync(process.env.NW_REQUEST_LOG_DB);
    const rows = log.prepare("SELECT action, client_ip, user_agent, query, body FROM requests").all();
    assert.ok(rows.length >= 10, "writes are logged");
    assert.ok(rows.every((r) => r.client_ip === "203.0.113.9" && r.user_agent === "law-agent/1.0"));
    const raw = fs.readFileSync(process.env.NW_REQUEST_LOG_DB);
    for (const t of [a.json.accept_token, again.json.accept_token, ans.json.undo_token, ans2.json.undo_token]) {
      assert.ok(!raw.includes(Buffer.from(t)), "a token must never be stored in the request log");
    }
    assert.ok(!rows.some((r) => r.action === "read"), "reads are not logged");
    console.log("L6 writes logged with IP and user agent; no token stored");
    console.log("all GET-lane / undo / request-log laws pass");
  } finally {
    server.close();
    fs.rmSync(dir, { recursive: true, force: true });
  }
})().catch((e) => { console.error(e); server.close(); process.exit(1); });
