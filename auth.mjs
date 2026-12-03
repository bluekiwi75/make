// 마켓데스크 로그인(세션) 모듈. server-node.mjs 에서만 사용합니다.
// 계정은 data/accounts.json 에 사업자별로 하나씩 두고, 비밀번호는 scrypt 해시로만 저장합니다.
import { scryptSync, randomBytes, timingSafeEqual, createHmac } from 'node:crypto';
import { readFileSync, writeFileSync, statSync } from 'node:fs';
import { join } from 'node:path';

const SESSION_SECONDS = 24 * 3600;
const COOKIE = 'md_session';
const b64 = buf => Buffer.from(buf).toString('base64url');

export function hashPassword(password, salt = randomBytes(16)) {
  return { salt: salt.toString('base64'), hash: scryptSync(String(password), salt, 64).toString('base64') };
}

export function createAuth(dataDir) {
  const accountsFile = join(dataDir, 'accounts.json');
  const keyFile = join(dataDir, 'session.key');
  let secret;
  try { secret = readFileSync(keyFile); }
  catch { secret = randomBytes(32); writeFileSync(keyFile, secret, { mode: 0o600 }); }

  let cache = { mtime: 0, accounts: [] };
  function accounts() {
    try {
      const mtime = statSync(accountsFile).mtimeMs;
      if (mtime !== cache.mtime) cache = { mtime, accounts: JSON.parse(readFileSync(accountsFile, 'utf8')).accounts || [] };
    } catch { cache = { mtime: 0, accounts: [] }; }
    return cache.accounts;
  }

  // 로그인 실패 횟수 제한: 아이디별 5회, 접속 주소별 20회 실패하면 15분간 막습니다.
  const fails = new Map();
  const LOCK_MS = 15 * 60 * 1000;
  const limits = [['id', 5], ['ip', 20]];
  function lockedFor(id, ip) {
    const now = Date.now();
    for (const [kind, max] of limits) {
      const entry = fails.get(kind + ':' + (kind === 'id' ? id : ip));
      if (entry && entry.until > now && entry.count >= max) return Math.ceil((entry.until - now) / 60000);
    }
    return 0;
  }
  function recordFail(id, ip) {
    const now = Date.now();
    for (const [kind] of limits) {
      const key = kind + ':' + (kind === 'id' ? id : ip);
      const entry = fails.get(key);
      if (!entry || entry.until <= now) fails.set(key, { count: 1, until: now + LOCK_MS });
      else entry.count += 1;
    }
  }
  function clearFails(id, ip) { fails.delete('id:' + id); fails.delete('ip:' + ip); }

  const dummy = hashPassword('dummy-password-for-timing');
  function verify(id, password) {
    const account = accounts().find(item => item.id === id);
    const target = account || dummy;
    const given = scryptSync(String(password), Buffer.from(target.salt, 'base64'), 64);
    const expected = Buffer.from(target.hash, 'base64');
    const same = given.length === expected.length && timingSafeEqual(given, expected);
    return account && same ? account : null;
  }

  function sign(body) { return b64(createHmac('sha256', secret).update(body).digest()); }
  function issue(account) {
    const body = b64(JSON.stringify({ id: account.id, business: account.business, exp: Math.floor(Date.now() / 1000) + SESSION_SECONDS }));
    return body + '.' + sign(body);
  }
  function sessionFrom(cookieHeader) {
    const raw = String(cookieHeader || '').split(';').map(part => part.trim()).find(part => part.startsWith(COOKIE + '='));
    if (!raw) return null;
    const token = raw.slice(COOKIE.length + 1);
    const [body, signature] = token.split('.');
    if (!body || !signature) return null;
    const expected = Buffer.from(sign(body)), given = Buffer.from(signature);
    if (expected.length !== given.length || !timingSafeEqual(expected, given)) return null;
    let payload;
    try { payload = JSON.parse(Buffer.from(body, 'base64url').toString('utf8')); } catch { return null; }
    if (!payload || payload.exp * 1000 < Date.now()) return null;
    const account = accounts().find(item => item.id === payload.id && item.business === payload.business);
    return account ? { id: account.id, business: account.business, name: account.name } : null;
  }
  const cookieHeader = (value, secure, maxAge) =>
    COOKIE + '=' + value + '; Path=/; HttpOnly; SameSite=Strict; Max-Age=' + maxAge + (secure ? '; Secure' : '');

  return {
    sessionFrom, verify, issue, lockedFor, recordFail, clearFails,
    setCookie: (account, secure) => cookieHeader(issue(account), secure, SESSION_SECONDS),
    clearCookie: secure => cookieHeader('', secure, 0)
  };
}

export const loginPage = `<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex"><title>마켓데스크 로그인</title>
<style>
:root{color-scheme:light dark;--bg:#f4f7f4;--card:#fff;--ink:#1d2b25;--line:#d8e2d8;--accent:#1f6a4a;--err:#b3261e}
@media(prefers-color-scheme:dark){:root{--bg:#101a16;--card:#17241f;--ink:#e6efe9;--line:#2b3d35;--accent:#4fb98a;--err:#ff8a80}}
*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,"Malgun Gothic",sans-serif}
main{width:min(380px,calc(100vw - 32px));background:var(--card);border:1px solid var(--line);border-radius:14px;padding:28px 24px}
h1{margin:0 0 4px;font-size:20px}p.sub{margin:0 0 20px;color:#6b7b73;font-size:13px}
label{display:block;margin:12px 0 4px;font-size:13px;font-weight:600}
input{width:100%;padding:11px 12px;border:1px solid var(--line);border-radius:9px;background:transparent;color:inherit;font:inherit}
input:focus{outline:2px solid var(--accent);outline-offset:1px}
button{width:100%;margin-top:18px;padding:12px;border:0;border-radius:9px;background:var(--accent);color:#fff;font:inherit;font-weight:700;cursor:pointer}
button:disabled{opacity:.6;cursor:default}.err{min-height:20px;margin:12px 0 0;color:var(--err);font-size:13px}
</style></head><body><main><h1>마켓데스크</h1><p class="sub">사업자 계정으로 로그인해 주세요.</p>
<form id="f" autocomplete="on"><label for="id">아이디</label><input id="id" name="username" autocomplete="username" required autofocus>
<label for="pw">비밀번호</label><input id="pw" name="password" type="password" autocomplete="current-password" required>
<button id="b" type="submit">로그인</button><p class="err" id="e" role="alert"></p></form></main>
<script>
const f=document.getElementById('f'),e=document.getElementById('e'),b=document.getElementById('b');
f.addEventListener('submit',async ev=>{ev.preventDefault();e.textContent='';b.disabled=true;
try{const r=await fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:document.getElementById('id').value.trim(),password:document.getElementById('pw').value})});
if(r.ok){location.replace('/');return}
const j=await r.json().catch(()=>({}));e.textContent=j.error||'로그인하지 못했습니다.';}
catch{e.textContent='서버에 연결하지 못했습니다.';}
b.disabled=false;});
</script></body></html>`;
