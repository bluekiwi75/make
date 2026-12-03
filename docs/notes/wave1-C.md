# wave1-C: A13 대기열 큰 파일·잠금, A14 인증 계층 (구현 담당 Opus)

작성 2026-12-03. 바꾼 파일: `tools/ds_queue.py`, `docs/WIZHOME_TOKEN.md`(새로), `tools/tests/test_queue_lib.py`(도우미), `test_queue_flow.py`, `test_queue_auth.py`, `test_queue_stream.py`.
시험: `PYTHONDONTWRITEBYTECODE=1 python3 -m pytest tools/tests/test_queue_flow.py tools/tests/test_queue_auth.py tools/tests/test_queue_stream.py -q -s` → 92개 통과(약 17초, 3회 반복 모두 통과). conftest에 의존하지 않음(도우미는 경로로 불러옴).

## 완료한 것

### A13 (완료)
- 업로드: 1MB 이하 단위로 읽어 `files/<id>.*.part`에 쓰면서 SHA-256 계산 → 해시 확인 → fsync → `os.replace`로 원자적 이름 바꾸기 → DB 갱신. 끊기면 임시 파일 삭제, 작업은 `rendering` 유지. 서버 시작 때 남은 `.part` 정리.
- 다운로드: 1MB 단위 전송. **끝까지 보낸 경우에만** 횟수 +1. 진행 중 전송은 메모리의 `INFLIGHT`로 한도에 넣어 동시 요청으로 한도를 넘지 않게 함.
- 전역 잠금은 DB 접근 구간에서만(`q()`), SQLite WAL. 본문 수신·파일 전송 중에는 잠금 없음.
- 느린 연결: 소켓 시간 제한(`DS_IO_TIMEOUT`), 최소 전송 속도(`DS_MIN_RATE`, 시간 > 제한 + 받은 양/속도이면 끊음), 동시 연결 한도(`DS_MAX_CONN`, 넘으면 503).
- Content-Length: 숫자만(음수·`+5`·`1e3`·중복 → 400), 한도 초과 → 413(본문을 읽기 전에), `Transfer-Encoding` → 411, 업로드에 없으면 411.
- 메타는 `POST /api/worker/<id>/meta`로(업로드 앞·뒤 모두 가능), 옛 `X-Meta` 헤더도 받음.
- 만료 정리는 배경 스레드가 `DS_SWEEP_SEC`(기본 60초)마다. 그 사이에도 상태 응답·다운로드는 만료 시각으로 바로 판단.
- 측정값(이 환경, 300MB): 업로드 0.6초·다운로드 0.2초, 그동안 상태 조회 최대 0.003초, 서버 최대 메모리(VmHWM) 증가 2.5MB(한도 50MB). 느린 연결 3개(1바이트씩 업로드, 머리말 미완, 무전송) 동안 요청 묶음 최대 0.008초, 느린 업로드는 4.5초에 끊김(제한 3초 설정).

### A14 (완료, 단 파일 분리는 못 함 — 아래 "남은 것")
- `GET|POST /auth/handoff`: HS256 JWT 직접 검증(표준 라이브러리). 거부 시험 23종: 서명 틀림(다른 키·작업기 토큰·세션 키로 서명), `alg` none/None/HS512/RS256/없음, 만료, `aud` 틀림/없음, `iss` 틀림, `iat` 5분 넘게 미래, 수명 600초 초과, `sub` 없음/이메일 형식/숫자형, `tier` 목록 밖/없음, `jti` 없음, 같은 `jti` 재사용, 내용 바꿔치기, 형식 오류.
- 성공 → `ds_session`(HttpOnly; Secure; SameSite=Lax; 12시간, 서명된 상태 없는 쿠키) + `ds_csrf`(스크립트가 읽는 쿠키) + 302. `next`는 사이트 안 경로만(열린 이동 시험 6종).
- 로그에 토큰·쿠키·다운로드 링크·비밀값이 남지 않음(시험). `/d/…` 경로는 `/d/…`로만 기록.
- `X-User`는 `DS_DEV_AUTH=1`일 때만, 시작 문구에 "개발용 인증 켜짐" 경고. 기본 꺼짐 → `X-User`만 보낸 요청 401(시험).
- 상태를 바꾸는 회원 요청(POST/PUT/DELETE)은 `X-CSRF-Token` 헤더가 세션에서 계산한 값과 같아야 함, 아니면 403. 작업기 경로는 Bearer 그대로.
- 비밀값 4개 분리, 같은 값이거나 32자 미만이면 시작 거부(시험). `*_OLD`로 교체 기간 두 값 함께 받기(시험).
- 브라우저 다운로드: 헤더 없이 쿠키만으로 `GET /d/<링크>`(시험). 남의 쿠키로는 403, 쿠키 없으면 401.
- `docs/WIZHOME_TOKEN.md`: 토큰 항목, 가짜 예시, PHP 9줄·파이썬 8줄 발급 예시(파이썬 예시는 서버 검증 통과 확인), 교체·유출 절차.

### REVIEW Q 항목
Q1·Q2(인증·브라우저 다운로드), Q3(잠금·시간 제한), Q4(음수 길이), Q6(스트리밍, 끊긴 전송 횟수 불변), Q7(상품번호 형식, 모르는 키 거부, 이름 100자, 제어 문자, 선택적으로 공개 카탈로그 대조), Q10(잘못된 JSON → 400), Q11(HEAD 지원, 작업번호 `DS-YYYYMMDD-` + 48비트, 충돌 시 재시도). Q5는 회원 사칭이 막혀 회원당 진행 중 5건 제한이 유효해졌으나 **요청 속도 제한·DB 정리는 A15 몫으로 남김**.

## API 변경 (요청/응답)

| 무엇 | 전 | 후 |
|---|---|---|
| 회원 인증 | `X-User` 헤더 | `ds_session` 쿠키(로그인은 `/auth/handoff`). `X-User`는 `DS_DEV_AUTH=1`일 때만 |
| 회원 쓰기 요청 | 없음 | `X-CSRF-Token: <ds_csrf 쿠키 값 또는 /api/me의 csrf>` 필수 |
| 새 주소 | — | `GET|POST /auth/handoff`, `POST /auth/logout`, `GET /api/me`, `POST /api/worker/<id>/meta`, 모든 GET에 `HEAD` |
| 작업 번호 | `J20261203-1A2B3C4D` | `DS-20261203-1A2B3C4D5E6F` (옛 번호도 조회·다운로드 가능) |
| 접수 본문 | 모르는 키 허용 | PLAN 2.1의 키만(`spec_version, product_id, design_id, size{w_mm}, edits{texts,images}, print{bleed_mm,marks}, terms_version`). 그 밖은 400 |
| claim 응답 | `{id, product_id, edits, print}` | 같음 + 접수에 있었으면 `spec_version, design_id, size, terms_version` |
| 결과 업로드 | 본문 통째 + `X-Meta` | `Content-Length` 필수(없으면 411, chunked 불가), `X-Content-SHA256: <hex>` 권장, 응답 `{"status":"ready","sha256"}`. `X-Meta`도 당분간 받음 |
| 다운로드 | `X-User` 필요, 전송 전 횟수 차감 | 쿠키로 본인 확인, 끝까지 보낸 뒤 차감, `HEAD`는 횟수 불변, `Cache-Control: no-store`, `nosniff` |
| 오류 | 413/500에 내부 문구 | 400/401/403/404/409/411/413/429, 401·403에는 `code`(`login_required`, `csrf`, 토큰 사유) |

## 다른 파일에 필요한 변경 (다른 에이전트가 이어받을 것)

- **`tools/ds_worker.py`** (지금 코드도 그대로 동작함: bytes 본문이라 urllib이 Content-Length를 넣고, `X-Meta`를 아직 받음. 아래는 메모리·헤더 한도 때문에 권장)
  1. 업로드 전에 `POST {server}/api/worker/{id}/meta`, 헤더 `Authorization: Bearer …`, `Content-Type: application/json`, 본문 `{"sha256","trim_mm","warnings","preflight"}`(1MB 이하). 409면 점유가 풀린 것.
  2. 업로드는 파일에서 흘려 보내기: `open(pdf,'rb')`를 `data`로 넘기고 헤더에 `Content-Length: <os.path.getsize>`(파일 객체면 urllib이 넣지 않으므로 **직접**), `X-Content-SHA256: <파일을 1MB씩 읽어 계산한 hex>`, `Content-Type: application/pdf`. 해시는 `data = open().read()` 없이 계산.
  3. 응답 코드: 200 성공, 400 해시·PDF 형식 오류(다시 렌더), 409 점유 만료(포기), 411/413 요청 문제, 401 토큰.
  4. 작업기 토큰은 32자 이상이어야 서버가 시작됨(이전 16자). 교체 기간에는 서버가 `DS_WORKER_TOKEN_OLD`도 받음.
- **`tools/README.md`, `docs/TODO.md`** (진행자): 실행 예시의 `DS_SECRET` → `DS_WIZHOME_KEY`, `DS_SESSION_KEY`, `DS_LINK_KEY`(각 32자 이상, 서로 다르게). `X-User` 설명 삭제, `docs/WIZHOME_TOKEN.md` 연결, 아래 환경변수 표.
- **`tools/ds_config.py` / `tools/ds_spec.py`** (A03·A12 담당): PLAN은 설정을 `ds_config.py`로 통일하라고 하지만 파일 소유 규칙 때문에 `ds_queue.py`는 아직 환경변수를 직접 읽음. 입력 검증도 `ds_queue.valid_spec`(PLAN 2.1 기준 최소 검증)이 따로 있음. 두 모듈이 안정되면 `ds_queue.load_config`/`valid_spec`을 그쪽 호출로 바꾸면 됨(작업 번호 형식은 `ds_spec.new_issue_id`와 같음).

## 환경변수 (ds_queue.py)

| 이름 | 기본 | 설명 |
|---|---|---|
| `DS_WORKER_TOKEN`, `DS_WIZHOME_KEY`, `DS_SESSION_KEY`, `DS_LINK_KEY` | 없음(필수) | 각 32자 이상, 서로 달라야 함. `DS_SECRET`은 더 이상 쓰지 않음 |
| `*_OLD` (위 네 개 각각) | 없음 | 교체 기간에 옛 값도 받기 |
| `DS_DEV_AUTH` | 꺼짐 | `1`일 때만 `X-User`/`X-Tier` 헤더 인증 |
| `DS_TOKEN_ISS` | `wizhome` | 토큰 `iss` |
| `DS_TOKEN_MAX_LIFE` | 600 | 토큰 `exp - iat` 최대(초) |
| `DS_SESSION_TTL` | 43200 | 세션 쿠키 수명(초) |
| `DS_TTL_SEC`, `DS_MAX_DL`, `DS_LEASE_SEC`, `DS_MAX_ACTIVE` | 7일, 5, 600, 5 | 전과 같음 |
| `DS_MAX_PDF` | 500000000 | 업로드 한도(바이트) |
| `DS_MAX_JSON` | 65536 | 회원 JSON 본문 한도 |
| `DS_CATALOG_PUBLIC` | 없음 | 공개용 카탈로그 JSON 경로. 있으면 상품번호 존재·`editable.texts` 이름 확인 |
| `DS_IO_TIMEOUT` | 30 | 소켓 읽기·쓰기 시간 제한(초) |
| `DS_MIN_RATE` | 16384 | 최소 전송 속도(바이트/초). 시간 > 제한 + 양/속도 이면 끊음 |
| `DS_MAX_CONN` | 128 | 동시 연결 한도(넘으면 503) |
| `DS_SWEEP_SEC` | 60 | 만료 정리 주기 |

## 남은 것

- PLAN A14의 파일 분리(`tools/ds_auth.py`, `tools/ds_devtoken.py`, `test_auth.py`)는 소유 규칙상 못 함. 인증 코드는 `ds_queue.py` 안 "인증" 구획에 모았고, 시험용 발급기는 `ds_queue.py devtoken` 부명령으로 넣음. 옮기는 일은 기계적.
- 세션은 서명된 상태 없는 쿠키라 **개별 세션을 강제로 끊을 수 없음**(전체 무효화는 `DS_SESSION_KEY` 교체). 필요하면 DB 세션 표로 바꿈.
- 등급 확인(발급 직전 1시간 재확인, `tier_exp`), 요청 속도 제한, 회원 `none` 등급 차단은 A15. 지금은 로그인만 되면 접수 가능.
- 다운로드 확인 화면(GET은 화면, POST로 파일)은 A16. 지금은 `GET /d/<링크>`가 바로 파일을 줌(쿠키 필요하므로 미리보기 로봇은 401).
- Range(이어받기) 미지원.
- 머리말을 아주 느리게 보내는 연결은 스레드 하나와 연결 한도 한 자리를 시간 제한마다 연장하며 붙잡을 수 있음(다른 요청은 막지 않음). 실서비스에서는 앞단 프록시(Caddy/nginx, D22)의 머리말 시간 제한에 맡김.
- 300MB를 느린 회선으로 올리다 점유 시간(600초)을 넘기면 업로드 끝에 409. 점유 연장은 A17.
- "전송 완료" 판단은 서버가 마지막 바이트를 소켓에 넘긴 시점. 상대가 마지막 커널 버퍼분을 못 받고 끊어도 1회로 셀 수 있음.
- DB가 계속 커지는 문제(Q5 일부)와 오래된 작업 행 정리는 다루지 않음.

## 가정

- 앞단 HTTPS 프록시 뒤에서 127.0.0.1로 운영(D22). 그래서 쿠키는 항상 `Secure`. 프록시 없이 http로 열면 브라우저가 쿠키를 저장하지 않음(localhost 제외).
- 위즈홈 `iss` 값은 `wizhome`, 회원 번호는 영문·숫자·`_.-` 64자 이하라고 가정(잠정, B01에서 확인).
- 토큰 넘기기에서 `next`는 같은 디스 사이트 안 경로만 쓴다고 가정.
- 로그인 위조(공격자가 자기 토큰으로 피해자를 로그인시키기)는 `jti` 1회용과 짧은 수명으로만 줄였고 완전히 막지는 않음.
- 확인하지 못한 것: 실제 `ds_worker.py` 프로세스로 끝까지 돌린 시험(렌더 환경 필요). 같은 요청 모양(bytes 본문 + `X-Meta`)은 시험으로 확인함. PHP 예시는 실행해 보지 않음(파이썬 예시만 실행 확인).
