import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";

const read = f => readFileSync(new URL("../../" + f, import.meta.url), "utf8");
const src = 'const assets={};const scannerHash="";\n' + ["public/raw-stock.js","public/order-flow.js","worker.mjs","markets.mjs","additional-markets.mjs"].map(read).join("\n") +
  "\nexport { mergeMarketOrders, validData, dispatchWrite, flowReconcile, flowCheckOrders, flowResolve };\n";
const lib = await import("data:text/javascript;base64," + Buffer.from(src).toString("base64"));

const now = "2026-12-03T00:00:00.000Z";
const order = (n, over = {}) => ({id: "o" + n, channel: "네이버", number: "N" + n, line: "L" + n, name: "상품" + n, sku: "", date: "2026-12-01",
  qty: 1, price: 1000, marketGross: 1000, status: "신규", carrier: "", tracking: "", cost: 0, fee: 0, shipping: 0, pack: 0, discount: 0,
  market: "naver", marketSku: "M" + n, costsReviewed: false, ...over});
const flowed = (n, flow, over = {}) => order(n, {flow, status: {"수집":"신규","확인":"포장중","송장":"포장중","출고":"발송완료","전송완료":"발송완료","취소요청":"취소","취소":"취소","출고후취소":"취소","반품완료":"반품"}[flow], ...over});

function fakeDb() {
  const rows = new Map();
  const stmt = (sql, args = []) => ({
    bind: (...a) => stmt(sql, a),
    async first() {
      if (sql.startsWith("SELECT revision, payload")) return rows.get(args[0]) ?? null;
      if (sql.includes("json_extract(payload, '$.businessName')")) return null;
      throw new Error("unexpected first: " + sql);
    },
    async run() {
      if (sql.startsWith("INSERT INTO market_state")) { if (rows.has(args[0])) return {meta: {changes: 0}}; rows.set(args[0], {revision: 1, payload: args[1]}); return {meta: {changes: 1}}; }
      if (sql.startsWith("UPDATE market_state SET revision")) { const r = rows.get(args[1]); if (!r || r.revision !== args[2]) return {meta: {changes: 0}}; rows.set(args[1], {revision: r.revision + 1, payload: args[0]}); return {meta: {changes: 1}}; }
      throw new Error("unexpected run: " + sql);
    }
  });
  return {rows, prepare: sql => stmt(sql)};
}
const base = "https://md.test";
async function put(env, business, rev, data) {
  const res = await lib.default.fetch(new Request(base + "/api/state?business=" + business, {method: "PUT", body: JSON.stringify({rev, data}),
    headers: {"content-type": "application/json", origin: base, "oai-authenticated-user-id": "u1"}}), env);
  return {status: res.status, body: await res.json()};
}
async function seed(orders, flowVersion) {
  const env = {DB: fakeDb()};
  const r = await put(env, "2", 0, {orders, products: [], ...(flowVersion ? {flowVersion} : {})});
  assert.equal(r.status, 200, JSON.stringify(r.body));
  return env;
}

test("켜는 저장: 기존 상태에서 채운 flow 만 통과한다", async () => {
  const legacy = [order(1), order(2, {status: "포장중", tracking: "T", carrier: "CJ대한통운"}), order(3, {status: "발송완료", tracking: "T"})];
  let env = await seed(legacy);
  const on = lib.flowReconcile(legacy, legacy, {}, false);
  assert.equal((await put(env, "2", 1, {orders: on, products: [], flowVersion: 2})).status, 200);
  env = await seed(legacy);
  const missing = await put(env, "2", 1, {orders: legacy, products: [], flowVersion: 2});
  assert.equal(missing.status, 422); assert.match(missing.body.error, /N1/);
  env = await seed(legacy);
  const wrong = await put(env, "2", 1, {orders: [{...on[0], flow: "확인", status: "포장중"}, on[1], on[2]], products: [], flowVersion: 2});
  assert.equal(wrong.status, 422);
  env = await seed(legacy);
  const mismatch = await put(env, "2", 1, {orders: [{...on[0], status: "포장중"}, on[1], on[2]], products: [], flowVersion: 2});
  assert.equal(mismatch.status, 422);
});

test("켠 뒤: 허용 이동·2단계·삭제·변경 없음은 통과, 되돌리기·새 주문 flow 없음은 거부", async () => {
  const start = [flowed(1, "수집"), flowed(2, "송장", {tracking: "T"}), flowed(3, "전송완료", {tracking: "T"}), flowed(4, "취소")];
  const cases = [
    [[flowed(1, "확인"), ...start.slice(1)], 200],
    [[flowed(1, "출고", {tracking: "T"}), ...start.slice(1)], 200],
    [start.slice(1), 200],
    [start, 200],
    [[start[0], start[1], flowed(3, "수집"), start[3]], 422],
    [[start[0], start[1], start[2], flowed(4, "확인")], 422],
    [[...start, order(9)], 422],
    [[flowed(1, "전송완료"), ...start.slice(1)], 422],
    [[flowed(1, "전송완료", {marketStatus: "발송완료"}), ...start.slice(1)], 200],
    [[start[0], start[2], start[3]], 422],
    [[start[0], start[1], start[3]], 422]
  ];
  for (const [orders, expected] of cases) {
    const env = await seed(start, 2);
    const r = await put(env, "2", 1, {orders, products: []});    // flowVersion 을 빼고 보내도 검증된다
    assert.equal(r.status, expected, JSON.stringify(orders.map(o => o.flow)) + " " + JSON.stringify(r.body));
  }
});

test("마켓 수집 결과(merge)를 그대로 저장하면 통과한다", async () => {
  const start = [flowed(1, "송장", {tracking: "T"}), flowed(2, "출고", {tracking: "T"}), flowed(3, "수집")];
  const env = await seed(start, 2);
  const items = [
    {...order(1, {status: "발송완료", tracking: "T"})}, {...order(2, {status: "취소", tracking: "T"})},
    {...order(3, {status: "포장중"})}, {...order(5, {id: "o5"})}
  ];
  const merged = lib.mergeMarketOrders({flowVersion: 2, orders: start, products: []}, items, now).data;
  assert.deepEqual(merged.orders.map(o => o.flow), ["전송완료", "출고후취소", "확인", "수집"]);
  assert.equal((await put(env, "2", 1, {orders: merged.orders, products: []})).status, 200);
});

test("되돌린(flowVersion null) 뒤에는 예전처럼 아무 상태로나 저장되고, 다시 켜면 켜기 규칙", async () => {
  const start = [flowed(1, "전송완료", {tracking: "T"})];
  const env = await seed(start, 2);
  assert.equal((await put(env, "2", 1, {orders: start, products: [], flowVersion: null})).status, 200);
  assert.equal((await put(env, "2", 2, {orders: [{...start[0], status: "신규"}], products: []})).status, 200);
  const legacy = [{...start[0], status: "신규"}];
  const on = lib.flowReconcile(legacy, legacy, {}, false);
  assert.equal(on[0].flow, "송장");
  assert.equal((await put(env, "2", 3, {orders: on, products: [], flowVersion: 2})).status, 200);
  for (const b of ["1", "3"]) {
    const other = {DB: fakeDb()};
    assert.equal((await put(other, b, 0, {orders: [flowed(1, "수집")], products: [], flowVersion: 2})).status, 400);
  }
});

test("송장 전송 기록: 꺼져 있으면 예전 문장 그대로", () => {
  const w = lib.dispatchWrite({index: 3, order: {id: "o1", tracking: "T", carrier: "CJ"}, today: "2026-12-03", ownerKey: "k", revision: 5, flowOn: false, at: now});
  assert.equal(w.sql, "UPDATE market_state SET revision=revision+1,payload=json_set(payload,?,'발송완료',?,?) WHERE owner_id=? AND json_extract(payload,?)=? AND json_extract(payload,?)=? AND json_extract(payload,?)=? AND json_extract(payload,?) IN ('신규','포장중')");
  assert.deepEqual(w.args, ["$.orders[3].status", "$.orders[3].shipDate", "2026-12-03", "k", "$.orders[3].id", "o1", "$.orders[3].tracking", "T", "$.orders[3].carrier", "CJ", "$.orders[3].status"]);
});

test("송장 전송 기록: 켜져 있으면 실제 sqlite 에서 flow·이력(배열)까지 기록하고 검증을 통과한다", () => {
  const db = new DatabaseSync(":memory:");
  db.exec("CREATE TABLE market_state(owner_id TEXT PRIMARY KEY, revision INTEGER, payload TEXT)");
  const target = flowed(2, "송장", {tracking: "T", carrier: "CJ대한통운"});
  const payload = {flowVersion: 2, products: [], orders: [flowed(1, "수집"), target]};
  const insert = () => { db.exec("DELETE FROM market_state"); db.prepare("INSERT INTO market_state VALUES (?,?,?)").run("k", 7, JSON.stringify(payload)); };
  const run = (over = {}) => {
    const w = lib.dispatchWrite({index: 1, order: target, today: "2026-12-03", ownerKey: "k", revision: 7, flowOn: true, at: now, ...over});
    return db.prepare(w.sql).run(...w.args).changes;
  };
  insert();
  assert.equal(run(), 1);
  const saved = JSON.parse(db.prepare("SELECT payload FROM market_state").get().payload);
  const o = saved.orders[1];
  assert.equal(o.status, "발송완료"); assert.equal(o.flow, "전송완료"); assert.equal(o.marketStatus, "발송완료"); assert.equal(o.shipDate, "2026-12-03");
  assert.ok(Array.isArray(o.flowHistory)); assert.deepEqual(o.flowHistory.at(-1), {at: now, from: "송장", to: "전송완료", by: "dispatch"});
  assert.ok(lib.validData(saved));
  assert.deepEqual(lib.flowCheckOrders(payload.orders, saved.orders, true), []);
  insert(); assert.equal(run({revision: 6}), 0);
  insert(); assert.equal(run({order: {...target, tracking: "다름"}}), 0);
  payload.orders[1] = {...target, flow: "취소요청", status: "취소"};
  insert(); assert.equal(run(), 0);
});

test("취소 승인·사유 없는 취소·잘못된 사유·원장 있는 주문 삭제", async () => {
  const req = flowed(1, "취소요청", {marketStatus: "취소"});
  let env = await seed([req], 2);
  const approved = lib.flowResolve(req, "approve", {cancelReason: "품절"}, {at: now, by: "user"});
  assert.equal((await put(env, "2", 1, {orders: [approved], products: []})).status, 200);
  env = await seed([flowed(2, "확인")], 2);
  const noReason = await put(env, "2", 1, {orders: [flowed(2, "취소")], products: []});
  assert.equal(noReason.status, 422); assert.match(noReason.body.error, /취소 사유 없음/);
  env = await seed([flowed(2, "확인")], 2);
  assert.equal((await put(env, "2", 1, {orders: [flowed(2, "취소", {cancelReason: "없는값"})], products: []})).status, 400);
  env = {DB: fakeDb()};
  assert.equal((await put(env, "2", 0, {orders: [flowed(1, "수집")], products: [], flowVersion: 2, stockLedger: [{id: "l1", orderId: "o1"}]})).status, 200);
  const del = await put(env, "2", 1, {orders: [], products: []});
  assert.equal(del.status, 422); assert.match(del.body.error, /삭제 불가/);
});
