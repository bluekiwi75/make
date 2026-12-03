"""A48(D39 6번 ②): DS_FONT_LICENSE_STRICT — 바꾼 칸을 라이선스 미확인 글꼴로 그리면 보류(hold).

- 설정 값: 1 / 0 / auto(기본: DS_ICC_DEV=1이면 0, 아니면 1 = 운영 1, 개발 0). 그 밖의 값은 설정 오류.
- 1이면 검사 항목 '글꼴 라이선스'가 fail → 상태 hold, hold_reasons에 칸 이름. 미리보기에서는 blocking에 나온다.
- 대응표에서 그 글꼴이 license_checked=true면 ok. 0(개발)이면 검사 항목을 늘리지 않고 meta 기록(font_license_unchecked)만.
"""
import json, os

import pytest

import ds_config
from conftest import REPO, ai_job, needs_render
from conftest import run_render as _run_render


def run_render(job, tmp, **kw):
    os.makedirs(str(tmp), exist_ok=True)
    return _run_render(job, tmp, **kw)

FONTS = os.path.join(REPO, 'ds-editor', 'fonts.json')


def checked_table(tmp_path, ids=('nanum-gothic',)):
    t = json.load(open(FONTS, encoding='utf8'))
    for f in t['fonts']:
        if f['id'] in ids:
            f.update(license_checked=True, license_checked_at='2026-12-01', license_source='https://example.invalid/license')
    p = tmp_path / 'fonts_checked.json'
    p.write_text(json.dumps(t, ensure_ascii=False), encoding='utf8')
    return str(p)


def test_setting_values():
    assert ds_config.font_license_strict(ds_config.load({})) is True                      # 운영(DS_ICC_DEV 없음)
    assert ds_config.font_license_strict(ds_config.load({'DS_ICC_DEV': '1'})) is False     # 개발·시험
    assert ds_config.font_license_strict(ds_config.load({'DS_ICC_DEV': '1', 'DS_FONT_LICENSE_STRICT': '1'})) is True
    assert ds_config.font_license_strict(ds_config.load({'DS_FONT_LICENSE_STRICT': '0'})) is False
    with pytest.raises(ds_config.ConfigError):
        ds_config.load({'DS_FONT_LICENSE_STRICT': 'yes'})


@needs_render
def test_strict_holds_unchecked_font_and_passes_checked(fx, tmp_path):
    rc, out, meta, _ = run_render(ai_job(fx), tmp_path / 's', env={'DS_FONT_LICENSE_STRICT': '1'})
    assert meta['status'] == 'hold' and meta['font_license_strict'] is True, out
    assert any(r.startswith('글꼴 라이선스: ') and '텍스트 1(nanum-gothic)' in r for r in meta['hold_reasons'])
    rc, out, meta, _ = run_render(ai_job(fx), tmp_path / 'c', env={'DS_FONT_LICENSE_STRICT': '1', 'DS_FONTS_JSON': checked_table(tmp_path)})
    assert meta['status'] == 'ready', out
    assert {'item': '글꼴 라이선스', 'result': 'ok', 'detail': '바꾼 칸 1개 모두 확인된 글꼴'} in meta['preflight']


@needs_render
def test_dev_records_only(fx, tmp_path):
    rc, out, meta, _ = run_render(ai_job(fx), tmp_path / 'd', env={'DS_FONT_LICENSE_STRICT': None})     # 시험 환경 auto -> 0
    assert meta['status'] == 'ready' and meta['font_license_strict'] is False
    assert meta['font_license_unchecked'] == ['nanum-gothic'] and not any(p['item'] == '글꼴 라이선스' for p in meta['preflight'])
    # 편집이 없으면 검사 항목이 없다(바꾼 칸이 없음)
    rc, out, meta, _ = run_render(ai_job(fx, edits={'texts': []}), tmp_path / 'n', env={'DS_FONT_LICENSE_STRICT': '1'})
    assert meta['status'] == 'ready' and not any(p['item'] == '글꼴 라이선스' for p in meta['preflight'])


@needs_render
def test_strict_preview_lists_blocking(fx, tmp_path):
    rc, out, meta, _ = run_render(ai_job(fx), tmp_path / 'p', env={'DS_FONT_LICENSE_STRICT': '1'},
                                  args=('--preview', '--result-json', str(tmp_path / 'r.json')))
    res = json.load(open(tmp_path / 'r.json', encoding='utf8'))
    assert res['status'] == 'preview' and any(b.startswith('글꼴 라이선스') for b in res['blocking'])
