"""A31 화면-인쇄 일치 회귀 시험: 같은 템플릿·같은 편집으로 편집기 화면(Playwright로 그린 Fabric 캔버스)과
인쇄 렌더 결과(render_job.py --preview PNG, 발급과 같은 경로)를 같은 크기로 놓고 **수치 기준**으로 비교한다(기준 그림 없음).

재는 것(사례마다):
  1. 칸 상자 좌표: 편집기 글자 개체의 상자(getCoords) vs 렌더 미리보기의 fields[칸].box_mm — 차이(mm)
  2. 글자 잉크 상자: 두 그림에서 그 칸 둘레의 글자 화소(배경과 다른 색) 경계 — 위치 차이(mm), 글자 높이 비(크기)
  3. 판정 일치: 넘침(편집기 getEditIssues overflow ↔ 렌더 overlaps reason overflow),
     겹침(편집기 상자에 렌더와 같은 D30 규칙을 적용 ↔ 렌더 reason overlap)
  4. 형태 일치도(참고): 밝기 윤곽선(경사 크기) F1 — 색은 CMYK 변환으로 다르므로 보지 않음
기준(PLAN A31): 글자 위치 어긋남이 재단 크기 긴 변의 1%를 넘으면 실패. 글자 높이 비 0.9~1.1. 판정은 같아야 함.

전제: 편집기 화면 글꼴은 실제로 구글 웹 글꼴을 내려받지만 시험 환경은 외부를 막으므로, 대응표(fonts.json)의 서버 TTF를
같은 글꼴 이름(@font-face)으로 브라우저에 넣어 준다(= 웹 글꼴이 서버 글꼴과 같은 글꼴이라는 가정, wave6-R 가정 1).
Chromium이 없으면 건너뛰고 이유를 출력한다(test_editor_stub.browser). 합성 파일만 쓴다.
측정 결과 표: 실행 끝에 출력, DS_CONSISTENCY_OUT=경로 를 주면 JSON으로도 남긴다.
"""
import base64, io, json, os, subprocess, sys

import pytest

import make_fixtures
from conftest import REPO, TOOLS, needs_render
from test_editor_stub import Ctx, Stub, browser, fill_field  # noqa: F401

FONTS = os.path.join(REPO, 'ds-editor', 'fonts.json')
RESULTS = []
POS_TOL_PCT = 1.0          # PLAN A31: 재단 긴 변의 1%
HEIGHT_RATIO = (0.9, 1.1)


# ------------------------------------------------------------ 준비
@pytest.fixture(scope='module')
def stub():
    s = Stub(api=True)
    yield s
    s.close()


def font_faces():
    """대응표의 서버 TTF를 편집기 글꼴 이름(family)으로: 시험 환경에서 구글 웹 글꼴 대신. -> ([(family, 파일 이름, 굵기)], {파일 이름: 경로})"""
    import ds_config
    t = json.load(open(FONTS, encoding='utf8'))
    faces, files = [], {}
    for f in t['fonts']:
        s = f.get('server') or {}
        # 같은 글꼴일 때만(편집기 이름 'Nanum Gothic' = 서버 'NanumGothic'). 나눔바른고딕처럼 화면은 다른 글꼴(Nanum Gothic)로
        # 대신 보이는 항목은 넣지 않는다 — 그 차이도 운영 화면 그대로 재야 하므로
        if not s or s['family'].replace(' ', '').lower() != f['family'].replace(' ', '').lower(): continue
        for k, w in (('regular', 400), ('bold', 700)):
            p = ds_config.find_ttf(s.get(k)) if s.get(k) else None
            if p:
                # 설치된 글꼴을 local()로 쓴다(Chromium의 글꼴 검사기(OTS)가 fonts-nanum의 TTF 파일을 웹 글꼴로는 거부함 — 이 환경에서 확인)
                ps = subprocess.run(['fc-query', '-f', '%{postscriptname}', p], stdout=subprocess.PIPE, timeout=20).stdout.decode().strip()
                if ps:
                    files[os.path.basename(p)] = p
                    faces.append((f['family'], ps, w))
    return faces, files


@pytest.fixture
def editor(browser, stub):
    c = Ctx(browser, stub, login=True)
    faces, files = font_faces()

    def serve(route):
        name = route.request.url.rsplit('/', 1)[-1]
        if name in files:
            return route.fulfill(status=200, body=open(files[name], 'rb').read(), headers={'Content-Type': 'font/ttf'})
        return route.fulfill(status=404, body=b'')
    c.ctx.route('**/__dsfonts/*', serve)
    # FontFace API로 넣는다(초기화 스크립트 시점에는 문서 요소가 없어 <style>을 붙일 수 없음)
    c.ctx.add_init_script("""(() => { for (const [fam, file, w] of %s) {
        try { document.fonts.add(new FontFace(fam, "local('" + file + "')", {weight: String(w)})); } catch (e) {} } })();"""
                          % json.dumps(faces))
    yield c
    c.close()


def ai_template(path, pid):
    import ai_to_ds
    data, info = ai_to_ds.convert(path, 4.0)
    names = [l['name'] for l in data['layers'] if l['kind'] == 'text']
    return {'product_id': pid, 'w': data['w'], 'h': data['h'], 'trim_mm': list(info['area_mm']), 'category': 'banner',
            'sizes_mm': [list(info['area_mm'])], 'bleed_default_mm': 0, 'editable': {'texts': names, 'images': []},
            'layers': data['layers'], 'font_substituted': False}, {}


def psd_template(path, pid, work):
    """ds_batch.work_psd(카탈로그 만들 때와 같은 변환)로 템플릿 JSON + 그림 파일"""
    import ds_batch
    for d in ('layers', 'preview', 'assets'): os.makedirs(os.path.join(work, d), exist_ok=True)
    ds_batch.work_psd(path, work, 'T', 4.0)
    data = json.load(open(os.path.join(work, 'layers', 'T.json'), encoding='utf8'))
    assets, layers = {}, []
    for l in data['layers']:
        l = dict(l)
        if l['kind'] == 'image':
            fn = 'assets/' + os.path.basename(l['src'])
            assets[(pid, fn)] = open(os.path.join(work, l['src']), 'rb').read()
            l['src'] = fn
        layers.append(l)
    from psd_tools import PSDImage
    import render_job
    ppi = render_job.psd_ppi(PSDImage.open(path))
    W, H = data['orig']
    trim = [W / ppi * 25.4, H / ppi * 25.4]
    return {'product_id': pid, 'w': data['w'], 'h': data['h'], 'trim_mm': trim, 'category': 'banner', 'sizes_mm': [trim],
            'bleed_default_mm': 0, 'editable': {'texts': [l['name'] for l in layers if l['kind'] == 'text'], 'images': []},
            'layers': layers, 'font_substituted': data.get('font_substituted') is True}, assets


def run_preview(src_type, src, texts, tmp):
    jp, rp = os.path.join(tmp, 'job.json'), os.path.join(tmp, 'r.json')
    job = {'source': {'type': src_type, 'path': src}, 'edits': {'texts': texts}, 'print': {'bleed_mm': 0}}
    with open(jp, 'w', encoding='utf8') as f: json.dump(job, f, ensure_ascii=False)
    env = dict(os.environ, DS_PREVIEW_WATERMARK='', DS_OVERLAP_ACTION='hold')
    r = subprocess.run([sys.executable, '-I', os.path.join(TOOLS, 'render_job.py'), jp, '--preview', '--out', os.path.join(tmp, 'pv'),
                        '--result-json', rp], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, timeout=600)
    res = json.load(open(rp, encoding='utf8')) if os.path.exists(rp) else None
    assert res and res['status'] == 'preview', r.stdout.decode('utf8', 'replace')
    return res


def editor_state(pg, png_w):
    """편집기 캔버스 그림(긴 변 = 미리보기와 같은 화소) + 글자 개체 상자(템플릿 좌표) + 편집기 판정"""
    pg.evaluate('window.__ds.canvas.discardActiveObject(); window.__ds.canvas.renderAll()')
    sz = pg.evaluate('window.__ds.getSize()')
    url = pg.evaluate('(m) => window.__ds.canvas.toDataURL({format: "png", multiplier: m})', png_w / (sz['w'] * sz['zoom']))
    from PIL import Image
    im = Image.open(io.BytesIO(base64.b64decode(url.split(',', 1)[1]))).convert('RGB')
    boxes = pg.evaluate("""() => { const out = {};
      window.__ds.canvas.getObjects().forEach(o => { if (o.dsName && (o.type === 'textbox' || o.type === 'i-text' || o.type === 'text')) {
        o.setCoords(); const p = o.getCoords(), xs = p.map(q => q.x), ys = p.map(q => q.y);
        out[o.dsName] = {box: [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)], font: o.fontFamily, weight: o.fontWeight,
                         size: o.fontSize, sx: o.scaleX}; } });
      return out; }""")
    issues = pg.evaluate('window.__ds.getEditIssues()')
    return im, sz, boxes, issues


# ------------------------------------------------------------ 측정
def ink_box(a, region, bg, exclude=()):
    """region(화소 x0,y0,x1,y1) 안에서 배경색과 다른 화소의 경계 -> (x0,y0,x1,y1) 또는 None.
    exclude: 빼고 볼 사각형(바꾸지 않은 다른 글자 칸 — 두 그림에서 같은 자리)"""
    import numpy as np
    x0, y0, x1, y1 = [int(round(v)) for v in region]
    h, w = a.shape[:2]
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
    sub = a[y0:y1, x0:x1].astype(int)
    m = np.abs(sub - np.asarray(bg)).max(axis=2) > 60
    for ex in exclude:
        ex0, ey0, ex1, ey1 = [int(round(v)) for v in ex]
        m[max(0, ey0 - y0):max(0, ey1 - y0), max(0, ex0 - x0):max(0, ex1 - x0)] = False
    if not m.any(): return None
    ys, xs = np.where(m)
    return (x0 + xs.min(), y0 + ys.min(), x0 + xs.max() + 1, y0 + ys.max() + 1)


def edge_f1(a, b):
    """밝기 윤곽선 일치도(F1, 2화소 허용)"""
    import numpy as np
    from PIL import Image, ImageFilter

    def edges(x):
        g = np.asarray(Image.fromarray(x.astype('uint8')).convert('L')).astype(float)
        gx, gy = np.zeros_like(g), np.zeros_like(g)
        gx[:, 1:-1] = g[:, 2:] - g[:, :-2]; gy[1:-1, :] = g[2:, :] - g[:-2, :]
        return np.hypot(gx, gy) > 40

    def dil(m):
        return np.asarray(Image.fromarray((m * 255).astype('uint8')).filter(ImageFilter.MaxFilter(5))) > 0
    ea, eb = edges(a), edges(b)
    if not ea.any() or not eb.any(): return 0.0
    p = (ea & dil(eb)).sum() / ea.sum(); r = (eb & dil(ea)).sum() / eb.sum()
    return float(2 * p * r / (p + r)) if p + r else 0.0


def d30_overlaps(boxes, edited, orig_boxes, min_pct=5.0):
    """render_ai와 같은 D30 규칙: 바꾼 상자가 다른 글자 상자와 새로 겹친 면적이 바꾼 상자 면적의 min_pct% 넘으면 겹침"""
    area = lambda q: max(0.0, q[2] - q[0]) * max(0.0, q[3] - q[1])
    inter = lambda p, q: area((max(p[0], q[0]), max(p[1], q[1]), min(p[2], q[2]), min(p[3], q[3])))
    out = set()
    for n in edited:
        A = area(boxes[n]) or 1.0
        for nm in boxes:
            if nm == n: continue
            grow = inter(boxes[n], boxes[nm]) - inter(orig_boxes[n], orig_boxes[nm])
            if grow > A * min_pct / 100.0: out.add(n)
    return out


def compare(case, kind, tpl, assets, src, edits, editor, stub, tmp, expect=None):
    """한 사례를 재서 RESULTS에 넣고 dict로 돌려준다"""
    import numpy as np
    pid = tpl['product_id']
    stub.templates[pid] = tpl
    stub.assets.update(assets)
    pg = editor.page('?product=' + pid)
    assert pg.evaluate('window.__ds.getMode()') == 'template', '템플릿 모드로 열리지 않음'
    _, _, orig_boxes, _ = editor_state(pg, 600)
    for n, t in edits.items():
        fill_field(pg, n, t)
    assert pg.evaluate('window.__ds.getEdits()')['texts'] == [{'name': n, 'text': t} for n, t in edits.items()]
    res = run_preview(kind, src, [{'name': n, 'text': t} for n, t in edits.items()], str(tmp))
    from PIL import Image
    pr = np.asarray(Image.open(res['preview_png']).convert('RGB')).astype(int)
    im, sz, boxes, issues = editor_state(pg, res['png_w'])
    ed = np.asarray(im.resize((res['png_w'], res['png_h']))).astype(int)
    pg.close()
    tw, th = tpl['trim_mm']
    long_mm = max(tw, th)
    kx = res['png_w'] / tw                                      # 화소/mm (도련 0: 그림 전체 = 재단)
    t2mm = lambda b: [b[0] / tpl['w'] * tw, b[1] / tpl['h'] * th, b[2] / tpl['w'] * tw, b[3] / tpl['h'] * th]
    rows = {}
    for n in edits:
        e_mm = t2mm(boxes[n]['box'])
        r_mm = res['fields'][n]['box_mm']
        if kind == 'ai':        # AI: 렌더 상자 = 새 글자 상자(시작점~폭, 아래 끝~글자 크기)
            box_d = max(abs(a - b) for a, b in zip(e_mm, r_mm))
        else:                   # PSD: 렌더 상자 = 레이어 사각형(칸)이라 크기가 아니라 가운데 점을 비교(편집기도 가운데 기준으로 놓음)
            box_d = max(abs((e_mm[0] + e_mm[2]) - (r_mm[0] + r_mm[2])) / 2, abs((e_mm[1] + e_mm[3]) - (r_mm[1] + r_mm[3])) / 2)
        # 잉크: 두 상자를 합친 곳을 가로 25%·세로 10%(글자 높이 기준) 넓혀 찾되 바꾸지 않은 다른 글자 칸은 뺀다
        u = [min(e_mm[0], r_mm[0]), min(e_mm[1], r_mm[1]), max(e_mm[2], r_mm[2]), max(e_mm[3], r_mm[3])]
        hh = u[3] - u[1]
        reg = [(u[0] - 0.25 * hh) * kx, (u[1] - 0.1 * hh) * kx, (u[2] + 0.25 * hh) * kx, (u[3] + 0.1 * hh) * kx]
        excl = [[v * kx for v in t2mm(b['box'])] for nm, b in boxes.items() if nm not in edits]
        bg_e = tuple(np.median(ed.reshape(-1, 3), axis=0)); bg_p = tuple(np.median(pr.reshape(-1, 3), axis=0))
        ie, ip = ink_box(ed, reg, bg_e, excl), ink_box(pr, reg, bg_p, excl)
        ink_d = hr = None
        if ie and ip:
            ink_d = max(abs(a - b) for a, b in zip(ie, ip)) / kx
            hr = (ie[3] - ie[1]) / float(max(1, ip[3] - ip[1]))
        rows[n] = {'box_diff_mm': round(box_d, 2), 'ink_diff_mm': None if ink_d is None else round(ink_d, 2),
                   'ink_height_ratio': None if hr is None else round(hr, 3), 'editor_box_mm': [round(v, 2) for v in e_mm], 'print_box_mm': r_mm,
                   'editor_font': '%s %s' % (boxes[n]['font'], boxes[n]['weight'])}
    e_over = {i['name'] for i in issues if i.get('code') == 'overflow'}
    r_over = {o['name'] for o in res['overlaps'] if o['reason'] == 'overflow'}
    r_ovl = {o['name'] for o in res['overlaps'] if o['reason'] == 'overlap'}
    e_ovl = d30_overlaps({n: t2mm(b['box']) for n, b in boxes.items()}, edits, {n: t2mm(b['box']) for n, b in orig_boxes.items()}) \
        if kind == 'ai' else set()
    out = {'case': case, 'kind': kind, 'long_mm': round(long_mm, 1), 'tol_mm': round(long_mm * POS_TOL_PCT / 100, 2), 'fields': rows,
           'overflow': {'editor': sorted(e_over), 'print': sorted(r_over)}, 'overlap': {'editor': sorted(e_ovl), 'print': sorted(r_ovl)},
           'edge_f1': round(edge_f1(ed, pr), 3), 'preview_seconds': res['seconds']}
    out['pass'] = {
        'position': all(r['box_diff_mm'] <= out['tol_mm'] and (r['ink_diff_mm'] is None or r['ink_diff_mm'] <= out['tol_mm']) for r in rows.values()),
        'size': all(r['ink_height_ratio'] is None or HEIGHT_RATIO[0] <= r['ink_height_ratio'] <= HEIGHT_RATIO[1] for r in rows.values()),
        'overflow': e_over == r_over, 'overlap': e_ovl == r_ovl if kind == 'ai' else None}
    if expect:
        for k, v in expect.items():
            assert set(out[k]['print']) == set(v), (k, out[k])
    RESULTS.append(out)
    if os.environ.get('DS_SHOTS'):
        os.makedirs(os.environ['DS_SHOTS'], exist_ok=True)
        Image.fromarray(np.vstack([ed, pr]).astype('uint8')).save(os.path.join(os.environ['DS_SHOTS'], 'a31-%s.png' % case))
    return out


def check(out):
    """PLAN A31 기준. 실패하면 무엇이 어긋났는지 숫자로"""
    assert out['pass']['overflow'], ('넘침 판정 불일치', out['overflow'])
    if out['pass']['overlap'] is not None:
        assert out['pass']['overlap'], ('겹침 판정 불일치', out['overlap'])
    assert out['pass']['position'], ('글자 위치 어긋남(기준 %smm)' % out['tol_mm'], out['fields'])
    assert out['pass']['size'], ('글자 크기 비', out['fields'])


# ------------------------------------------------------------ 사례
OVL_LINES = [('여름 세일', 24.0, 30.0, 30.0, (0, 0, 0, 1)), ('SALE', 24.0, 150.0, 30.0, (0, 1, 1, 0))]


@pytest.fixture(scope='module')
def files(tmp_path_factory):
    d = tmp_path_factory.mktemp('a31')
    ai = make_fixtures.make_ai(str(d / 'c.ai'))
    ovl = make_fixtures.make_ai(str(d / 'ovl.ai'), lines=OVL_LINES)
    psd = str(d / 'c.psd')
    has = make_fixtures.make_psd(psd)
    return {'dir': d, 'ai': ai, 'ovl': ovl, 'psd': psd if has else None}


AI_CASES = [  # (사례, 파일, 편집, 렌더 판정 기대)
    ('ai-short', 'ai', {'텍스트 1': '여유 한잔'}, {'overflow': [], 'overlap': []}),
    ('ai-long', 'ai', {'텍스트 1': '커피 한잔의 여유와 행복한 오후의 시간'}, {'overflow': ['텍스트 1']}),
    ('ai-overlap', 'ovl', {'텍스트 1': '여름 맞이 특별 할인 대잔치 세일'}, {'overflow': ['텍스트 1'], 'overlap': ['텍스트 1']}),
]


@needs_render
@pytest.mark.parametrize('case, which, edits, expect', AI_CASES, ids=[c[0] for c in AI_CASES])
def test_ai_screen_matches_print(case, which, edits, expect, files, editor, stub, tmp_path):
    tpl, assets = ai_template(files[which], 'C' + case.replace('-', '').upper()[:20])
    out = compare(case, 'ai', tpl, assets, files[which], edits, editor, stub, tmp_path, expect)
    check(out)


# 지금 통과하지 못하는 사례(PLAN A31: 고치지 않고 목록으로 보고, wave6-R): 편집기가 PSD 글자를 처음 열 때 원본 글자 칸 폭에 맞춰
# 최대 125%까지 키우는데(app.js buildLayer "원본 글자 폭에 맞춰 크기를 보정") 렌더는 넘칠 때 줄이기만 한다 -> 화면 글자가 약 24% 크고 위치가 어긋남.
PSD_KNOWN = pytest.mark.xfail(reason='알려진 불일치: 편집기는 PSD 글자를 칸 폭까지 키움(최대 125%), 렌더는 줄이기만 — 편집기 담당 수정 대상', strict=False)
PSD_CASES = [
    pytest.param('psd-short', {'title': '세일'}, {'overflow': []}, marks=PSD_KNOWN, id='psd-short'),
    pytest.param('psd-long', {'title': '봄맞이 특별 할인 대잔치 세일 행사'}, {'overflow': ['title']}, marks=PSD_KNOWN, id='psd-long'),
]


@needs_render
@pytest.mark.parametrize('case, edits, expect', PSD_CASES)
def test_psd_screen_matches_print(case, edits, expect, files, editor, stub, tmp_path):
    if not files['psd']: pytest.skip('합성 PSD에 글자 레이어를 만들지 못함(psd-tools)')
    tpl, assets = psd_template(files['psd'], 'C' + case.replace('-', '').upper(), str(tmp_path / 'tpl'))
    out = compare(case, 'psd', tpl, assets, files['psd'], edits, editor, stub, tmp_path, expect)
    check(out)


# A23 완료 기준: 대응표의 서버 글꼴마다 같은 글자를 편집기와 서버 렌더로 그렸을 때 글자 폭 차이 2% 이하
def _server_ttf_fonts():
    t = json.load(open(FONTS, encoding='utf8'))
    return [(f['id'], f['match'][0]) for f in t['fonts'] if f.get('server') and f['server'].get('regular')]


WIDTH_KNOWN = {'nanum-barun-gothic': '편집기 화면은 나눔바른고딕 대신 Nanum Gothic(fonts.json family)으로 보임 — 다른 글꼴이라 폭이 다름'}


@needs_render
@pytest.mark.parametrize('font_id, src_name', _server_ttf_fonts(), ids=[x[0] for x in _server_ttf_fonts()])
def test_text_width_per_font(font_id, src_name, files, editor, stub, tmp_path):
    src = make_fixtures.make_ai(str(tmp_path / 'f.ai'), font_name=src_name)
    tpl, assets = ai_template(src, 'CW' + font_id.replace('-', '').upper()[:20])
    out = compare('width-' + font_id, 'ai', tpl, assets, src, {'텍스트 1': '한잔 ABC 123'}, editor, stub, tmp_path)
    f = out['fields']['텍스트 1']
    we = f['editor_box_mm'][2] - f['editor_box_mm'][0]
    wp = f['print_box_mm'][2] - f['print_box_mm'][0]
    out['width_diff_pct'] = round(100 * abs(we - wp) / wp, 2)
    if font_id in WIDTH_KNOWN and out['width_diff_pct'] > 2.0:
        pytest.xfail('%s: 폭 차이 %.2f%%' % (WIDTH_KNOWN[font_id], out['width_diff_pct']))
    assert out['width_diff_pct'] <= 2.0, (font_id, we, wp, f['editor_font'])


def test_zz_report():
    """측정 표(앞 시험들의 결과). 실패한 사례도 여기 숫자로 남는다(PLAN A31: 고치지 말고 목록으로 보고)"""
    if not RESULTS: pytest.skip('측정한 사례 없음(Chromium·Ghostscript 없음 또는 앞 시험 건너뜀)')
    print('\nA31 화면-인쇄 비교 (허용: 위치 %.0f%% of 긴 변, 글자 높이 비 %.1f~%.1f)' % (POS_TOL_PCT, HEIGHT_RATIO[0], HEIGHT_RATIO[1]))
    print('%-11s %-9s %8s %8s %8s %6s  %-22s %-22s %6s' % ('사례', '칸', '상자차mm', '잉크차mm', '높이비', '허용mm', '넘침(편집기/인쇄)', '겹침(편집기/인쇄)', '윤곽F1'))
    for r in RESULTS:
        for n, f in r['fields'].items():
            print('%-11s %-9s %8s %8s %8s %6s  %-22s %-22s %6s' % (
                r['case'], n, f['box_diff_mm'], f['ink_diff_mm'], f['ink_height_ratio'], r['tol_mm'],
                '%s/%s' % (','.join(r['overflow']['editor']) or '-', ','.join(r['overflow']['print']) or '-'),
                '%s/%s' % (','.join(r['overlap']['editor']) or '-', ','.join(r['overlap']['print']) or '-') if r['kind'] == 'ai' else '(PSD 검사 없음)',
                r['edge_f1']))
    for r in RESULTS:
        if 'width_diff_pct' in r:
            print('글자 폭(A23): %-22s 편집기 %s, 폭 차이 %.2f%% (기준 2%%)' % (r['case'], r['fields']['텍스트 1']['editor_font'], r['width_diff_pct']))
    if os.environ.get('DS_CONSISTENCY_OUT'):
        with open(os.environ['DS_CONSISTENCY_OUT'], 'w', encoding='utf8') as f:
            json.dump(RESULTS, f, ensure_ascii=False, indent=1)
