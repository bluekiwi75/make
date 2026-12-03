"""wave7 편집기: 화면 = 인쇄 규칙 맞추기.
- PSD 글자: 템플릿 모드에서 렌더(render_job.py FIT_JS)처럼 원래 크기로 놓고 글자 칸보다 넓을 때만 줄인다(키우지 않음, 최소 60%).
- fonts.json 선택 항목 width_adjust(화면 글꼴이 인쇄 글꼴과 다를 때 가로 배율), 서버 TTF 없는 글꼴(노토 산스)의 AI 글자는 대체 글꼴로.
- 웹 글꼴이 템플릿을 연 뒤 늦게 도착해도 Fabric 글자 폭 캐시를 비우고 다시 맞춘다(줄바꿈·폭 어긋남 없음).
- 편집기 기본 크기 한도 sizeMaxLongMm 5000(서버 값이 우선)."""
import json, os, subprocess

import pytest

from test_editor_stub import Ctx, EDITOR, browser, stub, fill_field  # noqa: F401

OBJS = """() => window.__ds.canvas.getObjects().filter(o => o.type === 'textbox').map(o => ({
  name: o.dsName, family: o.fontFamily, fs: o.fontSize, sx: o.scaleX, lines: o._textLines.length,
  w: o.calcTextWidth() * o.scaleX, bw: o.width, left: o.left }))"""


def tpl(pid, layers, editable=None, w=1200, h=400):
    return {'product_id': pid, 'w': w, 'h': h, 'trim_mm': [300.0, 100.0], 'category': 'banner', 'sizes_mm': [[300.0, 100.0]],
            'bleed_default_mm': 0, 'editable': {'texts': editable if editable is not None else [l['name'] for l in layers if l['kind'] == 'text'],
                                                 'images': []}, 'layers': layers, 'font_substituted': False}


def ai_text(name, text, font, x=40, y=40, w=400, size=40):
    return {'kind': 'text', 'name': name, 'text': text, 'font': font, 'x': x, 'y': y, 'w': w, 'size': size, 'fill': '#000000'}


def psd_text(name, text, font, cx=600, cy=200, w=400, size=40):
    return {'kind': 'text', 'name': name, 'text': text, 'font': font, 'cx': cx, 'cy': cy, 'w': w, 'h': size, 'size': size, 'angle': 0,
            'fill': '#000000'}


@pytest.fixture
def member(browser, stub):
    c = Ctx(browser, stub, login=True)
    yield c
    c.close()


def objs(pg):
    return {o['name']: o for o in pg.evaluate(OBJS)}


def open_tpl(c, stub, t):
    stub.templates[t['product_id']] = t
    pg = c.page('?product=' + t['product_id'])
    assert pg.evaluate('window.__ds.getMode()') == 'template'
    return pg


# ---------------------------------------------------------------- 1. PSD 글자 크기 = 렌더 규칙
def test_psd_text_not_enlarged_only_shrunk(member, stub):
    t = tpl('W7PSD', [psd_text('짧은', '세일', 'NanumGothicBold', cy=100, w=900),            # 칸이 넓음: 전에는 최대 125%로 키움
                      psd_text('긴', '아주 긴 글자 칸 넘치는 문장', 'NanumGothicBold', cy=300, w=200)])   # 칸보다 넓음: 줄임(최소 60%)
    pg = open_tpl(member, stub, t)
    o = objs(pg)
    assert o['짧은']['fs'] == 40, o['짧은']                    # 키우지 않음
    assert abs(o['긴']['fs'] - 24) < 0.01, o['긴']             # 60%까지만
    assert o['짧은']['lines'] == 1 and o['긴']['lines'] == 1
    iss = pg.evaluate('window.__ds.getEditIssues()')
    assert [i['name'] for i in iss if i.get('code') == 'overflow'] == ['긴'], iss
    # 새 글자가 칸에 들어가면 원래 크기, 넘치면 칸 폭에 맞춰 줄임(렌더 FIT_JS와 같은 비교 대상 = 칸 폭)
    fill_field(pg, '짧은', '봄맞이 할인')
    assert objs(pg)['짧은']['fs'] == 40
    fill_field(pg, '긴', '짧게')
    o = objs(pg)['긴']
    assert o['fs'] == 40 and o['lines'] == 1, o
    assert not [i for i in pg.evaluate('window.__ds.getEditIssues()') if i.get('code') == 'overflow']
    fill_field(pg, '긴', '조금 긴 글자')                       # 칸(200) 보다 약간 넓음 -> 칸 폭에 맞게
    o = objs(pg)['긴']
    assert 24 < o['fs'] < 40 and abs(o['w'] - 200) < 3, o
    assert not pg.errors


# ---------------------------------------------------------------- 2. 글꼴 대응표: width_adjust, TTF 없는 글꼴의 AI 글자
def test_width_adjust_and_ai_ttf_rule(member, stub):
    t = tpl('W7FONT', [ai_text('바른', '한잔 ABC 123', 'NanumBarunGothic', y=40),
                       ai_text('노토AI', '노토 글자', 'NotoSansCJKkr-Regular', y=140),
                       psd_text('노토PSD', '노토 글자', 'NotoSansCJKkr-Regular', cy=300),
                       ai_text('고딕', '나눔 글자', 'NanumGothic', y=240)])
    pg = open_tpl(member, stub, t)
    o = objs(pg)
    adj = next(f for f in json.load(open(os.path.join(EDITOR, 'fonts.json'), encoding='utf8'))['fonts']
               if f['id'] == 'nanum-barun-gothic')['width_adjust']
    assert o['바른']['family'] == 'Nanum Gothic' and abs(o['바른']['sx'] - adj) < 1e-9, o['바른']
    assert o['고딕']['sx'] == 1
    # 노토 산스: 서버 TTF가 없어 AI 글자는 렌더처럼 대체 글꼴(나눔고딕), PSD 글자는 서버 글꼴 이름이 있으므로 그대로
    assert o['노토AI']['family'] == 'Nanum Gothic', o['노토AI']
    assert o['노토PSD']['family'] == 'Noto Sans KR', o['노토PSD']
    keys = pg.get_attribute('#notice', 'data-keys').split()
    assert 'subst' in keys and 'screenfont' in keys, keys
    # 2인자 mapFont(기존 계약)는 그대로: 인쇄 경로라도 TTF 조건은 보지 않음
    assert pg.evaluate("window.__ds.mapFont('NotoSansCJKkr-Regular', true)")['family'] == 'Noto Sans KR'
    # 편집해도 배율 유지(맞춤 k × width_adjust)
    fill_field(pg, '바른', '한잔')
    assert abs(objs(pg)['바른']['sx'] - adj) < 1e-9
    assert not pg.errors


def test_width_adjust_out_of_range_ignored(member, stub):
    src = json.load(open(os.path.join(EDITOR, 'fonts.json'), encoding='utf8'))
    for f in src['fonts']:
        if f['id'] == 'nanum-barun-gothic': f['width_adjust'] = 5
    member.ctx.route('**/fonts.json', lambda r: r.fulfill(status=200, body=json.dumps(src), headers={'Content-Type': 'application/json'}))
    pg = open_tpl(member, stub, tpl('W7ADJ', [ai_text('바른', '한잔', 'NanumBarunGothic')]))
    assert objs(pg)['바른']['sx'] == 1
    notice = pg.get_attribute('#notice', 'data-keys') or ''
    assert 'screenfont' not in notice.split()


# ---------------------------------------------------------------- 3. 늦게 도착한 웹 글꼴
def _ps_name(fn):
    p = os.path.join('/usr/share/fonts/truetype/nanum', fn)
    if not os.path.exists(p): return None
    try:
        return subprocess.run(['fc-query', '-f', '%{postscriptname}', p], stdout=subprocess.PIPE, timeout=20).stdout.decode().strip() or None
    except Exception:
        return None


LATE = [ai_text('제목', '커피 한잔의 여유와 행복', 'NanumMyeongjo', w=420), psd_text('고정', '고정된 글자 칸 문장', 'NanumMyeongjo', w=420),
        psd_text('칸', '여유 한잔 커피', 'NanumMyeongjo', cy=320, w=420)]


def test_late_webfont_relayout(browser, stub):
    """웹 글꼴(나눔명조)이 템플릿을 연 뒤 도착: 캐시를 비우고 다시 맞춰, 처음부터 글꼴이 있던 화면과 같은 폭·한 줄이어야 한다."""
    ps = _ps_name('NanumMyeongjo.ttf')
    if not ps: pytest.skip('시스템에 NanumMyeongjo.ttf 없음(fonts-nanum)')
    add = "(ps) => { const f = new FontFace('Nanum Myeongjo', \"local('\" + ps + \"')\", {weight: '400'}); document.fonts.add(f); return f.load().then(() => 1); }"
    t = tpl('W7LATE', LATE, editable=['제목', '칸'])
    stub.templates[t['product_id']] = t
    # 기준: 글꼴이 처음부터 있음
    ref = Ctx(browser, stub, login=True)
    try:
        ref.ctx.add_init_script("""(() => { try { document.fonts.add(new FontFace('Nanum Myeongjo', "local('%s')", {weight: '400'})); } catch (e) {} })();""" % ps)
        pg = ref.page('?product=W7LATE')
        pg.wait_for_timeout(400)
        want = objs(pg)
    finally:
        ref.close()
    c = Ctx(browser, stub, login=True)
    try:
        pg = c.page('?product=W7LATE')
        before = objs(pg)
        assert pg.evaluate("document.fonts.check('400 20px \"Nanum Myeongjo\"')") in (True, False)
        assert any(abs(before[n]['w'] - want[n]['w']) > 2 for n in want), (before, want)    # 시험이 의미 있음: 글꼴 전후 폭이 다름
        pg.evaluate(add, ps)
        pg.wait_for_timeout(600)          # loadingdone -> 100ms 묶음 -> 다시 계산
        after = objs(pg)
        for n in want:
            assert after[n]['lines'] == 1, (n, after[n])
            assert abs(after[n]['w'] - want[n]['w']) < 1.0, (n, after[n], want[n])
            assert abs(after[n]['fs'] - want[n]['fs']) < 0.01, (n, after[n], want[n])
        # 늦게 온 뒤 편집해도 기준과 같음
        fill_field(pg, '제목', '커피 한잔의 여유와 행복한 오후')
        assert objs(pg)['제목']['lines'] == 1
        assert not pg.errors
    finally:
        c.close()


def test_late_font_css_reloads_canvas_fonts(browser, stub):
    """fontCss로 붙인 CSS가 늦게 도착(onload)해도 캔버스에 쓰인 모든 글꼴을 불러온 뒤 다시 계산한다(기본 글꼴만이 아니라)."""
    ps = _ps_name('NanumMyeongjo.ttf')
    if not ps: pytest.skip('시스템에 NanumMyeongjo.ttf 없음(fonts-nanum)')
    t = tpl('W7CSS', LATE, editable=['제목', '칸'])
    stub.templates[t['product_id']] = t
    css = "@font-face{font-family:'Nanum Myeongjo';font-weight:400;src:local('%s')}" % ps
    c = Ctx(browser, stub, login=True, config={'fontCss': '/__late/fonts.css'})
    held = []

    def late(route):
        held.append(route)
    c.ctx.route('**/__late/fonts.css', late)
    try:
        pg = c.ctx.new_page()
        pg.errors = []
        pg.on('pageerror', lambda e: pg.errors.append(str(e)))
        pg.goto(stub.url + 'index.html?product=W7CSS')
        pg.wait_for_function("document.body.dataset.ready === '1'", timeout=20000)
        pg.wait_for_timeout(300)
        before = objs(pg)
        assert held, 'CSS 요청을 붙잡지 못함'
        held[0].fulfill(status=200, body=css, headers={'Content-Type': 'text/css'})
        pg.wait_for_timeout(800)
        after = objs(pg)
        assert any(abs(before[n]['w'] - after[n]['w']) > 2 for n in after), (before, after)
        assert all(after[n]['lines'] == 1 for n in after), after
        assert pg.evaluate("document.fonts.check('400 20px \"Nanum Myeongjo\"')")
        assert not pg.errors
    finally:
        c.close()


# ---------------------------------------------------------------- 4. 크기 한도 기본값
def test_size_max_long_default_5000(browser, stub):
    c = Ctx(browser, stub)
    try:
        pg = c.page()
        assert pg.evaluate('window.DS_CONFIG.sizeMaxLongMm') == 5000
        src = open(os.path.join(EDITOR, 'app.js'), encoding='utf8').read()
        assert 'sizeMaxLongMm: 5000' in src and 'sizeMaxLongMm: 10000' not in src
    finally:
        c.close()
