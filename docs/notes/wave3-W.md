# wave3-W: A21 회원 그림 → PSD 그림 교체 연결(작업기 쪽), 점유 연장 클라이언트, 배포 틀(A17·A19 문서) (구현 담당 Opus)

작성 2026-12-03. 진행자가 `docs/TODO.md`, `tools/README.md`에 합칠 내용입니다.

바꾼 파일: `tools/ds_worker.py`, `tools/tests/test_worker_lib.py`(가짜 대기열에 그림 주소·느린 업로드·lost 방식·claim 본문 기록, 스텁이 받은 그림 해시 기록),
`tools/tests/test_worker_flow.py`(+3, 1개 주석), `tools/tests/test_worker_queue.py`(옛 "점유 연장 없음" 시험 1개를 실제 연장 시험 2개로 교체),
새 `tools/tests/test_worker_assets.py`(36), 새 폴더 `tools/deploy/`(`ds-worker.service`, `ds-worker.env.example`, `ds-cleanup.service`, `ds-cleanup.timer`, `README.md`).
건드리지 않음: `render_job.py`, `ds_config.py`, `ds_spec.py`, `ds_queue.py` 등.

## 시험

```
PYTHONDONTWRITEBYTECODE=1 DS_CHROMIUM=/opt/pw-browsers/chromium-1243/chrome-linux64/chrome \
  python3 -m pytest tools/tests/test_worker_flow.py tools/tests/test_worker_queue.py tools/tests/test_cleanup_safety.py tools/tests/test_worker_assets.py -q
```
→ **86개 통과**(기존 46 → 47 + 새 39), 약 55초. `DS_CHROMIUM` 없이 돌리면 85 통과 + 1 건너뜀(실제 PSD 렌더, 이유 표시).
이 환경의 playwright 기본 Chromium 경로(headless_shell-1255)가 없어서, 실제 PSD 시험은 위처럼 `DS_CHROMIUM`을 줘야 돕니다.

## 완료한 것

### A21 작업기 쪽 (완료. render_job 쪽 남은 기준 2개는 아래 "다른 파일")
`Worker.fetch_asset()`:
1. `asset_id`가 `ds_spec.ASSET_ID_RE`가 아니면 요청도 하지 않음(경로 조작 번호 7종 시험: `../../etc/passwd`, `A…/../../x`, `%2F`, 소문자, `.png` 붙인 것 등. 명세 검증과 직접 호출 둘 다).
2. `GET /api/worker/assets/<id>`(작업기 토큰)를 **작업 임시 폴더(`dsw_…/inbox/`) 안**에 `O_EXCL|O_NOFOLLOW`, 권한 600으로 1MB씩 받음.
   `Content-Length`가 한도(`DS_IMAGE_MAX_BYTES`, ds_config)보다 크면 본문을 읽기 전에, 실제 받은 바이트가 넘으면 그 자리에서 중단.
3. `X-Content-SHA256` 없음·불일치 → 재시도 없는 실패. `Content-Type`이 png/jpeg가 아니거나, 머리 바이트가 PNG/JPEG가 아니거나, 둘이 다르면 실패.
   확장자는 머리 바이트로 정함(서버의 `Content-Disposition` 파일 이름은 쓰지 않음).
4. `ds_spec.resolve_asset(asset_id, inbox, 작업폴더)`로 `작업폴더/assets/<id>.png|jpg`에 두고 렌더 명세(`edits.images[].file`)에 연결. inbox 사본은 바로 지움.
5. **Pillow로만** 다시 확인: 머리 정보로 화소 수(`DS_IMAGE_MAX_PIXELS`)·긴 변(`DS_IMAGE_MAX_SIDE`, 10000)을 디코딩 전에 보고, 통과하면 끝까지 디코딩(잘린 파일 거부), 여러 장(APNG·MPO) 거부. pypdf는 쓰지 않음.
   10만×10만이라고 적힌 PNG는 별도 프로세스에서 최대 메모리 증가 50MB 미만으로 거부(시험).
6. 렌더가 끝나면(성공·실패·점유 잃음 모두) `dsw_…` 폴더째 지움(모든 시험에서 `wtmp`가 비어 있음을 확인).
- 실패 분류: 404/410·해시·형식·한도·깨짐·405/501 = 재시도 없는 실패("그림 편집 실패: …"), 연결 끊김·잘림·5xx·429·401/403 = 일시적 실패(1·5·15분 재시도).
  같은 작업에서 같은 그림은 한 번만 받음. 받는 중 점유를 잃으면 즉시 멈춤.
- 대기열의 `DS_IMAGE_EDITS` 기본 꺼짐은 그대로. 작업기는 그림 편집 작업이 오면 처리함.
- **실제 증명**: 실제 `ds_queue.py`(`DS_IMAGE_EDITS=1`) + 실제 `render_job.py` + Chromium + Ghostscript로, 빨간 `photo` 레이어(230,20,20)인 합성 PSD에
  회원이 올린 파란 PNG를 넣어 발급 → 결과 PDF를 CMYK로 래스터화해 그 영역이 **C225 M205 Y0 K0**(편집 없이 같은 PSD는 C7 M255 Y255), 배경은 흰색 그대로
  (`test_real_psd_image_swap_red_to_blue`). 실제 대기열 + 스텁으로 받은 그림 해시 = 서버 보관 인쇄용 사본 해시, 남의 그림은 접수 404·작업기 404도 확인.
- AI 상품에 그림 편집: 옛 카탈로그(`type: ai`)와 새 카탈로그(`editable.images: []`) 모두 그림을 받기 전에 "명세 오류"로 거부(시험).

### 점유 연장 클라이언트 (완료, 실제 대기열과 맞춰 시험)
- 계약 `POST /api/worker/heartbeat {"worker","jobs"}` → `{"ok":true,"lost":[…]}`. 시험 중 다른 담당이 대기열 쪽을 넣어서 **실제 서버로도 확인**함.
- 자동 감지: 404·405 = 서버가 모름 → 렌더 제한을 `점유 제한 − min(120, 점유/4)`로 줄임(기존 동작). 작업마다 첫 연장으로 다시 확인하므로 서버를 올리면 재시작 없이 풀림(시험).
  200인데 `ok:true`가 아니면 연장된 것으로 믿지 않고 지원 여부도 바꾸지 않음(→ 렌더 제한 축소 유지).
- `lost`에 내 작업이 있으면: 렌더 중이면 프로세스 그룹을 끝내고, 그림 받기 중이면 멈추고, **업로드 중이면 본문 전송을 그 자리에서 끊음**(`LeaseGuard`, 24MB를 천천히 받는 서버로 시험: 일부만 보내고 중단). 실패 보고도 업로드도 하지 않음.
- 새로: 연장 간격 = `min(DS_WORKER_HEARTBEAT_SEC, 점유 제한/3)`. 서버 응답의 `lease`가 있으면 그 값을 따름(설정 어긋남 방지, 로그에 알림).
- 새로: claim 본문 `{"worker": 이름, "features": ["reissue_req"]}`. 서버가 주는 `reissue_req`(재발급 요청 일련번호)로 재발급 시도 기록을 나눔 → 이전의 "점유 제한×3 지나면 새 요청" 시간 추정은 `reissue_req`가 없는 옛 서버에서만 씀.
- 작업기 이름은 서버 규칙(출력 가능한 ASCII 64자)에 맞춰 바꿈(한글 `DS_WORKER_NAME`은 `_`로).
- 실제 대기열 시험: 점유 2초·렌더 4초 → 렌더 중 다른 작업기 claim은 204, 렌더 1번으로 `ready`. 다른 이름이 연장하면 `lost`, 관리자가 실패 처리하면 작업기는 30초 렌더를 기다리지 않고 멈추고 결과를 만들지 않음.

### 배포 틀 (파일만, 설치·실행 안 함)
- `tools/deploy/ds-worker.service`: 전용 계정 `ds-worker`, `Restart=always`·`StartLimitIntervalSec=0`, `KillMode=control-group`, `MemoryMax=20G`(렌더 16GB 상한보다 크게),
  `EnvironmentFile=/etc/ds/worker.env`(root 600), `ProtectSystem=strict`, `ProtectHome`, `PrivateTmp`(작업 임시 폴더), `ReadOnlyPaths=/srv/ds-originals`, 쓰기는 `/srv/ds/endprintfile`만,
  `NoNewPrivileges`, 권한 모두 제거, `IPAddressDeny`로 사설망·자기 자신 차단(DNS 127.0.0.53만 허용). Chromium 때문에 `RestrictNamespaces`·`MemoryDenyWriteExecute`는 일부러 안 걺(파일에 이유).
- `ds-cleanup.service` + `.timer`: 하루 1회 04:17(±20분), 놓치면 켜진 뒤 실행, 네트워크 없음, 원본 폴더 안 보임.
- `ds-worker.env.example`: 토큰 칸은 비워 둠.
- `README.md`: 위치 표, 설치 순서 10단계(원본 읽기 전용 마운트 → 계정 → root 소유 코드·venv → 설정 → 표식 → 시험 실행 → 등록 → 격리 확인 명령 → `DS_IMAGE_EDITS`는 확인 뒤에만), 운영(갱신·토큰 교체·메모리), WSL2 대안, 확인하지 못한 것.
- 문법: `systemd-analyze verify`(systemd 255) → `/opt/ds/venv/bin/python` 없음 경고만(경로를 이 환경 것으로 바꾸면 경고 없음). `systemd-analyze security --offline` 노출 점수 작업기 3.8, 정리 2.1.

## 사용법·환경변수 변경

| 이름 | 기본 | 변경 |
|---|---|---|
| `DS_WORKER_ASSET_DIR` | 없음 | 이제 **개발용으로만**(주면 대기열 대신 로컬 폴더, 시작할 때 경고). 운영에서는 비워 둠 |
| `DS_IMAGE_MAX_SIDE` | 10000 | 새로(작업기). 웹서버와 같은 이름·값 |
| `DS_IMAGE_MAX_BYTES`, `DS_IMAGE_MAX_PIXELS` | 20MB, 5천만 | 작업기도 `ds_config`로 읽어 받은 그림에 다시 적용 |
| `DS_WORKER_HEARTBEAT_SEC` | 60 | 실제 간격은 점유 제한의 1/3을 넘지 않음 |
| `DS_LEASE_SEC` | 600 | 서버가 heartbeat 응답에 `lease`를 주면 그 값이 우선 |
| `DS_WORKER_NAME` | 호스트 이름 | ASCII가 아닌 글자는 `_` |

명령줄은 그대로. claim 요청에 JSON 본문이 생김(옛 대기열은 본문을 무시한다고 가정, 아래).

## 다른 파일에 필요한 변경 (제가 고치지 않음)

1. **`tools/render_job.py` `render_psd`(A21 남은 기준)**:
   - 교체 그림의 유효 해상도가 프리플라이트에 반영되지 않음. 지금은 회원 그림을 레이어 화소 크기로 `resize`한 뒤 PSD 해상도로 계산해,
     20×15px 그림을 200×150 칸에 넣어도 "유효 300ppi ok", 경고 없음(직접 확인). 교체 그림마다 `min(그림 가로/칸 가로(인치), 그림 세로/칸 세로)`로 유효 ppi를 구해 `psd_eff_ppi` 최소값·"유효 해상도" 항목에 넣어야 함. 칸보다 큰 그림을 레이어 화소로 줄이는 것도 해상도를 버림(레이어 화소 크기가 아니라 출력 크기 기준 화소로 넣어야 함).
   - CMYK JPEG를 `convert('RGBA')`로 바꿔 RGB를 거침. 최소한 `warn`("CMYK 그림을 RGB로 변환")을 남길 것(PLAN이 허용한 대안). 작업기는 받은 그대로(CMYK 유지) 넘김.
   - 그림 파일을 열 때 `Image.MAX_IMAGE_PIXELS`만 정하고 경고를 오류로 바꾸지 않음(`ds_spec.check_image_file`도 같음). 작업기가 이미 막지만 3중 방어라면 `warnings.simplefilter('error', DecompressionBombWarning)` 권장.
2. **`tools/ds_spec.py` `check_image_file`**: 위 경고 문제(시험 출력에 `DecompressionBombWarning`이 한 줄 보이는 원인). 긴 변 한도도 없음.
3. **`tools/ds_queue.py`**: 서버 쪽 일은 끝나 있음. 확인만: claim에 JSON 본문을 보내므로 아주 옛 대기열(본문을 읽지 않는 판)이 연결 재사용에서 문제를 일으키지 않는지 — 지금 판은 문제없음(시험).
4. `tools/ds_config.py`: `DS_IMAGE_MAX_SIDE`(웹서버 `SETTINGS`와 작업기 둘 다 씀)를 `DEFAULTS`로 옮기면 한곳에서 관리됨. `DS_WORKER_*`도 마찬가지(wave2-W에 적은 것과 같음).
5. `tools/README.md`, `docs/TODO.md`(진행자): 위 환경변수 표, `tools/deploy/README.md` 안내, A21 작업기 쪽·heartbeat 클라이언트 완료, REVIEW W7(자동 재시작) 해결.

## 남은 것

- A21: render_job 쪽 두 기준(위 1). `DS_IMAGE_EDITS`를 켜는 결정은 A19 실제 장비 확인 뒤(진행자).
- A17/A19 배포: 실제 systemd에서 켜 보는 확인(아래 "확인하지 못한 것"). 동시 처리(D14 "PSD 1 + AI 2")는 여전히 서비스 여러 개 방식뿐이고 시험 안 함.
- 렌더 하위 과정의 메모리·시간 상한, Chromium 네트워크 차단은 render_job 담당(이미 `DS_RENDER_MAX_MEM_MB` 등이 들어와 있음). 서비스 파일의 `MemoryMax`는 그 바깥 울타리.

## 가정

- 해시 불일치는 재시도하지 않음(PLAN "틀리면 실패 처리"). 전송 중 잘림(받은 길이 < `Content-Length`)은 일시적 실패로 재시도.
- 401/403(토큰 거절)은 설정 문제일 수 있어 일시적 실패로 봄(상한 뒤 실패 보고). claim도 같은 토큰이라 실제로는 거의 일어나지 않음.
- 결과 폴더 `/srv/ds/endprintfile`, 원본 `/srv/ds-originals`, 코드 `/opt/ds`, venv `/opt/ds/venv` 같은 경로와 렌더 장비 램 32GB(`MemoryMax=20G`)는 예시 값.
- 정리 시각 04:17은 렌더가 적은 시간이라는 추측.

## 걱정되는 것

- `IPAddressDeny`로 사설망을 막으면 공유기를 DNS로 쓰는 장비에서 이름 풀이가 안 될 수 있음(README에 적음). 대기열 서버를 사설망에 둔 시험 구성에서도 막힘.
- `MemoryMax`를 넘으면 작업기 자신도 같은 cgroup이라 함께 죽을 수 있음(재시작·시도 횟수 이어짐으로 복구되지만 확인 안 함).
- 대기열 heartbeat는 `worker IS NULL`이면 처음 연장한 작업기에게 점유를 줌. 이 작업기는 claim에 이름을 보내므로 문제없지만, 이름을 보내지 않는 다른 작업기가 섞이면 남의 작업을 연장할 수 있음(서버 담당 확인).

## 확인하지 못한 것

- 실제 systemd(이 환경은 PID 1이 systemd가 아님) 아래에서 서비스 실행, 그 격리 아래 Chromium 샌드박스·Ghostscript 동작, `IPAddressDeny` 적용. WSL2 절 전체.
- 실제 회원 사진(큰 JPEG, ICC 프로파일 있는 것)으로 PSD 교체 화질.
- 작업기의 그림 디코딩 최대 메모리(5천만 화소 RGBA ≈ 200MB)는 계산만 함.
