import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

// 서버 번들과 같은 순서로 소스를 메모리에서 묶어 불러온다(파일을 쓰지 않음).
const read = f => readFileSync(new URL("../../" + f, import.meta.url), "utf8");
const src = 'const assets={};const scannerHash="";\n' + ["public/raw-stock.js","public/order-flow.js","worker.mjs","markets.mjs","additional-markets.mjs"].map(read).join("\n") + "\nexport { mergeMarketOrders, validData };\n";
const lib = await import("data:text/javascript;base64," + Buffer.from(src).toString("base64"));

// ---- 단계 0·1 이전의 mergeMarketOrders 를 그대로 얼려 둔 사본(기존 동작 비교용) ----
const statuses = ["신규", "포장중", "발송완료", "취소", "반품"];
const amount = (value, min = 0, max = 1e9) => Number.isInteger(value) && value >= min && value <= max;
const legacyKey = o => JSON.stringify([o.channel,o.number,o.line]);

function legacyMerge(data, imported) {
  const orders=new Map(data.orders.map(o=>[legacyKey(o),o]));
  const products=new Map(data.products.map(p=>[p.sku,p]));
  const matches=new Map((data.officeRecords||[]).filter(row=>row.type==="matches"&&products.has(row.detail)).map(row=>[row.name,row.detail]));
  let added=0,updated=0,skipped=0;
  const incoming=new Map();
  for(const item of imported){
    if(!item)continue;
    if(!item.number||!item.line||!item.name||!amount(item.qty,1,100000)||!amount(item.price)||!amount(item.marketGross)){
      skipped++;continue;
    }
    const key=legacyKey(item);
    const prior=incoming.get(key);
    if(!prior||statuses.indexOf(item.status)>=statuses.indexOf(prior.status))incoming.set(key,item);
  }
  for(const [key,item] of incoming){
    const previous=orders.get(key);
    const sku=previous?.sku||matches.get(item.marketSku)||products.get(item.marketSku)?.sku||"";
    if(previous){
      const {qty,price,marketGross,status,carrier,tracking,fee,discount}=item;
      const next={...previous,market:item.market,marketSku:item.marketSku,qty,price,marketGross,status,
        sku,carrier:carrier||previous.carrier,tracking:tracking||previous.tracking,
        cost:previous.sku||previous.cost?previous.cost:(products.get(sku)?.cost??previous.cost),
        costsReviewed:!!previous.costsReviewed&&qty===previous.qty&&marketGross===previous.marketGross};
      if(item.shipDate)next.shipDate=item.shipDate;
      if(item.exchanged)next.exchanged=true;
      if(previous.market&&previous.costsReviewed!==true){
        next.fee=fee;
        next.discount=discount;
      }
      if(JSON.stringify(previous)!==JSON.stringify(next)){orders.set(key,next);updated++;}
    }else{
      orders.set(key,{...item,sku,cost:products.get(sku)?.cost??0});
      added++;
    }
  }
  return {data:{...data,orders:[...orders.values()]},added,updated,skipped};
}

// ---- 사본 끝 ----

const now = "2026-12-03T00:00:00.000Z";
const order = (n, over = {}) => ({id: "o" + n, channel: "네이버", number: "N" + n, line: "L" + n, name: "상품" + n, sku: "", date: "2026-12-01",
  qty: 1, price: 1000, marketGross: 1000, status: "신규", carrier: "", tracking: "", cost: 0, fee: 0, shipping: 0, pack: 0, discount: 0, market: "naver", marketSku: "M" + n, costsReviewed: false, ...over});
const item = (n, over = {}) => ({id: "i" + n, costsReviewed: false, channel: "네이버", number: "N" + n, line: "L" + n, name: "상품" + n, date: "2026-12-01", qty: 1, price: 1000,
  marketGross: 1000, status: "신규", carrier: "", tracking: "", fee: 10, discount: 0, shipping: 0, pack: 0, market: "naver", marketSku: "M" + n, ...over});

function fixture() {
  const orders = [], items = [];
  let n = 0;
  for (const prev of statuses) for (const next of statuses) for (const tracking of ["", "T1"]) for (const reviewed of [false, true]) {
    n++;
    orders.push(order(n, {status: prev, tracking, carrier: tracking ? "CJ대한통운" : "", costsReviewed: reviewed, ...(prev === "발송완료" ? {shipDate: "2026-12-02"} : {})}));
    items.push(item(n, {status: next, ...(next === "발송완료" ? {tracking: "T9", carrier: "한진택배", shipDate: "2026-12-03"} : {}), ...(n % 7 === 0 ? {qty: 2, marketGross: 2000} : {})}));
  }
  items.push(item(1, {status: "포장중"}));            // 같은 키 중복 수집분
  items.push(null, item(900, {qty: 0}), item(901, {number: ""}));   // 건너뛰는 불량 항목
  items.push(item(500), item(501, {marketSku: "SKU-A"}), item(502, {marketSku: "MATCH-1", exchanged: true}));  // 신규 추가·매칭
  return {
    data: {orders, products: [{sku: "SKU-A", name: "A", cost: 300, units: 0, limit: 0}, {sku: "SKU-B", name: "B", cost: 500, units: 0, limit: 0}],
      officeRecords: [{id: "m1", type: "matches", name: "MATCH-1", detail: "SKU-B", note: ""}]},
    items
  };
}

test("flowVersion 이 없거나 2가 아니면 예전과 결과가 완전히 같다", () => {
  for (const flag of [undefined, 1, "2", true, null]) {
    const {data, items} = fixture();
    if (flag !== undefined) data.flowVersion = flag;
    const a = lib.mergeMarketOrders(structuredClone(data), structuredClone(items), now);
    const b = legacyMerge(structuredClone(data), structuredClone(items));
    assert.equal(JSON.stringify(a), JSON.stringify(b), "flowVersion=" + String(flag));
  }
});

test("flowVersion 2: 발송완료 주문이 마켓 포장중으로 되돌아가지 않는다", () => {
  const data = {flowVersion: 2, products: [], orders: [order(1, {status: "발송완료", tracking: "T1", carrier: "CJ대한통운"})]};
  const result = lib.mergeMarketOrders(data, [item(1, {status: "포장중"})], now).data.orders[0];
  assert.equal(result.status, "발송완료");
  assert.equal(result.flow, "전송완료");
  assert.equal(result.marketStatus, "포장중");
  const old = legacyMerge({products: [], orders: [order(1, {status: "발송완료", tracking: "T1"})]}, [item(1, {status: "포장중"})]).data.orders[0];
  assert.equal(old.status, "포장중", "예전 코드는 되돌렸다(고친 문제 확인)");
});

test("flowVersion 2: 출고 이후는 신규·포장중에 그대로, 취소는 출고 전후로 나눈다", () => {
  for (const flow of ["출고", "전송완료", "출고후취소", "반품완료"]) for (const market of ["신규", "포장중"]) {
    const data = {flowVersion: 2, products: [], orders: [order(1, {flow})]};
    data.orders[0].status = {"출고": "발송완료", "전송완료": "발송완료", "출고후취소": "취소", "반품완료": "반품"}[flow];
    const r = lib.mergeMarketOrders(data, [item(1, {status: market})], now).data.orders[0];
    assert.equal(r.flow, flow); assert.equal(r.status, data.orders[0].status);
  }
  for (const [flow, status, to] of [["수집", "신규", "취소요청"], ["확인", "포장중", "취소요청"], ["송장", "포장중", "취소요청"], ["출고", "발송완료", "출고후취소"], ["전송완료", "발송완료", "출고후취소"]]) {
    const data = {flowVersion: 2, products: [], orders: [order(1, {flow, status})]};
    const r = lib.mergeMarketOrders(data, [item(1, {status: "취소"})], now).data.orders[0];
    assert.equal(r.flow, to, flow);
    assert.deepEqual(r.flowHistory.at(-1), {at: now, from: flow, to, by: "market"});
  }
});

test("flowVersion 2: 새 주문에 flow 가 붙고, 두 번째 같은 수집은 변경 0건, 결과는 저장 검증을 통과한다", () => {
  const {data, items} = fixture();
  data.flowVersion = 2;
  const first = lib.mergeMarketOrders(data, items, now);
  const added = first.data.orders.find(o => o.number === "N500");
  assert.equal(added.flow, "수집"); assert.equal(added.status, "신규"); assert.equal(added.marketStatus, "신규");
  assert.equal(first.data.flowVersion, 2);
  assert.ok(lib.validData(first.data));
  const second = lib.mergeMarketOrders(first.data, items, now);
  // 같은 수집을 다시 해도 flow 때문에 늘어나는 변경은 없다(예전 코드와 같은 건수), 이력도 늘지 않는다
  const legacy = fixture(), l1 = legacyMerge(legacy.data, legacy.items), l2 = legacyMerge(l1.data, legacy.items);
  assert.equal(second.added, 0); assert.equal(second.updated, l2.updated);
  const hist = d => d.orders.reduce((sum, o) => sum + (o.flowHistory?.length || 0), 0);
  assert.equal(hist(second.data), hist(first.data));
  const third = lib.mergeMarketOrders(second.data, items, now);
  assert.equal(hist(third.data), hist(first.data));
});

test("거절한 취소는 같은 상태로 재수집해도 다시 올라오지 않는다", async () => {
  const {createRequire} = await import("node:module");
  const f = createRequire(import.meta.url)("../../public/order-flow.js");
  let data = {flowVersion: 2, products: [], orders: [order(1, {flow: "확인", status: "포장중", marketStatus: "포장중"})]};
  data = lib.mergeMarketOrders(data, [item(1, {status: "취소"})], now).data;
  assert.equal(data.orders[0].flow, "취소요청"); assert.equal(data.orders[0].marketStatus, "취소");
  data = {...data, orders: [f.flowResolve(data.orders[0], "reject", {}, {at: now, by: "user"})]};
  assert.equal(data.orders[0].flow, "확인");
  const len = data.orders[0].flowHistory.length;
  const again = lib.mergeMarketOrders(data, [item(1, {status: "취소"})], now);
  assert.equal(again.data.orders[0].flow, "확인"); assert.equal(again.updated, 0); assert.equal(again.data.orders[0].flowHistory.length, len);
  const fresh = lib.mergeMarketOrders(again.data, [item(1, {status: "신규"})], now).data;
  assert.equal(fresh.orders[0].flow, "확인"); assert.equal(fresh.orders[0].marketStatus, "신규");
  const cancelledAgain = lib.mergeMarketOrders(fresh, [item(1, {status: "취소"})], now).data;
  assert.equal(cancelledAgain.orders[0].flow, "취소요청");
});

// ---- 저장(state PUT) 시 최상위 키 보존 ----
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
  const body = JSON.stringify({rev, data});
  const res = await lib.default.fetch(new Request(base + "/api/state?business=" + business, {method: "PUT", body,
    headers: {"content-type": "application/json", origin: base, "oai-authenticated-user-id": "u1"}}), env);
  return {status: res.status, body: await res.json()};
}
async function get(env, business) {
  const res = await lib.default.fetch(new Request(base + "/api/state?business=" + business, {headers: {"oai-authenticated-user-id": "u1"}}), env);
  return (await res.json()).data;
}
const plain = () => ({orders: [order(1)], products: []});
// 단계 0 이전의 저장 문자열 공식(키 순서 그대로)
const legacyOutput = d => JSON.stringify({costSheet: d.costSheet, officeRecords: d.officeRecords, collectionColumns: d.collectionColumns, purchases: d.purchases, production: d.production,
  schedules: d.schedules, scheduleTypes: d.scheduleTypes, sellerLogins: undefined, orders: d.orders, products: d.products, customChannels: d.customChannels,
  channelFees: d.channelFees, deletedChannels: d.deletedChannels, printRules: d.printRules, businessName: d.businessName?.trim()});

test("flow 키가 없으면 저장 문자열이 예전과 같다", async () => {
  const env = {DB: fakeDb()};
  const r = await put(env, "2", 0, plain());
  assert.equal(r.status, 200);
  const saved = [...env.DB.rows.values()][0].payload;
  assert.equal(saved, legacyOutput(plain()));
});

const flowPlain = () => ({orders: [order(1, {flow: "수집"})], products: []});
test("지비는 flow 키를 저장·유지·삭제할 수 있고, 다른 사업자는 켤 수 없다", async () => {
  const env = {DB: fakeDb()};
  assert.equal((await put(env, "2", 0, {...flowPlain(), flowVersion: 2, stockLedger: [{id: "a"}]})).status, 200);
  let data = await get(env, "2");
  assert.equal(data.flowVersion, 2); assert.deepEqual(data.stockLedger, [{id: "a"}]);
  assert.equal((await put(env, "2", 1, flowPlain())).status, 200);           // 키를 빼고 저장해도 유지
  data = await get(env, "2");
  assert.equal(data.flowVersion, 2); assert.deepEqual(data.stockLedger, [{id: "a"}]);
  assert.equal((await put(env, "2", 2, {...flowPlain(), flowVersion: null})).status, 200);   // 되돌리기
  data = await get(env, "2");
  assert.equal(data.flowVersion, undefined); assert.deepEqual(data.stockLedger, [{id: "a"}]);
  for (const b of ["1", "3"]) assert.equal((await put({DB: fakeDb()}, b, 0, {...flowPlain(), flowVersion: 2})).status, 400, "business " + b);
});

test("잘못된 flow 저장 형식은 거부한다", async () => {
  for (const bad of [{flowVersion: 3}, {stockLedger: [{id: "a"}, {id: "a"}]}, {dispatchJobs: {}}, {stockLedger: null}, {flowSettings: []}]) {
    const r = await put({DB: fakeDb()}, "2", 0, {...plain(), ...bad});
    assert.equal(r.status, 400, JSON.stringify(bad));
  }
  const badOrder = await put({DB: fakeDb()}, "2", 0, {orders: [order(1, {flow: "없음"})], products: []});
  assert.equal(badOrder.status, 400);
});
