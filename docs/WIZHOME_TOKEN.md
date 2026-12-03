# 위즈홈 → 디스(DS) 로그인 토큰 규격

읽는 사람: 위즈홈 서버 개발자, 디스 운영자. 결정 배경은 `docs/DECISIONS.md` D16. 구현은 `tools/ds_queue.py`의 `/auth/handoff`.

## 1. 흐름

1. 회원이 위즈홈에서 "디스로 편집"을 누르면 **위즈홈 서버**가 아래 토큰을 만듭니다(브라우저 스크립트에서 만들면 안 됨: 서명키가 새어 나감).
2. 위즈홈 화면이 토큰을 디스로 넘깁니다. **POST 폼 자동 제출을 권장**합니다(주소 줄·접속 기록에 토큰이 남지 않음).
   `POST https://ds.<위즈홈도메인>/auth/handoff` , `Content-Type: application/x-www-form-urlencoded`, 필드 `token`, `next`(선택)
   GET(`/auth/handoff?token=…&next=…`)도 받지만 접속 기록에 남을 수 있어 예비용입니다.
3. 디스는 토큰을 검사한 뒤 세션 쿠키(`ds_session`: HttpOnly·Secure·SameSite=Lax, 12시간)와 위조 방지 쿠키(`ds_csrf`)를 주고 `next`로 302 이동합니다. `next`는 디스 안의 경로(`/`로 시작)만 허용하며, 아니면 `/`로 갑니다.
4. 실패하면 401과 `{"error": "...", "code": "<사유>"}`를 돌려줍니다. 사유: `format`, `alg`, `signature`, `iss`, `aud`, `claims`, `expired`, `iat_future`, `lifetime`, `sub`, `tier`, `jti`, `replay`(이미 쓴 토큰).

## 2. 토큰 (JWT, HS256)

머리: `{"alg":"HS256","typ":"JWT"}` — `alg`가 HS256이 아니면(`none`, HS512, RS256 등) 거부합니다.

| 항목 | 필수 | 값 |
|---|---|---|
| `iss` | 예 | `"wizhome"` (디스의 `DS_TOKEN_ISS`와 같아야 함) |
| `aud` | 예 | `"ds"` (또는 `"ds"`를 포함한 배열) |
| `sub` | 예 | 회원 번호 **문자열**. 영문·숫자·`_.-`만, 64자 이하. **이메일·이름·전화번호 금지** |
| `tier` | 예 | `none` / `standard` / `premium` / `gold` 중 하나 |
| `tier_exp` | 아니오 | 등급 만료 시각(유닉스 초). 없으면 `null` |
| `iat` | 예 | 만든 시각(유닉스 초). 디스 시계보다 5분 넘게 미래면 거부 |
| `exp` | 예 | 만료 시각. **`iat + 300`(5분) 권장**, `exp - iat`가 600초를 넘으면 거부 |
| `jti` | 예 | 한 번만 쓰는 무작위 값(16바이트 이상 권장, 128자 이하). 같은 값은 두 번 받지 않음 |
| `product_id` | 아니오 | 편집을 시작할 상품 번호 |

예시(가짜 값, 서명 생략):

```
머리   {"alg":"HS256","typ":"JWT"}
내용   {"iss":"wizhome","aud":"ds","sub":"104233","tier":"premium","tier_exp":1798761600,
        "iat":1796300000,"exp":1796300300,"jti":"9f1c2b7e0d4a4e51a8c3f6b2d7e9a011"}
토큰   eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJ3aXpob21lIiwi…(생략).<서명>
```

두 서버의 시계는 NTP로 맞춰 두어야 합니다(만료 판정에 여유를 두지 않음).

### PHP 발급 예시

```php
function b64u($s) { return rtrim(strtr(base64_encode($s), '+/', '-_'), '='); }
$key = getenv('DS_WIZHOME_KEY');                       // 코드·저장소에 쓰지 말 것
$now = time();
$h = b64u(json_encode(['alg' => 'HS256', 'typ' => 'JWT']));
$p = b64u(json_encode(['iss' => 'wizhome', 'aud' => 'ds', 'sub' => (string)$member_no, 'tier' => $tier,
    'tier_exp' => $tier_exp, 'iat' => $now, 'exp' => $now + 300, 'jti' => bin2hex(random_bytes(16))]));
$jwt = "$h.$p." . b64u(hash_hmac('sha256', "$h.$p", $key, true));
// 화면: <form method="post" action="https://ds.예시/auth/handoff"> 에 token=$jwt, next=/editor?p=상품번호 를 넣고 자동 제출
```

### 파이썬 발급 예시

```python
import base64, hashlib, hmac, json, os, secrets, time
b64u = lambda b: base64.urlsafe_b64encode(b).rstrip(b'=').decode()
def ds_token(member_no, tier, tier_exp=None):
    now, key = int(time.time()), os.environ['DS_WIZHOME_KEY'].encode()
    h = b64u(json.dumps({'alg': 'HS256', 'typ': 'JWT'}).encode())
    p = b64u(json.dumps({'iss': 'wizhome', 'aud': 'ds', 'sub': str(member_no), 'tier': tier, 'tier_exp': tier_exp,
                         'iat': now, 'exp': now + 300, 'jti': secrets.token_hex(16)}).encode())
    return h + '.' + p + '.' + b64u(hmac.new(key, (h + '.' + p).encode(), hashlib.sha256).digest())
```

시험 때는 위즈홈 없이 `DS_WIZHOME_KEY=… python3 -I tools/ds_queue.py devtoken --sub 1001 --tier premium`으로 같은 형식의 토큰을 만들 수 있습니다.

## 3. 비밀값 네 가지 (서로 다른 값, 각 32자 이상)

| 환경변수 | 쓰는 곳 | 아는 쪽 |
|---|---|---|
| `DS_WIZHOME_KEY` | 위 토큰 서명·검증 | 위즈홈 서버 + 디스 서버 |
| `DS_SESSION_KEY` | 디스 세션 쿠키·위조 방지 토큰 서명 | 디스 서버만 |
| `DS_LINK_KEY` | 다운로드 링크(`/d/…`) 서명 | 디스 서버만 |
| `DS_WORKER_TOKEN` | 로컬 작업기 → 대기열(`Authorization: Bearer`) | 디스 서버 + 로컬 작업기 |

두 값이 같거나 32자보다 짧으면 디스 서버가 시작을 거부합니다. 만드는 법: `python3 -c "import secrets; print(secrets.token_urlsafe(48))"`.
값은 서버의 환경변수(서비스 설정 파일, 권한 600)에만 두고 저장소·채팅·메일에 쓰지 않습니다.

## 4. 서명키 교체 절차

디스는 각 비밀값마다 `<이름>_OLD`를 하나 더 받습니다. `_OLD`가 있으면 **검증은 새 값과 옛 값 둘 다**, **새로 만드는 서명은 새 값으로만** 합니다. 환경변수는 시작할 때만 읽으므로 바꾼 뒤 디스 서버를 다시 시작합니다(진행 중인 업로드는 끊기고 작업기가 다시 시도합니다).

**`DS_WIZHOME_KEY` (정기 교체)**
1. 새 값을 만든다.
2. 디스: `DS_WIZHOME_KEY_OLD=<옛 값>`, `DS_WIZHOME_KEY=<새 값>`으로 바꾸고 재시작. (이때부터 둘 다 받음)
3. 위즈홈: 발급 코드의 키를 새 값으로 바꾼다.
4. 10분 뒤(토큰 최대 수명 600초) 디스에서 `DS_WIZHOME_KEY_OLD`를 지우고 재시작.

**`DS_SESSION_KEY`**: `_OLD`에 옛 값을 두고 12시간(세션 수명) 뒤 지웁니다.
**`DS_LINK_KEY`**: 링크는 상태 조회 때마다 새 키로 다시 만들어지므로 `_OLD`는 이미 보낸 링크를 살려 둘 기간(최대 다운로드 기간 7일)만 둡니다.
**`DS_WORKER_TOKEN`**: 서버에 `_OLD`=옛 값, 새 값을 넣고 재시작 → 작업기의 값을 새 값으로 바꾸고 재시작 → 서버의 `_OLD`를 지우고 재시작.

**새어 나갔을 때(긴급)**: `_OLD`를 두지 않고 곧바로 새 값만 넣어 재시작합니다. 영향: `DS_WIZHOME_KEY` — 넘기던 중인 토큰만 실패(회원이 다시 누르면 됨). `DS_SESSION_KEY` — 모든 회원이 로그아웃(위즈홈에서 다시 들어오면 됨). `DS_LINK_KEY` — 보낸 링크가 무효, 상태 화면에서 새 링크가 나옴. `DS_WORKER_TOKEN` — 작업기를 새 값으로 바꿀 때까지 작업이 멈춤. 새어 나간 기간의 서버 로그를 확인합니다(로그에는 토큰·쿠키·링크 값이 남지 않으므로 시각·경로·응답 코드로 봅니다).

## 5. 개발용 인증 (실서비스 금지)

`DS_DEV_AUTH=1`일 때만 `X-User: <회원번호>`(선택 `X-Tier`) 헤더를 로그인으로 믿습니다. 켜지면 시작할 때 "개발용 인증 켜짐" 경고가 찍힙니다. **기본은 꺼짐**이며, 꺼져 있으면 `X-User`는 무시되어 401이 납니다.

## 6. 등급 확인과 다시 확인 이동 (A15, D16·D17·D23)

- 인쇄용 PDF 발급(`POST /api/jobs`)은 `tier`가 `premium`·`gold`인 회원만 됩니다(설정 `DS_ISSUE_TIERS`). 그 밖의 등급은 403 `{"code":"tier_forbidden"}`. 편집·디자인 저장·그림 업로드는 로그인 회원 모두 됩니다.
- 디스는 **세션의 등급 정보가 1시간(`DS_TIER_FRESH_SEC`)보다 오래됐거나 `tier_exp`가 지났으면** 발급 요청에 401 `{"code":"tier_recheck","recheck_url":…}`을 줍니다. 편집기는 이때 회원을 `recheck_url`(디스 설정 `DS_RECHECK_URL`, 위즈홈 쪽 주소)로 보냅니다.
- **위즈홈이 할 일**: `recheck_url` 주소에서 로그인 상태를 확인하고, 1절과 같은 방법으로 **새 토큰**을 만들어 `/auth/handoff`로 넘깁니다(`next`에 돌아갈 디스 경로). 새 토큰을 받으면 세션의 등급 정보가 새로 시작합니다. 이 주소는 아직 위즈홈에 없으므로 만들어야 합니다(B01).
- `tier_exp`는 등급이 끝나는 시각(유닉스 초)을 넣어 주세요. 없으면(`null`) 디스는 "1시간 안에 확인한 등급"만 봅니다.
- 발급 한도(프리미엄 월 30·하루 10, 골드 월 100·하루 30, 잠정 D23)는 디스가 회원 번호(`sub`)별로 셉니다. 등급이 바뀌면 바뀐 등급의 한도가 같은 달 건수에 적용됩니다.

## 7. 알림 메일을 위즈홈과 나누는 방법 (A29, D21) — 둘 중 하나를 위즈홈이 제공

디스는 회원 이메일을 저장하지 않습니다. 알림은 "보낼 편지함"(`outbox` 표)에 회원 번호(`sub`)로만 쌓이고, 발송기 `tools/ds_notify.py`가 보낼 때 아래 둘 중 하나로 처리합니다. **어느 쪽을 쓸지 위즈홈 확인이 필요합니다(D21 확인 질문).** 정해지기 전 기본은 `log`(실제로 보내지 않고 파일에만 기록)입니다.

**가. 위즈홈이 대신 보냄 (권장, 개인정보가 디스로 넘어오지 않음)** — `DS_NOTIFY_ADAPTER=webhook`
- 디스가 `POST DS_NOTIFY_WEBHOOK_URL`(https), 본문 `{"id","kind","audience":"member"|"ops","sub","subject","text"}`(UTF-8 JSON).
- 머리말 `X-DS-Timestamp: <유닉스 초>`, `X-DS-Signature: sha256=<hex>` = HMAC-SHA256(`DS_NOTIFY_WEBHOOK_KEY`, `타임스탬프 + "." + 본문 바이트`), `Idempotency-Key: ds-outbox-<id>`(같은 알림을 다시 보낼 수 있으므로 위즈홈은 이 값으로 중복을 거를 것).
- 위즈홈 응답: 2xx = 보냄, 400·404·410·422 = 보낼 수 없음(다시 보내지 않음), 그 밖 = 1·5·15분 뒤 다시(3회 뒤 포기).
- 위즈홈은 서명과 타임스탬프(예: 5분 이내)를 확인한 뒤 `sub`의 메일 주소로 보내고, 회원이 수신 거부한 경우 보내지 않으면 됩니다.

**나. 디스가 직접 SMTP로 보냄** — `DS_NOTIFY_ADAPTER=smtp` + `DS_MEMBER_LOOKUP_URL`(https), `DS_MEMBER_LOOKUP_KEY`
- 보내는 순간에만 `GET DS_MEMBER_LOOKUP_URL?sub=<회원번호>`, `Authorization: Bearer <DS_MEMBER_LOOKUP_KEY>` → `{"email": "…"}`. 없거나 수신 거부면 404(또는 `email: null`).
- 디스는 받은 주소를 그 메일 한 통에만 쓰고 DB·로그에 남기지 않습니다(오류 기록에도 주소 대신 오류 종류만).
- SMTP 계정: `DS_SMTP_HOST`, `DS_SMTP_PORT`, `DS_SMTP_TLS`(starttls|ssl), `DS_SMTP_USER`, `DS_SMTP_PASSWORD`, `DS_SMTP_FROM`, 운영자 주소 `DS_OPS_EMAIL`. 모두 환경변수로만(B04).

두 키(`DS_NOTIFY_WEBHOOK_KEY`, `DS_MEMBER_LOOKUP_KEY`)는 32자 이상, 다른 비밀값과 다른 값으로 둡니다. 메일 내용은 발급 완료·만료 하루 전·실패·보류 안내뿐이며 광고 문구는 넣지 않습니다. 메일의 링크는 로그인이 필요한 다운로드 확인 화면(`/d/…`)입니다.

## 8. 회원 IP와 `DS_TRUST_PROXY` (속도 제한, wave7)

디스의 속도 제한(무작위 대입 방어 포함)은 "회원 IP"를 기준으로 셉니다. 디스가 회원 IP를 어디서 읽는지는 `DS_TRUST_PROXY` 하나로 정합니다.

| 배치 | `DS_TRUST_PROXY` | 회원 IP로 쓰는 값 |
|---|---|---|
| 대기열이 바깥에 직접 열려 있음(앞단 프록시 없음) | **0(기본)** — 반드시 0 | 접속 주소. `X-Forwarded-For`는 무시(회원이 마음대로 넣을 수 있으므로) |
| 앞단 nginx/Caddy **하나**가 있고, 대기열은 127.0.0.1에만 붙어 바깥에서 직접 닿지 않음 | **1** | `X-Forwarded-For`의 **마지막 값** |

**1로 켜도 되는 조건(모두 지킬 것)**
1. 대기열은 `--host 127.0.0.1`(기본)로만 듣고, 방화벽에서도 대기열 포트(8800 등)를 바깥에 열지 않는다. 바깥에서 직접 닿으면 회원이 `X-Forwarded-For`를 꾸며 IP 한도를 피할 수 있다.
2. 앞단 프록시가 `X-Forwarded-For`를 **자기가 본 상대 주소 하나로 덮어쓴다**(nginx `proxy_set_header X-Forwarded-For $remote_addr;`, `tools/deploy/nginx-ds.conf.example`). 덧붙이는 방식(`$proxy_add_x_forwarded_for`)도 마지막 값은 같지만 덮어쓰기를 권장.
3. 프록시가 둘 이상 겹쳐 있거나(CDN → nginx 등) 앞 프록시 주소를 믿을 수 없는 배치에서는 마지막 값이 회원 IP가 아니므로 이대로 쓰면 안 된다(이 경우 가장 바깥 프록시가 회원 IP를 한 값으로 넘기도록 맞춘 뒤 켤 것).

**프록시가 있는데 0으로 두면**: 모든 회원이 프록시 주소(127.0.0.1) 하나로 보여, IP별 한도(`DS_RATE_IP_PER_MIN` 분당 60 등)를 **회원 전체가 나눠 씁니다** — 사무실 하나가 아니라 사이트 전체가 막힙니다. 배포 때 반드시 확인하세요.

**같은 사무실(같은 공인 IP)의 회원 여럿**: 이것은 정상 상황이라 IP 한도를 나눠 씁니다. 그래서 회원에게 꼭 필요한 조회는 일반 IP 한도와 따로 셉니다.
- 다운로드 확인 화면·다운로드·화면의 재발급 단추(`/d/…`, 로그인 회원): 회원별 `DS_RATE_DOWNLOAD_PER_MIN`(30) + IP 상한 `DS_RATE_DOWNLOAD_IP_PER_MIN`(600). 비로그인은 일반 IP 한도.
- 틀린 다운로드 링크(서명 틀림·남의 작업 링크): IP별 `DS_RATE_DOWNLOAD_FAIL_IP_PER_MIN`(10), 회원별 `DS_RATE_DOWNLOAD_FAIL_PER_MIN`(5). 넘으면 그 IP(또는 회원)의 `/d/` 요청을 링크를 보기 전에 잠시 429. 서명·로그인·본인 확인·횟수 제한은 그대로.
- 작업 상태·미리보기 상태·미리보기 그림·내 작업 목록(로그인 회원): IP 상한 `DS_RATE_STATUS_IP_PER_MIN`(600) + 회원별 한도(`DS_RATE_STATUS_PER_MIN` 120, 목록 `DS_RATE_JOBS_LIST_PER_MIN` 30).
- 그 밖의 일반 요청은 **로그인 여부로 두 통**을 씁니다(D43, wave8):

  | 누가 | 통 | 설정(기본값 = 첫 공개 운영 값) |
  |---|---|---|
  | 비로그인(유효한 세션 없음: 로그인 넘겨받기, `/api/config`, 서명이 틀리거나 만료된 쿠키, 작업기 인증 실패 등) | IP별 `ip:` | `DS_RATE_IP_PER_MIN` **60** |
  | 로그인 회원의 일반 요청(`/api/me`, 미리보기 요청, 발급 접수, 저장, 템플릿 JSON, 알림 등) | IP별 회원용 상한 `ipm:` + 회원별 `m:` | `DS_RATE_IP_MEMBER_PER_MIN` **600**, `DS_RATE_MEMBER_PER_MIN` 60 |
  | 관리자 세션(`ds_admin`)만 있는 `/admin` 화면 | IP별 `admip:` | `DS_RATE_ADMIN_IP_PER_MIN` 120 (관리자 로그인 시도는 따로 `DS_ADMIN_LOGIN_PER_MIN` 5) |
  | 미리보기 요청(위에 더해) | IP별 `pvip:`, 회원별 `pv:` | `DS_RATE_PREVIEW_IP_PER_MIN` 30, `DS_RATE_PREVIEW_PER_MIN` 10 |

  로그인 회원의 요청은 비로그인 통을 줄이지 않고, 비로그인 요청은 회원용 통을 쓰지 않습니다. 넓은 통(600)은 서명된 세션 쿠키가 있어야 쓰므로 로그인 토큰·다운로드 링크·작업기 토큰 대입은 전부 비로그인 통(60) 또는 더 좁은 실패 통에 남습니다. 발급·미리보기·템플릿 등 종류별 회원 한도는 그대로입니다.
- 429가 나면 대기열의 요청 기록 한 줄 끝에 통 종류가 붙습니다(예: `"GET /api/me" 429 limit=ipm`). IP·회원 번호는 새로 남기지 않습니다. 운영에서 `limit=ipm`이 같은 날 되풀이되면 그 사무실의 인원을 보고 `DS_RATE_IP_MEMBER_PER_MIN`을 올리세요(D43 5번: 1,200까지 `[추측]`).
- 측정(가짜 렌더, 같은 IP, `--preview --editor-calls`): 회원 20명 접수 100%, 429는 미리보기 요청 6건(1.2%)뿐 / 회원 50명 접수 100%, 429는 미리보기 요청 64건뿐(`docs/notes/wave8-Q.md`).
- **이 표의 IP 한도는 모두 `DS_TRUST_PROXY`가 배포 구조에 맞을 때만 뜻이 있습니다.** nginx 뒤인데 0이면 600도 사이트 전체가 나눠 씁니다.
