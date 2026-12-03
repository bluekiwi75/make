"""ds_batch(A02)·make_catalog(A11) 시험용 합성 원본 만들기 + 그 자체의 점검 시험.

실제 원본은 쓰지 않는다. AI 대용은 reportlab으로 만든 PDF(확장자 .ai, CMYK), PSD는 psd-tools로 만든다.
글자는 ai_to_ds가 읽는 형태(2바이트 16진 문자열 `<…> Tj`)가 되도록 CID 글꼴 글자를 16진으로 바꿔 쓴다.

명령줄로 합성 폴더(수백 개)도 만든다:
  python3 -I tools/tests/test_batch_synth.py 출력폴더 [개수(기본 300)]
"""
import io, os, random, re, struct, sys, zlib

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
if TOOLS not in sys.path: sys.path.insert(0, TOOLS)

MM = 72 / 25.4


# ------------------------------------------------------------ AI 대용 (PDF)
def _hexify(pdf_path):
    """reportlab이 CID 글꼴 글자를 (…) 문자열로 쓰는 것을 <…> 16진으로 바꾼다(압축 안 한 PDF 전제).
    xref 위치가 달라지므로 pypdf로 다시 써서 바로잡는다."""
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import DecodedStreamObject, NameObject

    def unesc(s):
        out = bytearray(); i = 0
        while i < len(s):
            ch = s[i]
            if ch == 0x5C:
                i += 1; e = s[i]
                if 0x30 <= e <= 0x37:
                    j = i
                    while j < len(s) and j < i + 3 and 0x30 <= s[j] <= 0x37: j += 1
                    out.append(int(s[i:j], 8) & 255); i = j; continue
                out.append({0x6E: 10, 0x72: 13, 0x74: 9, 0x62: 8, 0x66: 12}.get(e, e))
            else:
                out.append(ch)
            i += 1
        return bytes(out)

    r = PdfReader(pdf_path); w = PdfWriter()
    for page in r.pages:
        data = page.get_contents().get_data()
        data = re.sub(rb'\(((?:\\.|[^\\)])*)\)\s*Tj', lambda m: b'<' + unesc(m.group(1)).hex().encode() + b'> Tj', data, flags=re.S)
        page = w.add_page(page)
        st = DecodedStreamObject(); st.set_data(data)
        page[NameObject('/Contents')] = w._add_object(st)
    with open(pdf_path, 'wb') as f: w.write(f)


def make_ai(path, w_mm=90, h_mm=50, texts=('디스 명함', 'DS 010-0000'), outlined=False, bleed_art_mm=0.0,
            raster=False, spot=False, alpha=False, board_mm=None, bg=True):
    """AI 대용 PDF.
    board_mm: (가로, 세로) 주면 그 크기 아트보드 가운데에 w×h 디자인을 그린다(큰 아트보드 + 바탕 사각형).
    bleed_art_mm: 디자인 바깥으로 바탕을 이만큼 더 그린다(도련 여유).
    outlined: 글자 대신 도형만(윤곽선 저장 원본 흉내)."""
    from reportlab.pdfgen import canvas
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.lib.colors import CMYKColorSep
    try: pdfmetrics.getFont('HYGothic-Medium')
    except KeyError: pdfmetrics.registerFont(UnicodeCIDFont('HYGothic-Medium'))
    W, H = w_mm * MM, h_mm * MM
    PW, PH = (board_mm[0] * MM, board_mm[1] * MM) if board_mm else (W, H)
    ox, oy = (PW - W) / 2, (PH - H) / 2
    c = canvas.Canvas(path, pagesize=(PW, PH), pageCompression=0)
    b = bleed_art_mm * MM
    if bg:
        c.setFillColorCMYK(0.6, 0.4, 0, 0)
        c.rect(ox - b, oy - b, W + 2 * b, H + 2 * b, stroke=0, fill=1)
    c.setFillColorCMYK(0, 0.2, 0.9, 0)
    p = c.beginPath(); p.moveTo(ox + W * 0.1, oy + H * 0.1); p.curveTo(ox + W * 0.2, oy + H * 0.5, ox + W * 0.3, oy + H * 0.2, ox + W * 0.25, oy + H * 0.1); p.close()
    c.drawPath(p, stroke=0, fill=1)
    if alpha:
        c.saveState(); c.setFillAlpha(0.5); c.setFillColorCMYK(0, 0, 0, 1)
        c.circle(ox + W * 0.8, oy + H * 0.5, H * 0.2, stroke=0, fill=1); c.restoreState()
    if spot:
        c.setFillColor(CMYKColorSep(0, 0.5, 1, 0, spotName='DS_Orange'))
        c.rect(ox + W * 0.6, oy + H * 0.1, W * 0.1, H * 0.1, stroke=0, fill=1)
    if raster:
        from PIL import Image
        from reportlab.lib.utils import ImageReader
        im = Image.new('RGB', (60, 40), (200, 40, 40))
        c.drawImage(ImageReader(im), ox + W * 0.4, oy + H * 0.6, W * 0.2, H * 0.2)
    if outlined:
        c.setFillColorCMYK(0, 0, 0, 1)
        for i in range(3):
            p = c.beginPath(); x = ox + W * (0.4 + 0.08 * i); y = oy + H * 0.3
            p.moveTo(x, y); p.lineTo(x + 5, y + 12); p.lineTo(x + 10, y); p.close(); c.drawPath(p, stroke=0, fill=1)
    else:
        for i, t in enumerate(texts):
            c.setFillColorCMYK(0, 0, 0, 1); c.setFont('HYGothic-Medium', 9)
            c.drawString(ox + W * 0.35, oy + H * (0.65 - 0.22 * i), t)
    c.showPage(); c.save()
    if not outlined and texts: _hexify(path)
    return path


# ------------------------------------------------------------ PSD
def _res_info(ppi):
    from psd_tools.psd.image_resources import ImageResource, ResoulutionInfo
    from psd_tools.constants import Resource
    ri = ResoulutionInfo(horizontal=int(ppi * 65536), horizontal_unit=1, width_unit=1,
                         vertical=int(ppi * 65536), vertical_unit=1, height_unit=1)
    b = io.BytesIO(); ri.write(b)
    return Resource.RESOLUTION_INFO, ImageResource(key=Resource.RESOLUTION_INFO.value, data=b.getvalue())


def make_psd(path, size=(600, 200), mode='RGB', ppi=300, n_layers=2, hidden_group=False, dup_names=False):
    """psd-tools로 만든 PSD. 글자 레이어는 코드로 만들 수 없어 그림 레이어만 넣는다.
    hidden_group: 숨긴 그룹 안에 (자신은 보이는) 레이어 'in_hidden'을 넣는다(REVIEW C5 시험용)."""
    from psd_tools import PSDImage
    from psd_tools.api.layers import PixelLayer
    from PIL import Image
    # 주의: psd-tools의 new()는 CMYK 값을 PSD 원래 방식(255 = 잉크 없음)으로 받는다. 255 → 흰 바탕(잉크 0%)
    psd = PSDImage.new(mode, size, color=(255, 255, 255) if mode == 'RGB' else 255)
    k, v = _res_info(ppi); psd.image_resources[k] = v
    for i in range(n_layers):
        col = (40 * i % 255, 120, 200) if mode == 'RGB' else ((255, 0, 0, 0) if i == 0 else (0, 255, 0, 40))
        im = Image.new(mode, (max(4, size[0] // 4), max(4, size[1] // 3)), col)
        name = 'pic' if dup_names and i < 2 else 'layer%d' % i
        lay = PixelLayer.frompil(im, psd, name, top=10 + i * 3, left=10 + i * 30); psd.append(lay)
    if hidden_group:
        im = Image.new(mode, (20, 20), (0, 255, 0) if mode == 'RGB' else (0, 0, 255, 0))
        h = PixelLayer.frompil(im, psd, 'in_hidden', top=5, left=5)
        g = psd.create_group([h], name='hidden_group'); g.visible = False
    psd.save(path)
    return path


def make_tree(dest, n=300, seed=3):
    """합성 원본 폴더: AI 대용·PSD를 섞어 n개. 짝(같은 이름줄기 AI+PSD), 윤곽선 AI, 래스터·별색·투명 AI,
    CMYK PSD, 여러 ppi, 깨진 파일, 옛 PS형 AI 흉내를 포함한다. 반환: 기대값 사전."""
    rnd = random.Random(seed)
    os.makedirs(os.path.join(dest, 'a'), exist_ok=True); os.makedirs(os.path.join(dest, 'b', 'c'), exist_ok=True)
    exp = {'ai': 0, 'psd': 0, 'cmyk': 0, 'outlined': 0, 'pairs': 0, 'broken': 0}
    i = 0
    while i < n:
        kind = rnd.random()
        sub = rnd.choice(['a', os.path.join('b', 'c'), ''])
        pid = 'P%05d' % i
        if kind < 0.45:
            sz = rnd.choice([(90, 50), (180, 30), (210, 297), (600, 900)])
            outl = rnd.random() < 0.2; exp['outlined'] += outl
            make_ai(os.path.join(dest, sub, pid + '.ai'), *sz, outlined=outl, bleed_art_mm=rnd.choice([0, 0, 3]),
                    raster=rnd.random() < 0.2, spot=rnd.random() < 0.1, alpha=rnd.random() < 0.2,
                    board_mm=(297, 420) if sz == (180, 30) and rnd.random() < 0.5 else None)
            exp['ai'] += 1; i += 1
        elif kind < 0.8:
            mode = 'CMYK' if rnd.random() < 0.15 else 'RGB'
            make_psd(os.path.join(dest, sub, pid + '.psd'), size=rnd.choice([(600, 200), (300, 300), (800, 120)]), mode=mode,
                     ppi=rnd.choice([72, 150, 300, 304.8]), n_layers=rnd.randint(1, 4), hidden_group=rnd.random() < 0.2)
            exp['psd'] += 1; exp['cmyk'] += mode == 'CMYK'; i += 1
        elif kind < 0.95 and i + 2 <= n:     # 짝: 같은 이름줄기의 AI + PSD (비율 3:1)
            make_ai(os.path.join(dest, sub, pid + '.ai'), 180, 60)
            make_psd(os.path.join(dest, sub, pid + '.psd'), size=(900, 300), ppi=150)
            exp['ai'] += 1; exp['psd'] += 1; exp['pairs'] += 1; i += 2
        else:                                 # 깨진 파일 / 옛 PS형 AI 흉내
            ext = rnd.choice(['ai', 'psd'])
            with open(os.path.join(dest, sub, pid + '.' + ext), 'wb') as f:
                f.write(b'%!PS-Adobe-3.0\n%%Creator: Adobe Illustrator(R) 8.0\n%%EOF\n' if ext == 'ai' else b'not a psd' * 10)
            exp[ext] += 1; exp['broken'] += 1; i += 1
    return exp


# ------------------------------------------------------------ 합성 파일 자체 점검
def test_synth_ai_is_readable(tmp_path):
    import ai_to_ds
    p = make_ai(str(tmp_path / 'x.ai'))
    data, info = ai_to_ds.convert(p)
    assert info['texts'] == 2 and info['chars'] > 0
    assert info['area_mm'] == [90.0, 50.0]


def test_synth_psd_is_readable(tmp_path):
    from psd_tools import PSDImage
    p = make_psd(str(tmp_path / 'x.psd'), mode='CMYK', ppi=150)
    psd = PSDImage.open(p)
    assert int(psd.color_mode) == 4 and psd.width == 600


if __name__ == '__main__':
    d = sys.argv[1]; n = int(sys.argv[2]) if len(sys.argv) > 2 else 300
    print(make_tree(d, n))
