// 합배송·송장 정리 엔진(순수 함수). 화면·서버에 아직 연결하지 않았고 tools/qa/ship-engine.test.mjs 로만 검증한다.
const shipRegions = [["서울특별시","서울"],["부산광역시","부산"],["대구광역시","대구"],["인천광역시","인천"],["광주광역시","광주"],["대전광역시","대전"],["울산광역시","울산"],["세종특별자치시","세종"],["경기도","경기"],["강원특별자치도","강원"],["강원도","강원"],["충청북도","충북"],["충청남도","충남"],["전북특별자치도","전북"],["전라북도","전북"],["전라남도","전남"],["경상북도","경북"],["경상남도","경남"],["제주특별자치도","제주"]];

function shipNormalizeName(value) {
  return String(value ?? "").normalize("NFC").replace(/[\s()\[\]]/g,"").toLowerCase();
}

function shipNormalizePhone(value) {
  return String(value ?? "").replace(/\D/g,"");
}

function shipNormalizeAddress(value) {
  let text = String(value ?? "").normalize("NFC").replace(/\([^)]*\)/g,"").trim();
  for (const [long, short] of shipRegions) {
    if (text.startsWith(long)) { text = short + text.slice(long.length); break; }
  }
  text = text.replace(/(\d+)\s*동\s*[-\s]*(\d+)\s*호/g,"$1-$2").replace(/(\d+)\s*-\s*(\d+)(?!\d)/g,"$1-$2");
  return text.replace(/[\s,.·]/g,"").toLowerCase();
}

function shipLineQty(line) {
  const qty = Number(line.qty);
  return Number.isInteger(qty) && qty > 0 ? qty : 1;
}

// lines: {id, business, market, shipFeeType, name, zip, addr1, addr2, ...}. 같은 사업자·판매처·배송비 구분 안에서만 묶는다.
function shipPlanBundles(lines) {
  const groups = new Map();
  for (const line of lines) {
    const key = [line.business, line.market, line.shipFeeType || "", shipNormalizeName(line.name), String(line.zip ?? "").trim(), shipNormalizeAddress((line.addr1 ?? "") + (line.addr2 ?? ""))].join("|");
    if (!groups.has(key)) groups.set(key, { key, business: line.business, market: line.market, shipFeeType: line.shipFeeType || "", lines: [], reviewReasons: [] });
    groups.get(key).lines.push(line);
  }
  const list = [...groups.values()];
  const scopes = new Map();
  for (const group of list) {
    const scope = group.business + "|" + group.market + "|" + group.shipFeeType;
    if (!scopes.has(scope)) scopes.set(scope, []);
    scopes.get(scope).push(group);
  }
  for (const members of scopes.values()) {
    for (let i = 0; i < members.length; i++) {
      for (let j = i + 1; j < members.length; j++) {
        const [a, b] = [members[i].lines[0], members[j].lines[0]];
        const sameZip = String(a.zip ?? "").trim() === String(b.zip ?? "").trim();
        const sameName = shipNormalizeName(a.name) === shipNormalizeName(b.name);
        const addrA = shipNormalizeAddress((a.addr1 ?? "") + (a.addr2 ?? "")), addrB = shipNormalizeAddress((b.addr1 ?? "") + (b.addr2 ?? ""));
        const reason = sameName && sameZip && addrA !== addrB ? "상세주소 다름"
          : !sameName && sameZip && addrA === addrB ? "수령인 다름" : "";
        if (reason) for (const group of [members[i], members[j]]) if (!group.reviewReasons.includes(reason)) group.reviewReasons.push(reason);
      }
    }
  }
  return list.map(group => ({ ...group, review: group.reviewReasons.length > 0, totalQty: group.lines.reduce((sum, line) => sum + shipLineQty(line), 0) }));
}

const shipPrintHeader = ["고객주문번호","받는분성명","받는분전화번호","받는분기타연락처","받는분우편번호","받는분주소(전체, 분할)","내품수량","운임구분","배송메세지1","품목명","운송장번호"];

// 셀로 'CJ인쇄용' 11열과 같은 순서. refs: groupKey → 고객주문번호(우리가 정한 참조값).
function shipPrintRows(groups, refs, options = {}) {
  const rows = [shipPrintHeader];
  for (const group of groups) {
    const first = group.lines[0];
    const memo = group.lines.map(line => String(line.memo ?? "").trim()).find(Boolean) ?? "";
    const items = group.lines.map((line, i) => (i + 1) + "건▶" + line.product + "☞" + shipLineQty(line) + "EA").join(" / ");
    rows.push([
      refs.get(group.key) ?? "", first.name, first.tel1 ?? "", first.tel2 ?? "", String(first.zip ?? "").trim(),
      [first.addr1, first.addr2].filter(Boolean).join(" "), group.totalQty, options.freight ?? "신용",
      "[총:" + group.totalQty + "개]" + (memo ? " " + memo : ""), items, ""
    ]);
  }
  return rows;
}

function shipTracking(value) {
  return String(value ?? "").replace(/\D/g,"");
}

// resultRows: {refNo, name, zip, addr, qty, tracking, status}. 전화번호는 쓰지 않는다(쿠팡 안심번호 vs 실번호).
function shipMatchInvoices(groups, refs, resultRows, options = {}) {
  const refToGroup = new Map(groups.map(group => [refs.get(group.key), group]).filter(([ref]) => ref));
  const taken = new Set(), matched = [], suggested = [], review = [], ignored = [];
  const usable = resultRows.filter(row => {
    if (row.status && row.status !== "출력확정") { ignored.push({ row, reason: "상태 " + row.status }); return false; }
    return shipTracking(row.tracking) !== "";
  });
  const seenTracking = new Map();
  for (const row of usable) seenTracking.set(shipTracking(row.tracking), (seenTracking.get(shipTracking(row.tracking)) ?? 0) + 1);
  for (const row of usable) {
    const tracking = shipTracking(row.tracking);
    if (seenTracking.get(tracking) > 1) { review.push({ row, reason: "같은 송장이 여러 행" }); continue; }
    const direct = refToGroup.get(String(row.refNo ?? "").trim());
    if (direct) {
      if (taken.has(direct.key)) review.push({ row, reason: "같은 묶음에 송장 여러 개" });
      else { taken.add(direct.key); matched.push({ group: direct, tracking, how: "참조값" }); }
      continue;
    }
    const candidates = groups.filter(group => !taken.has(group.key)
      && shipNormalizeName(group.lines[0].name) === shipNormalizeName(row.name)
      && String(group.lines[0].zip ?? "").trim() === String(row.zip ?? "").trim()
      && shipNormalizeAddress((group.lines[0].addr1 ?? "") + (group.lines[0].addr2 ?? "")) === shipNormalizeAddress(row.addr));
    if (candidates.length === 0) review.push({ row, reason: "일치하는 묶음 없음" });
    else if (candidates.length > 1) review.push({ row, reason: "후보 " + candidates.length + "개" });
    else if (row.qty !== undefined && Number(row.qty) !== candidates[0].totalQty) review.push({ row, reason: "수량 다름" });
    else { taken.add(candidates[0].key); suggested.push({ group: candidates[0], tracking, how: "이름·우편번호·주소(사람 승인 필요)" }); }
  }
  const total = usable.length;
  const unmatched = review.filter(item => item.reason === "일치하는 묶음 없음").length;
  const wrongBatch = total > 0 && unmatched / total >= (options.wrongBatchRatio ?? 0.7);
  return { matched, suggested, review, ignored, wrongBatch, canApply: !wrongBatch };
}

if (typeof module !== "undefined") {
  module.exports = { shipNormalizeName, shipNormalizePhone, shipNormalizeAddress, shipPlanBundles, shipPrintRows, shipPrintHeader, shipMatchInvoices, shipTracking };
}
