import http from 'node:http';
import { DatabaseSync } from 'node:sqlite';
import { randomBytes, scryptSync, timingSafeEqual, createHash } from 'node:crypto';
import { mkdirSync, readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { amounts, settle } from './ledger.js';

const ROOT = dirname(fileURLToPath(import.meta.url));
const SESSION_DAYS = 30;
const STATIC = {
  '/': ['index.html', 'text/html'],
  '/app.js': ['app.js', 'text/javascript'],
  '/style.css': ['style.css', 'text/css'],
};

class HttpError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}
const bad = (m) => new HttpError(400, m);

function openDb(file) {
  if (file !== ':memory:') mkdirSync(dirname(file), { recursive: true });
  const db = new DatabaseSync(file);
  db.exec(`
    PRAGMA journal_mode = WAL;
    PRAGMA foreign_keys = ON;
    CREATE TABLE IF NOT EXISTS companies (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS users (
      id INTEGER PRIMARY KEY, login TEXT NOT NULL UNIQUE, pass TEXT NOT NULL,
      admin INTEGER NOT NULL DEFAULT 0, company_id INTEGER REFERENCES companies(id));
    CREATE TABLE IF NOT EXISTS sessions (
      token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      expires INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS trades (
      id INTEGER PRIMARY KEY, date TEXT NOT NULL, kind TEXT NOT NULL,
      seller_id INTEGER NOT NULL REFERENCES companies(id),
      buyer_id INTEGER NOT NULL REFERENCES companies(id),
      item TEXT NOT NULL, qty REAL NOT NULL, unit TEXT NOT NULL, price REAL, vat TEXT NOT NULL,
      supply INTEGER, tax INTEGER, total INTEGER, memo TEXT NOT NULL,
      edited_by TEXT NOT NULL, edited_at TEXT NOT NULL, deleted INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS payments (
      id INTEGER PRIMARY KEY, date TEXT NOT NULL,
      payer_id INTEGER NOT NULL REFERENCES companies(id),
      payee_id INTEGER NOT NULL REFERENCES companies(id),
      amount INTEGER NOT NULL, memo TEXT NOT NULL,
      edited_by TEXT NOT NULL, edited_at TEXT NOT NULL, deleted INTEGER NOT NULL DEFAULT 0);
  `);
  if (!db.prepare('SELECT 1 FROM companies').get()) {
    db.exec("INSERT INTO companies (name) VALUES ('A업체'), ('B업체'), ('C업체')");
  }
  return db;
}

function hashPassword(pw) {
  const salt = randomBytes(16);
  return `${salt.toString('hex')}:${scryptSync(pw, salt, 32).toString('hex')}`;
}
function checkPassword(pw, stored) {
  const [salt, hash] = stored.split(':').map((h) => Buffer.from(h, 'hex'));
  return timingSafeEqual(scryptSync(pw, salt, 32), hash);
}
const DUMMY_HASH = hashPassword('-');
const digest = (t) => createHash('sha256').update(t).digest('hex');

// ---- 입력값 검사 ----
function text(v, label, max, required = false) {
  const s = typeof v === 'string' ? v.trim() : '';
  if (required && !s) throw bad(`${label}을(를) 입력해 주세요.`);
  if (s.length > max) throw bad(`${label}이(가) 너무 길어요. ${max}자까지 됩니다.`);
  return s;
}
function isDate(v) {
  if (typeof v !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(v)) return false;
  const d = new Date(`${v}T00:00:00Z`);
  return !Number.isNaN(d.getTime()) && d.toISOString().slice(0, 10) === v;
}
function date(v) {
  if (!isDate(v)) throw bad('날짜를 확인해 주세요.');
  return v;
}
function number(v, label, { min, integer = false }) {
  if (typeof v !== 'number' || !Number.isFinite(v) || v < min || v > 1e11 || (integer && !Number.isInteger(v))) {
    throw bad(`${label}을(를) 확인해 주세요.`);
  }
  return v;
}
function oneOf(v, list, label) {
  if (!list.includes(v)) throw bad(`${label}을(를) 선택해 주세요.`);
  return v;
}

export function createApp({ dbFile = ':memory:', setupCode = randomBytes(4).toString('hex') } = {}) {
  const db = openDb(dbFile);
  const all = (sql, ...a) => db.prepare(sql).all(...a);
  const get = (sql, ...a) => db.prepare(sql).get(...a);
  const run = (sql, ...a) => db.prepare(sql).run(...a);
  const needsSetup = () => !get('SELECT 1 FROM users');
  const companyIds = () => all('SELECT id FROM companies ORDER BY id').map((c) => c.id);
  const failures = new Map(); // 아이디별 로그인 실패 기록

  const publicUser = (u) => ({ id: u.id, login: u.login, admin: !!u.admin, company_id: u.company_id });

  function pair(user, x, y, labels) {
    const ids = companyIds();
    oneOf(x, ids, labels[0]);
    oneOf(y, ids, labels[1]);
    if (x === y) throw bad('서로 다른 업체를 골라 주세요.');
    if (user.company_id && x !== user.company_id && y !== user.company_id) {
      throw new HttpError(403, '내 업체가 들어간 내용만 적을 수 있어요.');
    }
    return [x, y];
  }

  function readTrade(user, b) {
    const [seller, buyer] = pair(user, b.seller_id, b.buyer_id, ['파는 업체', '사는 업체']);
    const t = {
      date: date(b.date),
      kind: oneOf(b.kind, ['sale', 'return'], '구분'),
      seller, buyer,
      item: text(b.item, '품목', 100, true),
      qty: number(b.qty, '수량', { min: 0.001 }),
      unit: text(b.unit, '단위', 10),
      price: b.price === null ? null : number(b.price, '단가', { min: 0 }),
      vat: oneOf(b.vat, ['added', 'included', 'none'], '부가세'),
      memo: text(b.memo, '메모', 300),
    };
    const m = amounts(t);
    return [t.date, t.kind, seller, buyer, t.item, t.qty, t.unit, t.price, t.vat, m.supply, m.tax, m.total, t.memo];
  }

  function readPayment(user, b) {
    const [payer, payee] = pair(user, b.payer_id, b.payee_id, ['보낸 업체', '받은 업체']);
    return [date(b.date), payer, payee, number(b.amount, '금액', { min: 1, integer: true }), text(b.memo, '메모', 300)];
  }

  const TABLES = {
    trades: { read: readTrade, x: 'seller_id', y: 'buyer_id',
      cols: ['date', 'kind', 'seller_id', 'buyer_id', 'item', 'qty', 'unit', 'price', 'vat', 'supply', 'tax', 'total', 'memo'] },
    payments: { read: readPayment, x: 'payer_id', y: 'payee_id',
      cols: ['date', 'payer_id', 'payee_id', 'amount', 'memo'] },
  };

  /** 업체 소속 사용자는 자기 업체가 낀 기록만 본다. */
  function visible(user, table) {
    const { x, y } = TABLES[table];
    const base = `SELECT * FROM ${table} WHERE deleted = 0`;
    const order = 'ORDER BY date DESC, id DESC';
    return user.company_id
      ? all(`${base} AND (${x} = ? OR ${y} = ?) ${order}`, user.company_id, user.company_id)
      : all(`${base} ${order}`);
  }

  function saveRow(user, table, id, body) {
    const { read, cols } = TABLES[table];
    const values = [...read(user, body), user.login, new Date().toISOString()];
    const names = [...cols, 'edited_by', 'edited_at'];
    if (id === null) {
      const r = run(`INSERT INTO ${table} (${names}) VALUES (${names.map(() => '?')})`, ...values);
      return { id: Number(r.lastInsertRowid) };
    }
    ownRow(user, table, id);
    run(`UPDATE ${table} SET ${names.map((n) => `${n} = ?`)} WHERE id = ?`, ...values, id);
    return { id };
  }

  function ownRow(user, table, id) {
    const { x, y } = TABLES[table];
    const row = get(`SELECT * FROM ${table} WHERE id = ? AND deleted = 0`, id);
    if (!row || (user.company_id && row[x] !== user.company_id && row[y] !== user.company_id)) {
      throw new HttpError(404, '이미 지워졌거나 없는 기록이에요.');
    }
  }

  function range(q) {
    const from = q.get('from') || '0000-01-01';
    const to = q.get('to') || '9999-12-31';
    if (q.get('from')) date(from);
    if (q.get('to')) date(to);
    return [from, to];
  }

  function book(user, q) {
    const [from, to] = range(q);
    const trades = visible(user, 'trades');
    const payments = visible(user, 'payments');
    const inRange = (r) => r.date >= from && r.date <= to;
    const pairs = settle(companyIds(), trades, payments, from, to)
      .filter((p) => !user.company_id || p.a === user.company_id || p.b === user.company_id);
    return {
      pairs,
      trades: trades.filter(inRange),
      payments: payments.filter(inRange),
      items: [...new Set(trades.map((t) => t.item))].slice(0, 300),
    };
  }

  function csv(user, q) {
    const { trades, payments } = book(user, q);
    const name = Object.fromEntries(all('SELECT * FROM companies').map((c) => [c.id, c.name]));
    // 글자가 =,+,-,@ 로 시작하면 엑셀이 수식으로 실행하므로 앞에 '를 붙인다.
    const cell = (v) => {
      let s = v === null ? '' : String(v);
      if (typeof v === 'string' && /^[=+\-@\t\r]/.test(s)) s = `'${s}`;
      return /[",\r\n]/.test(s) ? `"${s.replaceAll('"', '""')}"` : s;
    };
    const vat = { added: '별도', included: '포함', none: '없음' };
    const rows = [
      ['날짜', '구분', '파는 업체/보낸 업체', '사는 업체/받은 업체', '품목', '수량', '단위', '단가', '부가세', '공급가', '세액', '합계', '메모'],
      ...[
        ...trades.map((t) => [t.date, t.kind === 'return' ? '반품' : '거래', name[t.seller_id], name[t.buyer_id], t.item,
          t.qty, t.unit, t.price ?? '미정', vat[t.vat], t.supply, t.tax, t.total, t.memo]),
        ...payments.map((p) => [p.date, '입금', name[p.payer_id], name[p.payee_id], '', '', '', '', '', '', '', p.amount, p.memo]),
      ].sort((a, b) => (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0)),
    ];
    return '\ufeff' + rows.map((r) => r.map(cell).join(',')).join('\r\n');
  }

  function newUser(b, admin) {
    const login = text(b.login, '아이디', 30, true);
    if (typeof b.password !== 'string' || b.password.length < 8 || b.password.length > 200) {
      throw bad('비밀번호는 8자 이상으로 정해 주세요.');
    }
    const company = b.company_id ?? null;
    if (company !== null) oneOf(company, companyIds(), '업체');
    if (get('SELECT 1 FROM users WHERE login = ?', login)) throw bad('이미 있는 아이디예요.');
    const r = run('INSERT INTO users (login, pass, admin, company_id) VALUES (?, ?, ?, ?)',
      login, hashPassword(b.password), admin ? 1 : 0, company);
    return Number(r.lastInsertRowid);
  }

  function cookie(req, value, maxAge) {
    const secure = req.headers['x-forwarded-proto'] === 'https' ? '; Secure' : '';
    return `sid=${value}; HttpOnly; SameSite=Strict; Path=/; Max-Age=${maxAge}${secure}`;
  }
  function startSession(req, res, userId) {
    const token = randomBytes(32).toString('hex');
    run('DELETE FROM sessions WHERE expires < ?', Date.now());
    run('INSERT INTO sessions VALUES (?, ?, ?)', digest(token), userId, Date.now() + SESSION_DAYS * 864e5);
    res.setHeader('Set-Cookie', cookie(req, token, SESSION_DAYS * 86400));
  }
  const sessionToken = (req) => /(?:^|;\s*)sid=([0-9a-f]{64})/.exec(req.headers.cookie ?? '')?.[1];
  function currentUser(req) {
    const token = sessionToken(req);
    return token && get('SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token = ? AND s.expires > ?',
      digest(token), Date.now());
  }

  function login(req, res, b) {
    const id = text(b.login, '아이디', 30, true);
    const now = Date.now();
    for (const [k, f] of failures) if (f.until < now) failures.delete(k);
    const f = failures.get(id) ?? { count: 0, until: 0 };
    if (f.count >= 10) throw new HttpError(429, '여러 번 틀렸어요. 10분 뒤에 다시 해 주세요.');
    const u = get('SELECT * FROM users WHERE login = ?', id);
    const ok = checkPassword(typeof b.password === 'string' ? b.password.slice(0, 200) : '', u?.pass ?? DUMMY_HASH);
    if (!u || !ok) {
      failures.set(id, { count: f.count + 1, until: now + 6e5 });
      throw new HttpError(401, '아이디나 비밀번호가 맞지 않아요.');
    }
    failures.delete(id);
    startSession(req, res, u.id);
    return { ok: true };
  }

  async function readBody(req) {
    // JSON만 받으면 다른 사이트의 폼이 몰래 요청을 보낼 수 없다.
    if (!/^application\/json/.test(req.headers['content-type'] ?? '')) throw new HttpError(415, '잘못된 요청이에요.');
    const chunks = [];
    let size = 0;
    for await (const c of req) {
      size += c.length;
      if (size > 20000) throw new HttpError(413, '내용이 너무 커요.');
      chunks.push(c);
    }
    let b;
    try { b = JSON.parse(Buffer.concat(chunks).toString()); } catch { throw bad('잘못된 요청이에요.'); }
    if (!b || typeof b !== 'object') throw bad('잘못된 요청이에요.');
    return b;
  }

  async function api(req, res, url) {
    const body = req.method === 'GET' ? null : await readBody(req);
    const route = `${req.method} ${url.pathname.slice(4)}`;

    if (route === 'POST /setup') {
      if (!needsSetup()) throw new HttpError(403, '이미 관리자가 있어요.');
      if (body.code !== setupCode) throw new HttpError(403, '설치 코드가 맞지 않아요.');
      startSession(req, res, newUser({ ...body, company_id: null }, true));
      return { ok: true };
    }
    if (route === 'POST /login') return login(req, res, body);

    const user = currentUser(req);
    if (route === 'GET /me') {
      return user
        ? { user: publicUser(user), companies: all('SELECT * FROM companies ORDER BY id') }
        : { user: null, setup: needsSetup() };
    }
    if (!user) throw new HttpError(401, '로그인해 주세요.');

    if (route === 'POST /logout') {
      run('DELETE FROM sessions WHERE token = ?', digest(sessionToken(req)));
      res.setHeader('Set-Cookie', cookie(req, '', 0));
      return { ok: true };
    }
    if (route === 'GET /book') return book(user, url.searchParams);
    if (route === 'GET /export.csv') {
      res.setHeader('Content-Type', 'text/csv; charset=utf-8');
      res.setHeader('Content-Disposition', 'attachment; filename="ledger.csv"');
      return csv(user, url.searchParams);
    }

    const row = /^(POST|PUT|DELETE) \/(trades|payments)(?:\/(\d+))?$/.exec(route);
    if (row) {
      const [, method, table, idText] = row;
      const id = idText ? Number(idText) : null;
      if (method === 'POST' && id === null) return saveRow(user, table, null, body);
      if (method === 'PUT' && id !== null) return saveRow(user, table, id, body);
      if (method === 'DELETE' && id !== null) {
        ownRow(user, table, id);
        run(`UPDATE ${table} SET deleted = 1, edited_by = ?, edited_at = ? WHERE id = ?`, user.login, new Date().toISOString(), id);
        return { ok: true };
      }
    }

    const admin = /^(GET|POST|PUT|DELETE) \/(users|companies)(?:\/(\d+))?$/.exec(route);
    if (admin) {
      if (!user.admin) throw new HttpError(403, '관리자만 할 수 있어요.');
      const [, method, what, idText] = admin;
      const id = Number(idText);
      if (what === 'users' && method === 'GET') return all('SELECT * FROM users ORDER BY id').map(publicUser);
      if (what === 'users' && method === 'POST') return { id: newUser(body, false) };
      if (what === 'users' && method === 'DELETE' && idText) {
        if (id === user.id) throw bad('내 계정은 지울 수 없어요.');
        run('DELETE FROM users WHERE id = ?', id);
        return { ok: true };
      }
      if (what === 'companies' && method === 'PUT' && idText) {
        run('UPDATE companies SET name = ? WHERE id = ?', text(body.name, '업체 이름', 30, true), id);
        return { ok: true };
      }
    }
    throw new HttpError(404, '없는 주소예요.');
  }

  const server = http.createServer(async (req, res) => {
    res.setHeader('X-Content-Type-Options', 'nosniff');
    res.setHeader('Content-Security-Policy', "default-src 'self'; frame-ancestors 'none'");
    res.setHeader('Cache-Control', 'no-store');
    try {
      const url = new URL(req.url, 'http://localhost');
      if (url.pathname.startsWith('/api/')) {
        const out = await api(req, res, url);
        if (typeof out === 'string') return res.end(out);
        res.setHeader('Content-Type', 'application/json; charset=utf-8');
        return res.end(JSON.stringify(out));
      }
      const file = STATIC[url.pathname];
      if (!file) throw new HttpError(404, '없는 주소예요.');
      res.setHeader('Content-Type', `${file[1]}; charset=utf-8`);
      res.end(readFileSync(join(ROOT, 'public', file[0])));
    } catch (e) {
      if (!e.status) console.error(e);
      res.statusCode = e.status ?? 500;
      res.setHeader('Content-Type', 'application/json; charset=utf-8');
      res.end(JSON.stringify({ error: e.status ? e.message : '서버에 문제가 생겼어요.' }));
    }
  });
  server.on('close', () => db.close());
  return { server, setupCode, needsSetup };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const port = Number(process.env.PORT || 3000);
  const app = createApp({ dbFile: process.env.DB_FILE || join(ROOT, 'data', 'ledger.db') });
  app.server.listen(port, process.env.HOST, () => {
    console.log(`장부가 켜졌어요: http://localhost:${port}`);
    if (app.needsSetup()) console.log(`처음 한 번만 쓰는 설치 코드: ${app.setupCode}`);
  });
}
