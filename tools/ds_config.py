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
import json, math, os, sys

# 렌더 결과가 바뀌는 수정을 하면 올립니다. meta.json에 기록되어 어떤 코드로 만든 파일인지 추적합니다.
RENDER_VERSION = '2026.12.1'

# (기본값, 설명) — 설명은 README 표와 `ds_config.py` 출력에 씁니다.
DEFAULTS = {
    # ---- 인쇄 프로파일 (서버 전용, 회원 입력 무시)
    'print_profile': ('default', '인쇄 프로파일 이름(meta.json 기록용)'),
    'max_tac': (300, '잉크 총량 한도 %(D05, 넘으면 warn)'),
    'min_ppi': (250, '이미지 최소 해상도 ppi(미만이면 warn)'),
    'icc': (None, 'CMYK 변환 출력 ICC 파일 경로(D02). 없으면 Ghostscript 기본 변환'),
    'outline_text': (True, '글자 윤곽선화(D06). 끄면 글꼴 임베드 검사로 돌아감'),
    'pdf_compat': ('1.6', 'Ghostscript 출력 PDF 버전'),
    'gs_timeout': (300, 'Ghostscript 한 번 실행 제한 시간(초)'),
    # ---- 회원이 고를 수 있는 인쇄 옵션의 범위
    'bleed_max_mm': (3.0, '도련 최대 mm(D03, 0~이 값)'),
    # ---- 편집 명세(2.1) 한도
    'spec_max_texts': (50, '글자 편집 최대 개수'),
    'spec_max_text_len': (200, '글자 하나의 최대 글자 수'),
    'spec_max_images': (20, '그림 편집 최대 개수'),
    'spec_max_name_len': (100, '레이어 이름 최대 길이'),
    'size_min_pct': (10.0, '크기 선택 최소 배율 %(D12)'),
    'size_max_pct': (2000.0, '크기 선택 최대 배율 %(D12)'),
    'size_max_long_mm': (10000.0, '크기 선택 긴 변 최대 mm(D12)'),
    # ---- 회원 그림(D20). 로컬에서 한 번 더 거는 한도
    'image_max_bytes': (20_000_000, '회원 그림 파일 최대 바이트'),
    'image_max_pixels': (50_000_000, '회원 그림 최대 화소 수'),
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
    return cfg


def print_profile(cfg=None):
    """렌더와 meta.json에 쓰는 인쇄 프로파일 값"""
    cfg = cfg or load()
    return {k: cfg[k] for k in ('print_profile', 'max_tac', 'min_ppi', 'icc', 'outline_text', 'pdf_compat')}


def markdown_table():
    rows = ['| 환경변수 | 기본값 | 설명 |', '|---|---|---|']
    for k, (d, desc) in DEFAULTS.items():
        rows.append('| `%s%s` | `%s` | %s |' % (ENV_PREFIX, k.upper(), json.dumps(d, ensure_ascii=False), desc))
    return '\n'.join(rows)


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == '--table':
        print(markdown_table())
    else:
        print(json.dumps(dict(load(), render_version=RENDER_VERSION), ensure_ascii=False, indent=1))
