// 마켓데스크 SQLite 일일 백업. 운영 서버에서 mydesk 계정으로 실행한다.
// 사용: node backup-db.mjs [DB경로] [백업폴더] [보관일수]
import { DatabaseSync, backup } from "node:sqlite";
import { copyFileSync, chmodSync, mkdirSync, readdirSync, statSync, unlinkSync, existsSync } from "node:fs";
import { join, dirname } from "node:path";

const source = process.argv[2] || "/srv/MYPRO/mydesk/data/marketdesk.sqlite3";
const folder = process.argv[3] || "/srv/MYPRO/mydesk/backup";
const keepDays = Number(process.argv[4] || 14);
const now = new Date(Date.now() + 9 * 3600000); // 한국시간
const stamp = now.toISOString().replace(/[-:]/g, "").replace(/\..*/, "").replace("T", "-");

mkdirSync(folder, { recursive: true, mode: 0o700 });
const target = join(folder, "marketdesk-" + stamp + ".sqlite3");
const db = new DatabaseSync(source, { readOnly: true });
await backup(db, target);
db.close();
chmodSync(target, 0o600);

const check = new DatabaseSync(target, { readOnly: true });
const integrity = check.prepare("PRAGMA integrity_check").get().integrity_check;
const rows = check.prepare("SELECT count(*) AS n FROM market_state").get().n;
check.close();
for (const extra of [target + "-shm", target + "-wal"]) if (existsSync(extra)) unlinkSync(extra);
if (integrity !== "ok") { unlinkSync(target); throw new Error("백업 검증 실패: " + integrity); }

const env = join(dirname(source), "server.env");
if (existsSync(env)) { const envTarget = join(folder, "server-" + stamp + ".env"); copyFileSync(env, envTarget); chmodSync(envTarget, 0o600); }
const accounts = join(dirname(source), "accounts.json");
if (existsSync(accounts)) { const accTarget = join(folder, "accounts-" + stamp + ".json"); copyFileSync(accounts, accTarget); chmodSync(accTarget, 0o600); }

const limit = Date.now() - keepDays * 86400000;
for (const name of readdirSync(folder)) {
  if (!/^(marketdesk-.*\.sqlite3|server-.*\.env|accounts-.*\.json)$/.test(name)) continue;
  const path = join(folder, name);
  if (statSync(path).mtimeMs < limit) unlinkSync(path);
}
console.log("백업 완료 " + target + " (무결성 " + integrity + ", market_state " + rows + "행)");
