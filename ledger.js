// 금액 계산과 정산 규칙. 화면이나 DB를 모르는 순수 함수만 둔다.

/** 수량·단가·부가세 방식으로 공급가/부가세/합계를 원 단위로 계산한다. 단가 미정이면 모두 null. */
export function amounts({ qty, price, vat, kind }) {
  if (price === null) return { supply: null, tax: null, total: null };
  const sign = kind === 'return' ? -1 : 1;
  // 1.1 * 1000 = 1100.0000000000002 같은 소수 오차를 없애고 반올림한다.
  const base = Math.round(Number((qty * price).toFixed(4)));
  let supply = base;
  let tax = 0;
  if (vat === 'added') tax = Math.round(base / 10);
  if (vat === 'included') {
    supply = Math.round((base * 10) / 11);
    tax = base - supply;
  }
  const n = (v) => (v === 0 ? 0 : sign * v);
  return { supply: n(supply), tax: n(tax), total: n(supply + tax) };
}

/**
 * 두 업체씩 짝지어 정산한다.
 * balance > 0 이면 b가 a에게, balance < 0 이면 a가 b에게 줄 돈이 남은 것.
 * from 이전 거래는 opening(이월)으로 합산하고, to 이후는 제외한다.
 */
export function settle(companyIds, trades, payments, from, to) {
  const pairs = [];
  for (let i = 0; i < companyIds.length; i++) {
    for (let j = i + 1; j < companyIds.length; j++) {
      const a = companyIds[i];
      const b = companyIds[j];
      const p = { a, b, opening: 0, aSold: 0, bSold: 0, aPaid: 0, bPaid: 0, unpriced: 0, balance: 0 };
      for (const t of trades) {
        const aSells = t.seller_id === a && t.buyer_id === b;
        const bSells = t.seller_id === b && t.buyer_id === a;
        if ((!aSells && !bSells) || t.date > to) continue;
        if (t.total === null) p.unpriced++;
        else if (t.date < from) p.opening += aSells ? t.total : -t.total;
        else if (aSells) p.aSold += t.total;
        else p.bSold += t.total;
      }
      for (const y of payments) {
        const aPays = y.payer_id === a && y.payee_id === b;
        const bPays = y.payer_id === b && y.payee_id === a;
        if ((!aPays && !bPays) || y.date > to) continue;
        if (y.date < from) p.opening += aPays ? y.amount : -y.amount;
        else if (aPays) p.aPaid += y.amount;
        else p.bPaid += y.amount;
      }
      p.balance = p.opening + p.aSold - p.bSold + p.aPaid - p.bPaid;
      pairs.push(p);
    }
  }
  return pairs;
}
