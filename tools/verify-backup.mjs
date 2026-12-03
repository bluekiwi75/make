// 받아 온 마켓데스크 DB 백업이 정상인지 확인한다(읽기 전용). 정상이면 0, 아니면 1로 끝난다.
// 사용: node verify-backup.mjs <백업.sqlite3>
import { DatabaseSync } from "node:sqlite";
import { existsSync, unlinkSync } from "node:fs";

const file = process.argv[2];
if (!file) { console.error("사용: node verify-backup.mjs <백업.sqlite3>"); process.exit(2); }
try {
  const db = new DatabaseSync(file, { readOnly: true });
  const integrity = db.prepare("PRAGMA integrity_check").get().integrity_check;
  const rows = db.prepare("SELECT count(*) AS n FROM market_state").get().n;
  db.close();
  // 읽기만 했어도 WAL 형식 파일이면 -shm/-wal 이 생긴다. 백업 사본에는 필요 없으므로 지운다.
  for (const extra of [file + "-shm", file + "-wal"]) if (existsSync(extra)) unlinkSync(extra);
  if (integrity !== "ok") throw new Error("무결성 검사 실패: " + integrity);
  if (rows < 1) throw new Error("market_state 가 비어 있습니다.");
  console.log("정상 (무결성 ok, market_state " + rows + "행)");
} catch (error) {
  console.error("백업 이상: " + error.message);
  process.exit(1);
}
