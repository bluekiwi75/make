import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
const f = createRequire(import.meta.url)("../../public/order-flow.js");
const meta = {at: "2026-12-03T00:00:00.000Z", by: "user"};
const legacy = ["신규","포장중","발송완료","취소","반품"];
const o = (over = {}) => ({id: "a", number: "N1", status: "신규", tracking: "", carrier: "", ...over});
const withFlow = (flow, over = {}) => o({flow, status: f.flowStatus(flow), ...over});

test("flowPath: 한 번 저장으로 갈 수 있는 경로(최대 2단계)", () => {
  assert.deepEqual(f.flowPath("수집", "수집"), []);
  assert.deepEqual(f.flowPath("수집", "출고"), ["송장", "출고"]);
  assert.deepEqual(f.flowPath("송장", "수집"), ["확인", "수집"]);
  assert.deepEqual(f.flowPath("출고", "반품완료"), ["출고후취소", "반품완료"]);
  assert.deepEqual(f.flowPath("취소요청", "출고"), ["송장", "출고"]);
  assert.equal(f.flowPath("전송완료", "수집"), null);
  assert.equal(f.flowPath("수집", "전송완료"), null);
  assert.equal(f.flowPath("수집", "반품완료"), null);
  for (const to of f.flowStates) {
    if (to !== "취소") assert.equal(f.flowPath("취소", to), null, "취소→" + to);
    if (to !== "반품완료") assert.equal(f.flowPath("반품완료", to), null, "반품완료→" + to);
  }
  for (const from of f.flowStates) for (const to of f.flowStates) {
    const path = f.flowPath(from, to);
    if (!path) continue;
    assert.ok(path.length <= 2);
    let cur = from;
    for (const hop of path) { assert.ok(f.flowCanMove(cur, hop), from + "→" + to); cur = hop; }
    if (path.length) assert.equal(cur, to);
  }
});

test("flowTargetForStatus: 고른 상태별 목표", () => {
  assert.equal(f.flowTargetForStatus("수집", "신규", false), "수집");
  assert.equal(f.flowTargetForStatus("수집", "신규", true), "송장");
  assert.equal(f.flowTargetForStatus("수집", "포장중", false), "확인");
  assert.equal(f.flowTargetForStatus("수집", "포장중", true), "송장");
  assert.equal(f.flowTargetForStatus("송장", "발송완료", true), "출고");
  assert.equal(f.flowTargetForStatus("송장", "취소", true), "취소");
  for (const shipped of f.flowShippedStates) assert.equal(f.flowTargetForStatus(shipped, "취소", true), "출고후취소");
  assert.equal(f.flowTargetForStatus("출고", "반품", true), "반품완료");
});

test("일괄 발송처리: 송장→출고, 송장 있는 수집은 송장→출고(이력 2줄), shipDate 유지", () => {
  const prev = [withFlow("송장", {tracking: "T"}), withFlow("수집", {id: "b", number: "N2", tracking: "T"})];
  const next = prev.map(x => ({...x, status: "발송완료", shipDate: "2026-12-03"}));
  const out = f.flowReconcile(prev, next, meta, true);
  assert.equal(out[0].flow, "출고"); assert.equal(out[0].status, "발송완료"); assert.equal(out[0].shipDate, "2026-12-03");
  assert.equal(out[1].flow, "출고"); assert.deepEqual(out[1].flowHistory.map(h => h.to), ["송장", "출고"]);
  assert.deepEqual(f.flowCheckOrders(prev, out, true), []);
});

test("주문 수정 창처럼 flow 가 빠진 객체도 이전 flow·이력·마켓상태를 이어받는다", () => {
  const prev = [withFlow("확인", {flowHistory: [{at: "x", from: "수집", to: "확인", by: "user"}], marketStatus: "포장중"})];
  const {flow, flowHistory, marketStatus, ...stripped} = prev[0];
  const out = f.flowReconcile(prev, [{...stripped, name: "고친 이름"}], meta, true);
  assert.equal(out[0].flow, "확인"); assert.equal(out[0].marketStatus, "포장중"); assert.equal(out[0].flowHistory.length, 1);
  assert.equal(out[0].name, "고친 이름");
});

test("송장 입력은 수집·확인→송장, 송장 삭제는 송장→확인, 전송완료는 그대로", () => {
  let out = f.flowReconcile([withFlow("수집")], [withFlow("수집", {tracking: "T"})], meta, true);
  assert.equal(out[0].flow, "송장"); assert.equal(out[0].status, "포장중");
  out = f.flowReconcile([withFlow("송장", {tracking: "T"})], [withFlow("송장", {tracking: ""})], meta, true);
  assert.equal(out[0].flow, "확인");
  out = f.flowReconcile([withFlow("전송완료", {tracking: "T"})], [withFlow("전송완료", {tracking: ""})], meta, true);
  assert.equal(out[0].flow, "전송완료");
});

test("상태 선택 전수: 결과는 오류이거나 서버 검증을 반드시 통과한다", () => {
  for (const from of f.flowStates) for (const status of legacy) for (const tracking of ["", "T"]) {
    const prev = [withFlow(from, {tracking})];
    const next = [{...prev[0], status}];
    let out;
    try { out = f.flowReconcile(prev, next, meta, true); }
    catch (error) { assert.match(error.message, /바꿀 수 없습니다|취소 사유|회수 확인/); continue; }
    assert.deepEqual(f.flowCheckOrders(prev, out, true), [], from + " / " + status + " / " + tracking);
    assert.equal(out[0].status, f.flowStatus(out[0].flow));
  }
});

test("되돌릴 수 없는 변경은 막는다", () => {
  assert.throws(() => f.flowReconcile([withFlow("취소")], [withFlow("취소", {status: "신규"})], meta, true), /바꿀 수 없습니다/);
  assert.throws(() => f.flowReconcile([withFlow("전송완료", {tracking: "T"})], [withFlow("전송완료", {tracking: "T", status: "포장중"})], meta, true));
});

test("새 주문은 기존 상태에서 정하고, 명시적으로 옮긴 주문·안 바뀐 주문은 그대로 둔다", () => {
  const prev = [withFlow("수집")];
  const created = o({id: "n", number: "N9", status: "포장중", tracking: "T"});
  const moved = f.flowMove(prev[0], "확인", meta);
  const out = f.flowReconcile(prev, [moved, created], meta, true);
  assert.equal(out[0], moved);
  assert.equal(out[1].flow, "송장"); assert.equal(out[1].status, "포장중");
  const same = f.flowReconcile(prev, prev, meta, true);
  assert.equal(same[0], prev[0]);
});

test("켜기(previousOn=false): 전부 기존 상태에서 채우고, 두 번 해도 같고, 서버 켜기 검증을 통과한다", () => {
  const prev = legacy.flatMap((status, i) => [o({id: "x" + i, number: "X" + i, status}), o({id: "y" + i, number: "Y" + i, status, tracking: "T"})]);
  const once = f.flowReconcile(prev, prev, {}, false);
  const twice = f.flowReconcile(prev, once, {}, false);
  assert.deepEqual(twice, once);
  for (const x of once) assert.equal(x.flow, f.flowFromLegacy(x));
  assert.deepEqual(f.flowCheckOrders(prev, once, false), []);
});

test("재고차감 표시·상품 매칭·폐기 같은 변경은 flow 를 바꾸지 않는다", () => {
  const prev = [withFlow("송장", {tracking: "T", customer: "홍"})];
  for (const change of [{stockOverride: true}, {sku: "SKU1"}, {customer: undefined}]) {
    const out = f.flowReconcile(prev, [{...prev[0], ...change}], meta, true);
    assert.equal(out[0].flow, "송장");
    assert.equal(out[0].flowHistory, undefined);
  }
});

test("서버 검증: flow 없음·상태 불일치·허용 안 되는 이동·마켓 이동", () => {
  const prev = [withFlow("수집")];
  assert.equal(f.flowCheckOrders(prev, [o()], true)[0].reason, "flow 없음");
  assert.equal(f.flowCheckOrders(prev, [withFlow("확인", {status: "신규"})], true)[0].reason, "상태 불일치");
  assert.equal(f.flowCheckOrders(prev, [withFlow("전송완료")], true).length, 1);
  assert.deepEqual(f.flowCheckOrders(prev, [withFlow("전송완료", {marketStatus: "발송완료"})], true), []);
  assert.deepEqual(f.flowCheckOrders([withFlow("출고")], [withFlow("출고후취소", {marketStatus: "취소"})], true), []);
});

test("송장 전송 성공 기록", () => {
  for (const from of ["수집", "확인", "송장"]) {
    const p = f.flowDispatched(withFlow(from, {tracking: "T"}), meta.at);
    assert.equal(p.flow, "전송완료"); assert.equal(p.status, "발송완료"); assert.equal(p.marketStatus, "발송완료");
    assert.deepEqual(p.flowHistory.at(-1), {at: meta.at, from, to: "전송완료", by: "dispatch"});
  }
  const long = withFlow("송장", {flowHistory: Array.from({length: 20}, (_, i) => ({at: String(i), from: "수집", to: "확인", by: "user"}))});
  assert.equal(f.flowDispatched(long, meta.at).flowHistory.length, 20);
});

test("사유·등급을 함께 넣으면 결과는 '바꿀 수 없음' 오류이거나 서버 검증을 통과한다", () => {
  for (const from of f.flowStates) for (const status of legacy) for (const tracking of ["", "T"]) {
    const prev = [withFlow(from, {tracking})];
    const next = [{...prev[0], status, cancelReason: "품절", returnGrade: "양품"}];
    let out;
    try { out = f.flowReconcile(prev, next, meta, true); }
    catch (error) { assert.match(error.message, /바꿀 수 없습니다|회수 확인/, from + "/" + status); continue; }
    assert.deepEqual(f.flowCheckOrders(prev, out, true), [], from + " / " + status + " / " + tracking);
  }
});

test("flow 가 빠진 수정 객체도 이전 취소 사유·회수 등급을 이어받는다", () => {
  const prev = [withFlow("반품완료", {tracking: "T", cancelReason: "고객요청", returnGrade: "불량"})];
  const {flow, cancelReason, returnGrade, ...stripped} = prev[0];
  const out = f.flowReconcile(prev, [{...stripped, deliveryMemo: "메모"}], meta, true);
  assert.equal(out[0].cancelReason, "고객요청"); assert.equal(out[0].returnGrade, "불량"); assert.equal(out[0].flow, "반품완료");
});

test("서버 검증: 취소·반품완료로 새로 들어갈 때 기록 필요", () => {
  assert.equal(f.flowCheckOrders([withFlow("확인")], [withFlow("취소")], true)[0].reason, "취소 사유 없음");
  assert.deepEqual(f.flowCheckOrders([withFlow("확인")], [withFlow("취소", {cancelReason: "품절"})], true), []);
  assert.equal(f.flowCheckOrders([withFlow("출고후취소")], [withFlow("반품완료", {cancelReason: "품절"})], true)[0].reason, "회수 확인 정보 없음");
  assert.deepEqual(f.flowCheckOrders([withFlow("취소")], [withFlow("취소")], true), []);
  assert.deepEqual(f.flowCheckOrders([o({status: "포장중"})], [withFlow("확인")], false), []);
});

test("서버 검증: 수집이고 재고 기록이 없는 주문만 삭제", () => {
  const prev = [withFlow("수집"), withFlow("송장", {id: "b", number: "N2", tracking: "T"})];
  const bad = f.flowCheckOrders(prev, [], true);
  assert.deepEqual(bad.map(b => b.number + ":" + b.reason), ["N2:삭제 불가"]);
  assert.equal(f.flowCheckOrders([withFlow("수집")], [], true, [{id: "l", orderId: "a"}])[0].reason, "삭제 불가");
  assert.deepEqual(f.flowCheckOrders(prev, [], false), []);
});
