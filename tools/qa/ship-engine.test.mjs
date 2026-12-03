import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
const e = createRequire(import.meta.url)("../../public/ship-engine.js");

const line = (id, over = {}) => ({ id, business: "1", market: "쿠팡", shipFeeType: "선결제", name: "홍길동", zip: "16538", addr1: "경기도 수원시 영통구 동수원로 448", addr2: "104동 1004호", tel1: "0502-0000-0001", tel2: "", memo: "문 앞", product: "구운아몬드 500g", qty: 1, ...over });

test("주소 표기 차이를 같게 본다", () => {
  assert.equal(e.shipNormalizeAddress("경기도 수원시 영통구 동수원로 448 104동 1004호 (매탄동, 현대아파트)"), e.shipNormalizeAddress("경기 수원시 영통구 동수원로 448 104-1004"));
});

test("같은 수령인·주소는 한 묶음, 총수량 합산", () => {
  const groups = e.shipPlanBundles([line("a"), line("b", { qty: 2, product: "호두 1kg" })]);
  assert.equal(groups.length, 1);
  assert.equal(groups[0].totalQty, 3);
  assert.equal(groups[0].review, false);
});

test("판매처·사업자·배송비 구분이 다르면 묶지 않는다", () => {
  assert.equal(e.shipPlanBundles([line("a"), line("b", { market: "스마트스토어" }), line("c", { business: "2" }), line("d", { shipFeeType: "착불" })]).length, 4);
});

test("같은 집 다른 이름, 같은 이름 다른 상세주소는 검수 대상", () => {
  const a = e.shipPlanBundles([line("a"), line("b", { name: "김철수" })]);
  assert.equal(a.length, 2);
  assert.ok(a.every(g => g.review && g.reviewReasons.includes("수령인 다름")));
  const b = e.shipPlanBundles([line("a"), line("b", { addr2: "105동 101호" })]);
  assert.ok(b.every(g => g.review && g.reviewReasons.includes("상세주소 다름")));
});

test("인쇄파일은 셀로 CJ인쇄용 11열 형식", () => {
  const groups = e.shipPlanBundles([line("a"), line("b", { qty: 2, product: "호두 1kg", memo: "" })]);
  const refs = new Map([[groups[0].key, "MD1-261129-01-0001"]]);
  const rows = e.shipPrintRows(groups, refs);
  assert.equal(rows[0].length, 11);
  assert.equal(rows[0][0], "고객주문번호");
  assert.equal(rows[1][0], "MD1-261129-01-0001");
  assert.equal(rows[1][6], 3);
  assert.equal(rows[1][7], "신용");
  assert.equal(rows[1][8], "[총:3개] 문 앞");
  assert.equal(rows[1][9], "1건▶구운아몬드 500g☞1EA / 2건▶호두 1kg☞2EA");
  assert.equal(rows[1][10], "");
});

const setup = () => {
  const groups = e.shipPlanBundles([line("a"), line("b", { name: "이영희", zip: "14998", addr1: "경기도 시흥시 장현동 541-4", addr2: "404호" })]);
  const refs = new Map([[groups[0].key, "MD1-A"], [groups[1].key, "MD1-B"]]);
  return { groups, refs };
};

test("참조값이 남아 있으면 그대로 확정", () => {
  const { groups, refs } = setup();
  const r = e.shipMatchInvoices(groups, refs, [{ refNo: "MD1-A", tracking: "6013-8505-2524", status: "출력확정" }, { refNo: "MD1-B", tracking: "6013-8505-2535", status: "출력확정" }]);
  assert.equal(r.matched.length, 2);
  assert.equal(r.matched[0].tracking, "601385052524");
});

test("참조값이 UUID여도 이름·우편번호·주소로 추천(안심번호와 달라도 전화는 보지 않음)", () => {
  const { groups, refs } = setup();
  const r = e.shipMatchInvoices(groups, refs, [{ refNo: "uuid-1", name: "홍길동", zip: "16538", addr: "경기 수원시 영통구 동수원로 448 104동 1004호", qty: 1, tracking: "601384789254", status: "출력확정" }, { refNo: "uuid-2", name: "이영희", zip: "14998", addr: "경기도 시흥시 장현동 541-4 404호", tracking: "601384789265", status: "출력확정" }]);
  assert.equal(r.suggested.length, 2);
  assert.equal(r.matched.length, 0);
  assert.equal(r.canApply, true);
});

test("다른 배치 파일이면 적용을 막는다(겹침 0건)", () => {
  const { groups, refs } = setup();
  const rows = ["가", "나", "다"].map((name, i) => ({ refNo: "uuid-" + i, name, zip: "10000", addr: "서울 어딘가 " + i, tracking: "60138478925" + i, status: "출력확정" }));
  const r = e.shipMatchInvoices(groups, refs, rows);
  assert.equal(r.wrongBatch, true);
  assert.equal(r.canApply, false);
});

test("같은 송장 중복·수량 다름·미출력 상태는 자동 적용하지 않는다", () => {
  const { groups, refs } = setup();
  const dup = e.shipMatchInvoices(groups, refs, [{ refNo: "MD1-A", tracking: "1", status: "출력확정" }, { refNo: "MD1-B", tracking: "1", status: "출력확정" }]);
  assert.equal(dup.matched.length, 0);
  assert.equal(dup.review.length, 2);
  const qty = e.shipMatchInvoices(groups, refs, [{ refNo: "x", name: "홍길동", zip: "16538", addr: "경기도 수원시 영통구 동수원로 448 104동 1004호", qty: 5, tracking: "9", status: "출력확정" }]);
  assert.equal(qty.review[0].reason, "수량 다름");
  const cancelled = e.shipMatchInvoices(groups, refs, [{ refNo: "MD1-A", tracking: "9", status: "취소" }]);
  assert.equal(cancelled.ignored.length, 1);
});
