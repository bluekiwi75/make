import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";

const read = f => readFileSync(new URL("../../" + f, import.meta.url), "utf8");
const src = 'const assets={};const scannerHash="";\n' + ["public/raw-stock.js","public/order-flow.js","worker.mjs","markets.mjs","additional-markets.mjs"].map(read).join("\n") +
  "\nexport { mergeMarketOrders, validData, dispatchWrite, flowResolve, ledgerOn, ledgerLevels, ledgerLevelMap, ledgerSync, ledgerMoves, ledgerCheck };\n";
const lib = await import("data:text/javascript;base64," + Buffer.from(src).toString("base64"));

const at = "2026-12-03T00:00:00.000Z", meta = {at, by: "user"};
const status = {"수집":"신규","확인":"포장중","송장":"포장중","출고":"발송완료","전송완료":"발송완료","취소요청":"취소","취소":"취소","출고후취소":"취소","반품완료":"반품"};
const order = (n, flow, over = {}) => ({id: "o" + n, channel: "네이버", number: "N" + n, line: "L" + n, name: "상품", sku: "A", date: "2026-12-01",
  qty: 1, price: 1000, marketGross: 1000, status: status[flow], flow, carrier: "", tracking: "", cost: 0, fee: 0, shipping: 0, pack: 0, discount: 0,
  costsReviewed: true, ...over});
const product = (sku, units) => ({sku, name: "상품" + sku, cost: 100, units, limit: 0});
const on = (orders, products, over = {}) => ({flowVersion: 2, flowSettings: {stockAt: at}, orders, products, ...over});

test("상태별 출고·예약·판매 가능", () => {
  const orders = [order(1, "수집", {qty: 1}), order(2, "확인", {qty: 2}), order(3, "송장", {qty: 3}), order(4, "출고", {qty: 4}), order(5, "전송완료", {qty: 5}),
    order(6, "취소요청", {qty: 6}), order(7, "취소", {qty: 7}), order(8, "출고후취소", {qty: 8}), order(9, "반품완료", {qty: 9, returnGrade: "양품"}),
    order(10, "반품완료", {qty: 10, returnGrade: "불량"}), order(11, "반품완료", {qty: 11}), order(12, "출고", {qty: 12, sku: ""})];
  const l = lib.ledgerLevels(on(orders, [product("A", 100)]), "A");
  assert.deepEqual(l, {base: 100, out: 4 + 5 + 8 + 10, reserved: 1 + 2 + 3 + 6, onHand: 100 - 27, available: 100 - 27 - 12});
  assert.equal(lib.ledgerOn({flowVersion: 2, orders, products: []}), false);
  assert.equal(lib.ledgerOn({flowSettings: {stockAt: at}, orders, products: []}), false);
});

test("반품: 양품은 복원, 불량은 복원 안 함, 거절하면 그대로 출고", () => {
  const shipped = order(1, "출고후취소", {qty: 3, tracking: "T"});
  const data = o => on([o], [product("A", 10)]);
  assert.equal(lib.ledgerLevels(data(shipped), "A").onHand, 7);
  const good = lib.flowResolve(shipped, "returned", {cancelReason: "고객요청", returnGrade: "양품"}, meta);
  assert.equal(lib.ledgerLevels(data(good), "A").onHand, 10);
  const bad = lib.flowResolve(shipped, "returned", {cancelReason: "고객요청", returnGrade: "불량"}, meta);
  assert.equal(lib.ledgerLevels(data(bad), "A").onHand, 7);
  const rejected = lib.flowResolve(shipped, "reject", {}, meta);
  assert.equal(lib.ledgerLevels(data(rejected), "A").onHand, 7);
  const req = order(2, "취소요청", {qty: 2});
  assert.equal(lib.ledgerLevels(data(req), "A").reserved, 2);
  const cancelled = lib.flowResolve(req, "approve", {cancelReason: "품절"}, meta);
  assert.deepEqual(lib.ledgerLevels(data(cancelled), "A"), {base: 10, out: 0, reserved: 0, onHand: 10, available: 10});
});

test("ledgerSync: 기초 → 그대로 → 차이만 조정, 두 번 해도 같다, 꺼져 있으면 손대지 않는다", () => {
  const off = {flowVersion: 2, orders: [], products: [product("A", 5)]};
  assert.equal(lib.ledgerSync(off, {at}), off);
  const first = lib.ledgerSync(on([], [product("A", 5), product("B", 0)]), {at});
  assert.deepEqual(first.stockLedger, [{id: "base:A:" + at, kind: "기초", sku: "A", qty: 5, date: "2026-12-03", at, note: "기초재고"}]);
  assert.equal(lib.ledgerSync(first, {at}), first);
  const more = lib.ledgerSync({...first, products: [product("A", 8), product("B", 2)]}, {at});
  assert.deepEqual(more.stockLedger.slice(1).map(r => [r.kind, r.sku, r.qty]), [["조정", "A", 3], ["기초", "B", 2]]);
  assert.equal(new Set(more.stockLedger.map(r => r.id)).size, 3);
  assert.deepEqual(lib.ledgerCheck(first, more), []);
  // 같은 SKU 재등록(원장 고아 행 5개) → 차이만큼
  const re = lib.ledgerSync({...first, products: [product("A", 2)]}, {at: "2026-12-04T00:00:00.000Z"});
  assert.equal(re.stockLedger.at(-1).qty, -3);
  assert.deepEqual(lib.ledgerCheck(first, re), []);
});

test("ledgerCheck: 수정·삭제·units 조작·음수 입고·모르는 값 거부", () => {
  const base = lib.ledgerSync(on([], [product("A", 5)]), {at});
  const row = base.stockLedger[0];
  assert.deepEqual(lib.ledgerCheck(base, base), []);
  assert.match(lib.ledgerCheck(base, {...base, stockLedger: []}).join(), /수정·삭제 불가/);
  assert.match(lib.ledgerCheck(base, {...base, stockLedger: [{...row, qty: 6}], products: [product("A", 6)]}).join(), /수정·삭제 불가/);
  assert.match(lib.ledgerCheck(base, {...base, products: [product("A", 9)]}).join(), /원장 합계/);
  const add = r => lib.ledgerCheck(base, {...base, stockLedger: [row, r], products: [product("A", 5 + (r.qty || 0))]}).join();
  assert.equal(add({id: "in:1", kind: "입고", sku: "A", qty: 2, date: "2026-12-03", ref: "p1"}), "");
  assert.equal(add({id: "adj:1", kind: "조정", sku: "A", qty: -2, date: "2026-12-03", note: "파손"}), "");
  assert.match(add({id: "in:2", kind: "입고", sku: "A", qty: -2, date: "2026-12-03"}), /수량/);
  assert.match(add({id: "x", kind: "출고", sku: "A", qty: -1, date: "2026-12-03"}), /구분/);
  assert.match(add({id: "x", kind: "조정", sku: "A", qty: 1.5, date: "2026-12-03"}), /수량/);
  assert.match(add({id: "x", kind: "조정", sku: "A", qty: 1, date: "12/03"}), /날짜/);
  assert.match(add({id: "x", kind: "조정", sku: "A", qty: 1, date: "2026-12-03", orderId: "o1"}), /알 수 없는 값/);
  assert.match(add({...row}), /중복/);
});

test("원장 화면 이동: 출고·반품 입고·반품(불량)", () => {
  const data = on([order(1, "전송완료", {qty: 2, shipDate: "2026-12-02"}),
    order(2, "반품완료", {qty: 1, returnGrade: "불량", cancelReason: "고객요청", flowHistory: [{at: "2026-12-02T16:00:00.000Z", from: "출고후취소", to: "반품완료", by: "user"}]}),
    order(3, "반품완료", {qty: 4, returnGrade: "양품"}), order(4, "확인", {qty: 9})], [product("A", 20)]);
  const moves = lib.ledgerMoves(lib.ledgerSync(data, {at}));
  assert.deepEqual(moves.map(m => [m.kind, m.qty]).sort(), [["기초", 20], ["반품 입고", 4], ["반품(불량)", 0], ["출고", -1], ["출고", -2], ["출고", -4]].sort());
  assert.equal(moves.find(m => m.kind === "반품(불량)").date, "2026-12-03");   // KST 날짜
  assert.equal(moves.reduce((s, m) => s + m.qty, 0), lib.ledgerLevels(data, "A").onHand);
});

// ── 서버(state PUT)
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
const saved = env => JSON.parse([...env.DB.rows.values()][0].payload);

test("서버: 켜기·입고·조정은 통과, 원장 없이 켜기·행 삭제·units 조작은 422, flowSettings 를 빼고 보내도 유지", async () => {
  const env = {DB: fakeDb()};
  const start = {orders: [order(1, "확인")], products: [product("A", 5)], flowVersion: 2};
  assert.equal((await put(env, "2", 0, start)).status, 200);
  const noRows = await put(env, "2", 1, {...start, flowSettings: {stockAt: at}});
  assert.equal(noRows.status, 422); assert.match(noRows.body.error, /원장 합계/);
  const enabled = lib.ledgerSync({...start, flowSettings: {stockAt: at}}, {at});
  assert.equal((await put(env, "2", 1, enabled)).status, 200);
  const {flowSettings, stockLedger, flowVersion, ...partial} = enabled;   // 화면이 flow 키를 빼고 보내도 서버가 이어받는다
  assert.equal((await put(env, "2", 2, {...partial, products: [product("A", 7)]})).status, 422);
  assert.equal((await put(env, "2", 2, partial)).status, 200);
  assert.equal(saved(env).flowSettings.stockAt, at); assert.equal(saved(env).stockLedger.length, 1);
  const inRow = {id: "in:p1", kind: "입고", sku: "A", qty: 2, date: "2026-12-03", at, ref: "p1"};
  assert.equal((await put(env, "2", 3, {...partial, products: [product("A", 7)], stockLedger: [...stockLedger, inRow]})).status, 200);
  const del = await put(env, "2", 4, {...partial, products: [product("A", 2)], stockLedger: [inRow]});
  assert.equal(del.status, 422); assert.match(del.body.error, /수정·삭제 불가/);
  assert.equal((await put(env, "2", 4, {...partial, flowSettings: {stockAt: 5}})).status, 400);
  // 되돌리기(stockAt 제거) 뒤에는 예전처럼 units 를 바꿔도 된다
  assert.equal((await put(env, "2", 4, {...partial, flowSettings: {}, products: [product("A", 99)]})).status, 200);
});

test("서버: 해목은 stockLedger 를 보내도 형식 검사만 한다(예전 그대로)", async () => {
  const env = {DB: fakeDb()};
  const data = {orders: [], products: [product("A", 5)], stockLedger: [{id: "x", anything: true}]};
  assert.equal((await put(env, "1", 0, data)).status, 200);
});

test("네이버 송장 전송 기록 뒤에도 원장·설정이 남고 실재고가 줄어든다", () => {
  const db = new DatabaseSync(":memory:");
  db.exec("CREATE TABLE market_state(owner_id TEXT PRIMARY KEY, revision INTEGER, payload TEXT)");
  const target = order(2, "송장", {tracking: "T", carrier: "CJ대한통운", qty: 3});
  const payload = lib.ledgerSync(on([order(1, "수집"), target], [product("A", 10)]), {at});
  db.prepare("INSERT INTO market_state VALUES (?,?,?)").run("k", 7, JSON.stringify(payload));
  const before = lib.ledgerLevels(payload, "A");
  const w = lib.dispatchWrite({index: 1, order: target, today: "2026-12-03", ownerKey: "k", revision: 7, flowOn: true, at});
  assert.equal(db.prepare(w.sql).run(...w.args).changes, 1);
  const after = JSON.parse(db.prepare("SELECT payload FROM market_state").get().payload);
  assert.deepEqual(after.stockLedger, payload.stockLedger); assert.equal(after.flowSettings.stockAt, at);
  const l = lib.ledgerLevels(after, "A");
  assert.equal(l.onHand, before.onHand - 3); assert.equal(l.available, before.available);
  assert.deepEqual(lib.ledgerCheck(payload, after), []);
});

test("마켓 수집 merge 는 원장·설정을 그대로 둔다", () => {
  const data = lib.ledgerSync(on([order(1, "송장", {tracking: "T", market: "naver", marketSku: "M1"})], [product("A", 10)]), {at});
  const merged = lib.mergeMarketOrders(data, [{...order(1, "송장", {market: "naver", marketSku: "M1"}), status: "발송완료", tracking: "T"}], at).data;
  assert.deepEqual(merged.stockLedger, data.stockLedger); assert.equal(merged.flowSettings.stockAt, at);
  assert.equal(lib.ledgerLevels(merged, "A").onHand, 9);
});

test("생산 → 완제품 입고: \"생산\" 행과 units 가 함께 늘면 통과, 행만·units 만은 422, 잘못된 stockIn 은 400", async () => {
  const env = {DB: fakeDb()};
  const recipes = [{type: "recipes", id: "rc1", name: "믹스넛", detail: "믹스넛", note: "시험", unit: "봉", materials: [{name: "땅콩", grams: 100}]}];
  const purchases = [{id: "seed-1", date: "2026-11-01", supplier: "시드", name: "땅콩", memo: "", type: "bulk", unit: "박스", qty: 1, price: 50000, vat: 5000, totalWeightKg: 5, packsPerBox: 1}];
  const enabled = lib.ledgerSync({orders: [], products: [product("A", 5)], officeRecords: recipes, purchases, flowVersion: 2, flowSettings: {stockAt: at}}, {at});
  const e0 = await put(env, "2", 0, enabled); assert.equal(e0.status, 200, JSON.stringify(e0.body));
  const record = {id: "r1", date: "2026-12-04", name: "믹스넛", method: "자동 포장", qty: 10, unit: "봉", memo: "", recipe: {id: "rc1", unit: "봉", materials: [{name: "땅콩", grams: 100}]}, stockIn: {sku: "A", qty: 10}};
  const row = {id: "prod:r1", kind: "생산", sku: "A", qty: 10, date: "2026-12-04", at, note: "생산 믹스넛", ref: "r1"};
  assert.equal((await put(env, "2", 1, {...enabled, production: [record], products: [product("A", 5)], stockLedger: [...enabled.stockLedger, row]})).status, 422);
  assert.equal((await put(env, "2", 1, {...enabled, production: [record], products: [product("A", 15)]})).status, 422);
  assert.equal((await put(env, "2", 1, {...enabled, production: [{...record, stockIn: {sku: "A", qty: 0}}], products: [product("A", 15)], stockLedger: [...enabled.stockLedger, row]})).status, 400);
  const okr = await put(env, "2", 1, {...enabled, production: [record], products: [product("A", 15)], stockLedger: [...enabled.stockLedger, row]}); assert.equal(okr.status, 200, JSON.stringify(okr.body));
  const levels = lib.ledgerLevels(saved(env), "A");
  assert.equal(levels.onHand, 15);
  assert.ok(lib.ledgerMoves(saved(env)).some(m => m.kind === "생산" && m.qty === 10));
});
