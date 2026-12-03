import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

const read = f => readFileSync(new URL("../../" + f, import.meta.url), "utf8");
const src = 'const assets={};const scannerHash="";\n' + ["public/raw-stock.js","public/order-flow.js","worker.mjs","markets.mjs","additional-markets.mjs"].map(read).join("\n") +
  "\nexport { mergeMarketOrders, storeMarketOrders, naverItem };\n";
const lib = await import("data:text/javascript;base64," + Buffer.from(src).toString("base64"));
const { recentDays } = createRequire(import.meta.url)("../../public/order-flow.js");

const now = "2026-12-04T00:00:00.000Z";
const item = (n, over = {}) => ({id: "o" + n, channel: "네이버", number: "N" + n, line: "L" + n, name: "상품" + n, sku: "", date: "2026-12-01",
  qty: 1, price: 1000, marketGross: 1000, status: "신규", carrier: "", tracking: "", cost: 0, fee: 0, shipping: 0, pack: 0, discount: 0,
  market: "naver", marketSku: "M" + n, costsReviewed: false, ...over});

test("recentDays: 오늘부터 과거 순, 월·연 경계, 범위 제한", () => {
  assert.deepEqual(recentDays("2026-03-02", 3), ["2026-03-02", "2026-03-01", "2026-02-28"]);
  assert.deepEqual(recentDays("2026-01-01", 2), ["2026-01-01", "2025-12-31"]);
  assert.deepEqual(recentDays("2026-12-04", 1), ["2026-12-04"]);
  assert.equal(recentDays("2026-12-04", 7).length, 7);
  assert.equal(recentDays("2026-12-04", 0).length, 1);
  assert.equal(recentDays("2026-12-04", 999).length, 31);
});

test("같은 주문을 다시 수집하면 중복·변경 없음, 여러 날짜에서 와도 한 건", () => {
  const first = lib.mergeMarketOrders({orders: [], products: []}, [item(1), item(2)], now);
  assert.equal(first.added, 2);
  const again = lib.mergeMarketOrders(first.data, [item(1), item(2)], now);
  assert.equal(again.added, 0); assert.equal(again.updated, 0);
  assert.deepEqual(again.data.orders.map(o => o.id), first.data.orders.map(o => o.id));
  const otherDay = lib.mergeMarketOrders(again.data, [item(1, {status: "포장중"})], now);
  assert.equal(otherDay.added, 0); assert.equal(otherDay.data.orders.length, 2);
});

test("새 흐름: 출고 이후 주문은 과거 날짜 재수집으로 되돌아가지 않는다", () => {
  const shipped = {...item(1, {status: "발송완료", tracking: "T", carrier: "CJ대한통운"}), flow: "전송완료", marketStatus: "발송완료",
    flowHistory: [{at: now, from: "송장", to: "전송완료", by: "dispatch"}]};
  const r = lib.mergeMarketOrders({flowVersion: 2, orders: [shipped], products: []}, [item(1, {status: "신규"})], now);
  assert.equal(r.data.orders[0].flow, "전송완료");
  assert.equal(r.data.orders[0].flowHistory.length, 1);
});

test("수집 저장: 1.75MB 를 넘는 자료도 저장된다", async () => {
  const big = Array.from({length: 6000}, (_, i) => item(i));
  let saved = null;
  const db = {prepare: sql => ({bind: (...args) => ({
    first: async () => null,
    run: async () => { saved = args[1]; return {meta: {changes: 1}}; }
  })})};
  const r = await lib.storeMarketOrders({DB: db}, "u1", "2", "naver", "sealed", big);
  assert.equal(r.added, 6000);
  assert.ok(Buffer.byteLength(saved) > 1750000, String(Buffer.byteLength(saved)));
});

test("네이버 클레임: 취소요청·반품요청은 취소·반품으로, 거부는 그대로, 새 흐름에서는 취소요청·출고후취소", () => {
  const detail = (status, claimType, claimStatus) => ({order: {orderId: "O1", orderDate: "2026-12-04T10:00:00+09:00"},
    productOrder: {productOrderId: "P1", productOrderStatus: status, placeOrderStatus: "OK", quantity: 1, unitPrice: 1000, totalProductAmount: 1000, productName: "상품", claimType, claimStatus}, delivery: {}});
  assert.equal(lib.naverItem(detail("PAYED"), "2026-12-04").status, "포장중");
  assert.equal(lib.naverItem(detail("PAYED", "CANCEL", "CANCEL_REQUEST"), "2026-12-04").status, "취소");
  assert.equal(lib.naverItem(detail("PAYED", "CANCEL", "CANCELING"), "2026-12-04").status, "취소");
  assert.equal(lib.naverItem(detail("PAYED", "CANCEL", "CANCEL_REJECT"), "2026-12-04").status, "포장중");
  assert.equal(lib.naverItem(detail("DELIVERED", "RETURN", "RETURN_REQUEST"), "2026-12-04").status, "반품");
  assert.equal(lib.naverItem(detail("DELIVERED", "RETURN", "RETURN_REJECT"), "2026-12-04").status, "발송완료");
  const requested = lib.naverItem(detail("PAYED", "CANCEL", "CANCEL_REQUEST"), "2026-12-04");
  const start = {flowVersion: 2, orders: [{...requested, id: "a", status: "포장중", flow: "확인", marketStatus: "포장중"}], products: []};
  assert.equal(lib.mergeMarketOrders(start, [requested], now).data.orders[0].flow, "취소요청");
  const shipped = lib.naverItem(detail("DELIVERED", "RETURN", "RETURN_REQUEST"), "2026-12-04");
  const s2 = {flowVersion: 2, orders: [{...shipped, id: "b", status: "발송완료", flow: "전송완료", marketStatus: "발송완료", tracking: "T"}], products: []};
  assert.equal(lib.mergeMarketOrders(s2, [shipped], now).data.orders[0].flow, "출고후취소");
});
