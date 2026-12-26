import test from 'node:test';
import assert from 'node:assert/strict';
import { amounts, settle } from '../ledger.js';
import { createApp } from '../server.js';

test('부가세 별도·포함·없음, 반품, 가격 미정', () => {
  const t = { qty: 10, price: 1100, vat: 'added', kind: 'sale' };
  assert.deepEqual(amounts(t), { supply: 11000, tax: 1100, total: 12100 });
  assert.deepEqual(amounts({ ...t, vat: 'included' }), { supply: 10000, tax: 1000, total: 11000 });
  assert.deepEqual(amounts({ ...t, vat: 'none' }), { supply: 11000, tax: 0, total: 11000 });
  assert.equal(amounts({ ...t, kind: 'return' }).total, -12100);
  assert.equal(amounts({ ...t, price: null }).total, null);
});

test('정산: 서로 판 금액을 상계하고 입금과 이월을 반영', () => {
  const s = (date, seller_id, buyer_id, total) => ({ date, seller_id, buyer_id, total });
  const trades = [s('2026-11-10', 1, 2, 500), s('2026-12-01', 1, 2, 1000), s('2026-12-02', 2, 1, 300),
    s('2026-12-03', 1, 2, null), s('2026-12-04', 3, 1, 700), s('2027-01-01', 1, 2, 9999)];
  const payments = [{ date: '2026-12-05', payer_id: 2, payee_id: 1, amount: 400 }];
  const [ab, ac, bc] = settle([1, 2, 3], trades, payments, '2026-12-01', '2026-12-31');
  assert.equal(ab.opening, 500);
  assert.equal(ab.balance, 500 + 1000 - 300 - 400);
  assert.equal(ab.unpriced, 1);
  assert.equal(ac.balance, -700);
  assert.equal(bc.balance, 0);
});

test('서버: 설치, 권한, 저장, 삭제', async (t) => {
  const { server } = createApp({ setupCode: 'code' });
  await new Promise((r) => server.listen(0, r));
  t.after(() => { server.close(); server.closeAllConnections(); });
  const call = async (cookie, method, path, body) => {
    const r = await fetch(`http://localhost:${server.address().port}/api${path}`, {
      method, headers: { 'Content-Type': 'application/json', cookie: cookie ?? '' }, body: body && JSON.stringify(body) });
    const text = await r.text();
    let data = text;
    try { data = JSON.parse(text); } catch { /* CSV */ }
    return { status: r.status, data, cookie: r.headers.get('set-cookie')?.split(';')[0] };
  };
  const pw = 'password1';
  assert.equal((await call(null, 'GET', '/book')).status, 401);
  assert.equal((await call(null, 'POST', '/setup', { code: 'x', login: 'boss', password: pw })).status, 403);
  const boss = (await call(null, 'POST', '/setup', { code: 'code', login: 'boss', password: pw })).cookie;
  assert.equal((await call(null, 'POST', '/setup', { code: 'code', login: 'b2', password: pw })).status, 403);
  await call(boss, 'POST', '/users', { login: 'c', password: pw, company_id: 3 });
  assert.equal((await call(null, 'POST', '/login', { login: 'c', password: 'wrong' })).status, 401);
  const c = (await call(null, 'POST', '/login', { login: 'c', password: pw })).cookie;

  const trade = { date: '2026-12-01', kind: 'sale', seller_id: 1, buyer_id: 2, item: '=1+1', qty: 2, unit: '개', price: 1000, vat: 'added', memo: '' };
  const { data: { id } } = await call(boss, 'POST', '/trades', trade);
  assert.equal((await call(boss, 'GET', '/book')).data.pairs[0].balance, 2200);
  assert.ok((await call(boss, 'GET', '/export.csv')).data.includes(",'=1+1,"));

  // C업체 사람은 A-B 거래를 보거나, 고치거나, 지우거나, 새로 적을 수 없다.
  const seen = (await call(c, 'GET', '/book')).data;
  assert.equal(seen.trades.length, 0);
  assert.equal(seen.items.length, 0);
  assert.equal(seen.pairs.length, 2);
  assert.equal((await call(c, 'PUT', `/trades/${id}`, { ...trade, seller_id: 3 })).status, 404);
  assert.equal((await call(c, 'DELETE', `/trades/${id}`, {})).status, 404);
  assert.equal((await call(c, 'POST', '/trades', trade)).status, 403);
  assert.equal((await call(c, 'GET', '/users')).status, 403);

  assert.equal((await call(boss, 'POST', '/trades', { ...trade, buyer_id: 1 })).status, 400);
  assert.equal((await call(boss, 'POST', '/trades', { ...trade, date: '2026-02-31' })).status, 400);
  assert.equal((await call(boss, 'DELETE', `/trades/${id}`, {})).status, 200);
  assert.equal((await call(boss, 'GET', '/book')).data.pairs[0].balance, 0);
});
