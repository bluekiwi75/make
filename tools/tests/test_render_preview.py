"""A40(D30): 인쇄 결과 미리보기 — render_job.py --preview.

- 발급과 같은 경로(합성 → 색 준비 → 배치 → Ghostscript)로 만들되 PDF·결과 폴더·meta.json을 남기지 않고 PNG(긴 변 1200px 이하)만.
- 결과 JSON: preview_png, png_w/h, trim_px, fields(바꾼 칸 상자), overlaps(칸 이름·사유·상자 좌표), blocking(실제 발급이면 보류될 사유), warnings.
- 시간 목표: 합성 AI 3초 이내(측정: 이 장비에서 렌더 자체 0.6~0.8초, 과정 시작 포함 약 1초).
"""
import json, os, subprocess, sys, time

import pytest

from conftest import TOOLS, ai_job, needs_render, psd_job, require_chromium
from test_render_ai_layout import same_line_ai


def run_preview(job, tmp, env=None):
    tmp = str(tmp)
    jp, rp, out = os.path.join(tmp, 'job.json'), os.path.join(tmp, 'r.json'), os.path.join(tmp, 'pv')
    with open(jp, 'w', encoding='utf8') as f: json.dump(job, f, ensure_ascii=False)
    e = dict(os.environ)
    for k, v in (env or {}).items():
        if v is None: e.pop(k, None)
        else: e[k] = v
    t0 = time.time()
    r = subprocess.run([sys.executable, '-I', os.path.join(TOOLS, 'render_job.py'), jp, '--preview', '--out', out, '--result-json', rp],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=e, timeout=600)
    wall = time.time() - t0
    res = json.load(open(rp, encoding='utf8')) if os.path.exists(rp) else None
    return r.returncode, r.stdout.decode('utf8', 'replace'), res, out, wall


def png_size(p):
    from PIL import Image
    with Image.open(p) as im:
        return im.size, im.format


@needs_render
def test_ai_preview_basic_and_fast(fx, tmp_path):
    rc, out, res, pv, wall = run_preview(ai_job(fx, print={'bleed_mm': 3}), tmp_path)
    assert rc == 0 and res['status'] == 'preview' and res['kind'] == 'preview', out
    (w, h), fmt = png_size(res['preview_png'])
    assert fmt == 'PNG' and max(w, h) <= 1200 and (w, h) == (res['png_w'], res['png_h']) and max(w, h) >= 1150
    # PDF·결과 폴더·meta.json을 만들지 않는다(발급이 아님)
    assert sorted(os.listdir(pv)) == [res['job_id'] + '.preview.png']
    assert res['pdf'] is None and res['folder'] is None and res['meta'] is None
    assert res['overlaps'] == [] and res['blocking'] == []
    # 재단선 상자: 186mm 페이지 중 3mm 도련 안쪽
    x0, y0, x1, y1 = res['trim_px']
    assert abs(x0 - 3 / 186 * w) < 1.5 and abs(x1 - 183 / 186 * w) < 1.5
    f = res['fields']['텍스트 1']
    assert 0 <= f['box_px'][0] < f['box_px'][2] <= w and 0 <= f['box_px'][1] < f['box_px'][3] <= h
    assert res['seconds'] < 3.0, res['seconds']                     # 목표: 합성 AI 3초 이내(렌더 자체)
    print('AI 미리보기: 렌더 %.2f초, 과정 시작 포함 %.2f초, PNG %dx%d' % (res['seconds'], wall, w, h))


@needs_render
def test_preview_is_same_path_as_print(fx, tmp_path):
    """미리보기 그림이 실제 발급 PDF를 같은 해상도로 그린 것과 거의 같다(같은 경로라는 증거)"""
    import numpy as np
    from PIL import Image
    from conftest import run_render
    (tmp_path / 'p').mkdir(); (tmp_path / 'r').mkdir()
    job = ai_job(fx, print={'bleed_mm': 3})
    rc, out, res, pv, _ = run_preview(job, tmp_path / 'p', env={'DS_PREVIEW_WATERMARK': ''})
    rc2, out2, meta, folder = run_render(job, tmp_path / 'r')
    assert rc == 0 and rc2 == 0, out + out2
    a = np.asarray(Image.open(res['preview_png']).convert('RGB')).astype(int)
    tif = str(tmp_path / 'r.tif')
    subprocess.run(['gs', '-q', '-dBATCH', '-dNOPAUSE', '-dSAFER', '-sDEVICE=tiff32nc', '-r%.4f' % res['dpi'], '-dTextAlphaBits=4',
                    '-dGraphicsAlphaBits=4', '-sOutputFile=' + tif, os.path.join(folder, 'print.pdf')], check=True)
    from PIL import ImageCms
    b = ImageCms.profileToProfile(Image.open(tif), os.environ['DS_ICC'], ImageCms.createProfile('sRGB'), outputMode='RGB',
                                  renderingIntent=ImageCms.Intent.RELATIVE_COLORIMETRIC)
    b = np.asarray(b).astype(int)
    hh, ww = min(a.shape[0], b.shape[0]), min(a.shape[1], b.shape[1])
    diff = (np.abs(a[:hh, :ww] - b[:hh, :ww]).max(axis=2) > 24).mean()
    assert diff < 0.005, diff


@needs_render
def test_preview_reports_overflow_box(fx, tmp_path):
    job = ai_job(fx, edits={'texts': [{'name': '텍스트 1', 'text': '아주 긴 커피 한잔의 여유 그리고 케이크'}]})
    rc, out, res, pv, _ = run_preview(job, tmp_path)
    assert rc == 0 and res['status'] == 'preview', out           # 미리보기는 만들어진다(보류 여부는 blocking으로)
    ov = [o for o in res['overlaps'] if o['reason'] == 'overflow']
    assert len(ov) == 1 and ov[0]['name'] == '텍스트 1' and '원래 폭' in ov[0]['detail']
    x0, y0, x1, y1 = ov[0]['box_px']
    assert 0 <= x0 < x1 <= res['png_w'] and 0 <= y0 < y1 <= res['png_h']
    assert any(b.startswith('글자 넘침') for b in res['blocking'])


@needs_render
def test_preview_reports_overlap_with_other_field(tmp_path):
    src = same_line_ai(str(tmp_path / 's.ai'))
    job = {'source': {'type': 'ai', 'path': src}, 'edits': {'texts': [{'name': '텍스트 1', 'text': '차 한잔의 여유를 즐기세요'}]},
           'print': {'bleed_mm': 0}}
    rc, out, res, pv, _ = run_preview(job, tmp_path, env={'DS_TEXT_MIN_SCALE_PCT': '95', 'DS_OVERLAP_ACTION': 'warn'})
    assert rc == 0, out
    ov = [o for o in res['overlaps'] if o['reason'] == 'overlap']
    assert ov and ov[0]['name'] == '텍스트 1' and ov[0]['other'] == '텍스트 2' and ov[0]['pct'] > 5
    a, b = ov[0]['box_px'], ov[0]['other_box_px']
    assert a[0] < b[2] and b[0] < a[2]                               # 두 상자가 가로로 실제로 겹침
    assert not any(x.startswith('글자 겹침') for x in res['blocking'])  # warn 설정이면 막지 않음
    # 겹침 검사를 꺼도(off) 미리보기에는 위치를 보여 준다
    (tmp_path / 'off').mkdir()
    rc, out, res, pv, _ = run_preview(job, tmp_path / 'off', env={'DS_TEXT_MIN_SCALE_PCT': '95', 'DS_OVERLAP_ACTION': 'off'})
    assert rc == 0 and any(o['reason'] == 'overlap' for o in res['overlaps']), out


@needs_render
def test_preview_failure_writes_result(fx, tmp_path):
    job = ai_job(fx, edits={'texts': [{'name': '없는 칸', 'text': 'x'}]})
    rc, out, res, pv, _ = run_preview(job, tmp_path)
    assert rc == 2 and res['status'] == 'fail' and '찾을 수 없습니다' in res['error'] and res['preview_png'] is None
    assert not os.path.exists(pv) or os.listdir(pv) == []


@needs_render
def test_psd_preview_with_image_and_text(fx, tmp_path):
    require_chromium()
    rc, out, res, pv, wall = run_preview(psd_job(fx), tmp_path)
    assert rc == 0 and res['status'] == 'preview', out
    assert max(res['png_w'], res['png_h']) <= 1200
    assert 'photo' in res['fields'] and (not fx['psd_has_text'] or 'title' in res['fields'])
    # photo 칸(left 360, top 120, 200x150 / 600x300)의 위치
    x0, y0, x1, y1 = res['fields']['photo']['box_px']
    assert abs(x0 - 360 / 600 * res['png_w']) < 2 and abs(y0 - 120 / 300 * res['png_h']) < 2
    print('PSD 미리보기: 렌더 %.2f초, 과정 시작 포함 %.2f초' % (res['seconds'], wall))


@needs_render
def test_psd_text_align_from_operator(fx, tmp_path):
    """D31: 운영자가 정한 정렬(source.text_align)을 PSD 글자도 따른다 — 왼쪽은 원래 글자 상자의 왼쪽 끝, 오른쪽은 오른쪽 끝이 고정점"""
    import numpy as np
    from PIL import Image
    require_chromium()
    if not fx['psd_has_text']:
        pytest.skip('PSD 글자 레이어를 만들지 못함')
    cols = {}
    for al in ('left', 'right', None):
        d = tmp_path / str(al); d.mkdir()
        job = psd_job(fx, edits={'texts': [{'name': 'title', 'text': '세일'}], 'images': []})
        if al: job['source']['text_align'] = {'title': al}
        rc, out, res, pv, _ = run_preview(job, d, env={'DS_PREVIEW_WATERMARK': ''})
        assert rc == 0, out
        a = np.asarray(Image.open(res['preview_png']).convert('L')).astype(int)
        k = res['png_w'] / 600.0
        band = a[int(25 * k):int(95 * k), :int(355 * k)]           # 글자 레이어 줄(그림 칸 왼쪽)
        c = np.nonzero((band < 100).any(axis=0))[0]
        cols[al] = (c.min() / k, c.max() / k)                        # PSD 화소 단위
    box = (40, 340)                                                  # title 레이어 상자(left 40, 폭 300)
    assert abs(cols['left'][0] - box[0]) < 12, cols
    assert abs(cols['right'][1] - box[1]) < 12, cols
    mid = (cols[None][0] + cols[None][1]) / 2
    assert abs(mid - sum(box) / 2) < 12 and cols['left'][1] < mid < cols['right'][0], cols   # 지정 없으면 지금처럼 가운데
