#!/usr/bin/env python3
"""디스(DS) 인쇄 작업 1건 처리: 작업 명세(job.json) + 원본(AI/PSD) -> 인쇄용 CMYK PDF -> 자동 검사 -> endprintfile 저장

사용:
  python3 -I tools/render_job.py job.json --out endprintfile [--work 임시폴더] [--result-json 결과.json]

필요: pypdf, pdfplumber, reportlab(AI 글자), numpy, pillow, psd-tools + playwright(PSD), ghostscript, poppler-utils(pdfinfo/pdffonts/pdfimages)
원본 파일은 읽기만 하며 수정하지 않습니다.

job.json 예 (로컬 작업기가 만든다. 회원 입력은 ds_spec.validate를 거친 뒤 ds_spec.to_render_job으로 바뀐다):
{
  "job_id": "DS-20261203-0123456789AB",
  "source": {"type": "ai", "path": "/원본/677252W.ai"},
  "size": {"w_mm": 1800},
  "edits": {"texts": [{"name": "텍스트 2", "text": "차 한잔의 여유"}],
            "images": [{"name": "Layer 1", "file": "/작업폴더/assets/A1234abcd.png"}]},
  "print": {"bleed_mm": 3, "marks": false}
}
처리 순서:
  1) 합성: AI는 원본 PDF 내용 그대로 + 바꾼 글자만 덮어쓰기, PSD는 레이어를 Chromium(네트워크·스크립트 차단)으로 재단 크기에 조립
  2) 색 준비(A05, A06): RGB 순검정 글자·선 -> K 단독, 나머지 RGB(벡터·그림) -> 설정된 ICC로 CMYK (이미 CMYK인 값은 그대로)
  3) 배치(A07, A08, A10): 배율(size), 도련 채우기(원본 바깥 그림 또는 거울 확장), 재단선 포함본 여백·재단선·발급번호
  4) Ghostscript: CMYK, 글자 윤곽선(D06), x1a면 PDF 1.3(투명도가 있으면 평탄화)
  5) 마무리: Trim/BleedBox, 출력 의도(OutputIntent), 문서 정보(발급번호, DS, 시각), 자동 검사
- print에서는 bleed_mm, marks만 읽는다. 잉크 한도·ICC·최소 해상도·윤곽선화 등은 ds_config(서버 설정)에서 정해진다.
- 결과 PDF: 글자는 윤곽선(글꼴 0개, D06), 문서 정보는 발급번호·DS·만든 시각만 남기고 원본의 문서 정보·XMP 등은 지운다(D18).
- --result-json: 끝나면(성공·보류·실패·초기 오류 모두) {"job_id","status","folder","pdf","meta","error","retryable"}를 쓴다.
  종료 코드는 ready=0, 그 밖=2. 표준출력의 "작업 … -> 폴더" 문장은 옛 작업기 호환으로 그대로 둔다.
"""
import argparse, datetime, hashlib, html, io, json, math, os, re, resource, shutil, signal, subprocess, sys, tempfile, time, zlib
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ds_config, ds_spec

# 편집기/원본 글꼴 이름 -> 서버에 설치된 글꼴 (fc-list 이름, 굵은 TTF, 보통 TTF). 필요하면 여기에 추가한다.
# TTF가 None인 글꼴(OTF/TTC)은 PSD(Chromium)에서만 쓰고, AI(reportlab)에서는 FALLBACK으로 대체한다.
FONT_MAP = [
    (r'NanumBarunGothic', 'NanumBarunGothic', 'NanumBarunGothicBold.ttf', 'NanumBarunGothic.ttf'),
    (r'NanumGothic', 'NanumGothic', 'NanumGothicBold.ttf', 'NanumGothic.ttf'),
    (r'NanumMyeongjo', 'NanumMyeongjo', 'NanumMyeongjoBold.ttf', 'NanumMyeongjo.ttf'),
    (r'NotoSansCJK|NotoSansKR|Noto Sans CJK|Noto Sans KR', 'Noto Sans CJK KR', None, None),
]
FONT_DIRS = ['/usr/share/fonts/truetype/nanum', '/usr/share/fonts/opentype/noto', os.path.expanduser('~/.fonts')]
# 표에 없는 글꼴의 정해진 대체 글꼴(REVIEW R2). 파일이 없으면 렌더는 명확한 오류로 실패한다.
FALLBACK = ('NanumGothic', 'NanumGothicBold.ttf', 'NanumGothic.ttf')
FALLBACK_FAMILY = FALLBACK[0]
BOLD_RE = re.compile(r'Bold|Black|Heavy|ExtraB|SemiB|DemiB|Demi|Ultra|-B$|_B$', re.I)
MM = 72.0 / 25.4          # 1mm = pt


# 큰 PSD(수백 MB)로 만든 PDF는 이미지 스트림이 pypdf 기본 안전 한도(75MB)를 넘는다.
# 이 프로그램은 자체 제작 파일(원본과 자체 생성 PDF)만 pypdf로 읽으므로 한도를 올린다(회원 그림은 Pillow로만 연다).
import pypdf.filters as _pf
for _k in ('MAX_DECLARED_STREAM_LENGTH', 'MAX_ARRAY_BASED_STREAM_OUTPUT_LENGTH', 'ZLIB_MAX_OUTPUT_LENGTH'):
    setattr(_pf, _k, 4_000_000_000)


class JobError(Exception):
    pass


class RetryableError(JobError):
    """자원 한도(시간·메모리)로 멈춘 경우: 작업기가 다시 시도할 수 있다."""


# 결과 PDF에 남기지 않는 페이지 키(원본 프로그램의 내부 데이터·메타데이터)
PAGE_PRIVATE_KEYS = ('/PieceInfo', '/Metadata', '/Thumb', '/LastModified')


def sh(cmd, timeout=300):
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RetryableError('%s 시간 초과(%d초)' % (cmd[0], timeout))
    if r.returncode != 0:
        raise JobError('%s 실패: %s' % (cmd[0], (r.stderr or b'').decode('utf8', 'replace').strip()[-300:]))
    return r.stdout.decode('utf8', 'replace')


def font_installed(family):
    try:
        out = subprocess.run(['fc-list', family, 'family'], stdout=subprocess.PIPE, timeout=20).stdout.decode('utf8', 'replace')
        return bool(out.strip())
    except Exception:
        return False


def _find_ttf(fn):
    for d in FONT_DIRS:
        if fn and os.path.exists(os.path.join(d, fn)): return os.path.join(d, fn)
    return None


def is_bold(name):
    return bool(BOLD_RE.search(name or ''))


def resolve_font(name, bold=None):
    """원본 글꼴 이름 -> (설치된 글꼴 family, TTF 경로 또는 None, 대체 여부). bold=None이면 이름에서 굵기를 읽는다(R3)."""
    if bold is None: bold = is_bold(name)
    for pat, fam, ttf_b, ttf_r in FONT_MAP:
        if re.search(pat, name or '', re.I):
            ttf = ttf_b if bold else ttf_r
            return fam, (_find_ttf(ttf) if ttf else None), False
    return FALLBACK[0], _find_ttf(FALLBACK[1] if bold else FALLBACK[2]), True


def fmt(v):
    s = ('%.5f' % v).rstrip('0').rstrip('.')
    return '0' if s in ('', '-0') else s


def retag_subset_fonts(pdf):
    """reportlab은 글꼴 부분집합 이름을 늘 AAAAAA+이름으로 짓는다. 따로 만든 덧그림 두 개(바꾼 글자, 재단선 글자)가
    같은 이름의 서로 다른 부분집합을 갖게 되면 Ghostscript가 하나로 보고 글자를 잘못 그린다(시험에서 확인).
    그래서 부분집합 이름 앞 6글자를 무작위로 바꾼다."""
    import secrets, string
    from pypdf import PdfWriter
    from pypdf.generic import NameObject
    tag = ''.join(secrets.choice(string.ascii_uppercase) for _ in range(6))
    w = PdfWriter(clone_from=pdf)
    for obj in w._objects:
        o = obj.get_object() if obj is not None else None
        if not hasattr(o, 'keys'): continue
        for key in ('/BaseFont', '/FontName'):
            v = o.get(key)
            if v is not None and re.match(r'/[A-Z]{6}\+', str(v)):
                o[NameObject(key)] = NameObject('/' + tag + str(v)[7:])
    with open(pdf, 'wb') as f: w.write(f)


# ------------------------------------------------------------ AI
def render_ai(job, work, warns, checks, cfg):
    """-> (합성 PDF, 재단 사각형(PDF 좌표), 재단 mm, 정보). 페이지 크기는 원본 그대로 두고 배치는 layout_page가 한다."""
    import ai_to_ds
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import DecodedStreamObject, NameObject
    from reportlab.pdfgen import canvas as rl
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    src = job['source']['path']
    with open(src, 'rb') as f:
        if not f.read(8).startswith(b'%PDF'):
            raise JobError('PDF 호환 없이 저장된 AI입니다 (AI 저장 시 "PDF 호환 파일 만들기" 필요)')
    data, info = ai_to_ds.convert(src, 4.0)
    x0, t0, x1, b1 = info['area_pt']
    texts = {l['name']: l for l in data['layers'] if l['kind'] == 'text'}
    edits = {e['name']: e for e in job.get('edits', {}).get('texts', [])}
    for n in edits:
        if n not in texts: raise JobError('편집 대상 글자를 찾을 수 없습니다: %s' % n)
    if job.get('edits', {}).get('images'):
        warns.append('AI의 그림 교체는 아직 지원하지 않아 무시했습니다')

    reader = PdfReader(src)
    page = reader.pages[0]
    mb = [float(v) for v in page.mediabox]
    stream = page.get_contents().get_data().decode('latin1')
    pat = re.compile(r'(\[[^\]]*\]|<[0-9A-Fa-f\s]*>)\s*(T[jJ])')
    ms = list(pat.finditer(stream))
    if len(ms) != info['segs']:
        raise JobError('글자 구조를 해석하지 못했습니다 (%d != %d)' % (len(ms), info['segs']))
    hide = set(i for n in edits for i in texts[n]['segs'])
    for i in sorted(hide, reverse=True):          # 교체할 글자는 "보이지 않게"(Tr 3): 뒤따르는 글자 위치가 유지된다
        m = ms[i]
        stream = stream[:m.start()] + '3 Tr ' + stream[m.start():m.end()] + ' 0 Tr' + stream[m.end():]
    # 원본 AI의 페이지 부속 정보(일러스트레이터 자체 데이터, 축소판, 페이지 XMP)는 가져가지 않는다:
    # 제작자 이름·PC 경로가 들어 있을 수 있다(D18, A09).
    for key in PAGE_PRIVATE_KEYS:
        if key in page: del page[key]
    w = PdfWriter(); page = w.add_page(page)
    st = DecodedStreamObject(); st.set_data(stream.encode('latin1'))
    page[NameObject('/Contents')] = w._add_object(st)

    # 새 글자를 원본 위치에 원본 색으로 덮어쓰기 (reportlab, TrueType)
    ov_path = os.path.join(work, 'overlay.pdf')
    c = rl.Canvas(ov_path, pagesize=(mb[2] - mb[0], mb[3] - mb[1]))
    c.translate(-mb[0], -mb[1])
    reg = {}
    min_scale = cfg['text_min_scale_pct']
    for n, e in edits.items():
        l = texts[n]
        fam, ttf, subst = resolve_font(l['font'])
        if not ttf:                         # 표에는 있으나 TTF가 아닌 글꼴(예: Noto CJK OTF) -> 정해진 대체 글꼴
            fam, ttf, subst = FALLBACK[0], _find_ttf(FALLBACK[1] if is_bold(l['font']) else FALLBACK[2]), True
        if not ttf:
            raise JobError('대체 글꼴 파일(%s)을 찾지 못했습니다: fonts-nanum 설치 필요' % FALLBACK[2])
        if ttf not in reg:
            f = TTFont(os.path.basename(ttf), ttf); pdfmetrics.registerFont(f); reg[ttf] = (os.path.basename(ttf), f)
        fn, font = reg[ttf]
        txt = e['text']
        # 글꼴에 없는 글자는 빈칸으로 나온다 -> 보류(R1)
        cmap = font.face.charToGlyph
        miss = sorted({ch for ch in txt if not ch.isspace() and ord(ch) not in cmap})
        if miss:
            checks.append(('글꼴에 없는 글자', 'fail', '%s: %s (%s)' % (n, ' '.join('U+%04X' % ord(ch) for ch in miss[:8]), fam)))
        lines = txt.split('\n')
        size = l['size_pt']
        wid = max(pdfmetrics.stringWidth(s, fn, size) for s in lines)
        scale = 100.0
        if e.get('fit', True) and wid > l['w_pt'] and l['w_pt'] > 0:
            scale = max(min_scale, 100.0 * l['w_pt'] / wid)   # 원본 글자 폭보다 길면 가로로 줄임(최대 min_scale%)
        if l['w_pt'] > 0 and wid * scale / 100 > l['w_pt'] * 1.02:
            checks.append(('글자 넘침', 'fail', '%s: %.0f%%로 줄여도 원래 폭의 %.0f%%' % (n, scale, 100.0 * wid * scale / 100 / l['w_pt'])))
        k = [float(v) for v in l['cmyk']]
        if len(k) == 4: c.setFillColorCMYK(*k)
        elif len(k) == 1: c.setFillGray(k[0])                  # 회색 1값(R5)
        elif len(k) == 3: c.setFillColorRGB(*k)                 # RGB는 뒤에서 ICC로 CMYK가 된다
        else: raise JobError('%s: 글자 색 형식을 알 수 없습니다' % n)
        lead = size * 1.2
        for i, s in enumerate(lines):                           # 줄바꿈은 원래 글자 아래로 이어 그린다(R1)
            t = c.beginText(l['ox'], l['oy'] - i * lead)
            t.setFont(fn, size)
            t.setHorizScale(scale)
            t.textOut(s)
            c.drawText(t)
        if len(lines) > 1:
            warns.append('%s: %d줄 글자를 원래 글자 아래로 이어 그렸습니다(줄 간격 120%%)' % (n, len(lines)))
        if subst: warns.append('%s: 글꼴 %s -> %s 로 대체' % (n, l['font'], fam))
    if edits:
        if not any(x[0] == '글자 넘침' for x in checks): checks.append(('글자 넘침', 'ok', '바꾼 글자 %d개' % len(edits)))
        if not any(x[0] == '글꼴에 없는 글자' for x in checks): checks.append(('글꼴에 없는 글자', 'ok', '없음'))
    c.showPage(); c.save()
    if edits:
        retag_subset_fonts(ov_path)
        page.merge_page(PdfReader(ov_path).pages[0])
    out = os.path.join(work, 'composed.pdf')
    with open(out, 'wb') as f: w.write(f)
    trim = (mb[0] + x0, mb[3] - b1, mb[0] + x1, mb[3] - t0)        # PDF 좌표(아래쪽 기준)
    trim_mm = ((trim[2] - trim[0]) / MM, (trim[3] - trim[1]) / MM)
    return out, trim, trim_mm, {'outside_mm': info.get('outside_mm') or [0, 0, 0, 0], 'rasters': info.get('rasters', 0), 'fit': (1.0, 1.0)}


# ------------------------------------------------------------ Chromium (격리, A19)
def chromium_args():
    """네트워크를 쓰지 못하게 하는 실행 옵션(페이지 수준 차단은 chromium_pdf의 route가 한 번 더 한다)"""
    return ['--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost', '--proxy-server=127.0.0.1:9',
            '--proxy-bypass-list=<-loopback>', '--disable-background-networking', '--disable-component-update',
            '--disable-sync', '--disable-extensions', '--disable-default-apps', '--no-first-run',
            '--disable-remote-fonts', '--disable-features=MediaRouter,OptimizationHints,Translate']


def chromium_sandbox(cfg):
    v = cfg['chromium_sandbox']
    return v == 'on' or (v == 'auto' and os.geteuid() != 0)


def chromium_pdf(html_path, pdf_out, w_in, h_in, jail, cfg, evaluate=None):
    """작업 임시 폴더(jail) 안의 HTML 하나를 PDF로. 스크립트 끔, 네트워크 끔, jail 밖 file:// 요청은 막는다.
    -> {'blocked': [막은 주소], 'eval': evaluate 결과}"""
    from playwright.sync_api import sync_playwright
    jail = os.path.realpath(jail)
    blocked = []

    def route(r):
        u = r.request.url
        ok = False
        if u.startswith('file://'):
            p = os.path.realpath(urllib.parse.unquote(urllib.parse.urlsplit(u).path))
            ok = os.path.commonpath([p, jail]) == jail
        if ok:
            r.continue_()
        else:
            blocked.append(u[:200]); r.abort()
    res = None
    with sync_playwright() as pw_:
        b = pw_.chromium.launch(executable_path=os.environ.get('DS_CHROMIUM') or None, args=chromium_args(),
                                chromium_sandbox=chromium_sandbox(cfg))
        try:
            ctx = b.new_context(java_script_enabled=False, offline=True, accept_downloads=False, service_workers='block')
            ctx.route('**/*', route)
            q = ctx.new_page()
            q.set_default_timeout(max(30, cfg['render_timeout']) * 1000)
            q.goto('file://' + urllib.parse.quote(os.path.realpath(html_path)))
            q.wait_for_timeout(300)
            if evaluate: res = q.evaluate(evaluate)      # 페이지 스크립트는 꺼져 있고, 이 평가만 렌더러가 실행한다
            q.pdf(path=pdf_out, width='%.5fin' % w_in, height='%.5fin' % h_in, print_background=True, prefer_css_page_size=True)
        finally:
            b.close()
    return {'blocked': blocked, 'eval': res}


def missing_glyphs(text, family, bold):
    """PSD(Chromium) 글자 중 글꼴에 없는 글자 -> (어떤 글꼴에도 없는 글자, 다른 글꼴로 대체되는 글자). 검사 불가면 None."""
    try:
        from PIL import ImageFont
        spec = '%s:weight=%d' % (family, 200 if bold else 80)
        f = subprocess.run(['fc-match', '-f', '%{file}\n%{index}', spec], stdout=subprocess.PIPE, timeout=20).stdout.decode().split('\n')
        font = ImageFont.truetype(f[0], 48, index=int(f[1] or 0))
        def sig(ch):
            m = font.getmask(ch); return (m.size, bytes(m))
        notdef = sig('\U0010FFFD')
        none_, other = [], []
        for ch in sorted(set(text)):
            if ch.isspace(): continue
            if sig(ch) != notdef: continue
            out = subprocess.run(['fc-list', ':charset=%x' % ord(ch), 'family'], stdout=subprocess.PIPE, timeout=20).stdout.strip()
            (other if out else none_).append(ch)
        return none_, other
    except Exception:
        return None


# ------------------------------------------------------------ PSD
FIT_JS = """(minK) => { const over = [];
  document.querySelectorAll('[data-w]').forEach(e => {
    const t = parseFloat(e.dataset.w) * 96, w = e.offsetWidth;
    if (w > t) { const k = Math.max(minK, t / w); e.style.fontSize = (parseFloat(getComputedStyle(e).fontSize) * k) + 'px'; }
    if (e.offsetWidth > t * 1.02) over.push([e.dataset.n, Math.round(100 * e.offsetWidth / t)]);
  }); return over; }"""


def render_psd(job, work, warns, checks, cfg):
    """레이어를 재단 크기(도련 없음)로 Chromium에 조립 -> (합성 PDF, 재단 사각형, 재단 mm, 정보)"""
    from psd_tools import PSDImage
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import ds_batch

    src = job['source']['path']
    psd = PSDImage.open(src)
    W, H = psd.width, psd.height
    ppi = 300.0
    try:
        ri = psd.image_resources.get_data(1005)
        if ri and ri.horizontal_unit == 1: ppi = ri.horizontal / 65536.0
    except Exception:
        pass
    if ppi < 50 or ppi > 2400: ppi = 300.0
    tw, th = W / ppi, H / ppi
    t_edits = {e['name']: e for e in job.get('edits', {}).get('texts', [])}
    i_edits = {e['name']: e for e in job.get('edits', {}).get('images', [])}
    seen = set(); parts = []; names = []
    for i, l in enumerate(psd.descendants()):
        if l.is_group() or not l.visible: continue
        left, top = l.left / ppi, l.top / ppi
        op = (l.opacity / 255.0) if l.opacity is not None else 1
        if l.kind == 'type':
            ex = ds_batch._psd_text_extra(l)
            text = (l.text or '').replace('\r', '\n')
            edited = l.name in t_edits
            if edited: text = t_edits[l.name]['text']; seen.add(('t', l.name))
            if ex['caps']: text = text.upper()
            fam, _, subst = resolve_font(ex['font'] or '', True)
            if ex['font'] and (subst or not font_installed(fam)):
                warns.append('%s: 글꼴 %s -> %s 로 대체' % (l.name, ex['font'], fam))
            weight = 900 if re.search(r'Black|Heavy', ex['font'] or '', re.I) else 700 if re.search(r'Bold', ex['font'] or '', re.I) else 400
            if edited:
                mg = missing_glyphs(text, fam, weight >= 700)
                if mg is None:
                    warns.append('%s: 글꼴에 없는 글자 검사를 하지 못했습니다' % l.name)
                else:
                    if mg[0]: checks.append(('글꼴에 없는 글자', 'fail', '%s: %s' % (l.name, ' '.join('U+%04X' % ord(ch) for ch in mg[0][:8]))))
                    if mg[1]: warns.append('%s: 글꼴 %s에 없는 글자 %d개는 다른 글꼴로 보입니다' % (l.name, fam, len(mg[1])))
            size_in = (ex['size'] or l.height * 0.8) / ppi
            cx, cy = (l.left + l.width / 2.0) / ppi, (l.top + l.height / 2.0) / ppi
            rad = math.radians(ex['angle'])
            target_in = max(0.05, (l.width / ppi - abs(math.sin(rad)) * size_in) / max(0.5, math.cos(rad)))
            css = ['position:absolute', 'left:%.5fin' % cx, 'top:%.5fin' % cy,
                   'transform:translate(-50%%,-50%%) rotate(%.2fdeg)' % ex['angle'], 'white-space:pre', 'line-height:1',
                   "font-family:'%s'" % fam, 'font-weight:%d' % weight, 'font-size:%.5fin' % size_in,
                   'color:%s' % (ex['fill'] or '#000'), 'letter-spacing:%.4fem' % (ex['spacing'] / 1000.0), 'opacity:%.2f' % op]
            if ex['stroke'] and ex['sw']:
                css += ['-webkit-text-stroke:%.5fin %s' % (ex['sw'] * 2 / ppi, ex['stroke']), 'paint-order:stroke fill']
            if ex['glow'] and ex['glow_size']:
                css.append('text-shadow:0 0 %.5fin %s' % (ex['glow_size'] * 1.5 / ppi, ex['glow']))
            names.append(l.name if edited else None)
            parts.append('<div data-w="%.5f" data-n="%d" style="%s">%s</div>'
                         % (target_in, len(names) - 1, html.escape(';'.join(css)), html.escape(text)))
        else:
            if l.width <= 0 or l.height <= 0: continue
            fp = os.path.join(work, 'l%d.png' % i)
            if l.name in i_edits:
                from PIL import Image
                ds_spec.check_image_file(i_edits[l.name]['file'], cfg)    # PNG/JPEG, 크기·화소 한도(D20) 재확인
                with Image.open(i_edits[l.name]['file']) as im0:
                    im = im0.convert('RGBA')
                tw_, th_ = l.width, l.height
                k = max(tw_ / im.width, th_ / im.height)         # 영역을 채우도록(cover) 맞춤
                im = im.resize((max(1, round(im.width * k)), max(1, round(im.height * k))))
                ox, oy = (im.width - tw_) // 2, (im.height - th_) // 2
                im.crop((ox, oy, ox + tw_, oy + th_)).save(fp); seen.add(('i', l.name))
            else:
                im = l.topil()
                if im is None: continue
                im.save(fp)
            parts.append('<img src="%s" style="position:absolute;left:%.5fin;top:%.5fin;width:%.5fin;height:%.5fin;opacity:%.2f">'
                         % (html.escape('file://' + urllib.parse.quote(fp)), left, top, l.width / ppi, l.height / ppi, op))
    for n in t_edits:
        if ('t', n) not in seen: raise JobError('편집 대상 글자 레이어를 찾을 수 없습니다: %s' % n)
    for n in i_edits:
        if ('i', n) not in seen: raise JobError('편집 대상 이미지 레이어를 찾을 수 없습니다: %s' % n)
    doc = ('<!doctype html><meta charset=utf-8><style>@page{size:%.5fin %.5fin;margin:0}html,body{margin:0;padding:0}'
           '#p{position:relative;width:%.5fin;height:%.5fin;overflow:hidden;background:#fff}</style><div id=p>%s</div>'
           % (tw, th, tw, th, ''.join(parts)))
    hp = os.path.join(work, 'page.html')
    with open(hp, 'w', encoding='utf8') as f: f.write(doc)
    out = os.path.join(work, 'composed.pdf')
    # 글꼴이 달라 원본 글자 폭보다 넓어지면 폭에 맞춰 줄인다(최소 text_min_scale_pct). 그래도 넘치면 보류(R1).
    r = chromium_pdf(hp, out, tw, th, work, cfg, evaluate='() => (%s)(%f)' % (FIT_JS, cfg['text_min_scale_pct'] / 100.0))
    for idx, pct in (r['eval'] or []):
        nm = names[int(idx)] if int(idx) < len(names) else None
        if nm is not None:
            checks.append(('글자 넘침', 'fail', '%s: 줄여도 원래 폭의 %d%%' % (nm, pct)))
    if t_edits:
        if not any(x[0] == '글자 넘침' for x in checks): checks.append(('글자 넘침', 'ok', '바꾼 글자 %d개' % len(t_edits)))
        if not any(x[0] == '글꼴에 없는 글자' for x in checks): checks.append(('글꼴에 없는 글자', 'ok', '없음'))
    # Chromium은 페이지 크기를 CSS 화소 단위로 잘라 재단 크기보다 1화소 이하로 작게 낸다(시험: 236.22pt -> 235.92pt).
    # 실제 페이지 상자를 재단 사각형으로 쓰고, layout_page가 이것을 원래 재단 크기로 맞춘다(fit). 흰 띠가 도련에 뒤집혀 들어가지 않게.
    from pypdf import PdfReader
    mb = [float(v) for v in PdfReader(out).pages[0].mediabox]
    fit = (tw * 72.0 / (mb[2] - mb[0]), th * 72.0 / (mb[3] - mb[1]))
    return out, tuple(mb), (tw * 25.4, th * 25.4), {'px': (W, H), 'ppi': ppi, 'blocked': len(r['blocked']), 'fit': fit}


# ------------------------------------------------------------ 색 준비 (A05 검정, A06 ICC)
class ColorPrep:
    """합성 PDF의 RGB를 CMYK로 바꾼다(이미 CMYK·회색인 값은 손대지 않음).
    - r=g=b<=black_rgb_max 인 RGB 글자·선(rg/RG, RGB 색공간의 sc/scn) -> DeviceGray 검정(Ghostscript가 K 단독으로 냄, D07)
    - 나머지 RGB 벡터 색과 RGB 그림(8비트, Flate/DCT/무압축, Indexed 포함) -> 설정 ICC로 변환(D02)
    - 처리하지 못한 RGB(음영, 인라인 그림, 16비트 등)는 Ghostscript 기본 변환으로 넘어가고 개수를 기록한다."""

    def __init__(self, cfg, icc):
        self.cfg, self.icc = cfg, icc
        self.black = cfg['black_rgb_max'] / 255.0 + 1e-6
        self.stats = {'black_ops': 0, 'rgb_vector': 0, 'rgb_images': 0, 'rgb_left': 0}
        self._t, self._vec = {}, {}

    def transform(self, src_icc=None):
        from PIL import ImageCms
        key = hashlib.sha256(src_icc).hexdigest() if src_icc else 'srgb'
        if key not in self._t:
            src = ImageCms.ImageCmsProfile(io.BytesIO(src_icc)) if src_icc else ImageCms.createProfile('sRGB')
            intent = {'perceptual': ImageCms.Intent.PERCEPTUAL, 'relative': ImageCms.Intent.RELATIVE_COLORIMETRIC,
                      'saturation': ImageCms.Intent.SATURATION, 'absolute': ImageCms.Intent.ABSOLUTE_COLORIMETRIC}[self.cfg['icc_intent']]
            flags = ImageCms.Flags.BLACKPOINTCOMPENSATION if self.cfg['icc_bpc'] else ImageCms.Flags.NONE
            try:
                self._t[key] = ImageCms.buildTransform(src, ImageCms.getOpenProfile(self.icc), 'RGB', 'CMYK',
                                                       renderingIntent=intent, flags=flags)
            except Exception:
                if not src_icc: raise
                self._t[key] = self.transform(None)
        return self._t[key]

    def rgb2cmyk(self, rgb):
        from PIL import Image
        key = tuple(round(min(1.0, max(0.0, float(v))) * 255) for v in rgb)
        if key not in self._vec:
            px = self.transform().apply(Image.new('RGB', (1, 1), key)).getpixel((0, 0))
            self._vec[key] = [round(v / 255.0, 4) for v in px]
        return self._vec[key]

    def is_black(self, v):
        try: v = [float(x) for x in v]
        except (TypeError, ValueError): return False
        return len(v) == 3 and max(v) - min(v) < 1e-6 and v[0] <= self.black

    @staticmethod
    def _cs_kind(cs, resources):
        """색공간 이름/배열 -> 'rgb' | 'other'"""
        try:
            if hasattr(cs, 'get_object'): cs = cs.get_object()
            if isinstance(cs, str) and cs not in ('/DeviceRGB', '/CalRGB', '/DeviceCMYK', '/DeviceGray', '/Pattern'):
                named = ((resources or {}).get('/ColorSpace') or {})
                if hasattr(named, 'get_object'): named = named.get_object()
                if cs in named: cs = named[cs].get_object()
            if cs in ('/DeviceRGB', '/CalRGB'): return 'rgb'
            if isinstance(cs, list) and cs:
                k = str(cs[0])
                if k == '/CalRGB': return 'rgb'
                if k == '/ICCBased' and int(cs[1].get_object().get('/N', 0)) == 3: return 'rgb'
        except Exception:
            pass
        return 'other'

    def ops(self, ops, resources):
        from pypdf.generic import FloatObject, NameObject
        fl = lambda vs: [FloatObject(v) for v in vs]
        if hasattr(resources, 'get_object'): resources = resources.get_object()
        out = []
        cur = {'f': False, 'S': False}; stack = []
        for operands, op in ops:
            if op == b'q': stack.append(dict(cur))
            elif op == b'Q' and stack: cur = stack.pop()
            if op in (b'rg', b'RG') and len(operands) == 3:
                fill = op == b'rg'
                if self.is_black(operands):
                    out.append((fl([float(operands[0])]), b'g' if fill else b'G')); self.stats['black_ops'] += 1; continue
                if self.icc:
                    out.append((fl(self.rgb2cmyk(operands)), b'k' if fill else b'K')); self.stats['rgb_vector'] += 1; continue
                self.stats['rgb_left'] += 1
            elif op in (b'cs', b'CS') and operands:
                key = 'f' if op == b'cs' else 'S'
                cur[key] = self._cs_kind(operands[0], resources) == 'rgb'
                if cur[key]:
                    out.append(([NameObject('/DeviceCMYK')], op)); continue
            elif op in (b'sc', b'scn', b'SC', b'SCN'):
                key = 'f' if op in (b'sc', b'scn') else 'S'
                if cur[key] and len(operands) == 3:
                    if self.is_black(operands):
                        out.append((fl([0, 0, 0, 1 - float(operands[0])]), op)); self.stats['black_ops'] += 1; continue
                    if self.icc:
                        out.append((fl(self.rgb2cmyk(operands)), op)); self.stats['rgb_vector'] += 1; continue
                    # ICC 없음: 색공간을 바꿀 수 없으니 회색 근사 대신 그대로 두면 색공간이 안 맞는다 -> 기본 sRGB 근사
                    v = [float(x) for x in operands]; kk = 1 - max(v)
                    out.append((fl([(1 - x - kk) / (1 - kk) if kk < 1 else 0 for x in v] + [kk]), op)); self.stats['rgb_left'] += 1; continue
            elif op == b'INLINE IMAGE':
                try:
                    cs = operands['settings'].get('/CS', operands['settings'].get('/ColorSpace'))
                    if str(cs) in ('/RGB', '/DeviceRGB') or self._cs_kind(cs, resources) == 'rgb': self.stats['rgb_left'] += 1
                except Exception:
                    pass
            out.append((operands, op))
        return out

    def image(self, x):
        from PIL import Image
        from pypdf.generic import ArrayObject, ByteStringObject, NameObject, NumberObject
        if x.get('/ImageMask') or '/Decode' in x or int(x.get('/BitsPerComponent', 8)) != 8:
            if self._cs_kind(x.get('/ColorSpace'), None) == 'rgb': self.stats['rgb_left'] += 1
            return
        cs = x.get('/ColorSpace')
        cs = cs.get_object() if hasattr(cs, 'get_object') else cs
        filt = x.get('/Filter')
        filt = [str(f) for f in (filt if isinstance(filt, list) else [filt] if filt else [])]
        if isinstance(cs, list) and cs and str(cs[0]) == '/Indexed':
            base = cs[1].get_object() if hasattr(cs[1], 'get_object') else cs[1]
            if self._cs_kind(base, None) != 'rgb': return
            lut = cs[3].get_object()
            if hasattr(lut, 'get_data'): lut = lut.get_data()
            elif hasattr(lut, 'original_bytes'): lut = lut.original_bytes
            else: lut = bytes(lut)
            n = len(lut) // 3
            src = base[1].get_object().get_data() if isinstance(base, list) and str(base[0]) == '/ICCBased' else None
            pal = self.transform(src).apply(Image.frombytes('RGB', (n, 1), lut[:n * 3])).tobytes()
            x[NameObject('/ColorSpace')] = ArrayObject([NameObject('/Indexed'), NameObject('/DeviceCMYK'), cs[2], ByteStringObject(pal)])
            self.stats['rgb_images'] += 1
            return
        if self._cs_kind(cs, None) != 'rgb': return
        src = cs[1].get_object().get_data() if isinstance(cs, list) and str(cs[0]) == '/ICCBased' else None
        w, h = int(x['/Width']), int(x['/Height'])
        try:
            if filt == ['/DCTDecode']:
                im = Image.open(io.BytesIO(x._data)); im.load()
                if im.mode != 'RGB': raise ValueError(im.mode)
            elif all(f == '/FlateDecode' for f in filt) and len(filt) <= 1:
                im = Image.frombytes('RGB', (w, h), x.get_data())
            else:
                raise ValueError(filt)
        except Exception:
            self.stats['rgb_left'] += 1
            return
        cm = self.transform(src).apply(im)
        del im
        for k in ('/DecodeParms', '/Filter'):
            if k in x: del x[k]
        x[NameObject('/Filter')] = NameObject('/FlateDecode')
        x._data = zlib.compress(cm.tobytes(), 6)
        x[NameObject('/Length')] = NumberObject(len(x._data))
        x[NameObject('/ColorSpace')] = NameObject('/DeviceCMYK')
        self.stats['rgb_images'] += 1

    def run(self, src, dst):
        from pypdf import PdfWriter
        from pypdf.generic import ContentStream
        w = PdfWriter(clone_from=src)
        page = w.pages[0]
        seen = set()

        def walk(res):
            res = res.get_object() if hasattr(res, 'get_object') else res
            for _, ref in ((res or {}).get('/XObject') or {}).items():
                key = getattr(ref, 'idnum', None) or id(ref)
                if key in seen: continue
                seen.add(key)
                x = ref.get_object()
                if x.get('/Subtype') == '/Image':
                    if self.icc: self.image(x)
                    elif self._cs_kind(x.get('/ColorSpace'), None) == 'rgb': self.stats['rgb_left'] += 1
                elif x.get('/Subtype') == '/Form':
                    sub = x.get('/Resources')
                    c = ContentStream(x, w)
                    c.operations = self.ops(c.operations, sub)
                    x.set_data(c.get_data())
                    walk(sub)
            for _, sh_ in ((res or {}).get('/Shading') or {}).items():
                try:
                    if self._cs_kind(sh_.get_object().get('/ColorSpace'), res) == 'rgb': self.stats['rgb_left'] += 1
                except Exception:
                    pass
        res = page.get('/Resources')
        if page.get_contents() is not None:
            c = ContentStream(page.get_contents(), w)
            c.operations = self.ops(c.operations, res)
            page.replace_contents(c)
        walk(res)
        with open(dst, 'wb') as f: w.write(f)
        return self.stats


def icc_info(path):
    """설정 ICC 확인 -> (이름, 바이트). CMYK 출력 프로파일이 아니면 오류."""
    if not path or not os.path.isfile(path):
        raise JobError('인쇄 설정의 ICC 파일이 없습니다: DS_ICC 경로 확인')
    with open(path, 'rb') as f: data = f.read()
    if len(data) < 128 or data[16:20] != b'CMYK':
        raise JobError('인쇄 설정의 ICC가 CMYK 프로파일이 아닙니다')
    from PIL import ImageCms
    try:
        name = ImageCms.getProfileDescription(ImageCms.ImageCmsProfile(io.BytesIO(data))).strip()
    except Exception:
        raise JobError('인쇄 설정의 ICC 파일을 읽지 못했습니다')
    return name, data


# ------------------------------------------------------------ 배치: 배율·도련·재단선 (A07, A08, A10)
def layout_page(src, dst, trim, scale, bleed, slug, mode, marks=None, cfg=None):
    """합성 PDF의 페이지를 Form으로 감싸 새 페이지에 놓는다(벡터·글자는 그대로, 래스터로 바꾸지 않음).
    trim: 원본 좌표의 재단 사각형. scale: 배율(또는 (가로, 세로) 배율). bleed·slug: 실제 pt(배율과 무관).
    mode: 'source'(원본의 재단선 바깥 그림을 도련에 씀) | 'mirror'(재단선 안쪽 가장자리를 뒤집어 도련에 붙임, 네 귀퉁이 포함)
    marks: None 또는 {'text': 여백 글자}. -> {'trim': 새 좌표 재단 사각형, 'bleed': 도련 사각형, 'page': (W, H)}"""
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import ArrayObject, DecodedStreamObject, DictionaryObject, FloatObject, NameObject, NumberObject, RectangleObject
    r = PdfReader(src)
    w = PdfWriter()
    page = w.add_page(r.pages[0])
    if int(page.get('/Rotate', 0) or 0) % 360:
        raise JobError('회전된 페이지는 지원하지 않습니다')
    tx0, ty0, tx1, ty1 = trim
    sx, sy = scale if isinstance(scale, (tuple, list)) else (scale, scale)
    tw, th = (tx1 - tx0) * sx, (ty1 - ty0) * sy
    o = slug + bleed
    PW, PH = tw + 2 * o, th + 2 * o
    cont = page.get_contents()
    content = cont.get_data() if cont is not None else b''
    mb = [float(v) for v in page.mediabox]
    m = bleed / min(sx, sy) + 1
    form = DecodedStreamObject(); form.set_data(content)
    form.update({NameObject('/Type'): NameObject('/XObject'), NameObject('/Subtype'): NameObject('/Form'),
                 NameObject('/FormType'): NumberObject(1),
                 NameObject('/BBox'): ArrayObject([FloatObject(min(mb[0], tx0 - m)), FloatObject(min(mb[1], ty0 - m)),
                                                   FloatObject(max(mb[2], tx1 + m)), FloatObject(max(mb[3], ty1 + m))]),
                 NameObject('/Resources'): page.get('/Resources') or DictionaryObject()})
    if '/Group' in page: form[NameObject('/Group')] = page['/Group']
    fref = w._add_object(form)
    M = (sx, 0, 0, sy, o - sx * tx0, o - sy * ty0)
    cm = lambda t: ' '.join(fmt(v) for v in t) + ' cm'
    clip = lambda a, b, c, d: '%s %s %s %s re W n' % (fmt(a), fmt(b), fmt(c - a), fmt(d - b))
    T = (o, o, o + tw, o + th)
    B = (slug, slug, PW - slug, PH - slug)
    ops = []
    if mode == 'mirror' and bleed > 0:
        # 도련 띠를 먼저 그리고(재단선 쪽으로 e만큼 겹치게) 재단 영역을 마지막에 덮는다: 화면의 앤티에일리어싱으로
        # 이음매에 가는 흰 선이 보이지 않도록. 겹친 부분은 가장자리를 뒤집은 것이라 원래 그림과 이어진다.
        e = min(0.3, bleed / 2.0)
        xs = {-1: (B[0], T[0] + e), 0: (T[0], T[2]), 1: (T[2] - e, B[2])}
        ys = {-1: (B[1], T[1] + e), 0: (T[1], T[3]), 1: (T[3] - e, B[3])}
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                if dx == 0 and dy == 0: continue
                R = (-1 if dx else 1, 0, 0, -1 if dy else 1,
                     2 * tx0 if dx == -1 else 2 * tx1 if dx == 1 else 0, 2 * ty0 if dy == -1 else 2 * ty1 if dy == 1 else 0)
                ops.append('q %s %s %s /DSPage Do Q' % (clip(xs[dx][0], ys[dy][0], xs[dx][1], ys[dy][1]), cm(M), cm(R)))
        ops.append('q %s %s /DSPage Do Q' % (clip(*T), cm(M)))
    else:
        ops.append('q %s %s /DSPage Do Q' % (clip(*B), cm(M)))
    for k in ('/TrimBox', '/BleedBox', '/ArtBox', '/CropBox', '/Group', '/Annots'):
        if k in page: del page[k]
    page[NameObject('/Resources')] = DictionaryObject({NameObject('/XObject'): DictionaryObject({NameObject('/DSPage'): fref})})
    st = DecodedStreamObject(); st.set_data(('\n'.join(ops) + '\n').encode('latin1'))
    page[NameObject('/Contents')] = w._add_object(st)
    page.mediabox = RectangleObject((0, 0, PW, PH))
    if marks is not None:
        page.merge_page(PdfReader(marks_overlay(os.path.dirname(dst), (PW, PH), T, bleed, slug, marks['text'], cfg)).pages[0])
    with open(dst, 'wb') as f: w.write(f)
    return {'trim': T, 'bleed': B, 'page': (PW, PH)}


def marks_overlay(work, size, T, bleed, slug, text, cfg):
    """재단선 8개(K100, 도련 바깥에서 시작)와 아래 여백의 발급번호·재단 크기 글자"""
    from reportlab.pdfgen import canvas as rl
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    p = os.path.join(work, 'marks.pdf')
    c = rl.Canvas(p, pagesize=size)
    c.setStrokeColorCMYK(0, 0, 0, 1); c.setFillColorCMYK(0, 0, 0, 1)
    c.setLineWidth(cfg['marks_line_pt'])
    gap = cfg['marks_gap_mm'] * MM
    edge = min(0.5 * MM, (slug - gap) / 2.0)
    start, end = bleed + gap, bleed + slug - edge
    for cx, sx in ((T[0], -1), (T[2], 1)):
        for cy, sy in ((T[1], -1), (T[3], 1)):
            c.line(cx + sx * start, cy, cx + sx * end, cy)       # 가로 재단선
            c.line(cx, cy + sy * start, cx, cy + sy * end)       # 세로 재단선
    ttf = _find_ttf(FALLBACK[2])
    if ttf:
        pdfmetrics.registerFont(TTFont('DSMarks', ttf)); fn = 'DSMarks'
    else:
        fn = 'Helvetica'; text = text.replace('재단', 'TRIM')
    sz = cfg['marks_text_pt']
    c.setFont(fn, sz)
    c.drawString(T[0] + gap + 1 * MM, max(0.3 * MM, slug / 2.0 - sz * 0.35), text)
    c.showPage(); c.save()
    retag_subset_fonts(p)
    return p


# ------------------------------------------------------------ 인쇄 변환 / 검사
def to_cmyk(src, dst, icc=None, outline=True, compat='1.6', timeout=300, flatten_ppi=None):
    """CMYK 변환. outline=True면 글자를 윤곽선(벡터 도형)으로 바꿔 글꼴을 하나도 남기지 않는다(D06, -dNoOutputFonts).
    compat 1.3이면 Ghostscript가 투명도를 평탄화한다(투명한 부분이 있는 페이지 전체를 flatten_ppi 그림으로).
    RGB->CMYK의 ICC 적용은 ColorPrep가 미리 한다(시험 결과 Ghostscript 10.02.1 pdfwrite는 -sOutputICCProfile을
    변환에 쓰지 않았다). icc 인수는 옛 호출 호환용으로 남긴다."""
    cmd = ['gs', '-q', '-dBATCH', '-dNOPAUSE', '-dSAFER', '-sDEVICE=pdfwrite', '-dCompatibilityLevel=' + compat,
           '-sColorConversionStrategy=CMYK', '-dProcessColorModel=/DeviceCMYK',
           '-dAutoFilterColorImages=false', '-dColorImageFilter=/FlateEncode',
           '-dAutoFilterGrayImages=false', '-dGrayImageFilter=/FlateEncode',
           '-dDownsampleColorImages=false', '-dDownsampleGrayImages=false', '-dDownsampleMonoImages=false']
    cmd.append('-dNoOutputFonts' if outline else '-dEmbedAllFonts=true')
    if flatten_ppi: cmd.append('-r%d' % flatten_ppi)
    sh(cmd + ['-sOutputFile=' + dst, src], timeout=timeout)


def pdf_date(dt):
    off = dt.utcoffset()
    if off is None:
        return 'D:' + dt.strftime('%Y%m%d%H%M%S')
    m = int(off.total_seconds() // 60)
    return "D:%s%s%02d'%02d'" % (dt.strftime('%Y%m%d%H%M%S'), '+' if m >= 0 else '-', abs(m) // 60, abs(m) % 60)


def finalize_pdf(pdf, trim_mm, bleed_mm, issue_id, created, boxes=None, intent=None):
    """재단/도련 박스와 출력 의도를 넣고 문서 정보를 새로 쓴다(D01, D18, A09).
    boxes: {'trim': (x0,y0,x1,y1), 'bleed': …} (없으면 페이지 가장자리에서 bleed_mm 안쪽이 재단선)
    intent: (이름, ICC 바이트) 또는 None.
    남기는 것: 제목 = 발급번호, 만든 프로그램 = DS, 만든 시각, Trapped=False. 지우는 것: 원본·Ghostscript가 남긴 문서 정보,
    XMP, 페이지 부속 데이터. 회원 번호·이름·원본 경로는 처음부터 넣지 않는다. ArtBox는 넣지 않는다(PDF/X는 TrimBox만 권장)."""
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import (ArrayObject, DecodedStreamObject, DictionaryObject, NameObject, NumberObject,
                               RectangleObject, TextStringObject)
    r = PdfReader(pdf); p = r.pages[0]
    W, H = float(p.mediabox.width), float(p.mediabox.height)
    if boxes is None:
        b = bleed_mm * MM
        boxes = {'trim': (b, b, W - b, H - b), 'bleed': (0, 0, W, H)}
    p.trimbox = RectangleObject(boxes['trim'])
    p.bleedbox = RectangleObject(boxes['bleed'])
    for key in PAGE_PRIVATE_KEYS + ('/ArtBox',):
        if key in p: del p[key]
    w = PdfWriter(); w.add_page(p)          # 페이지에서 닿는 객체만 복사된다(원본의 문서 XMP는 따라오지 않음)
    w.pdf_header = r.pdf_header             # Ghostscript가 쓴 판 그대로(pypdf 기본값 1.3으로 바꾸지 않음)
    d = pdf_date(created)
    w.metadata = {'/Title': issue_id, '/Creator': 'DS', '/Producer': 'DS %s' % ds_config.RENDER_VERSION,
                  '/CreationDate': d, '/ModDate': d}
    w._info.get_object()[NameObject('/Trapped')] = NameObject('/False')
    root = w._root_object
    if '/Metadata' in root: del root['/Metadata']
    if intent:
        name, data = intent
        prof = DecodedStreamObject(); prof.set_data(data); prof[NameObject('/N')] = NumberObject(4)
        oi = DictionaryObject({NameObject('/Type'): NameObject('/OutputIntent'), NameObject('/S'): NameObject('/GTS_PDFX'),
                               NameObject('/OutputConditionIdentifier'): TextStringObject(name),
                               NameObject('/OutputCondition'): TextStringObject(name),
                               NameObject('/Info'): TextStringObject(name),
                               NameObject('/RegistryName'): TextStringObject('http://www.color.org'),
                               NameObject('/DestOutputProfile'): w._add_object(prof)})
        root[NameObject('/OutputIntents')] = ArrayObject([w._add_object(oi)])
    tmp = pdf + '.tmp'
    with open(tmp, 'wb') as f: w.write(f)
    os.replace(tmp, pdf)


def pdf_fonts(pdf):
    """pdffonts의 글꼴 줄 목록(머리 두 줄 제외)"""
    return [l for l in sh(['pdffonts', pdf]).splitlines()[2:] if l.strip()]


def pdf_facts(pdf):
    """페이지와 그 안의 Form XObject(몇 겹이든)를 모두 돌며 색공간·투명도·RGB 연산자를 모은다(R9, A06)."""
    from pypdf import PdfReader
    r = PdfReader(pdf); p = r.pages[0]
    f = {'colorspaces': set(), 'rgb_ops': 0, 'rgb_ops_in_forms': 0, 'trans': [], 'spots': set(), 'version': r.pdf_header.replace('%PDF-', ''),
         'forms': 0, 'inline_rgb': 0, 'images': 0, 'image_widths': []}
    seen = set()

    def cs_name(cs, depth=0):
        try:
            cs = cs.get_object() if hasattr(cs, 'get_object') else cs
            if isinstance(cs, list) and cs:
                k = str(cs[0])
                if k == '/ICCBased': return 'ICCBased'
                if k in ('/Separation',):
                    if str(cs[1]) not in ('/All', '/None'): f['spots'].add(str(cs[1]).lstrip('/'))
                    return 'Separation:' + cs_name(cs[2], depth + 1) if depth < 4 else 'Separation'
                if k == '/DeviceN':
                    for n in cs[1].get_object():
                        if str(n) not in ('/Cyan', '/Magenta', '/Yellow', '/Black', '/None', '/All'): f['spots'].add(str(n).lstrip('/'))
                    return 'DeviceN:' + cs_name(cs[2], depth + 1) if depth < 4 else 'DeviceN'
                if k in ('/Indexed', '/I'): return 'Indexed:' + cs_name(cs[1], depth + 1) if depth < 4 else 'Indexed'
                if k == '/Pattern': return 'Pattern' + (':' + cs_name(cs[1], depth + 1) if len(cs) > 1 and depth < 4 else '')
                return k.lstrip('/')
            return str(cs).lstrip('/')
        except Exception:
            return '?'

    def scan(data, in_form):
        s = data.decode('latin1', 'replace')
        n = len(re.findall(r'(?<![A-Za-z])(rg|RG)(?![A-Za-z])', s))
        f['rgb_ops'] += n
        if in_form: f['rgb_ops_in_forms'] += n
        for m in re.finditer(r'(?<![A-Za-z])BI\s(.*?)\sID\s', s, re.S):
            if re.search(r'/(CS|ColorSpace)\s*/(RGB|DeviceRGB)', m.group(1)): f['inline_rgb'] += 1

    def walk(res, depth):
        res = res.get_object() if hasattr(res, 'get_object') else res
        if not res or depth > 20: return
        for _, cs in (res.get('/ColorSpace') or {}).items(): f['colorspaces'].add(cs_name(cs))
        for _, g in (res.get('/ExtGState') or {}).items():
            g = g.get_object()
            try:
                if float(g.get('/ca', 1)) < 1 or float(g.get('/CA', 1)) < 1: f['trans'].append('불투명도<1')
                sm = g.get('/SMask')
                if sm is not None and str(sm) != '/None': f['trans'].append('SMask')
                bm = g.get('/BM')
                if bm is not None and str(bm if not isinstance(bm, list) else bm[0]) not in ('/Normal', '/Compatible'): f['trans'].append('혼합 모드')
            except Exception:
                f['trans'].append('ExtGState 해석 불가')
        for _, sh_ in (res.get('/Shading') or {}).items():
            try: f['colorspaces'].add(cs_name(sh_.get_object().get('/ColorSpace')))
            except Exception: pass
        for _, pt in (res.get('/Pattern') or {}).items():
            try:
                pt = pt.get_object()
                if pt.get('/Shading') is not None: f['colorspaces'].add(cs_name(pt['/Shading'].get_object().get('/ColorSpace')))
                if pt.get('/Resources') is not None:
                    scan(pt.get_data(), True); walk(pt['/Resources'], depth + 1)
            except Exception:
                pass
        for _, ref in (res.get('/XObject') or {}).items():
            key = getattr(ref, 'idnum', None) or id(ref)
            if key in seen: continue
            seen.add(key)
            x = ref.get_object()
            if x.get('/Subtype') == '/Image':
                f['images'] += 1
                f['image_widths'].append(int(x.get('/Width', 0)))
                if x.get('/ColorSpace') is not None: f['colorspaces'].add(cs_name(x['/ColorSpace']))
                if x.get('/SMask') is not None or x.get('/SMaskInData'): f['trans'].append('그림 SMask')
            elif x.get('/Subtype') == '/Form':
                f['forms'] += 1
                g = x.get('/Group')
                if g is not None and g.get_object().get('/S') == '/Transparency': f['trans'].append('투명 그룹')
                scan(x.get_data(), True)
                walk(x.get('/Resources'), depth + 1)
    g = p.get('/Group')
    if g is not None and g.get_object().get('/S') == '/Transparency': f['trans'].append('페이지 투명 그룹')
    cont = p.get_contents()
    if cont is not None: scan(cont.get_data(), False)
    walk(p.get('/Resources'), 0)
    oi = r.trailer['/Root'].get('/OutputIntents')
    f['output_intents'] = []
    for it in (oi.get_object() if oi is not None else []):
        it = it.get_object()
        f['output_intents'].append({'s': str(it.get('/S')), 'id': str(it.get('/OutputConditionIdentifier')),
                                    'has_profile': it.get('/DestOutputProfile') is not None})
    f['info'] = {k: str(v) for k, v in (r.metadata or {}).items()}
    return f


BAD_CS = ('DeviceRGB', 'RGB', 'CalRGB', 'Lab', 'ICCBased', 'CalGray')


def black_text_ratio(pdf, w_mm, h_mm, timeout=300):
    """그림을 뺀 글자·벡터만 CMYK로 그려(-dFILTERIMAGE) 검정 면적 중 4색 검정(C·M·Y 중 하나라도 5% 넘음) 비율. -> (비율, 검정 화소 수)"""
    import numpy as np
    from PIL import Image
    dpi = max(20, min(150, int(6000 / max(w_mm, h_mm) * 25.4)))
    tif = pdf + '.blk.tif'
    try:
        sh(['gs', '-q', '-dBATCH', '-dNOPAUSE', '-dSAFER', '-dFILTERIMAGE', '-sDEVICE=tiff32nc', '-r%d' % dpi, '-sOutputFile=' + tif, pdf], timeout)
        with Image.open(tif) as im:
            a = np.asarray(im)
    finally:
        if os.path.exists(tif): os.remove(tif)
    C, M, Y, K = (a[..., i].astype(np.int16) for i in range(4))
    dark = (K >= 217) | ((C >= 128) & (M >= 128) & (Y >= 128) & (K >= 128))
    four = dark & (np.maximum(np.maximum(C, M), Y) > 13)
    n = int(dark.sum())
    return (float(four.sum()) / n if n else 0.0), n


def preflight(pdf, trim_mm, bleed_mm, pr, geom=None):
    """결과: [(항목, 'ok'|'warn'|'fail', 설명)]
    geom(선택): {'page_mm': (w, h) 기대 페이지 크기, 'out_mm': (w, h) 출력 재단 크기, 'pdfx', 'intent_name', 'psd_eff_ppi'}"""
    from pypdf import PdfReader
    res = []
    add = lambda k, s, m: res.append((k, s, m))
    geom = geom or {}
    try:
        r = PdfReader(pdf); p = r.pages[0]
        add('열림', 'ok' if len(r.pages) == 1 else 'fail', '페이지 %d' % len(r.pages))
    except Exception as e:
        return [('열림', 'fail', str(e)[:100])]
    mm = 25.4 / 72.0
    w_mm, h_mm = float(p.mediabox.width) * mm, float(p.mediabox.height) * mm
    ew, eh = geom.get('page_mm') or (trim_mm[0] + 2 * bleed_mm, trim_mm[1] + 2 * bleed_mm)
    ok = abs(w_mm - ew) <= 0.6 and abs(h_mm - eh) <= 0.6
    add('페이지 크기', 'ok' if ok else 'fail', '%.1f x %.1f mm (기대 %.1f x %.1f)' % (w_mm, h_mm, ew, eh))
    add('재단/도련 박스', 'ok' if '/TrimBox' in p and '/BleedBox' in p else 'fail', 'TrimBox, BleedBox ' + ('있음' if '/TrimBox' in p else '없음'))
    fo = pdf_fonts(pdf)
    if pr.get('outline_text', True):
        names = [l.split()[0] for l in fo]
        add('글꼴 없음(윤곽선)', 'ok' if not fo else 'fail', '글꼴 %d개 %s' % (len(fo), names[:3]))
    else:
        bad = [l.split()[0] for l in fo if l.split()[-5] != 'yes']
        add('글꼴 임베드', 'ok' if not bad else 'fail', '%d개 중 미임베드 %d %s' % (len(fo), len(bad), bad[:3]))
    imgs = [l.split() for l in sh(['pdfimages', '-list', pdf]).splitlines()[2:] if l.strip()]
    imgs = [i for i in imgs if i[2] == 'image']
    rgb = [i for i in imgs if i[5] in ('rgb', 'icc') and i[6] == '3']
    add('이미지 색상', 'ok' if not rgb else 'fail', '이미지 %d개, RGB %d개' % (len(imgs), len(rgb)))
    out_mm = geom.get('out_mm') or trim_mm
    large = max(out_mm) >= pr.get('large_long_mm', 1000.0)
    need = pr.get('min_ppi_large', 100) if large else pr['min_ppi']
    if imgs:
        low = min(float(i[12]) for i in imgs)
        add('이미지 해상도', 'ok' if low >= need else 'warn', '최저 %.0fppi (기준 %d%s)' % (low, need, ', 실사 출력 기준' if large else ''))
    eff = geom.get('psd_eff_ppi')
    if eff is not None:                     # PSD: 원본 화소 / 출력 크기(D12). 기준 미만 warn, 절반 미만 hold
        s = 'ok' if eff >= need else 'warn' if eff >= need / 2.0 else 'fail'
        add('유효 해상도', s, '유효 %.0fppi (기준 %d, 절반 미만이면 보류)' % (eff, need))
    fx = pdf_facts(pdf)
    # 벡터 RGB 연산자: 페이지와 안쪽 묶음(Form XObject)까지 (R9)
    add('벡터 색상', 'ok' if fx['rgb_ops'] == 0 else 'fail', 'RGB 연산자 %d개(안쪽 묶음 %d개)' % (fx['rgb_ops'], fx['rgb_ops_in_forms']))
    pdfx = geom.get('pdfx', pr.get('pdfx', 'none'))
    bad = sorted(c for c in fx['colorspaces'] if any(c == b or c.endswith(':' + b) or c.startswith(b) for b in BAD_CS))
    if fx['inline_rgb']: bad.append('인라인 그림 RGB %d' % fx['inline_rgb'])
    if pdfx == 'x1a':
        add('RGB·Lab·ICC 기반 색 없음', 'ok' if not bad and not fx['rgb_ops'] else 'fail',
            '색공간 %s' % (', '.join(sorted(fx['colorspaces'])) or '장치 CMYK/회색만') + (' / 문제: %s' % ', '.join(bad) if bad else ''))
        add('투명도 없음', 'ok' if not fx['trans'] else 'fail', ', '.join(sorted(set(fx['trans']))) or '없음')
        ver = fx['version']
        add('PDF 버전', 'ok' if ver in ('1.3', '1.4') else 'fail', '%s (X-1a: 1.3~1.4)' % ver)
    else:
        add('투명도', 'ok', ', '.join(sorted(set(fx['trans']))) or '없음')
        add('PDF 버전', 'ok', fx['version'])
    if fx['spots']:
        add('별색', 'warn', '별색 %s (D07: 4원색으로 바꿔야 함)' % ', '.join(sorted(fx['spots']))[:120])
    want = geom.get('intent_name')
    ois = [o for o in fx['output_intents'] if o['s'] == '/GTS_PDFX']
    if pdfx in ('x1a', 'x4'):
        if want is None:
            add('출력 의도', 'warn', '없음(ICC 없이 허용 설정)')
        else:
            good = bool(ois) and ois[0]['id'] == want and ois[0]['has_profile']
            add('출력 의도', 'ok' if good else 'fail', (ois[0]['id'] if ois else '없음') + ' (설정: %s)' % want)
    # 검정 글자/선(D07, A05): 그림을 뺀 글자·벡터 중 4색 검정 면적 비율
    try:
        ratio, n = black_text_ratio(pdf, w_mm, h_mm)
        lim = pr.get('black_4c_warn_pct', 1.0)
        add('검정 글자/선', 'ok' if ratio * 100 <= lim else 'warn',
            ('4색 검정 %.1f%% (검정 글자·선 면적 중, 기준 %.1f%%)' % (ratio * 100, lim)) if n else '검정 글자·선 없음')
    except Exception as e:
        add('검정 글자/선', 'warn', '측정 못함: %s' % str(e)[:80])
    # 잉크 총량(TAC): CMYK 이미지로 저해상도 렌더링해 화소별 C+M+Y+K 합의 최대/상위 1%를 구한다
    try:
        import numpy as np
        from PIL import Image
        dpi = max(10, min(50, int(4000 / max(w_mm, h_mm) * 25.4)))
        tif = pdf + '.tac.tif'
        sh(['gs', '-q', '-dBATCH', '-dNOPAUSE', '-dSAFER', '-sDEVICE=tiff32nc', '-r%d' % dpi, '-sOutputFile=' + tif, pdf])
        with Image.open(tif) as im:
            a = np.asarray(im).astype('float32') / 255.0
        os.remove(tif)
        tac = a[..., :4].sum(axis=2) * 100
        mx, p99 = float(tac.max()), float(np.percentile(tac, 99))
        add('잉크 총량(TAC)', 'ok' if mx <= pr['max_tac'] else 'warn', '최대 %.0f%%, 상위1%% %.0f%% (한도 %d%%, 저해상도 측정)' % (mx, p99, pr['max_tac']))
    except Exception as e:
        add('잉크 총량(TAC)', 'warn', '측정 못함: %s' % str(e)[:80])
    return res


# ------------------------------------------------------------ 격리·자원 한도 (A19)
def apply_limits(cfg):
    """메모리 상한(RLIMIT_DATA: 자식 Ghostscript·Chromium도 물려받음. Chromium이 예약만 하는 큰 주소 공간은 세지 않아
    RLIMIT_AS와 달리 Chromium이 뜬다)과 전체 시간 상한(SIGALRM)."""
    mb = cfg['render_max_mem_mb']
    if mb:
        lim = int(mb) << 20
        soft, hard = resource.getrlimit(resource.RLIMIT_DATA)
        if hard != resource.RLIM_INFINITY: lim = min(lim, hard)
        resource.setrlimit(resource.RLIMIT_DATA, (lim, hard))

    def on_alarm(signum, frame):
        raise RetryableError('렌더 시간 초과(%d초)' % cfg['render_timeout'])
    signal.signal(signal.SIGALRM, on_alarm)
    signal.alarm(int(cfg['render_timeout']))


def clean_stale_work(base, hours):
    """--work 폴더에 남은 오래된 ds_* 임시 폴더(강제 종료된 렌더의 흔적) 지우기"""
    if not base or not hours or not os.path.isdir(base): return 0
    n, cut = 0, time.time() - hours * 3600
    for name in os.listdir(base):
        p = os.path.join(base, name)
        try:
            if name.startswith('ds_') and os.path.isdir(p) and not os.path.islink(p) and os.lstat(p).st_mtime < cut:
                shutil.rmtree(p, ignore_errors=True); n += 1
        except OSError:
            pass
    return n


def write_result(path, d):
    if not path: return
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf8') as f: json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _on_term(signum, frame):
    raise SystemExit(143)


def main():
    ap = argparse.ArgumentParser(description='디스 인쇄 작업 1건 처리')
    ap.add_argument('job'); ap.add_argument('--out', default='endprintfile'); ap.add_argument('--work')
    ap.add_argument('--result-json', help='끝나면 결과(status, folder, pdf, meta, error)를 쓸 JSON 경로')
    a = ap.parse_args()
    signal.signal(signal.SIGTERM, _on_term)
    res_path = os.path.abspath(a.result_json) if a.result_json else None

    def early_fail(jid, msg):
        write_result(res_path, {'job_id': jid, 'status': 'fail', 'folder': None, 'pdf': None, 'meta': None,
                                'error': msg, 'retryable': False})
        print(msg); sys.exit(2)
    try:
        with open(a.job, 'rb') as f:
            job = ds_spec.parse_json(f.read())
        if not isinstance(job, dict): raise ds_spec.SpecError('작업 명세 형식 오류')
    except (OSError, ds_spec.SpecError) as e:
        early_fail(None, '작업 명세를 읽지 못했습니다: %s' % str(e)[:200])
    now = datetime.datetime.now().astimezone()
    jid = job.get('job_id') or ds_spec.new_issue_id(now)
    if not isinstance(jid, str) or not ds_spec.SAFE_JOB_ID_RE.fullmatch(jid):
        # 결과 폴더 이름으로 쓰이므로 경로 문자가 든 번호는 폴더를 만들기 전에 거부한다(R10)
        early_fail(None, '작업 번호 형식 오류: 렌더하지 않습니다')
    warns, checks, t0 = [], [], time.time()
    status, pf, err, trim_mm, retry = 'fail', [], None, (0, 0), False
    pr, ignored, final = {'bleed_mm': 0, 'marks': False}, [], None
    extra = {}
    try:
        cfg = ds_config.load()
        prof = ds_config.print_profile(cfg)
        rprof = ds_config.render_profile(cfg)
    except ds_config.ConfigError as e:
        cfg, prof, rprof, err = None, {}, {}, 'ConfigError: %s' % e
    if cfg:
        apply_limits(cfg)
        clean_stale_work(a.work, cfg['work_stale_hours'])
    work = tempfile.mkdtemp(prefix='ds_', dir=a.work) if a.work else tempfile.mkdtemp(prefix='ds_')
    try:
        try:
            if err: raise JobError(err)
            job['job_id'] = jid
            # 회원 쪽 인쇄 옵션(bleed_mm, marks)만 받고 나머지 인쇄 사양은 서버 설정에서 (A03)
            pr, ignored = ds_spec.print_options(job.get('print'), cfg, strict=False)
            job['edits'] = ds_spec.check_render_job(job, cfg)        # 3중 검증의 마지막 단계 (A12)
            job['print'] = dict(pr)
            # ICC(D02)·출력 의도(D01): 설정이 없으면 조용히 넘어가지 않고 실패(시험용 allow_no_icc 예외)
            intent = None
            if cfg['icc']:
                name, data = icc_info(cfg['icc'])
                intent = (cfg['icc_name'] or name, data)
            elif cfg['pdfx'] != 'none' and not cfg['allow_no_icc']:
                raise JobError('인쇄 설정에 ICC 프로파일(DS_ICC)이 없습니다: 출력 의도와 RGB 변환에 필요')
            typ = job['source']['type']
            if typ == 'ai': composed, trim, trim_mm, info = render_ai(job, work, warns, checks, cfg)
            elif typ == 'psd': composed, trim, trim_mm, info = render_psd(job, work, warns, checks, cfg)
            else: raise JobError('지원하지 않는 원본 형식: %s' % typ)
            bleed_mm = pr['bleed_mm']
            marks = pr['marks']
            if marks and bleed_mm == 0:
                warns.append('도련 0mm로 재단선 포함본을 만들었습니다(도련이 필요하면 도련을 고르세요)')
            slug_mm = cfg['marks_slug_mm'] if marks else 0.0
            # 크기 선택(A10, D12): 같은 비율 배율. 도련·여백은 배율과 무관한 실제 mm.
            if job.get('size'):
                try:
                    scale = ds_spec.size_scale(job['size']['w_mm'], trim_mm, cfg, 2 * bleed_mm + 2 * slug_mm)
                except ds_spec.SpecError as e:
                    raise JobError('크기 선택: %s' % e)
            else:
                scale = 1.0
                if max(trim_mm) + 2 * bleed_mm + 2 * slug_mm > cfg['page_max_mm']:
                    raise JobError('PDF 한 페이지로 만들 수 있는 크기(%.0fmm)를 넘습니다' % cfg['page_max_mm'])
            out_mm = (trim_mm[0] * scale, trim_mm[1] * scale)
            # 도련 채우기(A07, D03): AI는 아트보드 바깥 그림이 도련 폭 이상 있으면 원본 그대로, 아니면 거울 확장
            if bleed_mm <= 0:
                fill = 'none'
            elif typ == 'ai' and all(v + 0.05 >= bleed_mm / scale for v in info['outside_mm']):
                fill = 'source'
            else:
                fill = 'mirror'
            if fill == 'mirror':
                warns.append('도련 %gmm를 재단선 안쪽 가장자리를 뒤집어 채웠습니다(도련에 글자·로고가 걸리는지는 검사하지 않음)' % bleed_mm)
            # 색 준비(A05, A06)
            prepped = os.path.join(work, 'colors.pdf')
            cstats = ColorPrep(cfg, cfg['icc'] if intent else None).run(composed, prepped)
            if cstats['rgb_left']:
                warns.append('ICC로 바꾸지 못한 RGB %d개는 Ghostscript 기본 변환을 썼습니다' % cstats['rgb_left'])
            laid = os.path.join(work, 'laid.pdf')
            mtext = '%s   재단 %.1f x %.1f mm' % (jid, out_mm[0], out_mm[1])
            # 여백은 0.1pt(=1/720인치, Ghostscript 윤곽선 좌표 격자)의 배수로 맞춘다: 재단선 포함본과 없는 본의
            # 재단·도련 영역 그림이 화소 단위로 같도록(5mm -> 14.2pt, 차이 0.01mm)
            slug_pt = round(slug_mm * MM * 10) / 10.0
            g = layout_page(prepped, laid, trim, (scale * info['fit'][0], scale * info['fit'][1]), bleed_mm * MM, slug_pt, fill,
                            marks={'text': mtext} if marks else None, cfg=cfg)
            # x1a: 투명도가 있으면 Ghostscript가 페이지를 평탄화한다(PDF 1.3) — 그 해상도를 정한다
            flat = None
            lf = pdf_facts(laid)
            if cfg['pdfx'] == 'x1a' and lf['trans']:
                long_in = max(g['page']) / 72.0
                flat = int(max(72, min(cfg['flatten_ppi'], cfg['flatten_max_px'] / long_in)))
            final = os.path.join(work, 'print.pdf')
            to_cmyk(laid, final, None, cfg['outline_text'], cfg['pdf_compat'], cfg['gs_timeout'], flatten_ppi=flat)
            if flat and any(wd >= 0.9 * g['page'][0] / 72.0 * flat for wd in pdf_facts(final)['image_widths']):
                warns.append('투명도가 있어 페이지 전체를 %dppi 그림으로 평탄화했습니다(PDF/X-1a 조건, 글자·벡터도 그림이 됨)' % flat)
            else:
                flat = None             # 쓰이지 않는 투명도 자원만 있었던 경우: Ghostscript가 평탄화하지 않음
            finalize_pdf(final, trim_mm, bleed_mm, jid, now, boxes=g, intent=intent)
            size_b = os.path.getsize(final)
            if size_b > cfg['max_output_mb'] * (1 << 20):
                raise JobError('결과 PDF가 너무 큽니다(%.1fMB, 한도 %gMB)' % (size_b / 1048576.0, cfg['max_output_mb']))
            eff = None
            if typ == 'psd':
                eff = min(info['px'][0] / (out_mm[0] / 25.4), info['px'][1] / (out_mm[1] / 25.4))
            geom = {'page_mm': (g['page'][0] / MM, g['page'][1] / MM), 'out_mm': out_mm, 'pdfx': cfg['pdfx'],
                    'intent_name': intent[0] if intent else None, 'psd_eff_ppi': eff}
            pf = checks + preflight(final, trim_mm, bleed_mm, dict(rprof, bleed_mm=bleed_mm), geom)
            fails = [x for x in pf if x[1] == 'fail']
            status = 'ready' if not fails else 'hold'
            names = {x[0] for x in pf if x[1] != 'ok'}
            x1a_items = ('RGB·Lab·ICC 기반 색 없음', '투명도 없음', 'PDF 버전', '출력 의도', '재단/도련 박스', '글꼴 없음(윤곽선)')
            pdfx = None
            if cfg['pdfx'] == 'x1a':
                pdfx = 'x1a-조건충족(선언 없음)' if not names & set(x1a_items) else 'x1a-조건미충족'
            extra = {'bleed_fill': fill, 'size': {'w_mm': round(out_mm[0], 2), 'h_mm': round(out_mm[1], 2), 'scale': round(scale, 6)},
                     'out_trim_mm': [round(out_mm[0], 2), round(out_mm[1], 2)], 'page_mm': [round(v / MM, 2) for v in g['page']],
                     'pdfx': pdfx, 'output_intent': intent[0] if intent else None, 'flattened_ppi': flat, 'colors': cstats,
                     'outside_mm': info.get('outside_mm'), 'psd_eff_ppi': round(eff, 1) if eff else None}
            if typ == 'psd': extra['isolation_blocked'] = info['blocked']
        except RetryableError as e:
            err, retry, final = '%s: %s' % (type(e).__name__, e), True, None
        except MemoryError:
            err, retry, final = 'MemoryError: 메모리 상한(%sMB)에 걸렸습니다' % (cfg or {}).get('render_max_mem_mb'), True, None
        except Exception as e:
            err = '%s: %s' % (type(e).__name__, e)
            final = None
        finally:
            signal.alarm(0)
        folder = os.path.abspath(os.path.join(a.out, now.strftime('%Y'), now.strftime('%m'), jid))
        os.makedirs(folder, exist_ok=True)
        sha, dst = None, None
        if final and os.path.exists(final):
            dst = os.path.join(folder, 'print.pdf' if status == 'ready' else 'print_HOLD.pdf')
            shutil.copy2(final, dst)
            with open(dst, 'rb') as f:                       # 최종 파일 기준 해시(D18)
                sha = hashlib.sha256(f.read()).hexdigest()
        with open(os.path.join(folder, 'job.json'), 'w', encoding='utf8') as f:
            json.dump(job, f, ensure_ascii=False, indent=1)
        iso = {'chromium_js': False, 'chromium_network': 'blocked', 'chromium_files': 'job temp only',
               'chromium_sandbox': chromium_sandbox(cfg) if cfg else None, 'euid': os.geteuid(),
               'mem_limit_mb': (cfg or {}).get('render_max_mem_mb'), 'timeout_sec': (cfg or {}).get('render_timeout')}
        meta = {'job_id': jid, 'issue_id': jid, 'status': status if not err else 'fail', 'error': err, 'warnings': warns, 'sha256': sha,
                'trim_mm': [round(trim_mm[0], 2), round(trim_mm[1], 2)], 'bleed_mm': pr['bleed_mm'], 'marks': bool(pr['marks']),
                'preflight': [{'item': k, 'result': s, 'detail': m} for k, s, m in pf], 'created': now.isoformat(timespec='seconds'),
                'seconds': round(time.time() - t0, 2), 'retryable': retry,
                'render_version': ds_config.RENDER_VERSION, 'profile': prof, 'render_profile': {k: rprof[k] for k in ds_config.RENDER_PROFILE_KEYS if k in rprof}, 'print_ignored': ignored, 'isolation': iso}
        meta.update(extra)
        if meta['status'] == 'hold':
            meta['hold_reasons'] = ['%s: %s' % (k, m) for k, s, m in pf if s == 'fail']
        mp = os.path.join(folder, 'meta.json')
        with open(mp, 'w', encoding='utf8') as f:
            json.dump(meta, f, ensure_ascii=False, indent=1)
        write_result(res_path, {'job_id': jid, 'status': meta['status'], 'folder': folder,
                                'pdf': dst if meta['status'] == 'ready' else None, 'meta': mp, 'error': err, 'retryable': retry})
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print('작업 %s: %s (%.1f초) -> %s' % (jid, meta['status'], meta['seconds'], folder))
    for k, s, m in pf: print('  [%s] %s: %s' % (s, k, m))
    for w_ in warns: print('  [경고]', w_)
    if err: print('  [오류]', err)
    sys.exit(0 if meta['status'] == 'ready' else 2)


if __name__ == '__main__':
    main()
