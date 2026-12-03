# 디스(DS) 로컬 작업기 설치 (PLAN A17·A19 배포 부분, DECISIONS D14)

이 폴더는 **예시 파일**입니다. 저장소 안에서는 아무것도 설치되거나 켜지지 않습니다. 실제 설치는 사람이 아래 순서대로 합니다.

| 파일 | 하는 일 |
|---|---|
| `ds-worker.service` | 작업기(`tools/ds_worker.py`) 상시 실행. 전용 계정, 자동 재시작, 메모리 상한, 원본 읽기 전용, 쓰기는 결과 폴더만, 사설망 차단 |
| `ds-worker.env.example` | 환경 파일 예시 → `/etc/ds/worker.env`(root 600). 토큰은 설치할 때 직접 채움 |
| `ds-cleanup.service` / `ds-cleanup.timer` | 보관 정리(`tools/ds_cleanup.py --apply`) 하루 한 번. 네트워크 없음, 원본 폴더 안 보임 |
| `ds-notify.service` | **웹서버 장비용.** 알림 발송기(`tools/ds_notify.py`) 상시 실행. 대기열과 같은 계정·data 폴더(5절) |
| `ds-notify.env.example` | 발송기 환경 파일 예시 → `/etc/ds/notify.env`(root 600). 어댑터 기본 `log`(드라이런) |
| `nginx-ds.conf.example` | **웹서버 장비용.** 앞단 프록시: HTTPS 종료 → 127.0.0.1:8800, 편집기와 API 같은 출처, `/admin` 사내 IP만(6절) |

## 0. 정한 위치 (장비에 맞게 바꾸면 서비스 파일도 같이 고칠 것)

| 경로 | 소유·권한 | 내용 |
|---|---|---|
| `/opt/ds` | root:root 755 | 저장소 코드(`tools/…`). 작업기 계정은 읽기만 |
| `/opt/ds/venv` | root:root | 파이썬 가상환경(pypdf, psd-tools, pillow, playwright 등. 저장소 `requirements.txt`) |
| `/opt/ds/pw-browsers` | root:root | Chromium(`PLAYWRIGHT_BROWSERS_PATH`) |
| `/etc/ds/worker.env` | root:root 600 | 환경 파일(토큰 포함) |
| `/etc/ds/catalog.json` | root:ds-worker 640 | 카탈로그(상품 번호 → 원본 경로) |
| `/srv/ds/endprintfile` | ds-worker:ds-worker 700 | 결과 보관 + 표식 `.ds_endprintfile` |
| `/srv/ds/work` | ds-worker:ds-worker 700 | 작업 전용 폴더(`--work`). 작업마다 `dsw_…`, render_job 임시 파일도 그 안. 끝나면 비워짐 |
| `/opt/ds/icc/*.icc` | root:root 644 | 인쇄소 CMYK ICC(`DS_ICC`, **필수**) |
| `/srv/ds-originals` | 읽기 전용 마운트 | 원본 5만 개 |
| `/var/lib/ds-worker` | systemd가 만듦(StateDirectory) | 작업기 계정의 HOME(글꼴 캐시 등) |

## 1. 설치 순서 (우분투 24.04 LTS 전용 장비 기준)

1. **원본 디스크를 읽기 전용으로 마운트** (PLAN 6절 데이터 손실 1, B10). `/etc/fstab`에 `ro` 옵션:
   `UUID=… /srv/ds-originals ext4 ro,nosuid,nodev,noexec 0 2` (NAS면 `nfs ro,…` / `cifs ro,…`).
   확인: `sudo touch /srv/ds-originals/x` 가 "Read-only file system"으로 실패해야 함. **원본 백업이 따로 있는지 먼저 확인(C06).**
2. 프로그램: `sudo apt install python3-venv ghostscript poppler-utils fonts-nanum` (+ 인쇄소 ICC 파일).
3. 전용 계정(로그인 불가):
   `sudo useradd --system --home-dir /var/lib/ds-worker --shell /usr/sbin/nologin ds-worker`
4. 코드와 가상환경(모두 root 소유 — 작업기가 자기 코드를 바꿀 수 없게):
   ```bash
   sudo git clone <저장소> /opt/ds          # 또는 복사
   sudo python3 -m venv /opt/ds/venv
   sudo /opt/ds/venv/bin/pip install -r /opt/ds/requirements.txt
   sudo PLAYWRIGHT_BROWSERS_PATH=/opt/ds/pw-browsers /opt/ds/venv/bin/python -m playwright install chromium
   ```
5. 설정:
   ```bash
   sudo install -d -o root -g root -m 755 /etc/ds
   sudo install -o root -g root -m 600 /opt/ds/tools/deploy/ds-worker.env.example /etc/ds/worker.env
   sudoedit /etc/ds/worker.env               # DS_SERVER, DS_WORKER_TOKEN(웹서버와 같은 값), DS_LEASE_SEC(웹서버와 같은 값), DS_ICC(필수), DS_ICC_SHA256(필수: sha256sum 값)
   sudo install -d -o root -g root -m 755 /opt/ds/icc
   sudo install -o root -g root -m 644 인쇄소_CMYK.icc /opt/ds/icc/printer_CMYK.icc   # 경로는 DS_ICC와 같게
   sudo install -o root -g ds-worker -m 640 catalog.json /etc/ds/catalog.json
   ```
6. 결과 폴더와 표식:
   ```bash
   sudo install -d -o ds-worker -g ds-worker -m 700 /srv/ds /srv/ds/endprintfile /srv/ds/work
   sudo -u ds-worker /opt/ds/venv/bin/python -I /opt/ds/tools/ds_cleanup.py init --out /srv/ds/endprintfile
   ```
7. 시험 실행(서비스 등록 전, 한 번만 처리하고 끝):
   ```bash
   sudo systemd-run --pty --wait -p User=ds-worker -p EnvironmentFile=/etc/ds/worker.env -p Environment=HOME=/tmp \
     /opt/ds/venv/bin/python -I /opt/ds/tools/ds_worker.py --server https://웹서버주소 --catalog /etc/ds/catalog.json \
     --out /srv/ds/endprintfile --work /srv/ds/work --once
   ```
   **시작 점검**: `DS_ICC`가 없거나, 파일이 없거나, 작업기 계정이 읽을 수 없거나, CMYK 프로파일이 아니면 작업기는 작업을 하나도 가져오지 않고
   "DS_ICC …" 한 줄을 남기고 끝납니다(그대로 두면 모든 렌더가 실패해 회원 작업이 실패로 끝나므로). 시험용 `DS_ALLOW_NO_ICC=1`은 운영에서 쓰지 않습니다.
   **ICC 해시 고정(D29)**: `DS_ICC_SHA256`이 비어 있거나 파일 해시와 다르거나, `DS_ICC`가 Ghostscript 기본(시험용) 프로파일이면 역시 시작하지 않습니다.
   해시는 파일을 놓은 뒤 `sha256sum /opt/ds/icc/printer_CMYK.icc`로 구합니다. 개발·시험 장비에서만 `DS_ICC_DEV=1`로 이 검사를 풉니다.
   (토큰이 명령줄·셸 기록에 남지 않도록 환경 파일로 넘깁니다. `--server`에는 환경 파일의 `DS_SERVER`와 같은 주소를 적습니다.)
   (종료 코드 0 = 대기 작업 없음까지 처리, 1 = 서버에 닿지 못함.)
8. 서비스 파일 설치·문법 확인·켜기:
   ```bash
   sudo cp /opt/ds/tools/deploy/ds-worker.service /opt/ds/tools/deploy/ds-cleanup.{service,timer} /etc/systemd/system/
   sudo systemd-analyze verify /etc/systemd/system/ds-worker.service /etc/systemd/system/ds-cleanup.{service,timer}
   sudo systemd-analyze security ds-worker.service     # 노출 점수(저장소 예시 기준 3.8, 낮을수록 좋음)
   sudo systemctl daemon-reload
   sudo systemctl enable --now ds-worker.service
   sudo systemctl enable --now ds-cleanup.timer
   ```
9. 확인:
   - `journalctl -u ds-worker -f` 에 "작업기 시작: … 점유 제한 600s"가 보이고, 대기열 서버가 점유 연장을 모르면 "점유 연장을 지원하지 않습니다" 알림이 한 번 나온다.
   - 격리 확인(서비스와 같은 조건으로 명령 하나 실행):
     ```bash
     sudo systemd-run --pty --wait -p User=ds-worker -p ProtectSystem=strict -p ProtectHome=yes \
       -p ReadOnlyPaths=/srv/ds-originals -p ReadWritePaths=/srv/ds/endprintfile \
       -p "IPAddressDeny=localhost link-local 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16" /bin/sh -c \
       'touch /srv/ds-originals/x; touch /opt/ds/x; touch /srv/ds/endprintfile/ok && rm /srv/ds/endprintfile/ok; \
        ls /home; getent hosts 192.168.0.1; curl -m 3 http://192.168.0.1/ || echo 사설망-차단됨'
     ```
     앞의 두 `touch`는 실패, 결과 폴더 쓰기는 성공, `ls /home`은 비어 있어야 한다.
   - 정리 도구는 먼저 시험 실행으로 목록만 본다: `sudo -u ds-worker /opt/ds/venv/bin/python -I /opt/ds/tools/ds_cleanup.py --out /srv/ds/endprintfile`
10. 그림 바꾸기 발급(`DS_IMAGE_EDITS`)은 **웹서버 쪽 기본값(꺼짐)을 그대로 둡니다.** 작업기는 그림 편집 작업이 오면 처리할 수 있지만,
    A19 격리(이 문서의 서비스 설정을 실제 장비에서 확인한 것 포함)와 A21 결과를 진행자가 확인한 뒤에만 웹서버에서 켭니다(PLAN 6절 보안 2).

## 2. 운영

- **코드 갱신**: `sudo systemctl stop ds-worker` → `/opt/ds`에서 갱신 → `sudo -u ds-worker … pytest`는 하지 말고(쓰기 권한 없음) root로 시험 → `start`.
  작업기는 멈출 때 렌더 자식까지 끝내고(KillMode=control-group), 하던 작업은 대기열의 점유 제한 뒤 다시 나옵니다(시도 횟수는 결과 폴더의 `.ds_worker/attempts.json`에 이어짐).
- **토큰 교체**(PLAN 6절 보안 5): 웹서버에 새 토큰을 넣고 → `/etc/ds/worker.env` 고치고 → `sudo systemctl restart ds-worker`.
- **메모리 상한**: `MemoryMax`(20G)는 렌더의 `DS_RENDER_MAX_MEM_MB`(기본 16384)보다 커야 합니다. 램 32GB 장비 기준. 64GB면 둘 다 올리세요.
- **동시 처리**: 작업기 1개 = 한 번에 1건. D14의 "PSD 1 + AI 2"를 하려면 지금은 서비스를 여러 개(`ds-worker@1`, `@2` 같은 템플릿) 띄우는 방법뿐이고, 결과 폴더를 같이 써도 됩니다(작업 번호별 폴더). 시험하지 않았습니다.
- **정리 기간**: `/etc/ds/cleanup.env`에 `DS_KEEP_PDF_DAYS=30`, `DS_TRASH_HOURS=24`, `DS_KEEP_EDITS_DAYS=90`(바꿀 때만).
- 로그에는 회원 번호·작업 번호만 나옵니다(글자 내용·그림은 남기지 않음). 실패 사유의 로컬 경로는 `<경로>`로 지워 서버에 보냅니다.

## 3. 대안: 윈도우 PC + WSL2 (전용 장비 전의 임시·예비, D14)

전용 장비가 생기기 전까지 사람이 쓰는 윈도우 PC에서 돌리는 방법입니다. **이 환경에서 시험하지 못했습니다.**

1. WSL2에 Ubuntu 24.04 설치(`wsl --install -d Ubuntu-24.04`), 안에서 위 1절 2~7단계를 그대로.
2. systemd 켜기: WSL 안 `/etc/wsl.conf`에
   ```ini
   [boot]
   systemd=true
   ```
   → 윈도우에서 `wsl --shutdown` 후 다시 열면 1절 8단계가 그대로 동작합니다(WSL 0.67.6 이상 [관행·미확인]).
3. 원본: 윈도우 드라이브(`/mnt/d/…`)는 대용량 파일 읽기가 느립니다 `[관행·미확인]`. 가능하면 원본을 WSL 안 디스크(ext4)로 복사해 읽기 전용으로 두고,
   그대로 쓸 경우 `/etc/fstab`에 `D:\\원본 /srv/ds-originals drvfs ro,noexec 0 0` 처럼 **읽기 전용**으로 마운트합니다.
4. 상시 실행: WSL은 사용자가 로그인해 창을 열어야 뜹니다. 윈도우 작업 스케줄러에 "컴퓨터 시작 시, 로그인 여부와 상관없이" `wsl.exe -d Ubuntu-24.04 --exec /bin/true`를 등록하고,
   `%UserProfile%\.wslconfig`의 `[wsl2]`에 `vmIdleTimeout=-1`을 둡니다 `[미확인]`. 전원 옵션은 절전 안 함, 윈도우 업데이트 재시작은 사용 시간 밖으로.
5. 네트워크: WSL2 기본(NAT) 모드에서는 서비스 파일의 `IPAddressDeny`가 WSL 가상 네트워크 안에서만 적용됩니다. 윈도우 쪽 공유 폴더·프린터 등 사설망 접근 차단은
   윈도우 방화벽에서 따로 해야 합니다 `[미확인]`.
6. 한계: 재부팅·절전·업데이트로 끊기는 시간 동안 작업은 대기열에 쌓이고, 다시 켜지면 이어서 처리합니다(작업기는 서버·장비가 멈췄다 돌아와도 스스로 복구).
   회원이 몇 분 안에 결과를 기대하는 서비스 품질은 보장하지 못합니다.

## 4. 확인하지 못한 것 (이 저장소를 만든 환경의 한계)

- (웹서버 쪽) `nginx-ds.conf.example`은 이 환경에 nginx가 없어 `nginx -t`로 문법을 확인하지 못했습니다. `ds-notify.service`는 `systemd-analyze verify` 통과,
  `security --offline` 노출 점수 3.0(파이썬 경로를 이 환경 것으로 바꿔 확인).

- 실제 systemd 아래에서 서비스를 켜 본 적 없습니다(이 환경은 systemd가 PID 1이 아님). 확인한 것은 `systemd-analyze verify`(systemd 255) 문법 확인과
  `systemd-analyze security --offline` 점수(작업기 3.8, 정리 2.1)뿐입니다. 가상환경 경로(`/opt/ds/venv/bin/python`)가 없다는 경고만 나오고, 경로를 바꿔 넣으면 경고가 없습니다.
- `ProtectSystem=strict` + `PrivateTmp` + `NoNewPrivileges` 아래에서 Chromium(playwright)과 Ghostscript가 실제로 뜨는지, Chromium 샌드박스(사용자 이름공간)가 동작하는지.
  막히면 `DS_CHROMIUM_SANDBOX=off`로 우회할 수 있지만 그 경우 격리가 한 겹 줄어듭니다.
- `IPAddressDeny`/`IPAddressAllow`(cgroup BPF)가 해당 커널에서 실제로 적용되는지, DNS 설정과 맞는지.
- `MemoryMax` 초과 시 렌더만 죽고 작업기는 재시작되어 이어 가는지(작업기 자신도 같은 cgroup이라 함께 죽을 수 있음 — 그래도 `Restart=always`로 다시 뜨고 시도 횟수는 이어짐).
- WSL2 절의 모든 내용.

## 5. 웹서버: 알림 발송기 (`ds-notify.service`, A29)

대기열 서버(`ds_queue.py`)가 사건마다 편지함(`queue.sqlite`의 `outbox`)에 넣고, 발송기가 따로 돌며 보냅니다. **웹서버 장비에 설치합니다.**

- 계정·폴더: 대기열 서버와 같은 계정(예시 `ds-queue`)과 같은 `--data` 폴더(예시 `/srv/ds-queue/data`). SQLite 파일과 `-wal`·`-shm`을 함께 쓰므로 읽기·쓰기 둘 다 필요.
  (대기열 서버 자체의 서비스 파일은 이 폴더에 없습니다 — B06에서 같은 방식으로 만들 것.)
- 설치(진행자 확인 뒤):
  ```bash
  sudo install -o root -g root -m 600 /opt/ds/tools/deploy/ds-notify.env.example /etc/ds/notify.env
  sudoedit /etc/ds/notify.env                     # 처음에는 DS_NOTIFY_ADAPTER=log(드라이런) 그대로
  sudo cp /opt/ds/tools/deploy/ds-notify.service /etc/systemd/system/
  sudo systemd-analyze verify /etc/systemd/system/ds-notify.service
  sudo systemctl daemon-reload && sudo systemctl enable --now ds-notify.service
  sudo -u ds-queue /opt/ds/venv/bin/python -I /opt/ds/tools/ds_notify.py --data /srv/ds-queue/data --status
  ```
- 계속 도는 방식(30초마다)이라 타이머는 쓰지 않습니다. 발송기가 멈춰 있으면 `pending`이 쌓이기만 하고(사이트 안 알림은 그대로 보임), 다시 켜면 이어서 보냅니다.
- 네트워크: `log`만 쓰는 동안은 서비스 파일의 주석대로 `PrivateNetwork=yes`로 닫아도 됩니다. `smtp`·`webhook`으로 바꿀 때 메일 서버·위즈홈 주소로 나가는지 확인하세요
  (사설망은 막혀 있음 — 메일 릴레이를 사설망에 두면 그 주소를 `IPAddressAllow=`에 더할 것).
- 실제 메일 발송(계정 B04)·위즈홈 연동 방식(D21)은 아직 정해지지 않았습니다. **어댑터를 바꾸는 것은 진행자 확인 뒤에만.**

## 6. 웹서버: 앞단 프록시 (`nginx-ds.conf.example`, B06)

- HTTPS를 nginx에서 끝내고 대기열 서버(`--host 127.0.0.1 --port 8800`, 평문)로 넘깁니다. 8800은 방화벽에서도 바깥에 열지 않습니다.
- 편집기(`ds-editor/`) 정적 파일과 `/api/`·`/auth/`·`/d/`·`/admin`을 **같은 출처**로 제공합니다 → 편집기 `config.js`의 `apiBase: ''` 그대로, CORS 없음.
  세션 쿠키가 `Secure`이므로 반드시 https로만 제공합니다.
- `/admin`: nginx에서 사내 IP만 허용(그 밖은 404). 대기열의 `DS_ADMIN_KEY` 로그인(+ 선택 `DS_ADMIN_SUBS`)과 별개의 바깥 울타리입니다.
- 회원 IP: 대기열에 `DS_TRUST_PROXY=1`을 주고, nginx는 `X-Forwarded-For`를 `$remote_addr` **하나로 덮어씁니다.** 대기열은 마지막 값을 쓰므로 회원이 보낸
  가짜 `X-Forwarded-For`는 버려집니다(덧붙이는 `$proxy_add_x_forwarded_for`도 마지막 값은 같지만, 덮어쓰는 쪽이 단순합니다).
  nginx 앞에 CDN·부하 분산기가 또 있으면 `real_ip` 설정이 필요합니다(이 예시는 nginx가 회원과 바로 닿는다고 가정).
- 크기·시간: 회원 본문 25MB(그림 20MB + 여유), 작업기 결과 업로드 `/api/worker/` 510MB(`DS_MAX_PDF` 500MB) 흘려 올리기, `/d/` 다운로드는 nginx 디스크에 쌓지 않고 흘려 보냄.
- 로그: `/d/<서명값>`은 `/d/...`로 가려 적습니다(링크 자체가 비밀은 아니지만 남길 이유가 없음).
- 설치: `/etc/nginx/sites-available/ds`로 복사 → `server_name`·인증서·사내 IP 대역·편집기 경로 수정 → `sudo nginx -t` → `sudo systemctl reload nginx`.
