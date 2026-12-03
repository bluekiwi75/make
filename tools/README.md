# 디스 변환 도구 (노트북에서 실행)

| 파일 | 역할 |
|---|---|
| `ai_to_ds.py` | PDF 호환 AI 1페이지를 배경·객체 그룹·텍스트 레이어 JSON으로 변환 |
| `ds_batch.py` | 수만 개의 AI·PSD를 일괄 변환 (점검 → 시험 → 전체 → 보고서) |
| `render_job.py` | 인쇄 작업 1건 처리: 작업 명세 + 원본 → CMYK 인쇄 PDF → 자동 검사 → `endprintfile` 저장 |
| `ds_queue.py` | (웹서버 쪽 시제품) 작업 접수 대기열 + 기간·횟수 제한 다운로드 + 만료 시 파일 삭제 |
| `ds_worker.py` | (로컬 쪽) 대기열에서 작업을 가져와 `render_job.py`로 처리하고 결과 PDF를 올리는 작업기 |
| `build_samples.py` | 변환 결과를 편집기 샘플(`ds-editor/samples.js`)로 묶기 |

대상은 **AI와 PSD** 뿐입니다 (EPS, CDR, PDF는 제외). PSD가 100MB 이상이어도 원본 그대로 넣으면 레이어별로 웹용(긴 변 2000px)으로 자동 축소합니다.

```bash
pip install pdfplumber pypdf psd-tools      # + poppler(pdftoppm) 설치
python3 -I tools/ds_batch.py scan   원본폴더 --db ds.sqlite
python3 -I tools/ds_batch.py run    원본폴더 결과폴더 --db ds.sqlite --pilot 200
python3 -I tools/ds_batch.py run    원본폴더 결과폴더 --db ds.sqlite --workers 4 --psd-workers 2
python3 -I tools/ds_batch.py report 결과폴더 --db ds.sqlite
```

- 원본은 읽기만 합니다. 중단 후 같은 명령을 다시 실행하면 이어서 진행합니다.
- 결과: `결과폴더/layers/*.json`, `preview/*.png`, `assets/`(PSD 레이어 PNG), `report.html`, `failures.csv`
- 상태: ok(성공) / partial(그림 포함 등 일부만) / fail(사유 기록) / skip(PDF 호환 없는 옛 AI 등)
- 옵션: `--retry-failed`, `--ext ai|psd`, `--timeout`(파일당 초), `--max-px`(PSD 축소 크기, 기본 2000), `--psd-workers`(기본 2, 램이 적으면 1)
- PDF 호환 없이 저장된 옛 AI는 Ghostscript가 있을 때만 변환됩니다.

시험된 범위: AI(PDF 호환) 정상·손상, 235MB 합성 PSD(레이어 3개). 글자 레이어가 있는 실제 PSD는 시험 전입니다.

## 인쇄 작업 1건 (render_job.py)
```bash
sudo apt install ghostscript poppler-utils fonts-nanum fonts-noto-cjk
pip install pypdf pdfplumber reportlab psd-tools playwright numpy pillow && playwright install chromium
python3 -I tools/render_job.py tools/examples/job_ai.json --out endprintfile
```
- 결과: `endprintfile/연/월/작업번호/print.pdf`, `job.json`, `meta.json`(검사 결과, 파일 해시). 검사에 실패하면 `print_HOLD.pdf`로 보류하고 종료 코드 2.
- 자동 검사: 열림, 재단 크기, TrimBox/BleedBox, 글꼴 임베드, 이미지 색상·해상도, 벡터 RGB, 잉크 총량(TAC).
- AI: 바꾼 글자만 CMYK·TrueType으로 덮어쓰고 나머지는 원본 그대로. PSD: 원본 해상도 레이어를 Chromium으로 합성.
- 글꼴 대응은 `render_job.py`의 `FONT_MAP`에서 조정합니다. 서버에 설치된 글꼴만 사용할 수 있습니다.
- 미구현: PDF/X 규격, 인쇄소 ICC 적용 검증, 도련 영역 그림 확장, 재단선 표시, AI의 그림/도형 색 교체.

## 대기열 + 작업기 + 만료 다운로드 (시제품)
```bash
# 웹서버 쪽 (회원 접수·다운로드, 작업기 연결)
export DS_WORKER_TOKEN=긴-비밀값-16자이상 DS_SECRET=긴-서명키-16자이상 DS_TTL_SEC=604800 DS_MAX_DL=5
python3 -I tools/ds_queue.py --port 8800 --data ./queue_data

# 로컬 쪽 (밖으로만 통신, 포트 개방 없음)
export DS_WORKER_TOKEN=같은-비밀값
python3 -I tools/ds_worker.py --server https://웹서버 --catalog tools/examples/catalog.json --out endprintfile
```
- 회원이 보내는 작업에는 **파일 경로가 없고 상품 번호만** 있습니다. 작업기가 `catalog.json`으로 원본을 찾으므로 경로 조작이 막힙니다.
- 흐름: queued → rendering → ready → downloaded → expired (실패 failed, 검사 보류 hold). 작업기가 멈추면 점유 시간(기본 600초) 뒤 다시 대기로 돌아갑니다.
- 다운로드 링크는 서명된 만료 링크이고, 본인(X-User) 확인, 횟수 제한, 만료 시 파일 삭제를 합니다.
- **시제품입니다:** 로그인은 `X-User` 헤더로 대신했고 HTTPS가 없습니다. 실서비스는 위즈홈 로그인(JWT) 연동과 HTTPS 뒤에서 운영해야 합니다.
