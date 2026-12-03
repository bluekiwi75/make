#!/usr/bin/env python3
"""디스(DS) 인쇄 작업 1건 처리: 작업 명세(job.json) + 원본(AI/PSD) -> 인쇄용 CMYK PDF -> 자동 검사 -> endprintfile 저장

사용:
  python3 -I tools/render_job.py job.json --out endprintfile [--work 임시폴더]

필요: pypdf, pdfplumber, reportlab(AI 글자), numpy, pillow, psd-tools + playwright(PSD), ghostscript, poppler-utils(pdfinfo/pdffonts/pdfimages)
원본 파일은 읽기만 하며 수정하지 않습니다.

job.json 예 (로컬 작업기가 만든다. 회원 입력은 ds_spec.validate를 거친 뒤 ds_spec.to_render_job으로 바뀐다):
{
  "job_id": "DS-20261203-0123456789AB",
  "source": {"type": "ai", "path": "/원본/677252W.ai"},
  "edits": {"texts": [{"name": "텍스트 2", "text": "차 한잔의 여유"}],
            "images": [{"name": "Layer 1", "file": "/작업폴더/assets/A1234abcd.png"}]},
  "print": {"bleed_mm": 0, "marks": false}
}
- AI: 글자(name은 변환기가 붙인 '텍스트 N')를 교체. 바꾸지 않은 글자와 그림은 원본 그대로.
- PSD: 글자와 이미지 레이어(name) 교체. 레이어 효과(그림자 등)는 이미지 레이어에 반영되지 않음.
- print에서는 bleed_mm, marks만 읽는다. 잉크 한도·ICC·최소 해상도·윤곽선화는 ds_config(서버 설정)에서 정해지며
  작업 명세에 넣어도 무시된다(meta.json의 print_ignored에 기록). 옛 예시(max_tac 등 포함)도 그대로 돌아간다.
- 결과 PDF: 글자는 윤곽선(글꼴 0개, D06), 문서 정보는 발급번호·DS·만든 시각만 남기고 원본의 문서 정보·XMP 등은 지운다(D18).
"""
import argparse, datetime, hashlib, html, json, os, re, shutil, subprocess, sys, tempfile, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ds_config, ds_spec

# 편집기/원본 글꼴 이름 -> 서버에 설치된 글꼴 (fc-list 이름). 필요하면 여기에 추가한다.
FONT_MAP = [
    (r'NanumBarunGothic', 'NanumBarunGothic', 'NanumBarunGothicBold.ttf', 'NanumBarunGothic.ttf'),
    (r'NanumGothic', 'NanumGothic', 'NanumGothicBold.ttf', 'NanumGothic.ttf'),
    (r'NanumMyeongjo', 'NanumMyeongjo', 'NanumMyeongjoBold.ttf', 'NanumMyeongjo.ttf'),
    (r'NotoSansCJK|NotoSansKR', 'Noto Sans CJK KR', None, None),
]
FONT_DIRS = ['/usr/share/fonts/truetype/nanum', '/usr/share/fonts/opentype/noto', os.path.expanduser('~/.fonts')]
FALLBACK_FAMILY = 'NanumBarunGothic'


# 큰 PSD(수백 MB)로 만든 PDF는 이미지 스트림이 pypdf 기본 안전 한도(75MB)를 넘는다.
# 이 프로그램은 자체 제작 파일(원본과 자체 생성 PDF)만 읽으므로 한도를 올린다.
import pypdf.filters as _pf
for _k in ('MAX_DECLARED_STREAM_LENGTH', 'MAX_ARRAY_BASED_STREAM_OUTPUT_LENGTH', 'ZLIB_MAX_OUTPUT_LENGTH'):
    setattr(_pf, _k, 4_000_000_000)


class JobError(Exception):
    pass


# 결과 PDF에 남기지 않는 페이지 키(원본 프로그램의 내부 데이터·메타데이터)
PAGE_PRIVATE_KEYS = ('/PieceInfo', '/Metadata', '/Thumb', '/LastModified')


def sh(cmd, timeout=300):
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    if r.returncode != 0:
        raise JobError('%s 실패: %s' % (cmd[0], (r.stderr or b'').decode('utf8', 'replace').strip()[-300:]))
    return r.stdout.decode('utf8', 'replace')


def font_installed(family):
    try:
        out = subprocess.run(['fc-list', family, 'family'], stdout=subprocess.PIPE, timeout=20).stdout.decode('utf8', 'replace')
        return bool(out.strip())
    except Exception:
        return False


def resolve_font(name, bold=True):
    """원본 글꼴 이름 -> (설치된 글꼴 family, TTF 경로 또는 None, 대체 여부)"""
    for pat, fam, ttf_b, ttf_r in FONT_MAP:
        if re.search(pat, name or '', re.I):
            ttf = ttf_b if bold else ttf_r
            path = None
            for d in FONT_DIRS:
                if ttf and os.path.exists(os.path.join(d, ttf)): path = os.path.join(d, ttf); break
            return fam, path, False
    return FALLBACK_FAMILY, None, True


# ------------------------------------------------------------ AI
def render_ai(job, work, warns):
    import ai_to_ds
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import DecodedStreamObject, NameObject, RectangleObject
    from reportlab.pdfgen import canvas as rl
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    src = job['source']['path']
    with open(src, 'rb') as f:
        if not f.read(8).startswith(b'%PDF'):
            raise JobError('PDF 호환 없이 저장된 AI입니다 (AI 저장 시 "PDF 호환 파일 만들기" 필요)')
    data, info = ai_to_ds.convert(src, 4.0)
    W, H = info['page_pt']
    x0, t0, x1, b1 = info['area_pt']
    texts = {l['name']: l for l in data['layers'] if l['kind'] == 'text'}
    edits = {e['name']: e for e in job.get('edits', {}).get('texts', [])}
    for n in edits:
        if n not in texts: raise JobError('편집 대상 글자를 찾을 수 없습니다: %s' % n)
    if job.get('edits', {}).get('images'):
        warns.append('AI의 그림 교체는 아직 지원하지 않아 무시했습니다')

    reader = PdfReader(src)
    page = reader.pages[0]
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

    # 새 글자를 원본 위치에 CMYK, TrueType으로 덮어쓰기 (reportlab)
    ov_path = os.path.join(work, 'overlay.pdf')
    c = rl.Canvas(ov_path, pagesize=(W, H))
    reg = {}
    for n, e in edits.items():
        l = texts[n]
        fam, ttf, subst = resolve_font(l['font'], True)
        if not ttf:
            raise JobError('글꼴 파일을 찾지 못했습니다: %s (FONT_MAP/FONT_DIRS 확인)' % l['font'])
        if ttf not in reg:
            pdfmetrics.registerFont(TTFont(os.path.basename(ttf), ttf)); reg[ttf] = os.path.basename(ttf)
        fn = reg[ttf]
        txt = e['text']
        wid = pdfmetrics.stringWidth(txt, fn, l['size_pt'])
        scale = 100.0
        if e.get('fit', True) and wid > l['w_pt'] * 1.0 and l['w_pt'] > 0:
            scale = max(60.0, 100.0 * l['w_pt'] / wid)       # 원본 글자 폭보다 길면 가로로 줄임(최대 60%)
            if wid * scale / 100 > l['w_pt'] * 1.02:
                warns.append('%s: 새 글자가 원래 영역보다 깁니다 (%.0f%%로 줄여도 초과)' % (n, scale))
        k = l['cmyk']
        c.setFillColorCMYK(k[0], k[1], k[2], k[3])
        t = c.beginText(l['ox'], l['oy'])
        t.setFont(fn, l['size_pt'])
        t.setHorizScale(scale)
        t.textOut(txt)
        c.drawText(t)
        if subst: warns.append('%s: 글꼴 %s -> %s 로 대체' % (n, l['font'], fam))
    c.showPage(); c.save()
    if edits:
        page.merge_page(PdfReader(ov_path).pages[0])

    # 재단 크기(아트보드)로 자르기 (+도련)
    bleed = job.get('print', {}).get('bleed_mm', 0) * 72.0 / 25.4
    if bleed > 0:
        warns.append('AI 도련: 원본이 도련 영역까지 그려져 있지 않으면 도련 부분은 흰색입니다 (배경 확장은 자동으로 하지 않음)')
    trim = (x0, H - b1, x1, H - t0)                      # PDF 좌표(아래쪽 기준)
    media = (trim[0] - bleed, trim[1] - bleed, trim[2] + bleed, trim[3] + bleed)
    for key in ('/MediaBox', '/CropBox', '/TrimBox', '/BleedBox', '/ArtBox'):
        if key in page: del page[key]
    page.mediabox = RectangleObject(media)
    page.cropbox = RectangleObject(media)
    out = os.path.join(work, 'composed.pdf')
    with open(out, 'wb') as f: w.write(f)
    trim_mm = ((trim[2] - trim[0]) * 25.4 / 72.0, (trim[3] - trim[1]) * 25.4 / 72.0)
    return out, trim_mm


# ------------------------------------------------------------ PSD
def render_psd(job, work, warns):
    from psd_tools import PSDImage
    from playwright.sync_api import sync_playwright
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
    bleed = job.get('print', {}).get('bleed_mm', 0) / 25.4
    tw, th = W / ppi, H / ppi
    pw, ph = tw + 2 * bleed, th + 2 * bleed
    t_edits = {e['name']: e for e in job.get('edits', {}).get('texts', [])}
    i_edits = {e['name']: e for e in job.get('edits', {}).get('images', [])}
    seen = set(); parts = []
    for i, l in enumerate(psd.descendants()):
        if l.is_group() or not l.visible: continue
        left, top = l.left / ppi + bleed, l.top / ppi + bleed
        op = (l.opacity / 255.0) if l.opacity is not None else 1
        if l.kind == 'type':
            ex = ds_batch._psd_text_extra(l)
            text = (l.text or '').replace('\r', '\n')
            if l.name in t_edits: text = t_edits[l.name]['text']; seen.add(('t', l.name))
            if ex['caps']: text = text.upper()
            fam, _, subst = resolve_font(ex['font'] or '', True)
            if ex['font'] and (subst or not font_installed(fam)):
                warns.append('%s: 글꼴 %s -> %s 로 대체' % (l.name, ex['font'], fam))
            weight = 900 if re.search(r'Black|Heavy', ex['font'] or '', re.I) else 700 if re.search(r'Bold', ex['font'] or '', re.I) else 400
            size_in = (ex['size'] or l.height * 0.8) / ppi
            cx, cy = (l.left + l.width / 2.0) / ppi + bleed, (l.top + l.height / 2.0) / ppi + bleed
            import math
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
            parts.append('<div data-w="%.5f" style="%s">%s</div>' % (target_in, ';'.join(css), html.escape(text)))
        else:
            if l.width <= 0 or l.height <= 0: continue
            fp = os.path.join(work, 'l%d.png' % i)
            if l.name in i_edits:
                from PIL import Image
                ds_spec.check_image_file(i_edits[l.name]['file'])    # PNG/JPEG, 크기·화소 한도(D20) 재확인
                im = Image.open(i_edits[l.name]['file']).convert('RGBA')
                tw_, th_ = l.width, l.height
                k = max(tw_ / im.width, th_ / im.height)         # 영역을 채우도록(cover) 맞춤
                im = im.resize((max(1, round(im.width * k)), max(1, round(im.height * k))))
                ox, oy = (im.width - tw_) // 2, (im.height - th_) // 2
                im.crop((ox, oy, ox + tw_, oy + th_)).save(fp); seen.add(('i', l.name))
            else:
                im = l.topil()
                if im is None: continue
                im.save(fp)
            parts.append('<img src="file://%s" style="position:absolute;left:%.5fin;top:%.5fin;width:%.5fin;height:%.5fin;opacity:%.2f">'
                         % (fp, left, top, l.width / ppi, l.height / ppi, op))
    for n in t_edits:
        if ('t', n) not in seen: raise JobError('편집 대상 글자 레이어를 찾을 수 없습니다: %s' % n)
    for n in i_edits:
        if ('i', n) not in seen: raise JobError('편집 대상 이미지 레이어를 찾을 수 없습니다: %s' % n)
    doc = ('<!doctype html><meta charset=utf-8><style>@page{size:%.5fin %.5fin;margin:0}html,body{margin:0;padding:0}'
           '#p{position:relative;width:%.5fin;height:%.5fin;overflow:hidden;background:#fff}</style><div id=p>%s</div>'
           % (pw, ph, pw, ph, ''.join(parts)))
    hp = os.path.join(work, 'page.html')
    open(hp, 'w', encoding='utf8').write(doc)
    out = os.path.join(work, 'composed.pdf')
    with sync_playwright() as pw_:
        b = pw_.chromium.launch(executable_path=os.environ.get('DS_CHROMIUM') or None)
        q = b.new_page()
        q.goto('file://' + hp)
        q.wait_for_timeout(300)
        # 글꼴이 달라 원본 글자 폭보다 넓어지면 폭에 맞춰 줄인다 (최대 60%까지)
        q.evaluate("""() => document.querySelectorAll('[data-w]').forEach(e => {
            const t = parseFloat(e.dataset.w) * 96, w = e.offsetWidth;
            if (w > t) { const k = Math.max(0.6, t / w); e.style.fontSize = (parseFloat(getComputedStyle(e).fontSize) * k) + 'px'; }
        })""")
        q.pdf(path=out, width='%.5fin' % pw, height='%.5fin' % ph, print_background=True, prefer_css_page_size=True)
        b.close()
    return out, (tw * 25.4, th * 25.4)


# ------------------------------------------------------------ 인쇄 변환 / 검사
def to_cmyk(src, dst, icc=None, outline=True, compat='1.6', timeout=300):
    """CMYK 변환. outline=True면 글자를 윤곽선(벡터 도형)으로 바꿔 글꼴을 하나도 남기지 않는다(D06, -dNoOutputFonts)."""
    cmd = ['gs', '-q', '-dBATCH', '-dNOPAUSE', '-dSAFER', '-sDEVICE=pdfwrite', '-dCompatibilityLevel=' + compat,
           '-sColorConversionStrategy=CMYK', '-dProcessColorModel=/DeviceCMYK',
           '-dAutoFilterColorImages=false', '-dColorImageFilter=/FlateEncode',
           '-dAutoFilterGrayImages=false', '-dGrayImageFilter=/FlateEncode',
           '-dDownsampleColorImages=false', '-dDownsampleGrayImages=false', '-dDownsampleMonoImages=false']
    cmd.append('-dNoOutputFonts' if outline else '-dEmbedAllFonts=true')
    if icc: cmd.append('-sOutputICCProfile=' + icc)
    sh(cmd + ['-sOutputFile=' + dst, src], timeout=timeout)


def pdf_date(dt):
    off = dt.utcoffset()
    if off is None:
        return 'D:' + dt.strftime('%Y%m%d%H%M%S')
    m = int(off.total_seconds() // 60)
    return "D:%s%s%02d'%02d'" % (dt.strftime('%Y%m%d%H%M%S'), '+' if m >= 0 else '-', abs(m) // 60, abs(m) % 60)


def finalize_pdf(pdf, trim_mm, bleed_mm, issue_id, created):
    """재단/도련 박스를 넣고 문서 정보를 새로 쓴다(D18, A09).
    남기는 것: 제목 = 발급번호, 만든 프로그램 = DS, 만든 시각. 지우는 것: 원본·Ghostscript가 남긴 문서 정보,
    XMP, 페이지 부속 데이터. 회원 번호·이름·원본 경로는 처음부터 넣지 않는다."""
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import RectangleObject
    r = PdfReader(pdf); p = r.pages[0]
    pt = 72.0 / 25.4
    b = bleed_mm * pt
    W, H = float(p.mediabox.width), float(p.mediabox.height)
    p.trimbox = RectangleObject((b, b, W - b, H - b))
    p.bleedbox = RectangleObject((0, 0, W, H))
    p.artbox = p.trimbox
    for key in PAGE_PRIVATE_KEYS:
        if key in p: del p[key]
    w = PdfWriter(); w.add_page(p)          # 페이지에서 닿는 객체만 복사된다(원본의 문서 XMP는 따라오지 않음)
    d = pdf_date(created)
    w.metadata = {'/Title': issue_id, '/Creator': 'DS', '/Producer': 'DS %s' % ds_config.RENDER_VERSION,
                  '/CreationDate': d, '/ModDate': d}
    if '/Metadata' in w._root_object: del w._root_object['/Metadata']
    tmp = pdf + '.tmp'
    with open(tmp, 'wb') as f: w.write(f)
    os.replace(tmp, pdf)


def set_boxes(pdf, trim_mm, bleed_mm):
    """(옛 이름 호환) 박스만 넣는 대신 finalize_pdf를 쓰세요."""
    finalize_pdf(pdf, trim_mm, bleed_mm, 'DS', datetime.datetime.now().astimezone())


def pdf_fonts(pdf):
    """pdffonts의 글꼴 줄 목록(머리 두 줄 제외)"""
    return [l for l in sh(['pdffonts', pdf]).splitlines()[2:] if l.strip()]


def preflight(pdf, trim_mm, bleed_mm, pr):
    """결과: [(항목, 'ok'|'warn'|'fail', 설명)]"""
    from pypdf import PdfReader
    res = []
    add = lambda k, s, m: res.append((k, s, m))
    try:
        r = PdfReader(pdf); p = r.pages[0]
        add('열림', 'ok' if len(r.pages) == 1 else 'fail', '페이지 %d' % len(r.pages))
    except Exception as e:
        return [('열림', 'fail', str(e)[:100])]
    mm = 25.4 / 72.0
    w_mm, h_mm = float(p.mediabox.width) * mm, float(p.mediabox.height) * mm
    ew, eh = trim_mm[0] + 2 * bleed_mm, trim_mm[1] + 2 * bleed_mm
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
    if imgs:
        low = min(float(i[12]) for i in imgs)
        s = 'ok' if low >= pr['min_ppi'] else 'warn'
        add('이미지 해상도', s, '최저 %.0fppi (기준 %d)' % (low, pr['min_ppi']))
    # 벡터 RGB 연산자 검사
    try:
        content = p.get_contents().get_data().decode('latin1')
        n_rgb = len(re.findall(r'(?<![A-Za-z])(rg|RG)(?![A-Za-z])', content))
        add('벡터 색상', 'ok' if n_rgb == 0 else 'fail', 'RGB 연산자 %d개' % n_rgb)
    except Exception:
        pass
    # 잉크 총량(TAC): CMYK 이미지로 저해상도 렌더링해 화소별 C+M+Y+K 합의 최대/상위 1%를 구한다
    try:
        import numpy as np
        from PIL import Image
        dpi = max(10, min(50, int(4000 / max(w_mm, h_mm) * 25.4)))
        tif = pdf + '.tac.tif'
        sh(['gs', '-q', '-dBATCH', '-dNOPAUSE', '-sDEVICE=tiff32nc', '-r%d' % dpi, '-sOutputFile=' + tif, pdf])
        a = np.asarray(Image.open(tif)).astype('float32') / 255.0
        os.remove(tif)
        tac = a[..., :4].sum(axis=2) * 100
        mx, p99 = float(tac.max()), float(np.percentile(tac, 99))
        add('잉크 총량(TAC)', 'ok' if mx <= pr['max_tac'] else 'warn', '최대 %.0f%%, 상위1%% %.0f%% (한도 %d%%, 저해상도 측정)' % (mx, p99, pr['max_tac']))
    except Exception as e:
        add('잉크 총량(TAC)', 'warn', '측정 못함: %s' % str(e)[:80])
    return res


def main():
    ap = argparse.ArgumentParser(description='디스 인쇄 작업 1건 처리')
    ap.add_argument('job'); ap.add_argument('--out', default='endprintfile'); ap.add_argument('--work')
    a = ap.parse_args()
    job = json.load(open(a.job, encoding='utf8'))
    now = datetime.datetime.now().astimezone()
    jid = job.get('job_id') or ds_spec.new_issue_id(now)
    if not isinstance(jid, str) or not ds_spec.SAFE_JOB_ID_RE.fullmatch(jid):
        # 결과 폴더 이름으로 쓰이므로 경로 문자가 든 번호는 폴더를 만들기 전에 거부한다
        print('작업 번호 형식 오류: 렌더하지 않습니다'); sys.exit(2)
    warns, t0 = [], time.time()
    status, pf, err, trim_mm = 'fail', [], None, (0, 0)
    pr, ignored, final = {'bleed_mm': 0, 'marks': False}, [], None
    try:
        cfg = ds_config.load()
        prof = ds_config.print_profile(cfg)
    except ds_config.ConfigError as e:
        cfg, prof, err = None, {}, 'ConfigError: %s' % e
    work = tempfile.mkdtemp(prefix='ds_', dir=a.work) if a.work else tempfile.mkdtemp(prefix='ds_')
    try:
        if err: raise JobError(err)
        job['job_id'] = jid
        # 회원 쪽 인쇄 옵션(bleed_mm, marks)만 받고 나머지 인쇄 사양은 서버 설정에서 (A03)
        pr, ignored = ds_spec.print_options(job.get('print'), cfg, strict=False)
        job['edits'] = ds_spec.check_render_job(job, cfg)        # 3중 검증의 마지막 단계 (A12)
        job['print'] = dict(pr)
        if pr['marks']:
            warns.append('재단선 포함본은 아직 지원하지 않아 재단선 없이 만들었습니다')
        if job.get('size') is not None:
            raise JobError('크기 선택(size)은 아직 지원하지 않습니다')
        rpr = dict(prof, bleed_mm=pr['bleed_mm'])
        typ = job['source']['type']
        if typ == 'ai': composed, trim_mm = render_ai(job, work, warns)
        elif typ == 'psd': composed, trim_mm = render_psd(job, work, warns)
        else: raise JobError('지원하지 않는 원본 형식: %s' % typ)
        final = os.path.join(work, 'print.pdf')
        to_cmyk(composed, final, prof['icc'], prof['outline_text'], prof['pdf_compat'], cfg['gs_timeout'])
        finalize_pdf(final, trim_mm, pr['bleed_mm'], jid, now)
        pf = preflight(final, trim_mm, pr['bleed_mm'], rpr)
        fails = [x for x in pf if x[1] == 'fail']
        status = 'ready' if not fails else 'hold'
    except Exception as e:
        err = '%s: %s' % (type(e).__name__, e)
        final = None
    folder = os.path.join(a.out, now.strftime('%Y'), now.strftime('%m'), jid)
    os.makedirs(folder, exist_ok=True)
    sha = None
    if final and os.path.exists(final):
        dst = os.path.join(folder, 'print.pdf' if status == 'ready' else 'print_HOLD.pdf')
        shutil.copy2(final, dst)
        with open(dst, 'rb') as f:                       # 최종 파일 기준 해시(D18)
            sha = hashlib.sha256(f.read()).hexdigest()
    json.dump(job, open(os.path.join(folder, 'job.json'), 'w', encoding='utf8'), ensure_ascii=False, indent=1)
    meta = {'job_id': jid, 'issue_id': jid, 'status': status if not err else 'fail', 'error': err, 'warnings': warns, 'sha256': sha,
            'trim_mm': [round(trim_mm[0], 2), round(trim_mm[1], 2)], 'bleed_mm': pr['bleed_mm'], 'marks': False,
            'preflight': [{'item': k, 'result': s, 'detail': m} for k, s, m in pf], 'created': now.isoformat(timespec='seconds'),
            'seconds': round(time.time() - t0, 2),
            'render_version': ds_config.RENDER_VERSION, 'profile': prof, 'print_ignored': ignored}
    json.dump(meta, open(os.path.join(folder, 'meta.json'), 'w', encoding='utf8'), ensure_ascii=False, indent=1)
    shutil.rmtree(work, ignore_errors=True)
    print('작업 %s: %s (%.1f초) -> %s' % (jid, meta['status'], meta['seconds'], folder))
    for k, s, m in pf: print('  [%s] %s: %s' % (s, k, m))
    for w_ in warns: print('  [경고]', w_)
    if err: print('  [오류]', err)
    sys.exit(0 if meta['status'] == 'ready' else 2)


if __name__ == '__main__':
    main()
