import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
const f = createRequire(import.meta.url)("../../public/order-flow.js");
const legacy = ["신규","포장중","발송완료","취소","반품"];
const at = "2026-12-03T00:00:00.000Z";

test("상태 목록과 표의 키가 서로 맞다", () => {
  assert.equal(f.flowStates.length, 9);
  assert.equal(new Set(f.flowStates).size, 9);
  assert.deepEqual(Object.keys(f.flowLegacyStatus).sort(), [...f.flowStates].sort());
  assert.deepEqual(Object.keys(f.flowTransitions).sort(), [...f.flowStates].sort());
  for (const s of Object.values(f.flowLegacyStatus)) assert.ok(legacy.includes(s));
  for (const list of Object.values(f.flowTransitions)) for (const to of list) assert.ok(f.flowStates.includes(to));
  assert.deepEqual(f.flowTransitions["취소"], []);
  assert.deepEqual(f.flowTransitions["반품완료"], []);
  assert.deepEqual(Object.keys(f.flowMarketMoves).sort(), [...legacy].sort());
  for (const moves of Object.values(f.flowMarketMoves)) for (const [from, to] of Object.entries(moves)) {
    assert.ok(f.flowStates.includes(from)); assert.ok(f.flowStates.includes(to));
  }
});

test("기존 status 에서 처음 flow 를 정한다(송장 유무 반영)", () => {
  const cases = [
    ["신규", "", "수집"], ["신규", "123", "송장"], ["포장중", "", "확인"], ["포장중", "123", "송장"],
    ["발송완료", "", "전송완료"], ["발송완료", "123", "전송완료"], ["취소", "", "취소"], ["취소", "123", "취소"],
    ["반품", "", "반품완료"], ["반품", "123", "반품완료"]
  ];
  for (const [status, tracking, flow] of cases) assert.equal(f.flowFromLegacy({status, tracking}), flow, status + "/" + tracking);
  assert.equal(f.flowFromLegacy({status: "신규", tracking: "   "}), "수집");
  assert.equal(f.flowFromLegacy({status: "이상한값"}), "수집");
});

test("허용된 전이는 flow·status·이력을 바꾸고 원본은 그대로 둔다", () => {
  const order = {id: "a", status: "신규", tracking: ""};
  const copy = structuredClone(order);
  const next = f.flowMove(order, "확인", {at, by: "user"});
  assert.deepEqual(order, copy);
  assert.equal(next.flow, "확인");
  assert.equal(next.status, "포장중");
  assert.deepEqual(next.flowHistory.at(-1), {at, from: "수집", to: "확인", by: "user"});
  const noted = f.flowMove(next, "취소", {at, by: "user", note: "품절"});
  assert.equal(noted.status, "취소");
  assert.equal(noted.flowHistory.at(-1).note, "품절");
});

test("금지된 전이는 거부한다", () => {
  assert.throws(() => f.flowMove({flow: "취소", status: "취소"}, "수집", {at, by: "user"}));
  assert.throws(() => f.flowMove({flow: "수집", status: "신규"}, "출고", {at, by: "user"}));
  assert.throws(() => f.flowMove({flow: "전송완료", status: "발송완료"}, "송장", {at, by: "user"}));
  assert.throws(() => f.flowMove({flow: "수집", status: "신규"}, "수집", {at, by: "user"}));
  assert.throws(() => f.flowMove({flow: "수집", status: "신규"}, "없는상태", {at, by: "user"}));
});

test("이력은 최근 20개만 남긴다", () => {
  let order = {id: "a", status: "신규"};
  for (let i = 0; i < 25; i++) order = f.flowMove(order, order.flow === "확인" ? "수집" : "확인", {at: String(i), by: "user"});
  assert.equal(order.flowHistory.length, 20);
  assert.equal(order.flowHistory[0].at, "5");
  assert.equal(order.flowHistory.at(-1).at, "24");
});

test("마켓 상태 반영 45가지가 표와 같다", () => {
  const expected = {
    "신규":    {},
    "포장중":  {"수집": "확인"},
    "발송완료":{"수집": "전송완료", "확인": "전송완료", "송장": "전송완료", "출고": "전송완료"},
    "취소":    {"수집": "취소요청", "확인": "취소요청", "송장": "취소요청", "출고": "출고후취소", "전송완료": "출고후취소"},
    "반품":    {"수집": "출고후취소", "확인": "출고후취소", "송장": "출고후취소", "출고": "출고후취소", "전송완료": "출고후취소"}
  };
  for (const flow of f.flowStates) for (const market of legacy) {
    const previous = {flow, status: f.flowStatus(flow)};
    const patch = f.flowApplyMarket(previous, market, at);
    const to = expected[market][flow] ?? flow;
    assert.equal(patch.flow, to, flow + " + " + market);
    assert.equal(patch.status, f.flowStatus(to));
    assert.equal(patch.marketStatus, market);
    if (to === flow) assert.equal(patch.flowHistory, undefined);
    else assert.deepEqual(patch.flowHistory.at(-1), {at, from: flow, to, by: "market"});
  }
});

test("출고 이후 주문은 마켓 신규·포장중으로 되돌아가지 않는다", () => {
  for (const flow of ["출고", "전송완료", "출고후취소", "반품완료"]) for (const market of ["신규", "포장중"]) {
    const patch = f.flowApplyMarket({flow, status: f.flowStatus(flow)}, market, at);
    assert.equal(patch.flow, flow);
    assert.equal(patch.status, f.flowStatus(flow));
  }
  const legacyShipped = f.flowApplyMarket({status: "발송완료", tracking: "123"}, "포장중", at);
  assert.equal(legacyShipped.status, "발송완료");
  assert.equal(legacyShipped.flow, "전송완료");
});

test("출고 여부 판단", () => {
  assert.equal(f.flowIsShipped({flow: "출고"}), true);
  assert.equal(f.flowIsShipped({flow: "송장", status: "발송완료"}), false);
  assert.equal(f.flowIsShipped({status: "발송완료"}), true);
  assert.equal(f.flowIsShipped({status: "포장중"}), false);
});

test("새로 수집된 주문", () => {
  assert.deepEqual(f.flowNewFromMarket({status: "포장중", tracking: ""}), {flow: "확인", status: "포장중", marketStatus: "포장중"});
  assert.deepEqual(f.flowNewFromMarket({status: "취소"}), {flow: "취소", status: "취소", marketStatus: "취소"});
});

test("마켓 상태가 그대로면 옮기지 않는다(거절한 취소 재수집 방지)", () => {
  for (const flow of f.flowStates) for (const market of legacy) {
    const patch = f.flowApplyMarket({flow, status: f.flowStatus(flow), marketStatus: market}, market, at);
    assert.equal(patch.flow, flow); assert.equal(patch.flowHistory, undefined); assert.equal(patch.marketStatus, market);
  }
  assert.equal(f.flowApplyMarket({flow: "확인", status: "포장중", marketStatus: "신규"}, "취소", at).flow, "취소요청");
});

test("주문확인 가능 여부", () => {
  assert.equal(f.flowConfirmIssue({flow: "수집", status: "신규", market: "naver", sku: ""}), "SKU 미연결");
  assert.equal(f.flowConfirmIssue({flow: "수집", status: "신규", market: "naver", sku: "S1"}), null);
  assert.equal(f.flowConfirmIssue({flow: "수집", status: "신규", sku: ""}), null);
  assert.equal(f.flowConfirmIssue({flow: "확인", status: "포장중"}), "수집 상태 아님");
});

test("삭제 가능 여부", () => {
  for (const flow of f.flowStates) assert.equal(f.flowCanDelete({id: "a", flow}), flow === "수집", flow);
  assert.equal(f.flowCanDelete({id: "a", flow: "수집"}, [{id: "l", orderId: "a"}]), false);
  assert.equal(f.flowCanDelete({id: "a", flow: "수집"}, [{id: "l", orderId: "b"}]), true);
});

test("거절 시 돌아갈 상태", () => {
  assert.equal(f.flowRejectTarget({flow: "취소요청", tracking: "T"}), "송장");
  assert.equal(f.flowRejectTarget({flow: "취소요청", tracking: ""}), "확인");
  assert.equal(f.flowRejectTarget({flow: "출고후취소", flowHistory: [{from: "출고", to: "출고후취소"}]}), "출고");
  assert.equal(f.flowRejectTarget({flow: "출고후취소", marketStatus: "발송완료"}), "전송완료");
  assert.equal(f.flowRejectTarget({flow: "출고후취소", market: "naver"}), "전송완료");
  assert.equal(f.flowRejectTarget({flow: "출고후취소"}), "출고");
  for (const flow of ["수집", "확인", "송장", "출고", "전송완료", "취소", "반품완료"]) assert.equal(f.flowRejectTarget({flow}), null);
});

test("화면 처리 4가지", () => {
  const meta = {at, by: "user"};
  const req = {id: "a", number: "N1", flow: "취소요청", status: "취소", tracking: "T", cancelNote: "옛 메모"};
  const copy = structuredClone(req);
  const approved = f.flowResolve(req, "approve", {cancelReason: "품절"}, meta);
  assert.deepEqual(req, copy);
  assert.equal(approved.flow, "취소"); assert.equal(approved.cancelReason, "품절"); assert.equal(approved.cancelNote, undefined);
  assert.equal(approved.flowHistory.at(-1).note, "승인 · 품절");
  assert.throws(() => f.flowResolve(req, "approve", {}, meta), /사유/);
  assert.throws(() => f.flowResolve(req, "approve", {cancelReason: "기타"}, meta), /메모/);
  assert.equal(f.flowResolve(req, "approve", {cancelReason: "기타", cancelNote: " 이유 "}, meta).cancelNote, "이유");
  const rejected = f.flowResolve({...req, cancelReason: "품절", returnGrade: "양품"}, "reject", {}, meta);
  assert.equal(rejected.flow, "송장"); assert.equal(rejected.status, "포장중");
  assert.equal(rejected.cancelReason, undefined); assert.equal(rejected.returnGrade, undefined); assert.equal(rejected.cancelNote, undefined);
  const ret = {id: "b", number: "N2", flow: "출고후취소", status: "취소", tracking: "T"};
  assert.throws(() => f.flowResolve(ret, "returned", {cancelReason: "고객요청"}, meta), /양품/);
  const done = f.flowResolve(ret, "returned", {cancelReason: "고객요청", returnGrade: "불량"}, meta);
  assert.equal(done.flow, "반품완료"); assert.equal(done.status, "반품"); assert.equal(done.returnGrade, "불량");
  assert.throws(() => f.flowResolve(ret, "approve", {cancelReason: "품절"}, meta), /취소요청 상태가 아닙니다/);
  const confirmed = f.flowResolve({id: "c", number: "N3", flow: "수집", status: "신규"}, "confirm", {}, meta);
  assert.equal(confirmed.flow, "확인"); assert.equal(confirmed.status, "포장중");
  assert.throws(() => f.flowResolve({id: "d", number: "N4", flow: "수집", status: "신규", market: "naver", sku: ""}, "confirm", {}, meta), /SKU 미연결/);
  assert.throws(() => f.flowResolve(req, "unknown", {}, meta));
});
