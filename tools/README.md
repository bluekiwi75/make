# 디스 변환 도구 (노트북에서 실행)

| 파일 | 역할 |
|---|---|
| `ai_to_ds.py` | PDF 호환 AI 1페이지를 배경·객체 그룹·텍스트 레이어 JSON으로 변환 |
| `ds_batch.py` | 수만 개의 AI·PSD를 일괄 변환 (점검 → 시험 → 전체 → 보고서) |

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
