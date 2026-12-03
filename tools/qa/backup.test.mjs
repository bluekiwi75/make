// 백업 도구 시험: 임시 폴더에서 서버 백업(backup-db.mjs)과 PC 검사(verify-backup.mjs)를 실행한다.
import test from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { DatabaseSync } from "node:sqlite";
import { mkdtempSync, writeFileSync, readdirSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const tools = fileURLToPath(new URL("../", import.meta.url));
const run = (script, ...args) => spawnSync(process.execPath, [join(tools, script), ...args], { encoding: "utf8" });

test("서버 백업은 DB·server.env·accounts.json 을 함께 남기고, PC 검사는 정상 사본만 통과시킨다", () => {
  const dir = mkdtempSync(join(tmpdir(), "md-backup-"));
  try {
    const data = join(dir, "data"), out = join(dir, "backup");
    const dbFile = join(dir, "data.sqlite3");
    spawnSync(process.execPath, ["-e", "require('fs').mkdirSync(process.argv[1])", data]);
    const db = new DatabaseSync(join(data, "marketdesk.sqlite3"));
    db.exec("CREATE TABLE market_state(owner_id TEXT PRIMARY KEY, revision INTEGER, payload TEXT)");
    db.prepare("INSERT INTO market_state VALUES (?,?,?)").run("k", 1, "{}");
    db.close();
    writeFileSync(join(data, "server.env"), "KEY=시험값\n");
    writeFileSync(join(data, "accounts.json"), JSON.stringify({ accounts: [] }));
    const made = run("backup-db.mjs", join(data, "marketdesk.sqlite3"), out, "14");
    assert.equal(made.status, 0, made.stderr);
    const names = readdirSync(out);
    const copy = names.find(n => /^marketdesk-\d{8}-\d{6}\.sqlite3$/.test(n));
    assert.ok(copy, names.join(","));
    assert.ok(names.some(n => /^server-\d{8}-\d{6}\.env$/.test(n)));
    assert.ok(names.some(n => /^accounts-\d{8}-\d{6}\.json$/.test(n)));

    const good = run("verify-backup.mjs", join(out, copy));
    assert.equal(good.status, 0, good.stderr);
    assert.ok(!readdirSync(out).some(n => n.endsWith("-shm") || n.endsWith("-wal")));
    const bytes = readFileSync(join(out, copy));
    writeFileSync(dbFile, bytes.subarray(0, Math.floor(bytes.length / 3)));
    assert.notEqual(run("verify-backup.mjs", dbFile).status, 0);
    writeFileSync(dbFile, "이건 DB가 아님");
    assert.notEqual(run("verify-backup.mjs", dbFile).status, 0);
  } finally { rmSync(dir, { recursive: true, force: true }); }
});
