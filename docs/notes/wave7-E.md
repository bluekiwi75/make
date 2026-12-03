# wave7-E: 편집기 화면 = 인쇄 맞추기 (A31 PSD 글자 크기, A23 글꼴 대응표 화면 쪽, D27 크기 한도, 늦은 웹 글꼴) (구현 담당 Opus)

작성 2026-12-03. 진행자가 `docs/TODO.md`, `tools/README.md`에 합칠 내용입니다.

바꾼 파일: `ds-editor/app.js`, `ds-editor/config.js`, `ds-editor/fonts.json`, 시험 `tools/tests/test_editor_stub.py`(LIMITS),
`test_editor_wave5.py`·`test_editor_real.py`(샘플 PSD 칸 'dream'에 넣는 글자를 칸에 드는 5자 이하로: LEGACY→OLDER, TEXT ONLY→TEXT, DREAMY→DRAMA —
새 규칙에서는 렌더처럼 칸 폭과 비교하므로 대체 글꼴(나눔고딕) 6자 이상은 넘침이 되어 미리보기가 막혔음), 새 `tools/tests/test_editor_wave7.py`(6개). `tools/*.py`, `samples.js`, 다른 시험 파일은 고치지 않았습니다.

## 1. PSD 글자 크기 (A31 xfail 원인) — 완료
- 전: `buildLayer`가 PSD 글자를 처음 열 때 원본 글자 칸 폭에 맞춰 `Math.min(1.25, …)`로 **키움** → 화면 글자 24~28% 큼.
  편집 칸 맞춤(`fitText`)도 "원래 글자의 화면 폭"과 비교해 렌더(칸 폭과 비교)와 기준이 달랐음.
- 지금(템플릿 모드 = 인쇄용): 렌더 `FIT_JS`와 같은 규칙.
  - 글자 크기는 원본 `size` 그대로, 비교 대상은 렌더와 같은 칸 폭 `target = (w − |sin|·size) / max(0.5, cos)`.
  - 새 글자(또는 원래 글자)가 칸보다 넓을 때만 줄임, 최소 `FIT_MIN` 0.6(= `text_min_scale_pct` 60). 키우지 않음.
  - 넘침 = 줄인 뒤에도 칸의 102% 초과(렌더 `offsetWidth > t*1.02`).
  - 왼쪽·오른쪽 정렬 고정점 = 레이어 사각형의 끝(렌더 `left:l.left`/`l.left+l.width`). 전에는 원래 글자의 화면 폭 기준.
  - 줄바꿈 없음(렌더 `white-space:pre`): 고정(편집 칸이 아닌) 글자도 Textbox 폭 = 실제 글자 폭(`fitStatic`).
- 자유 모드 샘플(인쇄와 무관)은 예전대로(최대 125% 맞춤) 둠 — 샘플 모양 유지.
- 결과: `test_consistency_screen_print.py` PSD 2사례 **XPASS**(잉크차 1.02→0.08mm, 4.95→0.08mm, 높이 비 1.24→0.99, 1.28→1.016, 윤곽 F1 0.74→1.0, 0.62→0.98).
  → **그 시험 파일의 `PSD_KNOWN` 표시를 지워도 됨**(소유 밖이라 고치지 않음).

## 2. 글꼴 대응표 화면 쪽(`fonts.json`) — 완료(방침은 잠정)
- 사실: 구글 글꼴에는 **나눔바른고딕이 없음**(나눔 계열은 Nanum Gothic, Nanum Myeongjo, Nanum Gothic Coding, Nanum Pen Script, Nanum Brush Script).
  그래서 화면은 지금처럼 `family: "Nanum Gothic"`으로 보이게 두고, **선택 항목 `width_adjust`**(v2 형식에 추가)로 폭을 맞춤.
  - `width_adjust`: 0.8~1.25 숫자, 없으면 1. 템플릿 모드에서만 가로 배율(scaleX)로 곱함(AI: 맞춤 배율 × 보정, PSD: 보정, 칸 비교 폭에도 반영).
    범위 밖·숫자 아님은 무시(1). 렌더(`ds_config._check_font_table`)는 항목의 다른 키를 그대로 두므로 충돌 없음(확인: `load_font_table` 통과).
  - 나눔바른고딕 = **0.94**(fonts-nanum TTF로 잰 폭 비: 한글 문장 0.935~0.949, '한잔 ABC 123' 0.941, 숫자·라틴 0.96 — 한글 기준으로 잡음).
    결과: A23 폭 차이 5.71% → **0.64%**(기준 2%). 글자 모양(획)은 여전히 나눔고딕이라 다름 → 템플릿에 "화면은 비슷한 글꼴, 인쇄는 원래 글꼴" 안내(`screenfont`).
  - 되돌리기/바꾸기: 진짜 나눔바른고딕을 자체 호스팅하면(`config.js fontCss`) 이 항목의 `family`를 그 이름으로 바꾸고 `width_adjust`를 지움.
- 노토 산스(서버 TTF 없음, `server.regular/bold: null`): 렌더의 AI 경로(reportlab)는 TTF가 있어야 그 글꼴로 인쇄 → 대체 글꼴(나눔고딕).
  편집기도 같은 규칙: 템플릿 모드의 **AI 글자**는 그 굵기의 TTF가 대응표에 없으면 대체 글꼴로 그리고 "대체 글꼴로 표시·인쇄" 안내(`subst`),
  발급 창의 대체 글꼴 줄도 같은 판정. **PSD 글자**는 렌더가 `server.family`가 서버에 설치되어 있으면 그 글꼴로 그리므로 Noto Sans KR 그대로.
  `mapFont(name, printOnly)`(2인자, 시험·`ds_config.map_font`와 같은 결과)는 바꾸지 않았고, 3번째 인자 `ai`로만 TTF 조건을 봄.
- 방침 설명은 `fonts.json`의 `_note_screen`(렌더·편집기 모두 읽지 않는 설명 키).

## 3. 크기 한도 — 완료
- `config.js`·`app.js` 기본 `sizeMaxLongMm` 10000 → **5000**(서버 `/api/me`·`/api/config` limits가 오면 그 값). `test_editor_stub.LIMITS['size_max_long_mm']` 5000.

## 4. 늦게 도착한 웹 글꼴 — 완료
- 원인: `loadingdone` 때 `refreshTextLayout`이 `initDimensions`만 불러 Fabric 글자 폭 캐시(`fabric.cache.charWidthsCache`, 글꼴 이름별)에
  대신 쓰인 글꼴의 폭이 남음 → 맞춤 폭이 틀려 Textbox가 줄을 바꿈. 또 글꼴 CSS onload 때 기본 글꼴만 불러옴.
- 지금: `refreshTextLayout`이 `fabric.cache.clearFontCache()` → 모든 글자 `initDimensions` → 템플릿 고정 글자 `fitStatic`(PSD 크기·한 줄 폭) → `refitAll`.
  CSS onload 때 캔버스에 쓰인 모든 글꼴을 불러온 뒤 다시 계산(`reloadCanvasFonts`).
- 시험: 처음부터 글꼴이 있는 화면을 기준으로, 연 뒤 `FontFace`를 늦게 넣은 화면(폭이 기준과 다름을 먼저 확인)이 다시 계산 후 폭 1px·크기 0.01 안, 한 줄.
  `fontCss` 요청을 붙잡았다가 늦게 내주는 경우도 시험.

## 시험
- `test_editor_wave7.py` 6개: PSD 키우지 않음·줄임·넘침, width_adjust·노토 AI/PSD 규칙·안내, 범위 밖 width_adjust 무시, 늦은 FontFace, 늦은 CSS, 한도 기본값.
- 늦은 글꼴 시험 2개는 캐시 비우기 줄을 빼면 실패함을 확인(폭 13.9px 차이).

## 실행 기록
- `DS_CHROMIUM=/opt/pw-browsers/chromium python3 -m pytest tools/tests/test_editor_*.py tools/tests/test_consistency_screen_print.py -rfxX`
  → **72 통과, 2 XPASS(PSD), 실패 0**(5분 56초). 편집기 시험 65개(기존 59 + 새 6), 일치 시험 7 통과 + PSD 2 XPASS.
- `test_render_fonts.py`, `test_config_profile.py`, `test_render_wave6.py`: 70 통과 1 건너뜀. `ds_config.py --check-fonts`: 문제 0개.

## 다른 파일에 필요한 변경 (제가 고치지 않음)
1. `tools/tests/test_consistency_screen_print.py`: `PSD_KNOWN` 표시 제거(지금 XPASS). `WIDTH_KNOWN`의 나눔바른고딕도 이제 0.64%로 통과하므로 지워도 됨
   (지금은 2% 넘을 때만 xfail이라 그대로 통과).
2. `tools/ds_batch.py mark_font_substituted`(카탈로그 변환): AI 글자는 TTF 없는 항목(노토 산스)도 "대체"로 표시해야 편집기·렌더와 같음
   (지금은 `map_font(…, True)`만 봐서 false). 편집기는 스스로 다시 판정하므로 급하지 않음.
3. `ds_config.map_font`에 AI 경로용 TTF 조건 선택 인자를 두면 편집기 `mapFont(…, …, ai)`와 같은 기준 시험을 만들 수 있음.
4. `tools/README.md`/`docs/TODO.md`(진행자): fonts.json `width_adjust` 선택 항목, A31 PSD 완료, 편집기 한도 5000.

## 가정
- 나눔바른고딕 화면 보정 0.94는 fonts-nanum 판 기준(구글 Nanum Gothic 판과 fonts-nanum 판이 같다는 wave6-R 가정 위). 라틴·숫자가 많은 글자는 약 2% 좁게 보임.
- 렌더 서버에 `Noto Sans CJK KR`이 설치되어 있다고 봄(PSD 글자가 노토로 인쇄). 없으면 렌더는 대체하고 편집기는 노토로 보임(서버 설치 확인 필요).
- 자유 모드 샘플은 인쇄 대상이 아니라 예전 맞춤(최대 125%) 유지.

## 확인하지 못한 것
- 실제 구글 웹 글꼴(외부 차단)로 본 화면. 실제 운영에서 늦은 글꼴로 줄바꿈이 났는지(재현은 가짜 지연으로만).
