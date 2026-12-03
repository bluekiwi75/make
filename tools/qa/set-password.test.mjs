import test from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, writeFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { applyPassword } from "../set-password.mjs";
import { createAuth } from "../../auth.mjs";

const pw = "시험용-긴-비밀번호-" + Math.random().toString(36).slice(2);

test("비밀번호 바꾸기: 해시만 바뀌고, 새 비밀번호로만 로그인된다", () => {
  const dir = mkdtempSync(join(tmpdir(), "md-pw-"));
  try {
    const old = applyPassword([{id: "adming", business: "2", name: "지비", salt: "x", hash: "y"}], "adming", "예전-비밀번호-12345");
    const next = applyPassword(old, "adming", pw);
    assert.equal(next.length, 1); assert.equal(next[0].business, "2"); assert.equal(next[0].name, "지비");
    assert.notEqual(next[0].hash, old[0].hash);
    assert.ok(!JSON.stringify(next).includes(pw));
    writeFileSync(join(dir, "accounts.json"), JSON.stringify({accounts: next}));
    const auth = createAuth(dir);
    assert.equal(auth.verify("adming", pw)?.business, "2");
    assert.equal(auth.verify("adming", "예전-비밀번호-12345"), null);
  } finally { rmSync(dir, {recursive: true, force: true}); }
});

test("짧은 비밀번호·없는 아이디·같은 사업자 두 번째 계정은 거부, 새 계정은 사업자와 함께", () => {
  assert.throws(() => applyPassword([], "adming", "short"), /10자/);
  assert.throws(() => applyPassword([], "adming", pw), /없는 아이디/);
  const made = applyPassword([], "adming", pw, {business: "2", name: "지비"});
  assert.equal(made[0].business, "2");
  assert.throws(() => applyPassword(made, "other", pw, {business: "2"}), /이미 계정/);
  assert.throws(() => applyPassword([], "a b", pw, {business: "2"}), /아이디/);
});
