# 디스 변환 도구

| 파일 | 역할 |
|---|---|
| `ai_to_ds.py` | PDF 호환 AI/PDF 1페이지를 배경·객체 그룹·텍스트 레이어 JSON으로 변환 |
| `ds_batch.py` | 수만 개 파일을 일괄 변환하는 로컬 프로그램 (점검 → 시험 → 전체 → 보고서) |

```bash
pip install pdfplumber pypdf psd-tools      # PSD가 없으면 psd-tools 생략 가능
# 필요 프로그램: poppler-utils(pdftoppm), ghostscript(gs)
python3 -I tools/ds_batch.py scan   /원본폴더 --db ds.sqlite
python3 -I tools/ds_batch.py run    /원본폴더 /결과폴더 --db ds.sqlite --pilot 200
python3 -I tools/ds_batch.py run    /원본폴더 /결과폴더 --db ds.sqlite --workers 4
python3 -I tools/ds_batch.py report /결과폴더 --db ds.sqlite
```

- 원본은 읽기만 합니다. 중단 후 같은 명령을 다시 실행하면 이어서 진행합니다.
- 결과: `결과폴더/layers/*.json`, `preview/*.png`, `assets/`(PSD 이미지 레이어), `report.html`, `failures.csv`
- 상태: ok(성공) / partial(래스터 포함 등 일부만) / fail(사유 기록) / skip(CDR)
- `--retry-failed`로 실패 건만 다시, `--ext ai,eps`로 형식 지정, `--timeout`으로 파일당 제한 시간 조정

시험된 범위: AI(PDF 호환)/PDF 정상, 손상 파일 실패 처리, CDR 건너뜀. EPS·PSD·복잡한 AI는 실제 파일 시험 전입니다.
