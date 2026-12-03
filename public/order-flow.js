// 주문 흐름 상태 머신(순수 함수). 서버 번들(build.mjs)과 tools/qa/order-flow.test.mjs 에서 쓴다.
// 기존 status(신규·포장중·발송완료·취소·반품)는 그대로 두고 flow 를 함께 저장한다. flowVersion===2 인 사업자에서만 쓴다.
const flowStates = ["수집","확인","송장","출고","전송완료","취소요청","취소","출고후취소","반품완료"];
const flowShippedStates = ["출고","전송완료","출고후취소","반품완료"];
const flowHistoryLimit = 20;
const flowCancelReasons = ["품절","고객요청","주소불가","중복","기타"];
const flowReturnGrades = ["양품","불량"];
const flowExtraKeys = ["cancelReason","cancelNote","returnGrade"];

// flow → 기존 status
const flowLegacyStatus = {
  "수집":"신규", "확인":"포장중", "송장":"포장중", "출고":"발송완료", "전송완료":"발송완료",
  "취소요청":"취소", "취소":"취소", "출고후취소":"취소", "반품완료":"반품"
};

// 사람·시스템이 하는 전이 허용표
const flowTransitions = {
  "수집":      ["확인","송장","취소요청","취소"],
  "확인":      ["수집","송장","취소요청","취소"],
  "송장":      ["확인","출고","취소요청","취소"],
  "출고":      ["송장","전송완료","출고후취소"],
  "전송완료":  ["출고후취소"],
  "취소요청":  ["취소","확인","송장","출고후취소"],
  "취소":      [],
  "출고후취소":["반품완료","출고","전송완료"],
  "반품완료":  []
};

// 마켓 수집 상태(기존 status 값)가 로컬 flow 를 움직이는 표. 없으면 flow 유지, marketStatus 만 기록.
const flowMarketMoves = {
  "신규":   {},
  "포장중": {"수집":"확인"},
  "발송완료":{"수집":"전송완료","확인":"전송완료","송장":"전송완료","출고":"전송완료"},
  "취소":   {"수집":"취소요청","확인":"취소요청","송장":"취소요청","출고":"출고후취소","전송완료":"출고후취소"},
  "반품":   {"수집":"출고후취소","확인":"출고후취소","송장":"출고후취소","출고":"출고후취소","전송완료":"출고후취소"}
};

function flowHasTracking(order) {
  return String(order?.tracking ?? "").trim() !== "";
}
function flowStatus(flow) {
  return flowLegacyStatus[flow];
}
function flowIsShipped(order) {
  return order?.flow ? flowShippedStates.includes(order.flow) : ["발송완료","반품"].includes(order?.status);
}
function flowFromLegacy(order) {
  const tracked = flowHasTracking(order);
  switch (order?.status) {
    case "신규": return tracked ? "송장" : "수집";
    case "포장중": return tracked ? "송장" : "확인";
    case "발송완료": return "전송완료";
    case "취소": return "취소";
    case "반품": return "반품완료";
    default: return "수집";
  }
}
function flowCanMove(from, to) {
  return (flowTransitions[from] || []).includes(to);
}
function flowHistoryPush(history, entry) {
  return [...(Array.isArray(history) ? history : []), entry].slice(-flowHistoryLimit);
}
function flowMove(order, to, meta) {
  const from = order.flow ?? flowFromLegacy(order);
  if (!flowStates.includes(to) || !flowCanMove(from, to)) throw new Error("허용되지 않는 주문 상태 변경입니다: " + from + " → " + to);
  const {at, by, note} = meta || {};
  return {...order, flow: to, status: flowLegacyStatus[to],
    flowHistory: flowHistoryPush(order.flowHistory, {at, from, to, by, ...(note ? {note} : {})})};
}
function flowMarketTarget(flow, marketStatus) {
  return flowMarketMoves[marketStatus]?.[flow] ?? null;
}
function flowApplyMarket(previous, marketStatus, at) {
  const from = previous.flow ?? flowFromLegacy(previous);
  // 마켓 상태가 바뀐 때만 옮긴다(거절한 취소가 수집 때마다 다시 올라오지 않게). marketStatus 가 없으면 첫 반영으로 본다.
  const to = previous.marketStatus !== marketStatus ? (flowMarketTarget(from, marketStatus) ?? from) : from;
  const patch = {flow: to, status: flowLegacyStatus[to], marketStatus};
  if (to !== from) patch.flowHistory = flowHistoryPush(previous.flowHistory, {at, from, to, by: "market"});
  return patch;
}
function flowNewFromMarket(item) {
  const f = flowFromLegacy(item);
  return {flow: f, status: flowLegacyStatus[f], marketStatus: item.status};
}

// 사람이 한 번의 저장으로 갈 수 있는 경로(최대 2단계). 없으면 null, 같으면 [].
function flowPath(from, to) {
  if (from === to) return [];
  if (flowCanMove(from, to)) return [to];
  for (const mid of flowTransitions[from] || []) {
    const usable = ["확인","송장","출고"].includes(mid) || (mid === "출고후취소" && to === "반품완료");
    if (usable && flowCanMove(mid, to)) return [mid, to];
  }
  return null;
}
// 화면에서 기존 status 를 골랐을 때 가야 할 flow
function flowTargetForStatus(from, status, tracked) {
  switch (status) {
    case "신규": return tracked ? "송장" : "수집";
    case "포장중": return tracked ? "송장" : "확인";
    case "발송완료": return "출고";
    case "취소": return flowShippedStates.includes(from) ? "출고후취소" : "취소";
    case "반품": return "반품완료";
    default: return from;
  }
}
// 저장 직전: 예전 방식(status·송장만 바꾼) 변경을 flow 전이로 바꾼다. previousOn=false 면 전부 flowFromLegacy 로 다시 채운다(켜기).
function flowReconcile(previousOrders, nextOrders, meta, previousOn) {
  const prev = new Map((previousOrders || []).map(o => [o.id, o]));
  return nextOrders.map(o => {
    const p = prev.get(o.id);
    if (!p || !previousOn) {
      if (!p && o.flow && flowLegacyStatus[o.flow] === o.status) return o;
      const f = flowFromLegacy(o);
      return (o.flow === f && o.status === flowLegacyStatus[f]) ? o : {...o, flow: f, status: flowLegacyStatus[f]};
    }
    if (o === p) return o;
    const from = p.flow ?? flowFromLegacy(p);
    if (o.flow !== undefined && o.flow !== from) return o;
    const had = flowHasTracking(p), has = flowHasTracking(o);
    const target = o.status !== p.status ? flowTargetForStatus(from, o.status, has)
      : !had && has && (from === "수집" || from === "확인") ? "송장"
      : had && !has && from === "송장" ? "확인" : from;
    const path = flowPath(from, target);
    if (!path) throw new Error('주문 ' + o.number + ': "' + from + '" 상태에서는 "' + o.status + '"(으)로 바꿀 수 없습니다.');
    let out = {...o, flow: from, status: flowLegacyStatus[from]};
    const history = o.flowHistory ?? p.flowHistory, market = o.marketStatus ?? p.marketStatus;
    if (history !== undefined) out.flowHistory = history;
    if (market !== undefined) out.marketStatus = market;
    for (const k of flowExtraKeys) if (out[k] === undefined && p[k] !== undefined) out[k] = p[k];   // 주문 수정 창은 이 값들을 떨어뜨린다
    for (const hop of path) out = flowMove(out, hop, meta);
    const why = flowReasonProblem(from, out);
    if (why) throw new Error('주문 ' + o.number + ': ' + (out.flow === "취소" ? '취소 사유를 선택해 주세요.' : '반품은 취소주문체크의 "회수 확인"으로 처리해 주세요.'));
    return out;
  });
}
// 서버 검증: 위반 목록 [{number, from, to, reason}] (최대 50)
function flowCheckOrders(previousOrders, nextOrders, previousOn, ledger) {
  const prev = new Map((previousOrders || []).map(o => [o.id, o])), bad = [];
  for (const o of nextOrders) {
    if (bad.length >= 50) break;
    const p = prev.get(o.id);
    if (!o.flow) { bad.push({number: o.number, reason: "flow 없음"}); continue; }
    if (o.status !== flowLegacyStatus[o.flow]) { bad.push({number: o.number, to: o.flow, reason: "상태 불일치"}); continue; }
    if (!p) continue;
    if (!previousOn) { const f = flowFromLegacy(p); if (o.flow !== f) bad.push({number: o.number, from: f, to: o.flow, reason: "켜는 저장에서는 상태 변경 불가"}); continue; }
    const from = p.flow ?? flowFromLegacy(p);
    const ok = flowPath(from, o.flow) || (o.marketStatus !== undefined && flowMarketTarget(from, o.marketStatus) === o.flow);
    if (!ok) { bad.push({number: o.number, from, to: o.flow, reason: from + "→" + o.flow}); continue; }
    const why = flowReasonProblem(from, o);
    if (why) bad.push({number: o.number, from, to: o.flow, reason: why});
  }
  if (previousOn) {
    const ids = new Set(nextOrders.map(o => o.id));
    for (const p of previousOrders || []) {
      if (bad.length >= 50) break;
      if (!ids.has(p.id) && !flowCanDelete(p, ledger)) bad.push({number: p.number, from: p.flow ?? flowFromLegacy(p), reason: "삭제 불가"});
    }
  }
  return bad;
}
// 네이버 송장 전송 성공 기록
function flowDispatched(order, at) {
  const from = order.flow ?? flowFromLegacy(order);
  return {flow: "전송완료", status: "발송완료", marketStatus: "발송완료",
    flowHistory: flowHistoryPush(order.flowHistory, {at, from, to: "전송완료", by: "dispatch"})};
}

function flowLedgerHas(ledger, id) { return (ledger || []).some(r => r && r.orderId === id); }
// null 이면 주문확인 가능
function flowConfirmIssue(order) {
  if ((order.flow ?? flowFromLegacy(order)) !== "수집") return "수집 상태 아님";
  if (order.market && !String(order.sku ?? "").trim()) return "SKU 미연결";
  return null;
}
function flowCanDelete(order, ledger) {
  return (order.flow ?? flowFromLegacy(order)) === "수집" && !flowLedgerHas(ledger, order.id);
}
function flowRejectTarget(order) {
  const from = order.flow ?? flowFromLegacy(order);
  if (from === "취소요청") return flowHasTracking(order) ? "송장" : "확인";
  if (from !== "출고후취소") return null;
  if (order.marketStatus === "발송완료") return "전송완료";
  const last = [...(order.flowHistory || [])].reverse().find(h => h.to === "출고후취소");
  return last && ["출고","전송완료"].includes(last.from) ? last.from : (order.market ? "전송완료" : "출고");
}
// flow 가 from 에서 바뀐 주문에 필요한 기록이 있는지. 문제 없으면 null
function flowReasonProblem(from, order) {
  if (order.flow === from) return null;
  const reason = flowCancelReasons.includes(order.cancelReason);
  if (order.flow === "취소" && !reason) return "취소 사유 없음";
  if (order.flow === "반품완료" && (!reason || !flowReturnGrades.includes(order.returnGrade))) return "회수 확인 정보 없음";
  return null;
}
// 화면 버튼 한 번의 처리. kind: confirm | approve | reject | returned, input: {cancelReason, cancelNote, returnGrade}
function flowResolve(order, kind, input, meta) {
  const from = order.flow ?? flowFromLegacy(order), memo = String(input?.cancelNote ?? "").trim().slice(0, 60);
  const reason = input?.cancelReason, grade = input?.returnGrade;
  const needReason = () => {
    if (!flowCancelReasons.includes(reason)) throw new Error("사유를 선택해 주세요.");
    if (reason === "기타" && !memo) throw new Error("기타 사유는 메모를 입력해 주세요.");
  };
  const strip = o => { const {cancelReason, cancelNote, returnGrade, ...rest} = o; return rest; };
  if (kind === "confirm") {
    const issue = flowConfirmIssue(order);
    if (issue) throw new Error("주문 " + order.number + ": " + issue);
    return flowMove(order, "확인", meta);
  }
  if (kind === "approve") {
    if (from !== "취소요청") throw new Error("주문 " + order.number + ": 취소요청 상태가 아닙니다.");
    needReason();
    return {...strip(flowMove(order, "취소", {...meta, note: "승인 · " + reason + (memo ? ": " + memo : "")})), cancelReason: reason, ...(memo ? {cancelNote: memo} : {})};
  }
  if (kind === "reject") {
    const to = flowRejectTarget(order);
    if (!to) throw new Error("주문 " + order.number + ": 거절할 수 있는 상태가 아닙니다.");
    return strip(flowMove(order, to, {...meta, note: "거절" + (memo ? ": " + memo : "")}));
  }
  if (kind === "returned") {
    if (from !== "출고후취소") throw new Error("주문 " + order.number + ": 출고후취소 상태가 아닙니다.");
    needReason();
    if (!flowReturnGrades.includes(grade)) throw new Error("회수 상태(양품·불량)를 선택해 주세요.");
    return {...strip(flowMove(order, "반품완료", {...meta, note: "회수 확인 · " + grade + " · " + reason + (memo ? ": " + memo : "")})), cancelReason: reason, returnGrade: grade, ...(memo ? {cancelNote: memo} : {})};
  }
  throw new Error("알 수 없는 처리입니다.");
}

// ── 재고 원장(단계 4) ── 주문 이동(출고·반품)은 주문에서 계산하고, 기초·입고·조정만 stockLedger 에 저장한다.
// 불변식: 상품 SKU 마다 Σ stockLedger.qty === Σ product.units(누적 입고). flowSettings.stockAt 이 있을 때만 켜진다.
const ledgerKinds = ["기초","입고","조정","생산"];
const ledgerOutStates = ["출고","전송완료","출고후취소"];
const ledgerReserveStates = ["수집","확인","송장","취소요청"];
function ledgerOn(data) {
  return data?.flowVersion === 2 && typeof data?.flowSettings?.stockAt === "string" && data.flowSettings.stockAt !== "";
}
function ledgerKstDate(at) {
  const t = Date.parse(at);
  return Number.isFinite(t) ? new Date(t + 9 * 3600e3).toISOString().slice(0, 10) : "";
}
// 주문 하나가 재고에 주는 영향: out(실재고에서 빠짐) / reserved(예약) / 0
function ledgerOrderEffect(order) {
  if (!order || !String(order.sku ?? "").trim()) return {out: 0, reserved: 0};
  const qty = Number(order.qty) || 0, flow = order.flow ?? flowFromLegacy(order);
  if (ledgerOutStates.includes(flow) || (flow === "반품완료" && order.returnGrade === "불량")) return {out: qty, reserved: 0};
  if (ledgerReserveStates.includes(flow)) return {out: 0, reserved: qty};
  return {out: 0, reserved: 0};
}
// SKU → {base, out, reserved, onHand, available}
function ledgerLevelMap(data) {
  const map = new Map();
  const get = sku => { if (!map.has(sku)) map.set(sku, {base: 0, out: 0, reserved: 0, onHand: 0, available: 0}); return map.get(sku); };
  for (const p of data?.products || []) get(p.sku).base += Number(p.units) || 0;
  for (const o of data?.orders || []) {
    const e = ledgerOrderEffect(o);
    if (!e.out && !e.reserved) continue;
    const row = get(o.sku); row.out += e.out; row.reserved += e.reserved;
  }
  for (const row of map.values()) { row.onHand = row.base - row.out; row.available = row.onHand - row.reserved; }
  return map;
}
function ledgerLevels(data, sku) {
  return ledgerLevelMap(data).get(sku) ?? {base: 0, out: 0, reserved: 0, onHand: 0, available: 0};
}
function ledgerSums(ledger) {
  const sums = new Map();
  for (const r of ledger || []) if (r && typeof r.sku === "string") sums.set(r.sku, (sums.get(r.sku) || 0) + (Number(r.qty) || 0));
  return sums;
}
function ledgerUnits(products) {
  const units = new Map();
  for (const p of products || []) units.set(p.sku, (units.get(p.sku) || 0) + (Number(p.units) || 0));
  return units;
}
// 저장 직전 안전망: 상품마다 Σ행 ≠ units 이면 차이만큼 행을 덧붙인다. 같으면 같은 객체를 돌려준다.
function ledgerSync(data, meta) {
  if (!ledgerOn(data)) return data;
  const ledger = Array.isArray(data.stockLedger) ? data.stockLedger : [];
  const sums = ledgerSums(ledger), ids = new Set(ledger.map(r => r?.id));
  const at = meta?.at || new Date().toISOString(), date = ledgerKstDate(at), added = [];
  for (const [sku, units] of ledgerUnits(data.products)) {
    const diff = units - (sums.get(sku) || 0);
    if (!diff) continue;
    const first = !sums.has(sku) && diff > 0;
    let id = (first ? "base:" : "fix:") + sku + ":" + at, n = 1;
    while (ids.has(id)) id = (first ? "base:" : "fix:") + sku + ":" + at + ":" + (n++);
    ids.add(id);
    added.push({id, kind: first ? "기초" : "조정", sku, qty: diff, date, at, note: first ? "기초재고" : "자동 보정"});
  }
  return added.length ? {...data, stockLedger: [...ledger, ...added]} : data;
}
// 화면 표시용: 저장 행 + 주문에서 나온 출고·반품 이동. {date, at, kind, sku, qty, note, order}
function ledgerMoves(data) {
  const moves = (data?.stockLedger || []).map(r => ({date: r.date, at: r.at || "", kind: r.kind, sku: r.sku, qty: r.qty, note: r.note || ""}));
  const historyAt = (o, states) => [...(o.flowHistory || [])].reverse().find(h => states.includes(h.to))?.at;
  for (const o of data?.orders || []) {
    if (!String(o.sku ?? "").trim()) continue;
    const flow = o.flow ?? flowFromLegacy(o), qty = Number(o.qty) || 0;
    if (!ledgerOutStates.includes(flow) && flow !== "반품완료") continue;
    const shipAt = historyAt(o, ["출고","전송완료"]);
    const shipDate = o.shipDate || ledgerKstDate(shipAt) || o.date;
    moves.push({date: shipDate, at: shipAt || "", kind: "출고", sku: o.sku, qty: -qty, note: o.channel + " " + o.number, order: o.id});
    if (flow === "반품완료") {
      const backAt = historyAt(o, ["반품완료"]);
      const bad = o.returnGrade === "불량";
      moves.push({date: ledgerKstDate(backAt) || shipDate, at: backAt || "", kind: bad ? "반품(불량)" : "반품 입고", sku: o.sku, qty: bad ? 0 : qty,
        note: o.channel + " " + o.number + (o.cancelReason ? " · " + o.cancelReason : ""), order: o.id});
    }
  }
  // 기초는 그 전부터 있던 누적 입고라 맨 앞에 둔다(그 전 출고가 음수로 보이지 않게)
  return moves.sort((a, b) => (b.kind === "기초") - (a.kind === "기초") || String(a.date).localeCompare(String(b.date)) || String(a.at).localeCompare(String(b.at)));
}
function ledgerRowProblem(r) {
  if (!r || typeof r !== "object" || Array.isArray(r)) return "형식";
  if (typeof r.id !== "string" || !r.id || r.id.length > 200) return "id";
  if (!ledgerKinds.includes(r.kind)) return "구분";
  if (typeof r.sku !== "string" || !r.sku || r.sku.length > 120) return "SKU";
  if (!Number.isInteger(r.qty) || r.qty === 0 || Math.abs(r.qty) > 1e9) return "수량";
  if (r.kind !== "조정" && r.qty < 0) return "수량";
  if (typeof r.date !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(r.date)) return "날짜";
  if (r.at !== undefined && (typeof r.at !== "string" || r.at.length > 40)) return "시각";
  if (r.note !== undefined && (typeof r.note !== "string" || r.note.length > 120)) return "메모";
  if (r.ref !== undefined && (typeof r.ref !== "string" || r.ref.length > 200)) return "참조";
  const extra = Object.keys(r).filter(k => !["id","kind","sku","qty","date","at","note","ref"].includes(k));
  return extra.length ? "알 수 없는 값" : null;
}
// 서버 검증(켜져 있을 때): 위반 목록 [문자열] (최대 50)
function ledgerCheck(previous, next) {
  const bad = [], ledger = Array.isArray(next?.stockLedger) ? next.stockLedger : [];
  if (next?.stockLedger !== undefined && !Array.isArray(next.stockLedger)) return ["원장 형식"];
  const byId = new Map();
  for (const r of ledger) {
    if (bad.length >= 50) return bad;
    const why = ledgerRowProblem(r);
    if (why) { bad.push("원장 행 " + (r?.id ?? "?") + ": " + why); continue; }
    if (byId.has(r.id)) { bad.push("원장 행 " + r.id + ": 중복"); continue; }
    byId.set(r.id, r);
  }
  for (const r of previous?.stockLedger || []) {
    if (bad.length >= 50) return bad;
    if (!r || typeof r.id !== "string") continue;
    const now = byId.get(r.id);
    if (!now || JSON.stringify(now) !== JSON.stringify(r)) bad.push("원장 행 " + r.id + ": 수정·삭제 불가");
  }
  const sums = ledgerSums(ledger);
  for (const [sku, units] of ledgerUnits(next?.products)) {
    if (bad.length >= 50) break;
    if ((sums.get(sku) || 0) !== units) bad.push("상품 " + sku + ": 누적 입고(" + units + ")와 원장 합계(" + (sums.get(sku) || 0) + ")가 다름");
  }
  return bad;
}

// 최근 n일 날짜(YYYY-MM-DD, 오늘부터 과거 순). today 는 한국시간 날짜.
function recentDays(today, n) {
  const base = Date.parse(today + "T00:00:00Z");
  const count = Math.max(1, Math.min(31, Math.floor(Number(n) || 1)));
  return Array.from({length: count}, (_, i) => new Date(base - i * 86400000).toISOString().slice(0, 10));
}

if (typeof module !== "undefined") module.exports = {
  recentDays,
  flowCancelReasons, flowReturnGrades, flowExtraKeys, flowLedgerHas, flowConfirmIssue, flowCanDelete, flowRejectTarget, flowReasonProblem, flowResolve,
  flowStates, flowShippedStates, flowHistoryLimit, flowLegacyStatus, flowTransitions, flowMarketMoves,
  flowHasTracking, flowStatus, flowIsShipped, flowFromLegacy, flowCanMove, flowHistoryPush,
  flowMove, flowMarketTarget, flowApplyMarket, flowNewFromMarket,
  flowPath, flowTargetForStatus, flowReconcile, flowCheckOrders, flowDispatched,
  ledgerKinds, ledgerOn, ledgerKstDate, ledgerOrderEffect, ledgerLevelMap, ledgerLevels, ledgerSync, ledgerMoves, ledgerRowProblem, ledgerCheck
};
