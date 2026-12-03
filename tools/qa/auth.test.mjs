// 로그인·사업자 분리 시험: 임시 DB와 시험용 계정으로 서버를 띄워 확인합니다(운영 데이터·실제 비밀번호는 쓰지 않음).
import test from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { DatabaseSync } from "node:sqlite";
import { mkdtempSync, writeFileSync, readdirSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { hashPassword } from "../../auth.mjs";

const root = fileURLToPath(new URL("../../", import.meta.url));
const dir = mkdtempSync(join(tmpdir(), "md-auth-"));
const accounts = [["t-one", "1", "A"], ["t-two", "2", "B"]].map(([id, business, name]) => ({ id, business, name, ...hashPassword("pw-" + id) }));
writeFileSync(join(dir, "accounts.json"), JSON.stringify({ accounts }));
const port = 18000 + Math.floor(Math.random() * 1000);
const base = "http://127.0.0.1:" + port;
let server;

test.before(async () => {
  const db = new DatabaseSync(join(dir, "db.sqlite3"));
  for (const file of readdirSync(join(root, "drizzle")).filter(name => name.endsWith(".sql")).sort()) db.exec(readFileSync(join(root, "drizzle", file), "utf8"));
  db.close();
  server = spawn(process.execPath, ["server-node.mjs"], { cwd: root, env: { ...process.env, MARKETDESK_DB: join(dir, "db.sqlite3"), MARKETDESK_FILES: join(dir, "files"), MARKETDESK_PORT: String(port), MARKET_CONNECTION_KEY: "x".repeat(44) } });
  await new Promise((resolve, reject) => { server.stdout.on("data", d => String(d).includes("loopback") && resolve()); server.on("error", reject); setTimeout(() => reject(new Error("server start timeout")), 8000); });
});
test.after(() => server?.kill());

const post = (path, body, headers = {}) => fetch(base + path, { method: "POST", headers: { "Content-Type": "application/json", Origin: base, ...headers }, body: JSON.stringify(body) });
const login = async (id, password) => { const r = await post("/api/login", { id, password }); return { r, cookie: (r.headers.get("set-cookie") || "").split(";")[0] }; };

test("로그인 전에는 화면 대신 로그인 페이지, API는 401", async () => {
  const page = await fetch(base + "/");
  assert.equal(page.status, 200);
  assert.match(await page.text(), /마켓데스크 로그인|type="password"/);
  assert.equal((await fetch(base + "/api/state?business=1")).status, 401);
  assert.equal((await fetch(base + "/api/markets?business=1")).status, 401);
});

test("틀린 비밀번호는 401, 쿠키 없음", async () => {
  const { r, cookie } = await login("t-one", "wrong");
  assert.equal(r.status, 401);
  assert.equal(cookie, "");
});

test("맞는 계정은 자기 사업자만 접근", async () => {
  const { r, cookie } = await login("t-one", "pw-t-one");
  assert.equal(r.status, 200);
  assert.match(r.headers.get("set-cookie"), /HttpOnly/);
  assert.match(r.headers.get("set-cookie"), /SameSite=Strict/);
  const me = await (await fetch(base + "/api/me", { headers: { cookie } })).json();
  assert.equal(me.business, "1");
  assert.equal((await fetch(base + "/api/state?business=1", { headers: { cookie } })).status, 200);
  assert.equal((await fetch(base + "/api/state?business=2", { headers: { cookie } })).status, 403);
  assert.equal((await fetch(base + "/api/markets?business=2", { headers: { cookie } })).status, 403);
});

test("사업자 값이 없으면 계정의 사업자로 처리", async () => {
  const { cookie } = await login("t-two", "pw-t-two");
  const body = await (await fetch(base + "/api/state", { headers: { cookie } })).json();
  assert.ok(body.names["2"]);
  assert.equal((await fetch(base + "/api/state?business=1", { headers: { cookie } })).status, 403);
});

test("위조·변조한 쿠키는 거부", async () => {
  const { cookie } = await login("t-one", "pw-t-one");
  const forged = cookie.replace(/\.[^.]*$/, ".AAAA");
  assert.equal((await fetch(base + "/api/me", { headers: { cookie: forged } })).status, 401);
  assert.equal((await fetch(base + "/api/me", { headers: { cookie: "md_session=abc.def" } })).status, 401);
});

test("다른 출처에서의 로그인 요청은 거부", async () => {
  const r = await post("/api/login", { id: "t-one", password: "pw-t-one" }, { Origin: "https://evil.example" });
  assert.equal(r.status, 403);
});

test("로그아웃 뒤에는 쿠키가 지워짐", async () => {
  const { cookie } = await login("t-one", "pw-t-one");
  const out = await post("/api/logout", {}, { cookie });
  assert.match(out.headers.get("set-cookie"), /Max-Age=0/);
});

test("같은 아이디로 5번 틀리면 잠시 잠금(맞는 비밀번호도 거부)", async () => {
  for (let i = 0; i < 5; i++) assert.equal((await login("t-two", "bad" + i)).r.status, 401);
  const locked = await login("t-two", "pw-t-two");
  assert.equal(locked.r.status, 429);
});

// t-two 는 위 잠금 시험으로 잠겨 있으므로 t-one(사업자 1)으로 시험한다.
test("변경 확인(revOnly): 번호만 돌려주고, 저장하면 오르고, 남의 사업자·로그인 없음은 막힌다", async () => {
  const { cookie } = await login("t-one", "pw-t-one");
  const revOnly = async (business = "1", headers = { cookie }) => fetch(base + "/api/state?business=" + business + "&revOnly=1", { headers });
  const before = await (await revOnly()).json();
  assert.deepEqual(Object.keys(before), ["rev"]);
  const put = (rev) => fetch(base + "/api/state?business=1", { method: "PUT", headers: { "Content-Type": "application/json", Origin: base, cookie },
    body: JSON.stringify({ rev, data: { orders: [], products: [], businessName: "B" + rev } }) });
  assert.equal((await put(before.rev)).status, 200);
  const after = await (await revOnly()).json();
  assert.equal(after.rev, before.rev + 1);
  assert.equal((await put(before.rev)).status, 409);
  assert.equal((await (await revOnly()).json()).rev, after.rev);
  assert.equal((await revOnly("2")).status, 403);
  assert.equal((await revOnly("1", {})).status, 401);
});

test("로그인 전 큰 요청은 413, X-Forwarded-For 를 바꿔도 접속 주소 잠금은 피할 수 없다", async () => {
  const big = await fetch(base + "/api/state?business=1", { method: "PUT", headers: { "Content-Type": "application/json", Origin: base }, body: "x".repeat(10000) });
  assert.equal(big.status, 413);
  let last;
  for (let i = 0; i < 21; i++) last = await post("/api/login", { id: "nobody" + i, password: "bad" }, { "X-Forwarded-For": "10.0.0." + i });
  assert.equal(last.status, 429);
});
