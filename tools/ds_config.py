#!/usr/bin/env python3
"""디스(DS) 서버 설정과 인쇄 프로파일 (PLAN A03).

값은 아래 DEFAULTS가 기본이고, 같은 이름의 환경변수(접두사 DS_, 대문자)로 덮어씁니다.
  예) DS_MAX_TAC=320  DS_ICC=/srv/icc/JapanColor2001Coated.icc  DS_OUTLINE_TEXT=0

회원이 보낸 작업 명세에서는 bleed_mm, marks만 받습니다. 잉크 한도, ICC, 최소 해상도,
윤곽선화 같은 인쇄 사양은 회원 입력이 아니라 이 설정에서만 정해집니다(PLAN 2.1).
"잠정 결정(가정)" 값은 모두 여기 모아 두고 코드에 숫자를 박지 않습니다.
비밀값(토큰, 서명키)은 이 파일에 두지 않습니다. 환경변수로만 받습니다.

  python3 -I tools/ds_config.py     # 현재 적용되는 값을 출력
"""
import hashlib, json, math, os, re, sys

# 렌더 결과가 바뀌는 수정을 하면 올립니다. meta.json에 기록되어 어떤 코드로 만든 파일인지 추적합니다.
RENDER_VERSION = '2026.12.5'

# (기본값, 설명) — 설명은 README 표와 `ds_config.py` 출력에 씁니다.
DEFAULTS = {
    # ---- 인쇄 프로파일 (서버 전용, 회원 입력 무시)
    'print_profile': ('default', '인쇄 프로파일 이름(meta.json 기록용)'),
    'max_tac': (300, '잉크 총량 한도 %(D05, 넘으면 warn)'),
    'min_ppi': (250, '이미지 최소 해상도 ppi(미만이면 warn)'),
    'icc': (None, 'RGB->CMYK 변환과 출력 의도(OutputIntent)에 쓰는 CMYK ICC 파일 경로(D02). 없으면 렌더 실패(allow_no_icc 참조)'),
    'outline_text': (True, '글자 윤곽선화(D06). 끄면 글꼴 임베드 검사로 돌아감'),
    'pdf_compat': ('1.3', 'Ghostscript 출력 PDF 버전(pdfx=x1a일 때만 씀: 1.3 또는 1.4, 1.3이면 투명도를 평탄화). '
                          'x4·auto는 이 값을 쓰지 않고 코드가 정함(투명도 유지 1.6, 평탄화 1.3, D26 5번)'),
    'gs_timeout': (300, 'Ghostscript 한 번 실행 제한 시간(초)'),
    # ---- 색·규격 (A05, A06; D01, D02, D07)
    'pdfx': ('x1a', 'PDF 규격(D26): x1a(투명도 평탄화, D01·임시 기본) / x4(투명도 유지, PDF 1.6) / '
                    'auto(AI이고 출력 긴 변 large_long_mm 미만이면 투명도 유지, PSD·실사 출력은 평탄화) / none(검사 안 함)'),
    'flatten_ppi_small': (1200, 'D26 3번: 출력 긴 변이 flatten_small_mm 이하인 소형 인쇄물의 평탄화 해상도 ppi'),
    'flatten_small_mm': (300.0, 'D26 3번: 소형 평탄화 해상도(flatten_ppi_small)를 쓰는 출력 긴 변 mm(0이면 끔)'),
    'allow_no_icc': (False, 'ICC 없이 렌더 허용(시험 편의용, 기본 꺼짐). 켜면 Ghostscript 기본 변환 + OutputIntent 없음'),
    'icc_sha256': (None, 'D29: DS_ICC 파일의 기대 SHA-256(소문자 16진 64자). 운영 필수. 다르면 렌더·작업기 시작 거부'),
    'icc_dev': (False, 'D29 개발·시험 전용: DS_ICC_SHA256 없이 렌더 허용, Ghostscript 기본(Artifex) 프로파일 허용, DS_ALLOW_NO_ICC 허용'),
    'icc_name': (None, 'OutputIntent에 적을 프로파일 이름. 없으면 ICC 파일 안의 설명(desc)'),
    'icc_embed': (True, 'D29 6번: 출력 의도(OutputIntent)에 ICC 프로파일 자체를 넣음(DestOutputProfile). 끄면 프로파일 이름만 적음 — '
                        '이때 DS_ICC_NAME에 인쇄 조건 등록 이름(예: Japan Color 2001 Coated는 JC200103)을 써야 받는 쪽이 알아봄'),
    'icc_intent': ('relative', 'RGB->CMYK 렌더링 의도: perceptual / relative / saturation / absolute'),
    'icc_bpc': (True, 'RGB->CMYK 변환에 검정점 보정(BPC) 사용'),
    'flatten_ppi': (600, 'x1a에서 투명도가 있을 때 페이지 평탄화 해상도 ppi'),
    'flatten_max_px': (20000, '평탄화 그림의 긴 변 최대 화소(넘으면 해상도를 낮춤)'),
    'black_rgb_max': (0, 'r=g=b이고 이 값(0~255) 이하인 RGB 글자·선은 K 단독 검정으로(D07). 0이면 순검정만, -1이면 끔(측정용)'),
    'black_4c_warn_pct': (1.0, '검정 글자/선 중 4색 검정 면적 비율이 이 % 넘으면 warn'),
    # ---- 크기·해상도 (A10, D12)
    'min_ppi_large': (100, '긴 변이 large_long_mm 이상인 출력물의 최소 해상도 ppi(D12, 실사 출력)'),
    'large_long_mm': (1000.0, '실사 출력 해상도 기준을 쓰는 긴 변 mm'),
    'page_max_mm': (5000.0, 'PDF 한 페이지 최대 변 mm(PDF 한도 5080mm; UserUnit은 X-1a와 맞지 않아 쓰지 않음)'),
    # ---- 재단선 포함본 (A08, D04)
    'marks_slug_mm': (5.0, '재단선 포함본의 사방 여백 mm'),
    'marks_gap_mm': (1.0, '재단선이 도련 바깥에서 띄우는 간격 mm'),
    'marks_line_pt': (0.25, '재단선 굵기 pt'),
    'marks_text_pt': (6.0, '여백의 발급번호 글자 크기 pt'),
    # ---- 글자 교체 (REVIEW R1)
    'text_min_scale_pct': (60.0, '새 글자가 원래 폭보다 길 때 가로로 줄이는 최소 %(이보다 더 넘치면 hold)'),
    'overlap_action': ('hold', 'D30 글자 겹침(바꾼 AI 글자 상자가 다른 글자와 겹치거나 안전 여백 밖): hold / warn(미리보기 화면이 생긴 뒤) / off'),
    'overlap_min_pct': (5.0, 'D30 겹침 기준: 편집 때문에 새로 생기거나 늘어난 겹침 면적이 바꾼 글자 상자 면적의 이 %를 넘으면'),
    'safe_margin_mm': (2.0, 'D30 재단선 안쪽 안전 여백 mm(바꾼 글자가 이 밖으로 새로 나가면 겹침과 같이 처리)'),
    'unaligned_text': ('keep', '정렬을 읽지 못한 AI 글자: keep(왼쪽 정렬로 보고 경고) / exclude(카탈로그 편집 목록에서 뺌)'),
    'ai_rgb_text': ('exclude', 'D31 RGB 색 AI 글자: exclude(1차: 편집 목록에서 빼고 편집이 오면 hold) / convert(설정 ICC로 CMYK로 그림)'),
    'ai_rotated_text': ('exclude', 'D31 회전·기울임 AI 글자: exclude(1차: 편집 목록에서 빼고 편집이 오면 hold) / allow(글자 행렬대로 그림)'),
    # ---- PSD 합성 (A33, A34, A35)
    'psd_diff_max_pct': (2.0, 'PSD에 반영 못 하는 요소(효과·클리핑·혼합 모드 등)가 있을 때, 저장된 합성 그림과 다른 화소가 이 %를 넘으면 편집 불가(hold)'),
    'psd_diff_tol': (24, '화소가 "다르다"고 보는 채널 차이(0~255)'),
    'psd_check_px': (1000, '합성 그림 비교에 쓰는 긴 변 화소(줄여서 비교)'),
    'psd_strip_rows': (512, 'PSD 직접 합성에서 한 번에 처리하는 행 수(작을수록 임시 메모리가 적음)'),
    'gs_image_bypass_px': (4_000_000, '이 화소 수 이상인 CMYK 그림(이미 최종 형식)은 Ghostscript를 거치지 않고 그대로 넣음(A34 속도). 0이면 끔'),
    'psd_image_max_ppi': (1200, '회원 그림을 PSD에 넣을 때 재단 크기 기준 이 ppi를 넘으면 줄임(해상도는 버리지 않되 지나친 크기만 줄임)'),
    # ---- 인쇄 결과 미리보기 (A40, D30)
    'preview_max_px': (1200, '미리보기 PNG 긴 변 최대 화소'),
    'preview_watermark': ('DS 미리보기', '미리보기 PNG에 넣는 워터마크 글자(빈 값이면 없음)'),
    # ---- 렌더 격리·자원 한도 (A19)
    'render_timeout': (1800, '렌더 1건 전체 제한 시간(초). 넘으면 fail(재시도 대상)'),
    'render_max_mem_mb': (16384, '렌더 과정(자식 포함) 데이터 메모리 상한 MB(RLIMIT_DATA). 0이면 걸지 않음'),
    'max_output_mb': (500.0, '결과 PDF 최대 크기 MB(넘으면 fail; 대기열 업로드 한도 500MB에 맞춤)'),
    'chromium_sandbox': ('auto', 'Chromium 샌드박스: auto(root가 아니면 켬) / on / off'),
    'work_stale_hours': (24, '--work 폴더에 남은 오래된 ds_* 임시 폴더를 지우는 기준 시간'),
    # ---- 회원이 고를 수 있는 인쇄 옵션의 범위
    'bleed_max_mm': (3.0, '도련 최대 mm(D03, 0~이 값)'),
    # ---- 편집 명세(2.1) 한도
    'spec_max_texts': (50, '글자 편집 최대 개수'),
    'spec_max_text_len': (200, '글자 하나의 최대 글자 수'),
    'spec_max_images': (20, '그림 편집 최대 개수'),
    'spec_max_name_len': (100, '레이어 이름 최대 길이'),
    'size_min_pct': (10.0, '크기 선택 최소 배율 %(D12)'),
    'size_max_pct': (2000.0, '크기 선택 최대 배율 %(D12)'),
    'size_max_long_mm': (5000.0, '크기 선택 긴 변 최대 mm(D12를 D27이 5,000mm로 바꿈). 접수·렌더는 이 값과 page_max_mm(도련·재단선 여백 포함) '
                                 '중 작은 쪽을 지킨다'),
    # ---- 글꼴 대응표 (A23, D13-1)
    'fonts_json': (None, '글꼴 대응표(편집기와 같은 파일, version 2) 경로. 없으면 저장소 안 ds-editor/fonts.json. 없거나 형식이 틀리면 렌더 실패'),
    'font_license_strict': ('auto', 'D39: 1이면 바꾼 칸을 라이선스 미확인(license_checked=false) 글꼴로 그릴 때 보류(hold), ds_editable check도 '
                                    '미확인 글꼴 칸을 오류로. 0이면 기록·경고만(개발). auto(기본)는 DS_ICC_DEV=1이면 0, 아니면 1(운영 1, 개발 0)'),
    # ---- 그림 비교(A46 preview --original·snapshot, A51 compare_pdfx). 숫자는 추측(D38 단계 1의 "다른 화소 1% 미만")
    'compare_tol': (24, '두 그림을 비교할 때 화소가 "다르다"고 보는 채널 차이(0~255)'),
    'compare_max_pct': (1.0, '다른 화소가 이 %를 넘으면 "달라짐"(preview --original은 칸 상자 기준, snapshot·compare_pdfx는 페이지 기준)'),
    # ---- 회원 그림(D20). 로컬에서 한 번 더 거는 한도
    'image_max_bytes': (20_000_000, '회원 그림 파일 최대 바이트'),
    'image_max_pixels': (50_000_000, '회원 그림 최대 화소 수'),
    'image_max_side': (10000, '회원 그림 긴 변 최대 화소(웹서버·작업기의 DS_IMAGE_MAX_SIDE와 같은 이름·값)'),
    # ---- 대기열(웹서버) 속도 제한·약관 (ds_queue.py가 같은 이름의 환경변수를 직접 읽음. 여기는 기본값·설명을 한곳에 모은 것, 값은 같아야 함)
    'rate_ip_member_per_min': (600, 'D43: IP별 분당 로그인 회원 일반 요청 수(한 사무실 상한, 0=끔). 비로그인은 DS_RATE_IP_PER_MIN(60)'),
    'rate_download_per_min': (30, 'wave7: 로그인 회원별 분당 /d/ 요청 수(확인 화면·다운로드·재발급 단추, 0=끔)'),
    'rate_download_ip_per_min': (600, 'wave7: IP별 분당 /d/ 요청 수(로그인 회원, 한 사무실 상한, 0=끔)'),
    'rate_download_fail_per_min': (5, 'wave7: 회원별 분당 틀린 /d/ 링크 수(넘으면 그 회원의 /d/를 잠시 429, 0=끔)'),
    'rate_download_fail_ip_per_min': (10, 'wave7: IP별 분당 틀린 /d/ 링크 수(넘으면 그 IP의 /d/를 잠시 429, 0=끔)'),
    'terms_version': (None, 'D40: 대기열이 받아들이는 약관 판. 운영 모드(DS_TERMS_REQUIRED=1)에서 비어 있거나 draft로 시작하면 대기열이 시작하지 않음'),
    'preview_day_max_free': (10, 'D32: 발급 등급이 아닌 회원의 하루 미리보기 수(DS_PREVIEW_TIERS를 넓혔을 때만, 0=DS_PREVIEW_DAY_MAX와 같음)'),
}

ENV_PREFIX = 'DS_'


class ConfigError(Exception):
    pass


def _coerce(key, default, raw):
    """환경변수 문자열을 기본값의 형식으로 바꾼다. 잘못된 값은 조용히 넘기지 않고 오류."""
    try:
        if isinstance(default, bool):
            v = raw.strip().lower()
            if v in ('1', 'true', 'yes', 'on'): return True
            if v in ('0', 'false', 'no', 'off'): return False
            raise ValueError(raw)
        if isinstance(default, int):
            return int(raw)
        if isinstance(default, float):
            f = float(raw)
            if not math.isfinite(f): raise ValueError(raw)
            return f
    except ValueError:
        raise ConfigError('설정 %s%s 값이 잘못되었습니다: %r' % (ENV_PREFIX, key.upper(), raw))
    v = raw.strip()
    return v or None


def load(env=None):
    """기본값 + 환경변수 -> dict"""
    env = os.environ if env is None else env
    cfg = {}
    for k, (d, _) in DEFAULTS.items():
        raw = env.get(ENV_PREFIX + k.upper())
        cfg[k] = d if raw is None else _coerce(k, d, raw)
    if cfg['max_tac'] <= 0 or cfg['min_ppi'] <= 0:
        raise ConfigError('max_tac, min_ppi는 0보다 커야 합니다')
    if not (0 <= cfg['bleed_max_mm'] <= 10):
        raise ConfigError('bleed_max_mm은 0~10 사이여야 합니다')
    choices = {'pdfx': ('x1a', 'x4', 'auto', 'none'), 'icc_intent': ('perceptual', 'relative', 'saturation', 'absolute'),
               'chromium_sandbox': ('auto', 'on', 'off'), 'pdf_compat': ('1.3', '1.4', '1.5', '1.6', '1.7'),
               'overlap_action': ('hold', 'warn', 'off'), 'unaligned_text': ('keep', 'exclude'),
               'ai_rgb_text': ('exclude', 'convert'), 'ai_rotated_text': ('exclude', 'allow'),
               'font_license_strict': ('auto', '1', '0')}
    for k, ok in choices.items():
        if cfg[k] not in ok:
            raise ConfigError('설정 %s%s 값은 %s 중 하나여야 합니다' % (ENV_PREFIX, k.upper(), '/'.join(ok)))
    if cfg['pdfx'] == 'x1a' and cfg['pdf_compat'] not in ('1.3', '1.4'):
        raise ConfigError('pdfx=x1a에는 pdf_compat 1.3 또는 1.4만 쓸 수 있습니다')
    if cfg['icc_sha256'] is not None:
        cfg['icc_sha256'] = cfg['icc_sha256'].lower()
        if not re.fullmatch(r'[0-9a-f]{64}', cfg['icc_sha256']):
            raise ConfigError('설정 DS_ICC_SHA256은 SHA-256 16진 64자여야 합니다')
    if cfg['allow_no_icc'] and not cfg['icc_dev']:
        raise ConfigError('DS_ALLOW_NO_ICC는 시험 전용입니다: DS_ICC_DEV=1과 함께만 쓸 수 있습니다(D29)')
    for k in ('flatten_ppi', 'flatten_ppi_small', 'preview_max_px', 'flatten_max_px', 'min_ppi_large', 'large_long_mm', 'page_max_mm', 'marks_line_pt',
              'marks_text_pt', 'render_timeout', 'max_output_mb', 'psd_check_px', 'psd_strip_rows', 'psd_image_max_ppi',
              'image_max_side'):
        if cfg[k] <= 0:
            raise ConfigError('%s는 0보다 커야 합니다' % k)
    for k in ('flatten_small_mm', 'black_4c_warn_pct', 'marks_slug_mm', 'marks_gap_mm', 'render_max_mem_mb', 'work_stale_hours', 'gs_image_bypass_px',
              'rate_ip_member_per_min', 'rate_download_per_min', 'rate_download_ip_per_min', 'rate_download_fail_per_min',
              'rate_download_fail_ip_per_min', 'preview_day_max_free'):
        if cfg[k] < 0:
            raise ConfigError('%s는 0 이상이어야 합니다' % k)
    if not (-1 <= cfg['black_rgb_max'] <= 255) or not (10 <= cfg['text_min_scale_pct'] <= 100):
        raise ConfigError('black_rgb_max는 0~255, text_min_scale_pct는 10~100이어야 합니다')
    if not (0 <= cfg['psd_diff_max_pct'] <= 100) or not (0 <= cfg['psd_diff_tol'] <= 255) or not (0 <= cfg['overlap_min_pct'] <= 100) \
            or cfg['safe_margin_mm'] < 0:
        raise ConfigError('psd_diff_max_pct·overlap_min_pct는 0~100, psd_diff_tol은 0~255, safe_margin_mm은 0 이상이어야 합니다')
    if cfg['marks_gap_mm'] >= cfg['marks_slug_mm'] > 0:
        raise ConfigError('marks_gap_mm은 marks_slug_mm보다 작아야 합니다')
    if cfg['size_max_long_mm'] <= 0:
        raise ConfigError('size_max_long_mm는 0보다 커야 합니다')
    if not (0 <= cfg['compare_tol'] <= 255) or not (0 <= cfg['compare_max_pct'] <= 100):
        raise ConfigError('compare_tol은 0~255, compare_max_pct는 0~100이어야 합니다')
    return cfg


def font_license_strict(cfg):
    """D39 DS_FONT_LICENSE_STRICT: 1/0, auto면 운영(DS_ICC_DEV 꺼짐)은 참, 개발·시험(DS_ICC_DEV=1)은 거짓"""
    v = (cfg or {}).get('font_license_strict') or 'auto'
    if v == 'auto':
        return not (cfg or {}).get('icc_dev')
    return v == '1'


def size_long_limit_mm(cfg, extra_mm=0.0):
    """D27: 출력 재단 크기 긴 변의 실제 상한 = min(size_max_long_mm, page_max_mm - 도련·재단선 여백). 접수(ds_spec.validate)와 렌더가 같이 쓴다."""
    return min(cfg['size_max_long_mm'], cfg['page_max_mm'] - extra_mm)


def print_profile(cfg=None):
    """렌더와 meta.json에 쓰는 인쇄 프로파일 값"""
    cfg = cfg or load()
    return {k: cfg[k] for k in ('print_profile', 'max_tac', 'min_ppi', 'icc', 'outline_text', 'pdf_compat')}


# meta.json의 profile에 print_profile과 함께 기록하는 색·규격·크기 값
RENDER_PROFILE_KEYS = ('pdfx', 'icc_sha256', 'icc_dev', 'allow_no_icc', 'icc_name', 'icc_embed', 'icc_intent', 'icc_bpc', 'flatten_ppi', 'black_rgb_max',
                       'black_4c_warn_pct', 'min_ppi_large', 'large_long_mm', 'page_max_mm', 'size_max_long_mm')


def render_profile(cfg=None):
    cfg = cfg or load()
    return dict(print_profile(cfg), **{k: cfg[k] for k in RENDER_PROFILE_KEYS})


# Ghostscript에 딸린 프로파일(시험용): 설명이 'Artifex'로 시작하거나 이 폴더 안에 있음
GS_ICC_DIRS = ('/usr/share/color/icc/ghostscript', '/usr/share/ghostscript')


def is_dev_icc(path, desc=None, data=None):
    """Ghostscript에 딸린 시험용 프로파일인가: 그 폴더 안이거나, 설명이 Artifex로 시작(설명을 모르면 파일 안의 'Artifex' 글자)"""
    rp = os.path.realpath(path or '')
    if any(rp.startswith(d + os.sep) for d in GS_ICC_DIRS):
        return True
    if desc is None and data is not None:
        return b'Artifex' in data
    return bool(desc) and desc.strip().lower().startswith('artifex')


def icc_pin_problem(cfg, path, data, desc=None):
    """D29 ICC 고정 검사. -> (파일 SHA-256, 문제 문장 또는 None). 렌더(render_job)와 작업기 시작 점검이 같이 쓴다.
    - DS_ICC_SHA256이 있으면 파일 해시와 같아야 한다.
    - 없으면 운영에서는 거부(개발·시험은 DS_ICC_DEV=1).
    - Ghostscript 기본(Artifex) 프로파일은 DS_ICC_DEV=1일 때만(해시를 맞춰 두어도 운영에는 못 씀)."""
    sha = hashlib.sha256(data).hexdigest()
    if is_dev_icc(path, desc, data) and not cfg.get('icc_dev'):
        return sha, ('DS_ICC가 Ghostscript 기본(시험용) 프로파일입니다: 개발·시험에서만 DS_ICC_DEV=1로 쓸 수 있습니다(D29)')
    want = cfg.get('icc_sha256')
    if want:
        if want != sha:
            return sha, 'DS_ICC 파일의 해시가 DS_ICC_SHA256과 다릅니다(파일 %s…, 설정 %s…) — 프로파일이 바뀌었는지 확인하세요(D29)' % (sha[:12], want[:12])
        return sha, None
    if not cfg.get('icc_dev'):
        return sha, ('DS_ICC_SHA256이 설정되지 않았습니다: 운영에서는 ICC 해시 고정이 필수입니다(D29). '
                     '이 파일의 해시는 %s — 맞는 파일인지 확인한 뒤 설정하세요(개발·시험은 DS_ICC_DEV=1)' % sha)
    return sha, None


# ------------------------------------------------------------ 글꼴 대응표 (A23, D13-1)
# 편집기(ds-editor/app.js mapFont)와 서버 렌더(render_job.resolve_font)가 같은 파일 하나를 읽는다. 형식: docs/notes/wave5-E.md.
REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_FONTS_JSON = os.path.join(REPO_DIR, 'ds-editor', 'fonts.json')
# AI(reportlab) 경로가 TTF 파일을 찾는 폴더(대응표의 server.regular/bold는 파일 이름만, 경로 문자 없음)
FONT_DIRS = ['/usr/share/fonts/truetype/nanum', '/usr/share/fonts/opentype/noto', os.path.expanduser('~/.fonts')]
_FONT_ID_RE = re.compile(r'[a-z0-9-]{1,40}')
_TTF_RE = re.compile(r'[A-Za-z0-9_.-]{1,80}\.ttf')
_font_cache = {}


class FontTableError(ConfigError):
    pass


def fonts_json_path(cfg=None):
    p = (cfg or {}).get('fonts_json') if cfg is not None else os.environ.get(ENV_PREFIX + 'FONTS_JSON', '').strip() or None
    return p or DEFAULT_FONTS_JSON


def _check_font_table(t, path):
    def bad(msg):
        raise FontTableError('글꼴 대응표 %s 형식 오류: %s' % (path, msg))
    if not isinstance(t, dict): bad('최상위가 객체가 아님')
    if t.get('version') != 2: bad('version은 2여야 함(지금 %r)' % t.get('version'))
    fonts = t.get('fonts')
    if not isinstance(fonts, list) or not fonts: bad('fonts 목록이 비었음')
    for k in ('bold_min_weight', 'default_weight'):
        if isinstance(t.get(k), bool) or not isinstance(t.get(k), int) or not (100 <= t[k] <= 900): bad('%s는 100~900 정수' % k)
    rules = t.get('weight_rules')
    if not isinstance(rules, list): bad('weight_rules가 목록이 아님')
    out_rules = []
    for r in rules:
        if not isinstance(r, dict) or not isinstance(r.get('pattern'), str) or isinstance(r.get('weight'), bool) \
                or not isinstance(r.get('weight'), int) or not (100 <= r['weight'] <= 900):
            bad('weight_rules 항목 %r' % (r,))
        try: out_rules.append((re.compile(r['pattern'], re.I), r['weight']))
        except re.error as e: bad('weight_rules 정규식 %r: %s' % (r['pattern'], e))
    ids, out_fonts = set(), []
    for f in fonts:
        if not isinstance(f, dict): bad('fonts 항목이 객체가 아님')
        fid = f.get('id')
        if not isinstance(fid, str) or not _FONT_ID_RE.fullmatch(fid): bad('글꼴 id %r' % (fid,))
        if fid in ids: bad('글꼴 id %s가 두 번' % fid)
        ids.add(fid)
        m = f.get('match')
        if not isinstance(m, list) or not m or not all(isinstance(p, str) and p for p in m): bad('%s: match 목록' % fid)
        try: res = [re.compile(p, re.I) for p in m]
        except re.error as e: bad('%s: match 정규식 %s' % (fid, e))
        srv = f.get('server')
        if srv is not None:
            if not isinstance(srv, dict) or set(srv) != {'family', 'regular', 'bold'} or not isinstance(srv['family'], str) or not srv['family'].strip():
                bad('%s: server는 null 또는 {family, regular, bold}' % fid)
            for k in ('regular', 'bold'):
                if srv[k] is not None and not (isinstance(srv[k], str) and _TTF_RE.fullmatch(srv[k])):
                    bad('%s: server.%s는 null 또는 경로 없는 .ttf 파일 이름' % (fid, k))
        if not isinstance(f.get('license'), str) or not f['license'].strip(): bad('%s: license 이름 없음' % fid)
        if not isinstance(f.get('license_checked'), bool): bad('%s: license_checked는 true/false' % fid)
        out_fonts.append(dict(f, _res=res))
    fb = next((f for f in out_fonts if f['id'] == t.get('fallback')), None)
    if fb is None: bad('fallback(%r)이 fonts에 없음' % t.get('fallback'))
    if not fb['server'] or not fb['server']['regular'] or not fb['server']['bold']:
        bad('fallback 글꼴(%s)은 서버 글꼴과 regular·bold TTF가 있어야 함' % fb['id'])
    if t.get('default') not in ids: bad('default(%r)이 fonts에 없음' % t.get('default'))
    return {'path': path, 'version': 2, 'fonts': out_fonts, 'fallback': fb, 'rules': out_rules,
            'bold_min': t['bold_min_weight'], 'default_weight': t['default_weight'], 'default': t['default']}


def load_font_table(cfg=None, path=None):
    """글꼴 대응표를 읽어 검사한다(파일이 바뀌면 다시 읽음). 없거나 형식이 틀리면 FontTableError."""
    path = path or fonts_json_path(cfg)
    try:
        st = os.stat(path)
    except OSError:
        raise FontTableError('글꼴 대응표가 없습니다: %s (설정 DS_FONTS_JSON 또는 저장소의 ds-editor/fonts.json)' % path)
    key = (path, st.st_mtime_ns, st.st_size)
    if key in _font_cache: return _font_cache[key]
    try:
        with open(path, 'rb') as f: raw = json.loads(f.read().decode('utf8'))
    except (OSError, ValueError) as e:
        raise FontTableError('글꼴 대응표를 읽지 못했습니다(%s): %s' % (path, str(e)[:120]))
    t = _check_font_table(raw, path)
    _font_cache.clear(); _font_cache[key] = t
    return t


def map_font(table, name, print_only=True):
    """원본(PSD·AI) 글꼴 이름 -> 대응표 항목. 편집기 mapFont / tests ref_map()과 같은 규칙(wave5-E).
    -> {'id','family'(편집기 글꼴),'weight'(정수),'bold','substituted','server'(dict|None),'license','license_checked'}"""
    n = name or ''
    w = table['default_weight']
    for rx, wt in table['rules']:
        if rx.search(n): w = wt; break
    hit = None
    for f in table['fonts']:
        if (not print_only or f['server']) and any(rx.search(n) for rx in f['_res']):
            hit = f; break
    f = hit or table['fallback']
    return {'id': f['id'], 'family': f['family'], 'weight': w, 'bold': w >= table['bold_min'], 'substituted': hit is None,
            'server': f['server'], 'license': f['license'], 'license_checked': f['license_checked']}


def find_ttf(fn, dirs=None):
    for d in (dirs or FONT_DIRS):
        if fn and os.path.exists(os.path.join(d, fn)): return os.path.join(d, fn)
    return None


def fc_has_family(family, _cache={}):
    """fontconfig에 이 이름의 글꼴이 실제로 설치되어 있는가(대체 이름 일치가 아니라 같은 이름: fc-list의 family 목록에 그 이름이 있음)"""
    if family in _cache: return _cache[family]
    import subprocess
    ok = False
    try:
        out = subprocess.run(['fc-list', ':', 'family'], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=20).stdout.decode('utf8', 'replace')
        want = family.replace(' ', '').lower()
        ok = any(want == x.strip().replace(' ', '').lower() for line in out.splitlines() for x in line.split(','))
    except Exception:
        ok = False
    _cache[family] = ok
    return ok


def check_fonts(cfg=None, path=None):
    """점검 명령: 대응표의 서버 글꼴마다 fc-list 이름과 TTF 파일이 있는지. -> (줄 목록, 문제 수)"""
    t = load_font_table(cfg, path)
    lines, bad = ['글꼴 대응표: %s' % t['path']], 0
    for f in t['fonts']:
        s = f['server']
        lic = '%s%s' % (f['license'], '' if f['license_checked'] else ' (라이선스 미확인)')
        if s is None:
            lines.append('  - %-20s 서버 글꼴 없음(편집기 자유 모드 전용) / %s' % (f['id'], lic)); continue
        probs = []
        if not fc_has_family(s['family']): probs.append('fc-list에 "%s" 없음' % s['family'])
        for k in ('regular', 'bold'):
            if s[k] and not find_ttf(s[k]): probs.append('%s 파일 %s 없음' % (k, s[k]))
        bad += len(probs)
        lines.append('  %s %-20s %s / regular %s / bold %s / %s%s' % ('X' if probs else 'O', f['id'], s['family'], s['regular'], s['bold'], lic,
                                                                     (' — ' + ', '.join(probs)) if probs else ''))
    lines.append('대체 글꼴: %s' % t['fallback']['id'])
    return lines, bad


def markdown_table():
    rows = ['| 환경변수 | 기본값 | 설명 |', '|---|---|---|']
    for k, (d, desc) in DEFAULTS.items():
        rows.append('| `%s%s` | `%s` | %s |' % (ENV_PREFIX, k.upper(), json.dumps(d, ensure_ascii=False), desc))
    return '\n'.join(rows)


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == '--table':
        print(markdown_table())
    elif len(sys.argv) > 1 and sys.argv[1] == '--check-fonts':
        # A23 점검 명령: 대응표의 서버 글꼴(fc-list 이름·TTF 파일)이 이 장비에 있는지. 없으면 종료 코드 1
        try:
            ls, nbad = check_fonts(load())
        except ConfigError as e:
            print('오류:', e); sys.exit(2)
        print('\n'.join(ls)); print('문제 %d개' % nbad)
        sys.exit(1 if nbad else 0)
    else:
        print(json.dumps(dict(load(), render_version=RENDER_VERSION), ensure_ascii=False, indent=1))
