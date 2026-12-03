# 디파 서버에 스튜디오메이트 시험 서버 올리기

디파 서버(61.111.38.122)의 SSH 키가 있는 PC의 세션(디파)에서 실행한다. 목표: 디파 운영 서비스에 영향 없이, 별도 계정으로 예약앱 시험 서버를 띄우고 외부에서 열리는 주소를 만든다.

## 앱 받기
GitHub `bluekiwi75/make`, 브랜치 `claude/exciting-dirac-8znbls`. PC에서 clone(또는 zip)한 뒤 `app/`, `design/schema.sql`, `ops/`를 서버로 scp. 의존성은 `pg` 하나(`npm ci --omit=dev`). 실행법은 `app/README.md`.

## 순서
1. **읽기만 먼저**: OS, `node -v`, `psql --version`과 PostgreSQL 서비스 유무, 사용 중 포트(`ss -ltnp`), nginx/apache 설정, ufw 상태, 디스크·메모리 여유. 결과를 사용자에게 보여 주고 진행.
2. Linux 사용자 `studiomate` 생성(sudo 권한 없음). 앱은 `/home/studiomate/app`.
3. Node: 시스템 Node가 22 이상이 아니면 시스템 것은 건드리지 않고 `/home/studiomate/node`에 Node 22 LTS 바이너리를 풀어 쓴다.
4. PostgreSQL: 이미 있으면 새 role `studiomate`(랜덤 비밀번호)와 DB `studiomate`만 만든다. 기존 DB·설정은 건드리지 않는다. `psql -v ON_ERROR_STOP=1 -f schema.sql`. PostgreSQL이 없으면 설치 전에 사용자에게 먼저 묻는다.
5. 환경변수 파일 `/home/studiomate/app.env`(권한 600, 소유 studiomate):
   ```
   DATABASE_URL=postgres://studiomate:<비밀번호>@127.0.0.1:5432/studiomate
   SECRET=<openssl rand -hex 32>
   AUTH_MODE=admin_code
   NODE_ENV=production
   PORT=3100
   STUDIO_TZ=Asia/Seoul
   TRUST_PROXY=1
   ```
   `TRUST_PROXY=1`은 nginx 뒤에서 실행할 때 필수다. 없으면 모든 로그인이 nginx IP 하나로 잡혀 로그인 제한(15분 10회 실패)을 회원 전체가 같이 쓴다.
   dev 모드는 운영에서 시작을 거부한다(정상).
6. 시드: `node src/seed.js "테스트점" "관리자" 010-0000-0001` → 관리자 인증번호(24시간, 1회용)가 출력된다. 테스트점에는 가짜 번호(010-0000-xxxx)만 쓴다. 실제 스튜디오는 시험 통과 후 따로 시드한다.
7. systemd 서비스 `/etc/systemd/system/studiomate.service`:
   ```
   [Service]
   User=studiomate
   WorkingDirectory=/home/studiomate/app
   EnvironmentFile=/home/studiomate/app.env
   ExecStart=/home/studiomate/node/bin/node src/index.js
   Restart=on-failure
   [Install]
   WantedBy=multi-user.target
   ```
8. 외부 접속: **실회원에게는 HTTPS 주소만 쓴다.** 주소는 회원에게 나간 뒤 바꾸지 않는다.
   - ① 기존 nginx에 **새 파일로** server 블록 추가 + certbot. 서브도메인이 없으면 `studiomate.61-111-38-122.sslip.io`로 시도하고 인증서 발급 결과를 보고한다. 기존 사이트 설정 파일은 수정하지 않는다.
   - nginx: `proxy_pass http://127.0.0.1:3100;` `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;` `proxy_set_header Host $host;`
   - ② HTTPS가 오늘 안 되면 ufw로 3100 포트만 열어 **시험 데이터 확인용으로만** 쓴다(실회원 코드 배포 금지).
   - 앱이 루트 경로(`/`, `/admin.html`, `/auth/...`)를 쓰므로 하위 경로(`/sm/`) 프록시는 안 된다.
9. 백업·점검 cron(studiomate 계정 crontab):
   ```
   30 3 * * * pg_dump -Fc "$DATABASE_URL" -f /home/studiomate/backups/backup-$(date +\%F).dump && find /home/studiomate/backups -name '*.dump' -mtime +14 -delete
   40 3 * * * (date; psql "$DATABASE_URL" -At -f /home/studiomate/ops/consistency.sql) >> /home/studiomate/check.log 2>&1
   ```
   crontab에서 `DATABASE_URL`을 쓰려면 crontab 맨 위에 같은 값을 적거나 `set -a; . /home/studiomate/app.env` 후 실행한다. 백업을 한 번 손으로 돌려 덤프 파일이 생기는지 확인하고, PC로 1부 복사한다.
10. 확인: `curl <주소>/auth/config`가 JSON을 돌려주고, `systemctl restart studiomate` 뒤에도 정상이면 끝.

## 파일럿 중 매일(사용자가 "스튜디오메이트 점검"이라고 하면)
`check.log` 마지막 점검 결과가 0줄인지, 오늘 덤프가 있는지, 서비스가 active인지 보고하고 최신 덤프를 PC로 scp한다. 점검에 한 줄이라도 나오면 그 출력을 그대로 보여 준다.

## 실제 스튜디오 시드(시험 통과 후)
`node src/seed.js "<스튜디오 이름>" "<관리자 이름>" <관리자 번호>` → 나온 인증번호를 관리자에게 전달(24시간 안에 사용).

## 하지 말 것
기존 서비스·DB·웹 설정 수정, SSH 설정·키 변경, 재부팅, 디파 데이터 접근.

## 끝나면 보고
- 접속 주소(HTTPS 여부), 관리자 번호 010-0000-0001, 관리자 인증번호(시험용)
- cron 설치와 첫 백업 파일 확인 결과
- 바꾼 것(계정, 서비스, 방화벽/nginx 파일)과 되돌리는 명령
- 막힌 단계와 이유

## 되돌리기
```
systemctl disable --now studiomate
rm /etc/systemd/system/studiomate.service
sudo -u postgres dropdb studiomate; sudo -u postgres dropuser studiomate
userdel -r studiomate
# 추가한 nginx 파일 삭제 후 nginx -t && systemctl reload nginx, 또는 ufw delete allow 3100/tcp
```
