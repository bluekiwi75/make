# 디스(DS)

위즈홈(디자인파일) 회원이 템플릿을 웹에서 편집하고, 로컬 서버가 원본 AI·PSD에 편집을 적용해 인쇄용 CMYK PDF를 만들어 기간 한정으로 전달하는 시스템입니다. 영문 약칭 DS.

## 어디부터 읽나
1. `docs/STATUS.md` — 지금 어디까지 됐고 무엇이 막혀 있는지 (한 장 요약)
2. `docs/QUESTIONS.md` — **사용자가 한 번에 답할 질문과 직접 할 일** (오픈 전 필수 19개)
3. `docs/DECISIONS.md` — 결정(D01~D42)과 이유, 되돌리는 방법
4. `docs/PLAN.md` — 구현 백로그(A01~A51, B, C)와 완료 기준
5. `docs/REVIEW.md` — 전체 점검(빠른 오픈 기준, 위험, 대안)
6. `docs/notes/` — 웨이브별 구현 메모(API 표, 환경변수, 가정)
7. `tools/README.md`, `tools/deploy/README.md` — 도구 사용법과 배포 틀

## 구성
- `ds-editor/` — Fabric.js 웹 편집기(자유 모드, 템플릿 모드, 미리보기, 발급 화면)
- `tools/ds_queue.py` — 웹 쪽 서버(인증, 접수, 미리보기, 다운로드, 관리자), `tools/ds_notify.py` 발송기
- `tools/ds_worker.py` — 로컬 작업기(밖으로만 통신), `tools/render_job.py` — 인쇄 렌더·검사
- `tools/ds_batch.py`, `ai_to_ds.py`, `make_catalog.py`, `ds_editable.py` — 원본 조사·변환·카탈로그·편집 칸 승인
- `tools/tests/` — 시험 (`python3 -m pytest`, 부하 시험은 `-m slow`)

## 주의
- 원본·인쇄 결과가 인쇄소에서 맞는지는 **아직 확인하지 않았습니다.** 실제 인쇄 시험 전에는 "인쇄 적합"이라고 안내하지 않습니다.
- 약관·권리 확인 문구는 자리 표시입니다. 사용자 확정 전에는 운영하지 않습니다.
