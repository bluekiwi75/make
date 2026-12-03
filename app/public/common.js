// 두 화면이 같이 쓰는 도우미
export const $ = (s, r = document) => r.querySelector(s);
export const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
let KEY = 'studiomate.token';
export const useKey = (k) => { KEY = k; };   // 관리자 화면은 회원 로그인과 따로 저장
export const getToken = () => { try { return localStorage.getItem(KEY); } catch { return null; } };
export const setToken = (t) => { try { t ? localStorage.setItem(KEY, t) : localStorage.removeItem(KEY); } catch {} };

export async function api(method, path, body, headers = {}) {
  const res = await fetch(path, {
    method,
    headers: { 'content-type': 'application/json', ...(getToken() ? { authorization: 'Bearer ' + getToken() } : {}), ...headers },
    body: body ? JSON.stringify(body) : undefined,
  });
  let data = {}; try { data = await res.json(); } catch {}
  if (res.status === 401 && getToken() && !path.startsWith('/auth')) { setToken(null); location.reload(); }
  if (!res.ok) { const e = new Error(data.message || '잠시 후 다시 시도해 주세요'); e.code = data.code; e.status = res.status; throw e; }
  return data;
}

const DAY = ['일', '월', '화', '수', '목', '금', '토'];
export const fmtTime = (iso) => new Date(iso).toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit', hour12: false });
export const fmtDay = (iso) => { const d = new Date(iso); return `${d.getMonth() + 1}/${d.getDate()} ${DAY[d.getDay()]}`; };
export const dayKey = (iso) => { const d = new Date(iso); return `${d.getFullYear()}-${d.getMonth() + 1}-${d.getDate()}`; };

let toastTimer;
export function toast(msg, kind = '') {
  let t = $('#toast'); if (!t) { t = el('div'); t.id = 'toast'; t.setAttribute('role', 'status'); document.body.appendChild(t); }
  t.textContent = msg; t.className = 'show ' + kind; clearTimeout(toastTimer); toastTimer = setTimeout(() => (t.className = ''), 3200);
}

export const PASS_KIND = { GRANT: '수강권 지급', USE: '예약 차감', USE_PROMOTED: '대기 확정 차감',
  REFUND: '취소 환급', REFUND_ADMIN: '관리자 취소 환급', REFUND_CLASS_CANCELED: '폐강 환급', ADJUST: '횟수 조정' };

// 수강권 내역(회원, 관리자 같은 모양). passes: /me/pass/history 응답
export function passHistoryView(passes, emptyText, tools = null) {
  if (!passes.length) return [el('p', 'empty', emptyText)];
  return passes.map((p) => {
    const box = el('div', 'panel hist'); const hd = el('div', 'hd');
    hd.append(el('b', null, p.name), el('span', 'muted', `남은 ${p.remaining}회 · ${p.expiresOn}까지`));
    if (p.expired) hd.append(el('span', 'chip gray', '만료'));
    box.append(hd);
    if (tools) box.append(...tools(p));
    for (const e of p.entries) {
      const row = el('div', 'hrow'); const left = el('div'), right = el('div');
      let sub = `${fmtDay(e.at)} ${fmtTime(e.at)}`;
      if (e.class) sub += ` · ${e.class.name} (${fmtDay(e.class.startsAt)} ${fmtTime(e.class.startsAt)} 수업)`;
      if (e.forfeited) sub += ' · 마감 후 취소, 환급 없음';
      if (e.note) sub += ` · ${e.note}`;
      left.append(el('div', 'nm', PASS_KIND[e.kind] || e.kind), el('div', 'sub', sub));
      right.append(el('div', 'd' + (e.delta > 0 ? ' plus' : ''), (e.delta > 0 ? '+' : '') + e.delta), el('div', 'bal', `남은 ${e.balance}회`));
      row.append(left, right); box.append(row);
    }
    if (p.truncated) box.append(el('p', 'muted', '최근 100건만 보여요.'));
    return box;
  });
}

export const baseCss = `
:root{--bg:#f3f6f6;--surface:#fff;--fg:#13201f;--muted:#5a6b69;--line:#d8e1e0;--accent:#0b7a70;--accent-soft:#d9f0ec;--warn:#a85a00;--warn-soft:#fbead2;--bad:#b3261e;--bad-soft:#fbdedb}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#0c1514;--surface:#142120;--fg:#e4f0ee;--muted:#9bb2af;--line:#25403d;--accent:#4fd1c0;--accent-soft:#12403b;--warn:#f0b35c;--warn-soft:#3b2a10;--bad:#ff8d85;--bad-soft:#42201d;color-scheme:dark}}
:root[data-theme="dark"]{--bg:#0c1514;--surface:#142120;--fg:#e4f0ee;--muted:#9bb2af;--line:#25403d;--accent:#4fd1c0;--accent-soft:#12403b;--warn:#f0b35c;--warn-soft:#3b2a10;--bad:#ff8d85;--bad-soft:#42201d;color-scheme:dark}
*{box-sizing:border-box}
[hidden]{display:none!important}
body{margin:0;background:var(--bg);color:var(--fg);font:400 15px/1.55 "Noto Sans KR",system-ui,sans-serif;padding-bottom:84px}
.wrap{max-width:520px;margin:0 auto;padding:16px max(16px,env(safe-area-inset-right)) 16px max(16px,env(safe-area-inset-left));display:flex;flex-direction:column;gap:12px}
h1{font-size:20px;margin:0}h2{font-size:16px;margin:0}
.muted{color:var(--muted);font-size:13px}
.card{background:var(--surface);border:1px solid var(--line);border-radius:12px;padding:12px 14px;display:grid;grid-template-columns:auto 1fr auto;gap:2px 12px;align-items:center}
.card .time{font:500 14px ui-monospace,monospace;font-variant-numeric:tabular-nums}
.card .nm{font-weight:700}.card .sub{font-size:12px;color:var(--muted)}
.card .full{grid-column:1/-1}
.chip{font:500 12px/1 ui-monospace,monospace;padding:5px 9px;border-radius:99px;background:var(--accent-soft);color:var(--accent);white-space:nowrap}
.chip.warn{background:var(--warn-soft);color:var(--warn)}.chip.bad{background:var(--bad-soft);color:var(--bad)}.chip.gray{background:var(--line);color:var(--muted)}
button,.btn{font:500 14px "Noto Sans KR",system-ui,sans-serif;border:1px solid var(--accent);background:var(--accent);color:var(--surface);padding:9px 14px;border-radius:9px;cursor:pointer}
button.ghost{background:transparent;color:var(--accent)}button.warn{background:var(--warn);border-color:var(--warn)}button.bad{background:var(--bad);border-color:var(--bad)}
button:disabled{opacity:.55;cursor:default}
button:focus-visible,input:focus-visible,select:focus-visible,a:focus-visible{outline:3px solid var(--warn);outline-offset:2px}
input,select{font:inherit;color:var(--fg);background:var(--surface);border:1px solid var(--line);border-radius:9px;padding:10px 12px;width:100%}
label{display:flex;flex-direction:column;gap:4px;font-size:13px;color:var(--muted)}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.tabs{display:flex;gap:6px;overflow-x:auto}.tab{background:var(--surface);color:var(--muted);border:1px solid var(--line);padding:7px 12px;border-radius:99px;white-space:nowrap}
.tab[aria-selected="true"]{background:var(--fg);color:var(--bg);border-color:var(--fg)}
.nav{position:fixed;inset:auto 0 0 0;display:flex;justify-content:space-around;background:var(--surface);border-top:1px solid var(--line);padding:6px 0 max(8px,env(safe-area-inset-bottom))}
.nav button{background:none;border:0;color:var(--muted);padding:8px 14px}.nav button[aria-current="page"]{color:var(--accent);font-weight:700}
#toast{position:fixed;left:50%;bottom:calc(84px + env(safe-area-inset-bottom));transform:translateX(-50%);background:var(--fg);color:var(--bg);padding:10px 16px;border-radius:10px;opacity:0;pointer-events:none;transition:opacity .2s;max-width:90vw;text-align:center}
#toast.show{opacity:1}#toast.bad{background:var(--bad);color:#fff}
.empty{text-align:center;color:var(--muted);padding:32px 0}
.passbar{background:var(--accent-soft);border-radius:12px;padding:10px 14px;display:flex;justify-content:space-between;align-items:center}
.passbar b{font-size:22px;color:var(--accent);font-variant-numeric:tabular-nums}
.panel{background:var(--surface);border:1px solid var(--line);border-radius:12px;padding:14px}
.hist{display:flex;flex-direction:column}.hist .hd{display:flex;gap:8px;align-items:center;flex-wrap:wrap;padding-bottom:8px}
.hrow{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:0 12px;padding:9px 0;border-top:1px solid var(--line)}
.hrow .nm{font-weight:700;font-size:14px}.hrow .sub,.hrow .bal{font-size:12px;color:var(--muted)}
.hrow .d{font:500 15px ui-monospace,monospace;text-align:right;font-variant-numeric:tabular-nums}.hrow .d.plus{color:var(--accent)}
.hrow .bal{text-align:right;white-space:nowrap}
button.passbar{width:100%;border:0;color:var(--fg);font:inherit;text-align:left;gap:8px}button.passbar .muted{margin-left:auto}
@media(prefers-reduced-motion:reduce){*{transition:none!important}}
`;

// 개인 링크(#p=전화&t=토큰)로 들어왔으면 주소에서 지우고 로그인 시도. 결과: 로그인 응답, 실패 시 'bad', 링크 없으면 null
export async function linkLogin() {
  const h = new URLSearchParams(location.hash.slice(1)); const p = h.get('p'), t = h.get('t');
  if (!p || !t) return null;
  try { history.replaceState(null, '', location.pathname + location.search); } catch {}
  try { return await api('POST', '/auth/login', { phone: p, code: t }); } catch { return 'bad'; }
}
