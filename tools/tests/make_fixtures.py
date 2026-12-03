#!/usr/bin/env python3
"""디스(DS) 시험용 합성 파일 생성기 (PLAN A01). 실제 원본은 저장소·시험에 쓰지 않습니다.

  python3 -I tools/tests/make_fixtures.py 임시폴더

만드는 파일:
  fixture.ai   PDF 호환 AI 대용(.ai 확장자의 PDF, CMYK). 첫 사각형 = 작업 영역(배경 C60 M40 Y0 K0),
               글자 2줄(한글 "차 한잔의 여유" K100, 영문 "TEA HOUSE" M100 Y100). 글자는 일러스트레이터처럼
               CID 글꼴(Identity-H) + 16진수 글자(<…>Tj)로 넣어 ai_to_ds 변환기가 기대하는 구조와 같다.
               문서 정보·XMP·페이지 PieceInfo에 가짜 제작자 이름·PC 경로를 넣어 둔다(메타데이터 제거 시험용).
  fixture.psd  600x300px(300ppi), 글자 레이어 'title'(한글, NanumGothicBold) + 그림 레이어 'photo'.
               psd-tools에는 글자 레이어를 만드는 기능이 없어 TySh(글자 설정) 블록을 직접 붙인다.
  type3.pdf    Type 3 글꼴로만 글자를 그린 PDF(윤곽선화가 Type 3에도 되는지 시험용)
  asset.png    회원 그림 대용 PNG
필요: reportlab(글꼴 표 읽기), psd-tools, pillow, 나눔고딕 글꼴(/usr/share/fonts/truetype/nanum/NanumGothic.ttf)
"""
import os, sys, zlib

FONT_CANDIDATES = ['/usr/share/fonts/truetype/nanum/NanumGothic.ttf',
                   os.path.expanduser('~/.fonts/NanumGothic.ttf')]

# 메타데이터 제거 시험에서 결과 PDF에 "없어야" 하는 문자열 (가짜 값)
SECRET_AUTHOR = 'HongGildongSecret'
SECRET_AUTHOR_KO = '홍길동비밀'
SECRET_PATH = r'C:\Users\HongGildongSecret\Desktop\원본폴더\ORIGINAL_SECRET_NAME.ai'
SECRET_FILENAME = 'ORIGINAL_SECRET_NAME'
SECRET_STRINGS = [SECRET_AUTHOR, SECRET_AUTHOR_KO, SECRET_PATH, SECRET_FILENAME, 'HongGildong']

AI_TRIM_MM = (180.0, 30.0)
AI_LINES = [  # (글자, 크기 pt, x pt, y pt, CMYK)
    ('차 한잔의 여유', 28.0, 30.0, 40.0, (0, 0, 0, 1)),
    ('TEA HOUSE', 14.0, 30.0, 14.0, (0, 1, 1, 0)),
]
AI_BG_CMYK = (0.6, 0.4, 0, 0)
PSD_TEXT = '봄 세일'


def find_font():
    for p in FONT_CANDIDATES:
        if os.path.exists(p): return p
    raise SystemExit('나눔고딕 글꼴(NanumGothic.ttf)을 찾지 못했습니다: fonts-nanum 설치 필요')


def _pdf_str_utf16(s):
    return '<FEFF%s>' % s.encode('utf-16-be').hex().upper()


def _write_pdf(path, objs, trailer_extra=''):
    """objs: 1부터 번호가 붙는 객체 본문(bytes) 목록 -> 교차 참조표가 맞는 PDF"""
    out = bytearray(b'%PDF-1.6\n%\xe2\xe3\xcf\xd3\n')
    offs = []
    for i, body in enumerate(objs, 1):
        offs.append(len(out))
        out += b'%d 0 obj\n' % i + body + b'\nendobj\n'
    x = len(out)
    out += b'xref\n0 %d\n0000000000 65535 f \n' % (len(objs) + 1)
    for o in offs: out += b'%010d 00000 n \n' % o
    out += ('trailer\n<< /Size %d /Root 1 0 R %s>>\nstartxref\n%d\n%%%%EOF\n' % (len(objs) + 1, trailer_extra, x)).encode('latin1')
    with open(path, 'wb') as f: f.write(out)


def _stream(data, extra='', compress=True):
    if compress:
        data = zlib.compress(data)
        extra += ' /Filter /FlateDecode'
    return b'<< /Length %d %s >>\nstream\n' % (len(data), extra.encode('latin1')) + data + b'\nendstream'


def _color_op(c):
    """색 값(1=회색, 3=RGB, 4=CMYK) -> 채우기 연산자"""
    return {1: '%g g', 3: '%g %g %g rg', 4: '%g %g %g %g k'}[len(c)] % tuple(c)


def make_ai(path, margin_mm=0.0, lines=None, font_name='NanumGothic', transparent=False, content_fn=None, private=None,
            colorspaces=''):
    """PDF 호환 AI 대용 파일. margin_mm>0이면 페이지를 작업 영역보다 크게 만들고 배경을 페이지 끝까지 그린다
    (아트보드 밖 그림이 있는 원본 흉내; 첫 사각형=작업 영역은 그대로).
    lines: AI_LINES 형식(색은 회색 1값·RGB 3값·CMYK 4값 가능). font_name: PDF 안 글꼴 이름(표에 없는 글꼴 시험용).
    transparent: 불투명도 50% 사각형(ExtGState /ca 0.5)을 하나 그린다(투명도 평탄화 시험용).
    content_fn(hexs, m): 글자 부분 내용을 직접 만든다(hexs(글자) -> 16진 글리프 문자열, m = 여백 pt). lines 대신 쓴다(wave4).
    private: 일러스트레이터 자체 데이터(AIPrivateData1) 바이트(옛 글자 형식 To…TO, 정렬 Ta 시험용).
    colorspaces: 페이지 /ColorSpace 자원 사전 안쪽(예: '/CS0 [/Separation /Gold /DeviceCMYK …]')"""
    from reportlab.pdfbase.ttfonts import TTFontFile
    lines = AI_LINES if lines is None else lines
    fp = find_font()
    tt = TTFontFile(fp)
    pt = 72.0 / 25.4
    m = margin_mm * pt
    aw, ah = AI_TRIM_MM[0] * pt, AI_TRIM_MM[1] * pt
    W, H = aw + 2 * m, ah + 2 * m

    used = {}
    cs = []
    # 첫 사각형 = 작업 영역. 아트보드 밖 배경은 그 뒤에 그린다(먼저 그리면 변환기가 보는 첫 사각형이 바뀜)
    cs.append('%g %g %g %g k' % AI_BG_CMYK)
    cs.append('%.3f %.3f %.3f %.3f re' % (m, m, aw, ah))
    cs.append('f')
    if m > 0:
        cs.append('%g %g %g %g k' % AI_BG_CMYK)
        for r in ((0, 0, W, m), (0, H - m, W, m), (0, m, m, ah), (W - m, m, m, ah)):
            cs.append('%.3f %.3f %.3f %.3f re f' % r)
    if transparent:
        cs.append('q /GS0 gs 0 0 0 1 k %.3f %.3f %.3f %.3f re f Q' % (m + aw * 0.6, m + ah * 0.2, aw * 0.3, ah * 0.6))
    def hexs_of(text):
        hexs = ''
        for ch in text:
            g = tt.charToGlyph.get(ord(ch))
            if g is None: raise SystemExit('글꼴에 없는 글자: %r' % ch)
            used[g] = (ch, tt.charWidths.get(ord(ch), tt.defaultWidth))
            hexs += '%04X' % g
        return hexs
    if content_fn is not None:
        cs += list(content_fn(hexs_of, m))
        lines = []
    for text, size, x, y, cmyk in lines:
        hexs = hexs_of(text)
        cs += ['BT', _color_op(cmyk), '/C0_0 1 Tf',
               '%g 0 0 %g %.3f %.3f Tm' % (size, size, x + m, y + m), '<%s>Tj' % hexs, 'ET']
    content = ('\n'.join(cs) + '\n').encode('latin1')

    wid = ' '.join('%d [%d]' % (g, w) for g, (_, w) in sorted(used.items()))
    cmap = ['/CIDInit /ProcSet findresource begin', '12 dict begin', 'begincmap',
            '/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def',
            '/CMapName /Adobe-Identity-UCS def', '/CMapType 2 def',
            '1 begincodespacerange', '<0000> <FFFF>', 'endcodespacerange',
            '%d beginbfchar' % len(used)]
    cmap += ['<%04X> <%s>' % (g, ch.encode('utf-16-be').hex().upper()) for g, (ch, _) in sorted(used.items())]
    cmap += ['endbfchar', 'endcmap', 'CMapName currentdict /CMap defineresource pop', 'end', 'end']
    font_data = open(fp, 'rb').read()
    xmp = ('<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
           '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
           '<rdf:Description rdf:about="" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:stRef="http://ns.adobe.com/xap/1.0/sType/ResourceRef#">'
           '<dc:creator><rdf:Seq><rdf:li>%s %s</rdf:li></rdf:Seq></dc:creator>'
           '<stRef:filePath>%s</stRef:filePath></rdf:Description></rdf:RDF></x:xmpmeta>\n<?xpacket end="w"?>'
           % (SECRET_AUTHOR, SECRET_AUTHOR_KO, SECRET_PATH)).encode('utf8')
    bbox = ' '.join(str(v) for v in tt.bbox)
    box = '[%.3f %.3f %.3f %.3f]' % (m, m, m + aw, m + ah)
    priv = ''
    if private is not None:
        priv = ' /AIPrivateData1 12 0 R /NumBlock 1'
    objs = [
        b'<< /Type /Catalog /Pages 2 0 R /Metadata 9 0 R >>',
        b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        ('<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %.3f %.3f] /ArtBox %s /TrimBox %s '
         '/Resources << /Font << /C0_0 5 0 R >> %s%s>> /Contents 4 0 R '
         '/PieceInfo << /Illustrator << /LastModified (D:20160125150609) /Private << /AIMetaData %s /RoundTripVersion 16%s >> >> >> >>'
         % (W, H, box, box, '/ExtGState << /GS0 << /Type /ExtGState /ca 0.5 /CA 0.5 >> >> ' if transparent else '',
            ('/ColorSpace << %s >> ' % colorspaces) if colorspaces else '', _pdf_str_utf16(SECRET_PATH), priv)).encode('latin1'),
        _stream(content),
        ('<< /Type /Font /Subtype /Type0 /BaseFont /%s /Encoding /Identity-H /DescendantFonts [6 0 R] /ToUnicode 8 0 R >>' % font_name).encode('latin1'),
        ('<< /Type /Font /Subtype /CIDFontType2 /BaseFont /%s /CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> '
         '/FontDescriptor 7 0 R /DW 1000 /W [%s] /CIDToGIDMap /Identity >>' % (font_name, wid)).encode('latin1'),
        ('<< /Type /FontDescriptor /FontName /%s /Flags 4 /FontBBox [%s] /ItalicAngle 0 /Ascent %d /Descent %d '
         '/CapHeight %d /StemV %d /FontFile2 10 0 R >>' % (font_name, bbox, tt.ascent, tt.descent, tt.capHeight, tt.stemV)).encode('latin1'),
        _stream('\n'.join(cmap).encode('latin1')),
        _stream(xmp, '/Type /Metadata /Subtype /XML', compress=False),
        _stream(font_data, '/Length1 %d' % len(font_data)),
        ('<< /Title %s /Author %s /Creator (Adobe Illustrator CS6 \\(Windows\\)) /Producer (Adobe PDF library 10.01) '
         '/CreationDate (D:20160125150609+09\'00\') >>' % (_pdf_str_utf16(SECRET_PATH), _pdf_str_utf16(SECRET_AUTHOR + ' ' + SECRET_AUTHOR_KO))).encode('latin1'),
    ]
    if private is not None:
        objs.append(_stream(private))
    _write_pdf(path, objs, '/Info 11 0 R ')
    return path


def ai_legacy_private(blocks):
    """옛 일러스트레이터 글자 형식(To … TO)의 자체 데이터. blocks: [(글자, 정렬 번호 0 왼쪽/1 가운데/2 오른쪽, 종류 0 점/2 경로)]
    한글은 EUC-KR(KSCpc-EUC-H 글꼴 이름)로 넣는다(실제 샘플과 같은 방식)."""
    out = ['%AI9_BeginDocumentData', '%%EndSetup', '%AI5_BeginLayer']
    for text, align, kind in blocks:
        raw = text.encode('cp949')
        esc = ''.join('\\%03o' % b if b > 126 or b < 32 or chr(b) in '()\\' else chr(b) for b in raw)
        out += ['%d To' % kind, '1 0 0 1 10 10 0 Tp', 'TP', '1 0 0 1 10 10 Tm',
                '/_NanumGothic-KSCpc-EUC-H 12 10 -3 Tf', '%d Ta' % align, '(%s) Tx 1 0 Tk' % esc, 'TO']
    out += ['%AI5_EndLayer--']
    return ('\r\n'.join(out) + '\r\n').encode('latin1')


def make_psd(path, with_text=True):
    """글자 레이어 1개(title) + 그림 레이어 1개(photo)인 RGB PSD (600x300px). 반환: 글자 레이어 생성 여부."""
    from PIL import Image, ImageDraw
    from psd_tools import PSDImage
    from psd_tools.constants import Tag
    from psd_tools.psd.tagged_blocks import TypeToolObjectSetting, TaggedBlock
    from psd_tools.psd.descriptor import DescriptorBlock, String, RawData

    psd = PSDImage.new('RGB', (600, 300), color=(255, 255, 255))
    bg = Image.new('RGB', (600, 300), (240, 200, 120))
    psd.create_pixel_layer(bg, name='background', top=0, left=0)
    img = Image.new('RGB', (200, 150), (30, 120, 200))
    ImageDraw.Draw(img).ellipse((20, 20, 180, 130), fill=(250, 220, 40))
    psd.create_pixel_layer(img, name='photo', top=120, left=360)
    if not with_text:
        psd.save(path); return False

    def estr(s):  # EngineData 문자열: 괄호 안 UTF-16BE(BOM 포함)
        raw = ('\ufeff' + s).encode('utf-16-be').decode('latin1')
        return '(' + raw.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)') + ')'
    tl = psd.create_pixel_layer(Image.new('RGBA', (300, 70), (0, 0, 0, 0)), name='title', top=25, left=40)
    eng = ('<<\n/EngineDict\n<<\n/Editor << /Text %s >>\n/StyleRun\n<<\n/RunArray [ << /StyleSheet << /StyleSheetData << '
           '/Font 0 /FontSize 54.0 /FillColor << /Type 1 /Values [ 1.0 0.0 0.0 0.0 ] >> >> >> >> ]\n/RunLengthArray [ %d ]\n>>\n>>\n'
           '/ResourceDict\n<<\n/FontSet [ << /Name %s /Type 0 >> ]\n>>\n>>\n'
           % (estr(PSD_TEXT + '\r'), len(PSD_TEXT) + 1, estr('NanumGothicBold')))
    db = DescriptorBlock(classID=b'TxLr')
    db[b'Txt '] = String(PSD_TEXT + '\x00')
    db[b'EngineData'] = RawData(eng.encode('latin1'))
    ts = TypeToolObjectSetting(version=1, transform=(1.0, 0.0, 0.0, 1.0, 40.0, 80.0), text_version=50, text_data=db,
                               warp_version=1, warp=DescriptorBlock(classID=b'warp'), left=0, top=0, right=300, bottom=70)
    tl.tagged_blocks[Tag.TYPE_TOOL_OBJECT_SETTING] = TaggedBlock(key=Tag.TYPE_TOOL_OBJECT_SETTING, data=ts)
    psd.save(path)
    chk = PSDImage.open(path)
    return any(l.kind == 'type' for l in chk.descendants())


def _attach_text(layer, text, font='NanumGothicBold', size=54.0, transform=(1.0, 0.0, 0.0, 1.0, 40.0, 80.0), box=(0, 0, 300, 70),
                 fill=(1.0, 0.0, 0.0, 0.0)):
    """픽셀 레이어에 글자 설정(TySh, EngineData)을 붙여 글자 레이어로 만든다(make_psd와 같은 방식)"""
    from psd_tools.constants import Tag
    from psd_tools.psd.tagged_blocks import TypeToolObjectSetting, TaggedBlock
    from psd_tools.psd.descriptor import DescriptorBlock, String, RawData

    def estr(s):
        raw = ('\ufeff' + s).encode('utf-16-be').decode('latin1')
        return '(' + raw.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)') + ')'
    eng = ('<<\n/EngineDict\n<<\n/Editor << /Text %s >>\n/StyleRun\n<<\n/RunArray [ << /StyleSheet << /StyleSheetData << '
           '/Font 0 /FontSize %s /FillColor << /Type 1 /Values [ %s ] >> >> >> >> ]\n/RunLengthArray [ %d ]\n>>\n>>\n'
           '/ResourceDict\n<<\n/FontSet [ << /Name %s /Type 0 >> ]\n>>\n>>\n'
           % (estr(text + '\r'), size, ' '.join('%g' % v for v in fill), len(text) + 1, estr(font)))
    db = DescriptorBlock(classID=b'TxLr')
    db[b'Txt '] = String(text + '\x00')
    db[b'EngineData'] = RawData(eng.encode('latin1'))
    ts = TypeToolObjectSetting(version=1, transform=transform, text_version=50, text_data=db,
                               warp_version=1, warp=DescriptorBlock(classID=b'warp'), left=box[0], top=box[1], right=box[2], bottom=box[3])
    layer.tagged_blocks[Tag.TYPE_TOOL_OBJECT_SETTING] = TaggedBlock(key=Tag.TYPE_TOOL_OBJECT_SETTING, data=ts)


CMYK_C100_BOX = (60, 50, 260, 200)       # (left, top, right, bottom) px: C100 단색 레이어
CMYK_TEXT_INK = (0, 255, 0, 0)            # CMYK PSD 글자 레이어 화소 색 = M100


def make_psd_transparent(path, opacity=128):
    """make_psd와 같되 글자 레이어(title)의 불투명도가 opacity/255 — Chromium이 그린 글자에 투명도(ExtGState ca<1)가 생긴다(A37 시험용)."""
    from psd_tools import PSDImage
    make_psd(path)
    psd = PSDImage.open(path)
    for l in psd.descendants():
        if l.name == 'title': l.opacity = opacity
    psd.save(path)
    return path


def make_cmyk_psd(path, with_text=True):
    """CMYK PSD (600x300px, 300ppi): 흰 바탕 + C100 단색 레이어 'cyan' + (선택) 글자 레이어 'title'(저장된 화소 M100)
    + 그림 레이어 'photo'(C20 Y60, 회원 그림 교체 칸). 반환: 글자 레이어 생성 여부."""
    from PIL import Image, ImageDraw
    from psd_tools import PSDImage
    psd = PSDImage.new('CMYK', (600, 300), color=(0, 0, 0, 0))
    psd.create_pixel_layer(Image.new('CMYK', (600, 300), (0, 0, 0, 0)), name='background', top=0, left=0)
    l, tp, r, b = CMYK_C100_BOX
    psd.create_pixel_layer(Image.new('CMYK', (r - l, b - tp), (255, 0, 0, 0)), name='cyan', top=tp, left=l)
    psd.create_pixel_layer(Image.new('CMYK', (200, 150), (51, 0, 153, 0)), name='photo', top=120, left=360)
    if with_text:
        import numpy as np
        arr = np.zeros((60, 220, 5), np.uint8); arr[..., :4] = 255 - np.array(CMYK_TEXT_INK)   # psd-tools 배열은 CMYK를 뒤집어 받음(0 = 잉크 100%)
        a = Image.new('L', (220, 60), 0); ImageDraw.Draw(a).rectangle((10, 10, 210, 50), fill=255)   # 글자 모양 대신 막대
        arr[..., 4] = np.asarray(a)
        tl = psd.create_pixel_layer_from_array(arr, name='title', top=230, left=40)
        _attach_text(tl, PSD_TEXT, size=40.0, transform=(1.0, 0.0, 0.0, 1.0, 40.0, 275.0), box=(0, -40, 220, 10))
    psd.save(path)
    chk = PSDImage.open(path)
    return any(x.kind == 'type' for x in chk.descendants())


def make_psd_feature(path, feature, with_text=True):
    """반영 못 하는 요소 시험용 RGB PSD(make_psd + 요소 하나, A35). 저장할 때 psd-tools가 합성 그림을 다시 만든다.
    feature: 'mask'(photo 왼쪽 절반을 가리는 래스터 마스크: 반영함) / 'multiply'(넓은 '곱하기' 레이어: 차이 큼)
             / 'tiny_multiply'(작은 곱하기 레이어: 차이 2% 미만) / 'clip'(photo 위 클리핑 레이어)"""
    from PIL import Image
    from psd_tools import PSDImage
    from psd_tools.constants import BlendMode
    make_psd(path, with_text=with_text)
    psd = PSDImage.open(path)
    photo = [l for l in psd.descendants() if l.name == 'photo'][0]
    if feature == 'mask':
        m = Image.new('L', (200, 150), 255); m.paste(0, (0, 0, 100, 150))
        photo.create_mask(m)
    elif feature in ('multiply', 'tiny_multiply'):
        size = (600, 300) if feature == 'multiply' else (12, 12)
        l = psd.create_pixel_layer(Image.new('RGB', size, (128, 128, 128)), name='shade', top=0, left=0)
        l.blend_mode = BlendMode.MULTIPLY
    elif feature == 'clip':
        l = psd.create_pixel_layer(Image.new('RGB', (600, 300), (200, 0, 0)), name='clipped', top=0, left=0)
        l.clipping = True
    else:
        raise ValueError(feature)
    psd.save(path)
    return path


def make_big_psd(path, size=(15000, 10000), n_layers=30, ppi=300):
    """A34 대형 PSD(기본 15,000×10,000px, 레이어 30개, RGB 8비트)를 메모리를 적게 쓰며 직접 쓴다(무압축, 약 1.5GB).
    psd-tools로 저장하면 합성 그림을 원래 크기 float로 다시 만들어 16GB 장비에서 죽었다(이 환경에서 확인).
    바탕(가로 그라데이션 + 줄무늬) 1장 + 줄무늬 그림 레이어. 저장된 합성 그림은 바탕만 넣는다(반영 못 하는 요소가 없어
    렌더는 쓰지 않음). 시간이 걸리므로 test_render_big_psd.py는 DS_BIG_PSD_TEST=1일 때만 만든다."""
    import struct
    import numpy as np
    from PIL import Image, ImageDraw
    W, H = size
    rnd = np.random.default_rng(1)
    x = np.linspace(0, 255, W).astype(np.uint8)

    def bg_rows(c, y0, y1):
        base = {0: x, 1: x[::-1], 2: np.full(W, 128, np.uint8)}[c]
        blk = np.repeat(base[None, :], y1 - y0, axis=0)
        if c == 2: blk[(np.arange(y0, y1) % 7) == 0] = 200
        return blk.tobytes()
    layers = [('background', 0, 0, W, H, None)]
    for i in range(n_layers - 1):
        w, h = int(W * rnd.uniform(0.15, 0.4)), int(H * rnd.uniform(0.15, 0.4))
        layers.append(('layer %02d' % (i + 1), int(rnd.integers(0, W - w)), int(rnd.integers(0, H - h)), w, h,
                       (tuple(int(v) for v in rnd.integers(0, 255, 3)), tuple(int(v) for v in rnd.integers(0, 255, 3)))))

    def pascal4(s):
        b = s.encode('latin1')[:255]; b = bytes([len(b)]) + b
        return b + b'\0' * ((4 - len(b) % 4) % 4)
    recs, sizes = b'', []
    for name, l, tp, w, h, _ in layers:
        n = w * h
        extra = struct.pack('>I', 0) + struct.pack('>I', 0) + pascal4(name)
        recs += struct.pack('>iiiiH', tp, l, tp + h, l + w, 4)
        for cid in (-1, 0, 1, 2): recs += struct.pack('>hI', cid, 2 + n)
        recs += b'8BIMnorm' + bytes([255, 0, 0, 0]) + struct.pack('>I', len(extra)) + extra
        sizes.append(4 * (2 + n))
    li_len = 2 + len(recs) + sum(sizes)
    li_pad = li_len % 2
    with open(path, 'wb') as f:
        f.write(b'8BPS' + struct.pack('>H', 1) + b'\0' * 6 + struct.pack('>HIIHH', 3, H, W, 8, 3))
        f.write(struct.pack('>I', 0))
        res = b'8BIM' + struct.pack('>H', 1005) + b'\0\0' + struct.pack('>I', 16) + \
            struct.pack('>IHHIHH', int(ppi * 65536), 1, 1, int(ppi * 65536), 1, 1)
        f.write(struct.pack('>I', len(res)) + res)
        f.write(struct.pack('>I', 4 + li_len + li_pad + 4))
        f.write(struct.pack('>I', li_len + li_pad) + struct.pack('>h', len(layers)) + recs)
        for name, l, tp, w, h, cols in layers:
            if cols is None:
                for c in (-1, 0, 1, 2):
                    f.write(struct.pack('>H', 0))
                    for y0 in range(0, h, 1000):
                        y1 = min(h, y0 + 1000)
                        f.write(b'\xff' * (W * (y1 - y0)) if c < 0 else bg_rows(c, y0, y1))
            else:
                im = Image.new('RGB', (w, h), cols[0]); d = ImageDraw.Draw(im)
                for k in range(0, w, 97): d.line((k, 0, k + h // 3, h), fill=cols[1], width=9)
                a = np.asarray(im)
                f.write(struct.pack('>H', 0) + b'\xff' * (w * h))
                for c in range(3): f.write(struct.pack('>H', 0) + np.ascontiguousarray(a[..., c]).tobytes())
                del a, im, d
        f.write(b'\0' * li_pad)
        f.write(struct.pack('>I', 0))                                       # 전체 마스크 정보 없음
        f.write(struct.pack('>H', 0))                                       # 합성 그림: 무압축, 면 단위
        for c in range(3):
            for y0 in range(0, H, 1000): f.write(bg_rows(c, y0, min(H, y0 + 1000)))
    return path


def make_type3_pdf(path):
    """Type 3 글꼴(글자 모양 = 작은 사각형·삼각형 그리기 명령)만으로 'ABAB'를 쓴 PDF (100x40mm)"""
    pt = 72.0 / 25.4
    W, H = 100 * pt, 40 * pt
    content = b'BT 0 0 0 1 k /T3 40 Tf 20 30 Td (ABAB) Tj ET\n'
    a = b'1000 0 0 0 800 800 d1 0 0 800 800 re f'
    b = b'1000 0 0 0 800 800 d1 0 0 m 800 0 l 400 800 l h f'
    objs = [
        b'<< /Type /Catalog /Pages 2 0 R >>',
        b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        ('<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %.3f %.3f] /Resources << /Font << /T3 5 0 R >> >> /Contents 4 0 R >>' % (W, H)).encode(),
        _stream(content),
        b'<< /Type /Font /Subtype /Type3 /FontBBox [0 0 800 800] /FontMatrix [0.001 0 0 0.001 0 0] '
        b'/CharProcs << /a 6 0 R /b 7 0 R >> /Encoding << /Type /Encoding /Differences [65 /a /b] >> '
        b'/FirstChar 65 /LastChar 66 /Widths [1000 1000] /Resources << >> >>',
        _stream(a), _stream(b),
    ]
    _write_pdf(path, objs)
    return path


def make_rgb_form_pdf(path):
    """페이지 맨 바깥은 CMYK뿐이고, 안쪽 묶음(Form XObject) 안에만 RGB 색(rg)이 있는 PDF (REVIEW R9 시험용)"""
    pt = 72.0 / 25.4
    W, H = 60 * pt, 30 * pt
    objs = [
        b'<< /Type /Catalog /Pages 2 0 R >>',
        b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        ('<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %.3f %.3f] /Resources << /XObject << /Fm0 5 0 R >> >> /Contents 4 0 R >>' % (W, H)).encode(),
        _stream(b'0 0 0 1 k 0 0 20 20 re f q /Fm0 Do Q\n'),
        _stream(b'1 0 0 rg 30 10 40 20 re f\n', '/Type /XObject /Subtype /Form /BBox [0 0 200 100]'),
    ]
    _write_pdf(path, objs)
    return path


def make_asset_png(path, size=(400, 300)):
    from PIL import Image, ImageDraw
    im = Image.new('RGB', size, (200, 30, 60))
    ImageDraw.Draw(im).rectangle((50, 50, size[0] - 50, size[1] - 50), fill=(20, 160, 80))
    im.save(path)
    return path


def make_all(out):
    os.makedirs(out, exist_ok=True)
    r = {'ai': make_ai(os.path.join(out, 'fixture.ai')),
         'psd': os.path.join(out, 'fixture.psd'),
         'type3': make_type3_pdf(os.path.join(out, 'type3.pdf')),
         'asset': make_asset_png(os.path.join(out, 'asset.png')),
         'rgb_form': make_rgb_form_pdf(os.path.join(out, 'rgb_form.pdf'))}
    r['psd_has_text'] = make_psd(r['psd'])
    return r


if __name__ == '__main__':
    if len(sys.argv) != 2: sys.exit('사용: make_fixtures.py 임시폴더')
    r = make_all(sys.argv[1])
    for k, v in r.items(): print('%-12s %s' % (k, v))
