import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

const read = f => readFileSync(new URL("../../" + f, import.meta.url), "utf8");
const src = 'const assets={};const scannerHash="";\n' + ["public/raw-stock.js","public/order-flow.js","worker.mjs","markets.mjs","additional-markets.mjs"].map(read).join("\n") +
  "\nexport { mergeMarketOrders, storeMarketOrders, naverItem, validData, coupangDispatch };\n";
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

test("상태만 알려 주는 취소 신청: 있는 주문만 바꾸고 새로 만들지 않으며, 조회 실패는 확인 필요로 센다", () => {
  const cancel = n => ({statusOnly: true, market: "eleven", channel: "11번가", number: "E" + n, line: "1", status: "취소"});
  const e = (n, over = {}) => item(n, {channel: "11번가", market: "eleven", number: "E" + n, line: "1", ...over});
  const legacy = lib.mergeMarketOrders({orders: [e(1), e(2, {status: "발송완료", tracking: "T"})], products: []}, [cancel(1), cancel(2), cancel(3), {claimError: true}], now);
  assert.deepEqual(legacy.data.orders.map(o => o.status), ["취소", "발송완료"]);
  assert.equal(legacy.added, 0); assert.equal(legacy.updated, 1); assert.equal(legacy.skipped, 1);
  const flow = lib.mergeMarketOrders({flowVersion: 2, orders: [e(1, {status: "포장중", flow: "확인", marketStatus: "포장중"})], products: []}, [cancel(1)], now);
  assert.equal(flow.data.orders[0].flow, "취소요청");
  const same = lib.mergeMarketOrders({orders: [e(1)], products: []}, [e(1, {status: "포장중"}), cancel(1)], now);
  assert.equal(same.data.orders[0].status, "포장중");
});

test("수령인: 설정이 꺼져 있으면 저장하지 않고, 켜면 저장·끝난 주문은 기간 뒤 자동 폐기, 형식 검사", () => {
  const receiver = {name: "홍길동", phone: "050-0000-0000", zip: "12345", addr1: "서울시 어딘가", addr2: "101호", memo: "문 앞"};
  const parsed = lib.naverItem({order: {orderId: "O9", orderDate: "2026-12-04T10:00:00+09:00"}, productOrder: {productOrderId: "P9", productOrderStatus: "PAYED", placeOrderStatus: "OK", quantity: 1, unitPrice: 1000, totalProductAmount: 1000, productName: "상품",
    shippingAddress: {name: "홍길동", tel1: "050-0000-0000", zipCode: "12345", baseAddress: "서울시 어딘가", detailedAddress: "101호"}, shippingMemo: "문 앞"}, delivery: {}}, "2026-12-04");
  assert.deepEqual(parsed.receiver, receiver);
  const off = lib.mergeMarketOrders({orders: [], products: []}, [parsed], now);
  assert.equal(off.data.orders[0].receiver, undefined);
  const on = lib.mergeMarketOrders({orders: [], products: [], flowSettings: {collectRecipient: true}}, [parsed], now);
  assert.deepEqual(on.data.orders[0].receiver, receiver);
  const old = {...on.data.orders[0], status: "발송완료", date: "2026-10-01"};
  const purged = lib.mergeMarketOrders({orders: [old], products: [], flowSettings: {collectRecipient: true}}, [], now);
  assert.equal(purged.data.orders[0].receiver, undefined);
  assert.ok(lib.validData({orders: [on.data.orders[0]], products: []}));
  assert.ok(!lib.validData({orders: [{...on.data.orders[0], receiver: {name: 1}}], products: []}));
  assert.ok(!lib.validData({orders: [{...on.data.orders[0], receiver: {ssn: "x"}}], products: []}));
});

test("쿠팡 송장 전송: 결제완료면 상품준비중 처리 후 송장 등록, 실패는 오류(가짜 응답)", async () => {
  const real = globalThis.fetch, calls = [];
  const reply = body => new Response(JSON.stringify(body), {status: 200});
  try {
    globalThis.fetch = async (url, opt) => { calls.push([opt.method, new URL(url).pathname, JSON.parse(opt.body)]);
      return url.includes("acknowledgement") ? reply({code: 200}) : reply({code: 200, data: {responseList: [{succeed: true}]}}); };
    const credentials = {id: "A00012345", access: "ak", secret: "sk"};
    const order = {market: "coupang", number: "9100041863244", line: "642538970006401/70010573125", tracking: "123456789012", carrier: "CJ대한통운", status: "신규"};
    await lib.coupangDispatch(credentials, order, "CJGLS");
    assert.deepEqual(calls.map(c => c[0] + " " + c[1].split("/").slice(-2).join("/")), ["PATCH ordersheets/acknowledgement", "POST orders/invoices"]);
    assert.deepEqual(calls[1][2].orderSheetInvoiceApplyDtos[0], {shipmentBoxId: 642538970006401, orderId: 9100041863244, vendorItemId: 70010573125, deliveryCompanyCode: "CJGLS", invoiceNumber: "123456789012", splitShipping: false, preSplitShipped: false, estimatedShippingDate: ""});
    calls.length = 0;
    await lib.coupangDispatch(credentials, {...order, status: "포장중"}, "CJGLS");
    assert.equal(calls.length, 1);
    globalThis.fetch = async () => reply({code: 200, data: {responseList: [{succeed: false, resultMessage: "송장번호 오류"}]}});
    await assert.rejects(lib.coupangDispatch(credentials, {...order, status: "포장중"}, "CJGLS"), /송장번호 오류/);
    await assert.rejects(lib.coupangDispatch(credentials, {...order, line: "x"}, "CJGLS"), /묶음배송번호/);
  } finally { globalThis.fetch = real; }
});
