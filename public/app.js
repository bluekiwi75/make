const app = document.getElementById('app');
const dialog = document.getElementById('dialog');
const state = { tab: 'settle', month: today().slice(0, 7), company: '', me: null, companies: [], book: null, users: [] };

function today() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}
const won = (n) => `${n.toLocaleString('ko-KR')}원`;
const nameOf = (id) => state.companies.find((c) => c.id === id)?.name ?? '?';
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const co = (id) => esc(nameOf(id));

async function api(method, path, body) {
  let r;
  try {
    r = await fetch(`/api${path}`, { method, headers: { 'Content-Type': 'application/json' }, body: method === 'GET' ? undefined : JSON.stringify(body ?? {}) });
  } catch { throw new Error('서버에 연결되지 않아요. 인터넷을 확인해 주세요.'); }
  const data = await r.json().catch(() => ({}));
  if (r.status === 401 && state.me) location.reload();
  if (!r.ok) throw new Error(data.error ?? '문제가 생겼어요.');
  return data;
}

function range() {
  if (!state.month) return '';
  const [y, m] = state.month.split('-').map(Number);
  return `?from=${state.month}-01&to=${state.month}-${new Date(y, m, 0).getDate()}`;
}

async function start() {
  const r = await api('GET', '/me');
  if (!r.user) return showLogin(r.setup);
  state.me = r.user;
  state.companies = r.companies;
  if (r.user.company_id) state.company = String(r.user.company_id);
  await refresh();
}
async function refresh() {
  state.book = await api('GET', `/book${range()}`);
  if (state.me.admin && state.tab === 'settings') state.users = await api('GET', '/users');
  draw();
}

/** 폼 제출을 처리하고, 실패하면 폼 안에 이유를 보여준다. */
function onSubmit(form, fn) {
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const btn = form.querySelector('.main');
    const err = form.querySelector('.err');
    err.textContent = '';
    btn.disabled = true;
    try { await fn(Object.fromEntries(new FormData(form))); } catch (x) { err.textContent = x.message; }
    btn.disabled = false;
  });
}

function showLogin(setup) {
  app.innerHTML = `<form class="card login">
    <h1>${setup ? '처음 설정하기' : '세 업체 장부'}</h1>
    ${setup ? `<p class="sub">관리자 계정을 만들어요. 설치 코드는 서버를 켠 화면에 나와 있어요.</p>
      <label>설치 코드<input name="code" required autocomplete="off"></label>` : ''}
    <label>아이디<input name="login" required autocomplete="username" autocapitalize="none"></label>
    <label>비밀번호${setup ? ' (8자 이상)' : ''}<input name="password" type="password" required autocomplete="${setup ? 'new' : 'current'}-password"></label>
    <p class="err" role="alert"></p>
    <button class="main">${setup ? '관리자 만들기' : '로그인'}</button></form>`;
  onSubmit(app.querySelector('form'), async (f) => { await api('POST', setup ? '/setup' : '/login', f); await start(); });
}

const TABS = { settle: '정산', trades: '거래', payments: '입금', settings: '설정' };

function draw() {
  const tabs = Object.entries(TABS).filter(([k]) => k !== 'settings' || state.me.admin);
  app.innerHTML = `<header><h1>세 업체 장부</h1><button class="plain" data-do="logout">${esc(state.me.login)} · 로그아웃</button></header>
    <nav>${tabs.map(([k, v]) => `<button data-tab="${k}" ${k === state.tab ? 'aria-current="page"' : ''}>${v}</button>`).join('')}</nav>
    ${state.tab === 'settings' ? settingsView() : bar() + { settle: settleView, trades: tradesView, payments: paymentsView }[state.tab]()}`;
}

function bar() {
  const add = state.tab === 'payments' ? ['payment', '입금 적기'] : ['trade', '거래 적기'];
  const filter = state.me.company_id || state.tab === 'settle' ? '' : `<select data-set="company" aria-label="업체 기준">
    <option value="">모든 업체</option>${state.companies.map((c) => `<option value="${c.id}" ${String(c.id) === state.company ? 'selected' : ''}>${esc(c.name)} 기준</option>`).join('')}</select>`;
  return `<div class="bar"><input type="month" data-set="month" value="${state.month}" aria-label="볼 달">
    ${state.month ? '<button data-do="allmonths">전체 기간</button>' : '<button data-do="thismonth">이번 달</button>'}
    ${filter}<button class="main push" data-do="${add[0]}">+ ${add[1]}</button></div>`;
}

/** 큰 금액에 '20억 원'처럼 읽는 말을 붙인다. 1억 미만은 빈 글자. */
function spoken(n) {
  if (n < 1e8) return '';
  const man = Math.floor((n % 1e8) / 1e4);
  return `${n % 1e4 ? '약 ' : ''}${Math.floor(n / 1e8).toLocaleString('ko-KR')}억${man ? ` ${man.toLocaleString('ko-KR')}만` : ''} 원`;
}

/** 보낼 돈이 있는 쪽을 먼저, 한 줄씩 보여준다. 0원인 내역은 숨긴다. */
function settleView() {
  const rows = [...state.book.pairs].sort((x, y) => !x.balance - !y.balance).map((p) => {
    const n = Math.abs(p.balance);
    const [from, to] = p.balance > 0 ? [p.b, p.a] : [p.a, p.b];
    const lines = [
      ['넘어온 돈', p.opening > 0 ? p.b : p.a, p.opening > 0 ? p.a : p.b, Math.abs(p.opening)],
      ['판매', p.a, p.b, p.aSold], ['판매', p.b, p.a, p.bSold],
      ['입금', p.a, p.b, p.aPaid], ['입금', p.b, p.a, p.bPaid],
    ].filter((l) => l[3]);
    return `<section class="${n ? '' : 'zero'}"><p class="who">${co(from)} ${n ? '→' : '·'} ${co(to)}</p><p class="amt num">${n ? won(n) : '없음'}</p>
      ${spoken(n) ? `<p class="say">${spoken(n)}</p>` : ''}
      ${p.unpriced ? `<p class="wait">가격 미정 ${p.unpriced}건은 빠져 있어요</p>` : ''}
      ${lines.length ? `<details><summary>내역 보기</summary><dl class="sum">${lines.map(([k, x, y, v]) => `<dt>${k} · ${co(x)} → ${co(y)}</dt><dd class="num">${won(v)}</dd>`).join('')}</dl></details>` : ''}</section>`;
  });
  return `<h2>보낼 돈</h2><div class="sheet">${rows.join('')}</div><p><a href="/api/export.csv${range()}" download>엑셀용 파일(CSV) 받기</a></p>`;
}

const byDay = (rows, draw) => {
  let out = '';
  let day = '';
  for (const r of rows) {
    if (r.date !== day) { out += `${day ? '</ul>' : ''}<h3 class="day">${r.date.replaceAll('-', '. ')}</h3><ul class="list">`; day = r.date; }
    out += `<li>${draw(r)}</li>`;
  }
  return out ? `${out}</ul>` : '<p class="empty">이 기간에는 적은 내용이 없어요.</p>';
};
const mine = (x, y) => !state.company || String(x) === state.company || String(y) === state.company;

function tradesView() {
  const rows = state.book.trades.filter((t) => mine(t.seller_id, t.buyer_id));
  let totals = '';
  if (state.company) {
    const sum = (k) => rows.filter((t) => String(t[k]) === state.company).reduce((s, t) => s + (t.total ?? 0), 0);
    totals = `<dl class="card sum"><dt>매출 합계</dt><dd class="num out">${won(sum('seller_id'))}</dd><dt>매입 합계</dt><dd class="num in">${won(sum('buyer_id'))}</dd></dl>`;
  }
  return totals + byDay(rows, (t) => {
    const back = t.kind === 'return';
    let label = back ? '<span class="in">반품</span> · ' : '';
    if (state.company) {
      const sells = String(t.seller_id) === state.company;
      label = `<span class="${sells ? 'out' : 'in'}">${sells ? '매출' : '매입'}${back ? ' 반품' : ''} · ${sells !== back ? '출고' : '입고'}</span> · `;
    }
    const [src, dst] = back ? [t.buyer_id, t.seller_id] : [t.seller_id, t.buyer_id];
    return `<button class="row" data-trade="${t.id}"><b>${esc(t.item)}</b><b class="right num">${t.total === null ? '<span class="in">가격 미정</span>' : won(t.total)}</b>
      <span class="sub">${label}${co(src)} → ${co(dst)}</span>
      <span class="sub right num">${t.qty.toLocaleString('ko-KR')}${esc(t.unit)}${t.price === null ? '' : ` × ${won(t.price)}`}</span>
      ${t.memo ? `<span class="sub">${esc(t.memo)}</span>` : ''}</button>`;
  });
}

function paymentsView() {
  return byDay(state.book.payments.filter((p) => mine(p.payer_id, p.payee_id)), (p) =>
    `<button class="row" data-payment="${p.id}"><b>${co(p.payer_id)} → ${co(p.payee_id)}</b><b class="right num">${won(p.amount)}</b>${p.memo ? `<span class="sub">${esc(p.memo)}</span>` : ''}</button>`);
}

function settingsView() {
  return `<h2>업체 이름</h2>${state.companies.map((c) => `<div class="item"><input value="${esc(c.name)}" data-company="${c.id}" aria-label="업체 이름" maxlength="30"><button data-rename="${c.id}">저장</button></div>`).join('')}
    <h2>같이 쓰는 사람</h2><ul class="list">${state.users.map((u) => `<li class="row"><span><b>${esc(u.login)}</b><br><span class="sub">${u.admin ? '관리자 · ' : ''}${u.company_id ? `${co(u.company_id)} 거래만 봄` : '전체를 봄'}</span></span>
      ${u.id === state.me.id ? '' : `<button class="danger" data-deluser="${u.id}">삭제</button>`}</li>`).join('')}</ul>
    <h2>사람 추가</h2><form class="card" id="adduser"><label>아이디<input name="login" required autocomplete="off" autocapitalize="none" maxlength="30"></label>
      <label>비밀번호 (8자 이상)<input name="password" type="password" required minlength="8" autocomplete="new-password"></label>
      <label>볼 수 있는 범위<select name="company_id">${state.companies.map((c) => `<option value="${c.id}">${esc(c.name)} 거래만</option>`).join('')}<option value="">세 업체 전체</option></select></label>
      <p class="err" role="alert"></p><button class="main">추가</button></form>`;
}

const options = (chosen) => `<option value="">고르기</option>${state.companies.map((c) => `<option value="${c.id}" ${c.id === chosen ? 'selected' : ''}>${esc(c.name)}</option>`).join('')}`;
const buttons = (row) => `<p class="err" role="alert"></p><div class="actions">
  ${row ? '<button type="button" class="danger" data-delete>삭제</button>' : ''}<button type="button" data-close>닫기</button><button class="main">저장</button></div>`;

function openForm(table, row, html, read) {
  dialog.innerHTML = html;
  const form = dialog.querySelector('form');
  const done = async (date) => {
    dialog.close();
    // 다른 달 날짜로 적었으면 그 달로 옮겨 방금 적은 것이 보이게 한다.
    if (date && state.month) state.month = date.slice(0, 7);
    await refresh();
  };
  form.querySelector('[data-close]').onclick = () => dialog.close();
  const del = form.querySelector('[data-delete]');
  if (del) del.onclick = async () => {
    if (!confirm('이 기록을 지울까요?')) return;
    try { await api('DELETE', `/${table}/${row.id}`); await done(); } catch (x) { form.querySelector('.err').textContent = x.message; }
  };
  onSubmit(form, async (f) => {
    await api(row ? 'PUT' : 'POST', `/${table}${row ? `/${row.id}` : ''}`, read(f));
    await done(f.date);
  });
  dialog.showModal();
  return form;
}

function tradeForm(row) {
  const t = row ?? { date: today(), kind: 'sale', seller_id: state.me.company_id, buyer_id: null, item: '', qty: '', unit: '개', price: null, vat: 'added', memo: '' };
  const pick = (v, now, label) => `<option value="${v}" ${v === now ? 'selected' : ''}>${label}</option>`;
  const read = (f) => ({ ...f, seller_id: Number(f.seller_id), buyer_id: Number(f.buyer_id), qty: Number(f.qty), price: f.price === '' ? null : Number(f.price) });
  const form = openForm('trades', row, `<form><h2>${row ? '거래 고치기' : '거래 적기'}</h2>
    <div class="two"><label>날짜<input type="date" name="date" value="${t.date}" required></label>
    <label>구분<select name="kind">${pick('sale', t.kind, '판매')}${pick('return', t.kind, '반품')}</select></label></div>
    <div class="two"><label>파는 업체<select name="seller_id" required>${options(t.seller_id)}</select></label>
    <label>사는 업체<select name="buyer_id" required>${options(t.buyer_id)}</select></label></div>
    <label>품목<input name="item" value="${esc(t.item)}" list="items" required maxlength="100"></label>
    <datalist id="items">${state.book.items.map((i) => `<option value="${esc(i)}">`).join('')}</datalist>
    <div class="two"><label>수량<input type="number" name="qty" value="${t.qty}" min="0.001" step="any" inputmode="decimal" required></label>
    <label>단위<input name="unit" value="${esc(t.unit)}" maxlength="10"></label></div>
    <div class="two"><label>단가 (미정이면 비움)<input type="number" name="price" value="${t.price ?? ''}" min="0" step="any" inputmode="decimal"></label>
    <label>부가세<select name="vat">${pick('added', t.vat, '별도 (+10%)')}${pick('included', t.vat, '단가에 포함')}${pick('none', t.vat, '없음')}</select></label></div>
    <p class="calc num" aria-live="polite"></p>
    <label>메모<input name="memo" value="${esc(t.memo)}" maxlength="300"></label>
    ${row ? `<p class="sub">마지막으로 고친 사람: ${esc(row.edited_by)}</p>` : ''}${buttons(row)}</form>`, read);
  const calc = () => {
    const f = read(Object.fromEntries(new FormData(form)));
    const el = form.querySelector('.calc');
    if (f.price === null || !f.qty) { el.textContent = f.price === null ? '가격을 넣으면 정산에 들어가요.' : '수량을 넣어 주세요.'; return; }
    const base = Math.round(Number((f.qty * f.price).toFixed(4)));
    const total = f.vat === 'added' ? base + Math.round(base / 10) : base;
    el.textContent = `합계 ${f.kind === 'return' ? '-' : ''}${won(total)}`;
  };
  form.addEventListener('input', calc);
  calc();
}

function paymentForm(row) {
  const p = row ?? { date: today(), payer_id: state.me.company_id, payee_id: null, amount: '', memo: '' };
  openForm('payments', row, `<form><h2>${row ? '입금 고치기' : '입금 적기'}</h2>
    <label>날짜<input type="date" name="date" value="${p.date}" required></label>
    <div class="two"><label>보낸 업체<select name="payer_id" required>${options(p.payer_id)}</select></label>
    <label>받은 업체<select name="payee_id" required>${options(p.payee_id)}</select></label></div>
    <label>금액 (원)<input type="number" name="amount" value="${p.amount}" min="1" step="1" inputmode="numeric" required></label>
    <label>메모<input name="memo" value="${esc(p.memo)}" maxlength="300"></label>${buttons(row)}</form>`,
  (f) => ({ ...f, payer_id: Number(f.payer_id), payee_id: Number(f.payee_id), amount: Number(f.amount) }));
}

const guard = (fn) => async (e) => { try { await fn(e); } catch (x) { alert(x.message); } };

app.addEventListener('click', guard(async (e) => {
  const b = e.target.closest('button');
  if (!b) return;
  const d = b.dataset;
  if (d.tab) { state.tab = d.tab; await refresh(); }
  if (d.do === 'trade') tradeForm();
  if (d.do === 'payment') paymentForm();
  if (d.do === 'allmonths') { state.month = ''; await refresh(); }
  if (d.do === 'thismonth') { state.month = today().slice(0, 7); await refresh(); }
  if (d.do === 'logout') { await api('POST', '/logout'); location.reload(); }
  if (d.trade) tradeForm(state.book.trades.find((t) => t.id === Number(d.trade)));
  if (d.payment) paymentForm(state.book.payments.find((p) => p.id === Number(d.payment)));
  if (d.rename) {
    await api('PUT', `/companies/${d.rename}`, { name: app.querySelector(`[data-company="${d.rename}"]`).value });
    state.companies = (await api('GET', '/me')).companies;
    draw();
  }
  if (d.deluser && confirm('이 사람이 더는 로그인하지 못하게 할까요?')) { await api('DELETE', `/users/${d.deluser}`); await refresh(); }
}));
app.addEventListener('change', guard(async (e) => {
  const key = e.target.dataset.set;
  if (!key) return;
  state[key] = e.target.value;
  await refresh();
}));
app.addEventListener('submit', async (e) => {
  if (e.target.id !== 'adduser') return;
  e.preventDefault();
  const f = Object.fromEntries(new FormData(e.target));
  try { await api('POST', '/users', { ...f, company_id: f.company_id ? Number(f.company_id) : null }); await refresh(); }
  catch (x) { e.target.querySelector('.err').textContent = x.message; }
});

start().catch((x) => { app.innerHTML = `<p class="empty">${esc(x.message)}</p>`; });
