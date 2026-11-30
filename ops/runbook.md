# 운영 절차 (MVP)

## 매일
- `psql "$DATABASE_URL" -At -f ops/consistency.sql` 를 하루 한 번 실행한다. **출력이 없으면 정상.** 한 줄이라도 나오면 그 수업·수강권을 확인하고 원장(`pass_ledger`)으로 바로잡는다.
- DB 백업: `pg_dump -Fc "$DATABASE_URL" -f backup-$(date +%F).dump` (매일, 최근 14일 보관, 서버 밖 저장소에도 한 부).

## 복구
```bash
createdb studiomate_restored
pg_restore -d studiomate_restored --no-owner backup-YYYY-MM-DD.dump
psql studiomate_restored -At -f ops/consistency.sql      # 문제 없는지 확인한 뒤 앱의 DATABASE_URL 교체
```
`ops/backup_drill.sh` 로 연습할 수 있다(임시 DB에서 백업→복구→점검까지 약 1초).

## 문제가 커졌을 때 기존 방식으로 되돌리기 (파일럿 기간)
1. 스튜디오에 알린다: 지금부터 전화·메신저로 예약을 받는다(파일럿 중에는 병행하고 있으므로 이미 가능).
2. 앱을 점검 상태로 둔다: 서버를 멈추거나 `OTP_MODE`를 비워 로그인을 막는다.
3. 현재 예약표를 내보낸다: 관리자 화면 "오늘 수업 현황 → 명단", 또는
   `select c.starts_at, c.name, m.name, m.phone, r.status from reservations r join classes c on c.id=r.class_id join members m on m.id=r.member_id where r.status in ('CONFIRMED','WAITLISTED') and c.starts_at > now() order by 1;`
4. 앱 사용 중 차감된 횟수는 `pass_balance` 에서 회원별로 확인해 스튜디오 장부에 옮긴다.
5. 원인을 고친 뒤 다시 열고, 회원에게 공지한다.

## 배포 전 필수 확인
- `NODE_ENV=production`, `SECRET`(길고 무작위) 설정, **`OTP_MODE=dev` 금지**, HTTPS 뒤에서 실행.
- 문자 인증 업체 연동 전에는 가입·로그인이 막혀 있다(의도된 동작).
