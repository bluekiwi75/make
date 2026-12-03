#!/usr/bin/env python3
"""PDF 호환 AI 파일 1페이지를 디스 편집기용 레이어 JSON으로 변환한다.

사용: python3 -I tools/ai_to_ds.py 입력.ai 출력.json [배율(px/pt, 기본 4)]
필요: pdfplumber, pypdf
- 배경(작업 영역을 거의 덮는 사각형), 도형 묶음(그리기 순서상 이어지고 서로 맞닿은 벡터 패스),
  텍스트(문자열·색·크기)를 분리해 낸다. 특정 샘플에 맞춘 위치·색 규칙은 쓰지 않는다.
- 작업 영역(재단 크기) 판정은 area_pick() 참고. 결과는 info['area_src']에 남는다.
- 투명도는 원본의 ExtGState(/ca, /CA) 값을 그대로 읽는다(읽지 못하면 1).
"""
import contextlib, json, math, re, sys
import pdfplumber
from pypdf import PdfReader

PT_MM = 25.4 / 72.0


def cmyk_hex(c):
    if c is None: return None
    if not isinstance(c, (tuple, list)): c = (c,)
    try: c = tuple(float(v) for v in c)
    except (TypeError, ValueError): return None          # 패턴 등 색이 아닌 값
    if len(c) == 1: g = int(round(255 * c[0])); return '#%02x%02x%02x' % (g, g, g)
    if len(c) == 3: return '#%02x%02x%02x' % tuple(int(round(255 * v)) for v in c)
    if len(c) != 4: return None
    C, M, Y, K = c
    return '#%02x%02x%02x' % tuple(int(round(255 * (1 - v) * (1 - K))) for v in (C, M, Y))

def tokens(s):
    return re.findall(r'\[.*?\]|<[0-9A-Fa-f\s]*>|/[^\s/\[\]<>()]+|[-+]?\d*\.?\d+|[A-Za-z\*\'"]+', s)

def text_segments(page):
    """BT~ET 블록에서 Tj/TJ 단위 세그먼트를 뽑는다: CID 개수, 색, 크기, 줄 이동량, 자간(Tc), 글꼴 크기(Tf).
    색은 참고용(옛 키). 실제 글자 색은 pdfplumber 글자의 non_stroking_color·ncs(BT 밖에서 정한 색, rg·sc·scn 포함)를 쓴다."""
    data = page.get_contents().get_data().decode('latin1')
    segs = []
    fill = (0, 0, 0, 1)
    tc, tfs, tz = 0.0, 1.0, 100.0          # 글자 상태는 BT/ET를 넘어 이어진다(PDF 규격)
    for blk in re.finditer(r'BT(.*?)ET', data, flags=re.S):
        size = 1; first = True; dx_since = 0.0
        stack = []
        for t in tokens(blk.group(1)):
            if re.fullmatch(r'[A-Za-z\*\'"]+', t):
                op = t
                try:
                    if op == 'k' and len(stack) >= 4: fill = tuple(float(x) for x in stack[-4:])
                    elif op == 'g' and stack: fill = (float(stack[-1]),)
                    elif op == 'rg' and len(stack) >= 3: fill = tuple(float(x) for x in stack[-3:])
                    elif op == 'Tm' and len(stack) >= 6: size = abs(float(stack[3])); dx_since = 99; first = True
                    elif op == 'Td' and len(stack) >= 2: dx_since = abs(float(stack[0]))
                    elif op == 'Tc' and stack: tc = float(stack[-1])
                    elif op == 'Tf' and stack: tfs = abs(float(stack[-1])) or 1.0
                    elif op == 'Tz' and stack: tz = float(stack[-1]) or 100.0
                except ValueError:
                    pass
                if op in ('Tj', 'TJ'):
                    arg = stack[-1] if stack else ''
                    n = sum(len(re.sub(r'\s', '', h)) // 4 for h in re.findall(r'<([0-9A-Fa-f\s]*)>', arg))
                    kern = 0.0                    # TJ 배열 안의 숫자(1/1000 글자 공간) 합: 글자 위치를 옮긴다
                    if arg.startswith('['):
                        for num in re.findall(r'(?:^|(?<=[\]>\s\[]))([-+]?\d*\.?\d+)', re.sub(r'<[^>]*>', ' ', arg)):
                            try: kern += float(num)
                            except ValueError: pass
                    segs.append({'n': n, 'fill': fill, 'size': size, 'jump': dx_since if dx_since is not None else 0,
                                 'tc': tc, 'tfs': tfs, 'tz': tz, 'kern': kern})
                    dx_since = 0.0
                stack = []
            else:
                stack.append(t)
    return segs


# ------------------------------------------------------------ 글자 색·정렬 (REVIEW R4, wave4)
DEVICE_N = {'DeviceGray': 1, 'DeviceRGB': 3, 'DeviceCMYK': 4, 'G': 1, 'RGB': 3, 'CMYK': 4}


def text_color(ch, reader_page):
    """글자의 채우기 색 -> (값 튜플 1·3·4개, None) 또는 (None, 못 읽은 이유).
    장치 색(회색·RGB·CMYK)과 성분 수가 맞는 ICC 기반·Cal 색만 읽는다. 별색(Separation)·DeviceN·패턴·Lab·인덱스는 못 읽음."""
    v = ch.get('non_stroking_color')
    ncs = str(ch.get('ncs') or '').lstrip('/')
    if v is None: v = (0.0,)                 # 처음 상태: 회색 검정
    if not isinstance(v, (tuple, list)): v = (v,)
    try: v = tuple(float(x) for x in v)
    except (TypeError, ValueError): return None, '글자 색이 패턴 등 숫자가 아닌 값(%s)' % (ncs or '?')
    kind = DEVICE_N.get(ncs)
    if kind is None and ncs:
        try:
            cs = reader_page['/Resources']['/ColorSpace'][('/' + ncs)].get_object()
            k = str(cs[0]) if isinstance(cs, list) else str(cs)
            if k == '/ICCBased': kind = int(cs[1].get_object().get('/N', 0))
            elif k == '/CalRGB': kind = 3
            elif k == '/CalGray': kind = 1
            else: return None, '글자 색공간 %s' % k.lstrip('/')
        except Exception:
            if ncs in ('ICCBased', 'CalRGB', 'CalGray'): kind = len(v)
            else: return None, '글자 색공간 %s' % ncs
    if kind is None: kind = len(v)
    if kind != len(v) or kind not in (1, 3, 4):
        return None, '글자 색 값 %d개(색공간 %s)' % (len(v), ncs or '?')
    return v, None


_PS_ESC = {'n': '\n', 'r': '\r', 't': '\t', 'b': '\b', 'f': '\f'}


def _ps_string(s):
    out = bytearray(); i = 0
    while i < len(s):
        c = s[i]
        if c == '\\' and i + 1 < len(s):
            n = s[i + 1]
            m = re.match(r'[0-7]{1,3}', s[i + 1:])
            if m: out.append(int(m.group(0), 8) & 255); i += 1 + len(m.group(0)); continue
            if n in _PS_ESC: out += _PS_ESC[n].encode('latin1')
            elif n in '\r\n': pass
            else: out += n.encode('latin1')
            i += 2; continue
        out += c.encode('latin1'); i += 1
    return bytes(out)


def _font_codec(font):
    f = font or ''
    if re.search(r'KSC|UHC|KSCms|Korea', f): return 'cp949'
    if re.search(r'RKSJ|90ms|90pv|Japan', f): return 'cp932'
    if re.search(r'GBK|GBpc|GB-|GBT', f): return 'gbk'
    if re.search(r'B5|ETen|HKscs', f): return 'big5'
    if re.search(r'UCS2|UTF16', f): return 'utf-16-be'
    return 'latin1'


ALIGN = {0: 'left', 1: 'center', 2: 'right', 3: 'justify', 4: 'justify'}


def ai_private_text(reader_page):
    """일러스트레이터 자체 데이터(PieceInfo의 AIPrivateData)에서 옛 형식 글자 객체(To … TO)의 글자·정렬(Ta)·종류(To)를 읽는다.
    -> [{'text', 'align': 'left'|'center'|'right'|'justify', 'kind': 'point'|'area'|'path'}] 또는 None(자체 데이터가 없거나
    이 형식이 아님 = 정렬 미확인). AI CS 이후의 새 글자 형식(AI11 TextDocument)·압축 방식은 읽지 못한다(None)."""
    import zlib as _z
    try:
        priv = reader_page['/PieceInfo']['/Illustrator']['/Private'].get_object()
        n = int(priv.get('/NumBlock', 0))
        data = b''.join(priv['/AIPrivateData%d' % i].get_object().get_data() for i in range(1, n + 1))
    except Exception:
        return None
    m = re.search(rb'%AI12_CompressedData', data)
    if m:
        try: data = _z.decompressobj().decompress(data[m.end():].lstrip(b'\r\n'))
        except Exception: return None
    s = data.decode('latin1')
    if not re.search(r'(?m)^\s*\d\s+To\s*$', s): return None
    out = []; align = 0; font = ''
    for blk in re.finditer(r'(?ms)^\s*(\d)\s+To\s*$(.*?)^\s*TO\s*$', s):
        kind = {0: 'point', 1: 'area', 2: 'path'}.get(int(blk.group(1)), 'path')
        body = blk.group(2); parts = []
        for m in re.finditer(r'/(_?[^\s/\[\]()<>]+)\s+[-\d.\s]*Tf|(-?\d+)\s+Ta\b|\(((?:\\.|[^\\)])*)\)\s*T[xXj]\b', body, re.S):
            if m.group(1): font = m.group(1)
            elif m.group(2) is not None: align = int(m.group(2))
            else:
                raw = _ps_string(m.group(3))
                try: parts.append(raw.decode(_font_codec(font)))
                except UnicodeDecodeError: parts.append(raw.decode('latin1'))
        out.append({'text': ''.join(parts), 'align': ALIGN.get(align, 'left'), 'kind': kind})
    return out


def _norm(s):
    return re.sub(r'\s+', '', s or '')


def match_alignment(runs_text, blocks):
    """글자 묶음(텍스트 N)마다 자체 데이터의 글자 객체를 이어 붙여 같은 글자가 되는 것을 찾는다 -> [(정렬 또는 None, 종류 또는 None)]"""
    res = []
    bl = [(_norm(b['text']), b) for b in (blocks or [])]
    for rt in runs_text:
        r = _norm(rt); found = None
        if blocks and r:
            for i in range(len(bl)):
                acc, grp = '', []
                for j in range(i, len(bl)):
                    acc += bl[j][0]; grp.append(bl[j][1])
                    if acc == r: found = grp; break
                    if not r.startswith(acc): break
                if found: break
        if not found:
            res.append((None, None)); continue
        al = {b['align'] for b in found}; kd = {b['kind'] for b in found}
        res.append((al.pop() if len(al) == 1 else None, kd.pop() if len(kd) == 1 else 'mixed'))
    return res


# ------------------------------------------------------------ 투명도·그리기 순서 읽기
@contextlib.contextmanager
def _paint_probe(log):
    """pdfminer가 도형을 그릴 때마다 (종류, 채우기 불투명도, 선 불투명도)를 log에 그리기 순서대로 남긴다.
    pdfminer는 ExtGState(gs)를 무시하므로 여기서 직접 따라간다(q/Q, Form XObject 상속 포함).
    pdfminer 내부가 바뀌어 실패하면 log에 None을 넣고 조용히 물러난다(호출 쪽은 불투명도 1로 처리)."""
    try:
        from pdfminer import pdfinterp, converter
        from pdfminer.pdftypes import resolve1
        from pdfminer.psparser import literal_name
        I = pdfinterp.PDFPageInterpreter; D = converter.PDFLayoutAnalyzer
        names = ('init_state', 'do_gs', 'do_q', 'do_Q', 'do_Do', 'subinterp')
        orig = {n: getattr(I, n) for n in names}
        orig_pp = D.paint_path
    except Exception:
        log.append(None); yield; return

    def eff(self):
        a, m = self._ds_a, self._ds_mul
        return (a[0] * m[0], a[1] * m[1])

    def set_dev(self):
        self.device._ds_a = eff(self)

    def init_state(self, ctm):
        orig['init_state'](self, ctm)
        self._ds_a, self._ds_mul = getattr(self, '_ds_inherit', ((1.0, 1.0), (1.0, 1.0)))
        self._ds_st = []; set_dev(self)

    def do_gs(self, name):
        orig['do_gs'](self, name)
        try:
            egs = resolve1(resolve1(self.resources.get('ExtGState'))[literal_name(name)])
            fa, sa = self._ds_a
            if 'ca' in egs: fa = float(resolve1(egs['ca']))
            if 'CA' in egs: sa = float(resolve1(egs['CA']))
            if 'SMask' in egs:
                sm = resolve1(egs['SMask'])
                if isinstance(sm, dict) or literal_name(sm) != 'None':
                    fa, sa = min(fa, 0.999), min(sa, 0.999)   # 부드러운 마스크: "투명도 있음"으로만 표시
            self._ds_a = (fa, sa); set_dev(self)
        except Exception:
            pass

    def do_q(self):
        orig['do_q'](self); self._ds_st.append(self._ds_a)

    def do_Q(self):
        orig['do_Q'](self)
        if self._ds_st: self._ds_a = self._ds_st.pop(); set_dev(self)

    def subinterp(self):
        child = orig['subinterp'](self)
        # 투명 그룹 Form: 안쪽 그림 전체에 바깥 불투명도가 곱해진다. 일반 Form: 바깥 상태를 그대로 이어받는다.
        child._ds_inherit = ((1.0, 1.0), eff(self)) if getattr(self, '_ds_group', False) else (self._ds_a, self._ds_mul)
        return child

    def do_Do(self, xobjid):
        self._ds_group = False
        try:
            x = resolve1(self.xobjmap[literal_name(xobjid)])
            g = resolve1(x.get('Group')) if hasattr(x, 'get') else None
            self._ds_group = bool(g) and literal_name(resolve1(g.get('S'))) == 'Transparency'
        except Exception:
            pass
        try: orig['do_Do'](self, xobjid)
        finally: self._ds_group = False; set_dev(self)

    def paint_path(self, gstate, stroke, fill, evenodd, path):
        depth = getattr(self, '_ds_depth', 0)
        item = self.cur_item; n = len(item._objs)
        self._ds_depth = depth + 1
        try: orig_pp(self, gstate, stroke, fill, evenodd, path)
        finally: self._ds_depth = depth
        if depth == 0:
            a = getattr(self, '_ds_a', (1.0, 1.0))
            for o in item._objs[n:]:
                log.append((type(o).__name__[2:].lower(), a[0], a[1]))

    try:
        for n, f in (('init_state', init_state), ('do_gs', do_gs), ('do_q', do_q), ('do_Q', do_Q),
                     ('do_Do', do_Do), ('subinterp', subinterp)):
            setattr(I, n, f)
        D.paint_path = paint_path
        yield
    finally:
        for n, f in orig.items(): setattr(I, n, f)
        D.paint_path = orig_pp


def _bbox(o):
    return (float(o['x0']), float(o['top']), float(o['x1']), float(o['bottom']))


def _union(bbs):
    bbs = list(bbs)
    if not bbs: return None
    return (min(b[0] for b in bbs), min(b[1] for b in bbs), max(b[2] for b in bbs), max(b[3] for b in bbs))


def _area(b):
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def area_pick(pg, reader_page, art):
    """작업 영역(재단 크기, 위쪽 기준 좌표)과 그 근거를 고른다.
    1) 기본은 페이지(= 일러스트레이터 아트보드; TrimBox가 페이지보다 작으면 TrimBox).
       페이지 밖으로 나간 그림은 도련 여유로 본다.
    2) 예외: 큰 아트보드 가운데에 작게 그린 디자인(예: A4 위의 180×30mm 배너). 그림이 페이지의 50% 미만만 차지하고,
       그림 영역의 50% 이상을 덮으면서 페이지의 70% 이하인 채워진 사각형(디자인의 바탕)이 있으면 그중 가장 큰 것.
    이전 판은 "첫 사각형"을 무조건 작업 영역으로 봐서 배경 사각형이 없는 디자인에서 틀렸다(REVIEW C2).
    바탕 사각형이 없으면 그림 외곽이나 ArtBox로 줄이지 않는다(여백이 많은 흰 바탕 명함을 잘라 먹기 때문).
    """
    W, H = float(pg.width), float(pg.height)
    page = (0.0, 0.0, W, H); src = 'page'
    try:
        if '/TrimBox' in reader_page:
            mb = [float(v) for v in reader_page.mediabox]
            b = [float(v) for v in reader_page['/TrimBox']]
            if (b[2] - b[0]) < (mb[2] - mb[0]) - 1 or (b[3] - b[1]) < (mb[3] - mb[1]) - 1:
                page = (b[0] - mb[0], mb[3] - b[3], b[2] - mb[0], mb[3] - b[1]); src = 'trimbox'
    except Exception:
        pass
    if art is None:
        return page, src
    inside = (max(art[0], page[0]), max(art[1], page[1]), min(art[2], page[2]), min(art[3], page[3]))
    if _area(inside) >= 0.5 * _area(page):
        return page, src
    best = None
    for r in pg.rects:
        if not r.get('fill'): continue
        b = _bbox(r)
        if _area(b) >= 0.5 * _area(inside) and _area(b) <= 0.7 * _area(page) and (best is None or _area(b) > _area(best)):
            best = b
    if best is not None:
        return best, 'rect'
    return page, src


def _resource_facts(reader_page):
    """페이지(와 안에 든 Form XObject)의 자원에서 별색 이름, 투명도 사용, 색공간 종류를 모은다."""
    spots, cs_kinds, seen = set(), set(), set()
    trans = False

    def walk_cs(cs):
        try:
            cs = cs.get_object()
            if isinstance(cs, list) and cs:
                k = str(cs[0]); cs_kinds.add(k)
                if k == '/Separation' and len(cs) > 1 and str(cs[1]) not in ('/All', '/None'):
                    spots.add(str(cs[1]).lstrip('/'))
                elif k == '/DeviceN' and len(cs) > 1:
                    for n in cs[1].get_object():
                        if str(n) not in ('/Cyan', '/Magenta', '/Yellow', '/Black', '/None', '/All'): spots.add(str(n).lstrip('/'))
                if k in ('/Indexed',) and len(cs) > 1: walk_cs(cs[1])
                if k in ('/Pattern',) and len(cs) > 1: walk_cs(cs[1])
            else:
                cs_kinds.add(str(cs))
        except Exception:
            pass

    def walk_res(res, depth=0):
        nonlocal trans
        if res is None or depth > 6: return
        try: res = res.get_object()
        except Exception: return
        if id(res) in seen: return
        seen.add(id(res))
        for _, cs in (res.get('/ColorSpace') or {}).items(): walk_cs(cs)
        for _, g in (res.get('/ExtGState') or {}).items():
            try:
                g = g.get_object()
                if float(g.get('/ca', 1)) < 1 or float(g.get('/CA', 1)) < 1: trans = True
                sm = g.get('/SMask')
                if sm is not None and str(sm) != '/None': trans = True
            except Exception:
                pass
        for _, sh in (res.get('/Shading') or {}).items():
            try: walk_cs(sh.get_object().get('/ColorSpace'))
            except Exception: pass
        for _, x in (res.get('/XObject') or {}).items():
            try:
                x = x.get_object()
                if x.get('/Subtype') == '/Image':
                    walk_cs(x.get('/ColorSpace')) if x.get('/ColorSpace') is not None else None
                    if x.get('/SMask') is not None: trans = True
                elif x.get('/Subtype') == '/Form':
                    g = x.get('/Group')
                    if g is not None and g.get_object().get('/S') == '/Transparency': trans = True
                    walk_res(x.get('/Resources'), depth + 1)
            except Exception:
                pass

    try:
        walk_res(reader_page.get('/Resources'))
        g = reader_page.get('/Group')
        if g is not None and g.get_object().get('/S') == '/Transparency': trans = True
    except Exception:
        pass
    return sorted(spots), trans, sorted(cs_kinds)


def convert(src, S=4.0):
    """PDF(또는 PDF 호환 AI) 1페이지 -> 레이어 dict. 반환: (data, info)
    info의 기존 키(segs, paths, texts, rasters, page_pt, area_pt, fonts, pages)는 렌더러가 쓰므로 바꾸지 않는다.
    추가 키: area_src, area_mm, art_pt, outside_mm, chars, spots, transparency, rgb, colorspaces,
            raster_ppi_min, alpha_probe, creator, pdf_version"""
    pdf = pdfplumber.open(src)
    pg = pdf.pages[0]
    reader = PdfReader(src)
    rp = reader.pages[0]
    log = []
    with _paint_probe(log):
        objs = pg.objects            # 여기서 처음 해석되므로 그리기 순서·투명도를 함께 기록
    rects, curves, lines = objs.get('rect', []), objs.get('curve', []), objs.get('line', [])
    chars, images = objs.get('char', []), objs.get('image', [])

    # 그림 전체 외곽(작업 영역 판정, 도련 여유 판정용)
    art = _union([_bbox(o) for o in rects + curves + lines + chars + images])
    (X0, T0, X1, B1), area_src = area_pick(pg, rp, art)
    W, Hh = round((X1 - X0) * S), round((B1 - T0) * S)
    # pdfplumber의 경로 좌표는 이미 위쪽 기준(top-based)이다
    P = lambda x, y: (round((x - X0) * S, 2), round((y - T0) * S, 2))

    def path_d(items):
        out = []; cur = (0, 0)
        for it in items:
            op = it[0]
            if op == 'm': cur = it[1]; out.append('M %s %s' % P(*cur))
            elif op == 'l': cur = it[1]; out.append('L %s %s' % P(*cur))
            elif op == 'c':
                out.append('C %s %s %s %s %s %s' % (P(*it[1]) + P(*it[2]) + P(*it[3]))); cur = it[3]
            elif op == 'v':
                out.append('C %s %s %s %s %s %s' % (P(*cur) + P(*it[1]) + P(*it[2]))); cur = it[2]
            elif op == 'y':
                out.append('C %s %s %s %s %s %s' % (P(*it[1]) + P(*it[2]) + P(*it[2]))); cur = it[2]
            elif op == 'h': out.append('Z')
        return ' '.join(out)

    # 그리기 순서: probe 기록이 pdfplumber 객체 수와 맞으면 그 순서, 아니면 사각형→곡선→선 순서
    by_kind = {'rect': rects, 'curve': curves, 'line': lines}
    seq = []
    probe_ok = bool(log) and log[0] is not None
    if probe_ok:
        cnt = {k: sum(1 for e in log if e[0] == k) for k in by_kind}
        probe_ok = all(cnt[k] == len(v) for k, v in by_kind.items())
    if probe_ok:
        idx = {k: 0 for k in by_kind}
        for kind, fa, sa in log:
            seq.append((kind, by_kind[kind][idx[kind]], fa, sa)); idx[kind] += 1
    else:
        for kind in ('rect', 'curve', 'line'):
            seq += [(kind, o, 1.0, 1.0) for o in by_kind[kind]]

    area_b = (X0, T0, X1, B1)
    diag = ((X1 - X0) ** 2 + (B1 - T0) ** 2) ** 0.5
    tol = max(0.5, 0.01 * diag)
    layers = []
    groups = []                         # [{'bb': bbox, 'paths': [...]}] 그리기 순서대로
    bg_done = False
    for kind, o, fa, sa in seq:
        fill = cmyk_hex(o.get('non_stroking_color')) if o.get('fill') else None
        stroke = cmyk_hex(o.get('stroking_color')) if o.get('stroke') else None
        sw = round((o.get('linewidth') or 0) * S, 2) if stroke else 0
        op = round(fa if fill else sa, 3)
        bb = _bbox(o)
        # 배경: 아직 다른 도형이 없을 때 작업 영역의 90% 이상을 덮는 채워진 사각형
        if kind == 'rect' and not groups and fill and _area(bb) >= 0.9 * _area(area_b):
            x, y = P(bb[0], bb[1])
            layers.append({'kind': 'rect', 'name': '배경' if not bg_done else '배경 %d' % (len(layers) + 1),
                           'x': x, 'y': y, 'w': round((bb[2] - bb[0]) * S, 2), 'h': round((bb[3] - bb[1]) * S, 2),
                           'fill': fill, 'stroke': stroke, 'sw': sw, 'op': op})
            bg_done = True
            continue
        if kind == 'rect':
            x, y = P(bb[0], bb[1]); w, h = round((bb[2] - bb[0]) * S, 2), round((bb[3] - bb[1]) * S, 2)
            d = 'M %s %s L %s %s L %s %s L %s %s Z' % (x, y, x + w, y, x + w, y + h, x, y + h)
        else:
            d = path_d(o.get('path') or [])
            if not d: continue
        p = {'d': d, 'fill': fill, 'stroke': stroke, 'sw': sw, 'op': op, 'eo': bool(o.get('evenodd'))}
        # 띠·큰 바탕처럼 작업 영역을 가로지르는 도형은 따로 한 묶음(다른 도형이 모두 여기에 붙어 한 덩어리가 되는 것을 막음)
        big = (bb[2] - bb[0]) >= 0.8 * (X1 - X0) or (bb[3] - bb[1]) >= 0.8 * (B1 - T0)
        g = groups[-1] if groups else None
        if big or (g and g.get('big')):
            g = None
        if g and bb[0] <= g['bb'][2] + tol and bb[2] >= g['bb'][0] - tol and bb[1] <= g['bb'][3] + tol and bb[3] >= g['bb'][1] - tol:
            g['paths'].append(p); g['bb'] = _union([g['bb'], bb])
        else:
            groups.append({'bb': bb, 'paths': [p], 'big': big})
    for i, g in enumerate(groups):
        layers.append({'kind': 'group', 'name': '도형 %d' % (i + 1), 'paths': g['paths']})

    # 텍스트
    segs = text_segments(rp)
    pos = 0; runs = []; seg_tj = []
    for si, s in enumerate(segs):
        cs = chars[pos:pos + s['n']]; pos += s['n']
        # 이 세그먼트가 글자 위치를 옮기는 양(글자 공간, PDF 규격: 글자마다 폭×Tf×Tz + Tc×Tz, TJ 숫자는 빼기) ->
        # 같은 양을 옮기는 TJ 숫자. 렌더가 글자를 숨길 때 [숫자] TJ로 바꿔 뒤 글자 위치를 지킨다
        # (Ghostscript 10.02.1은 보이지 않는 글자(Tr 3)의 이동을 빼먹어 뒤 글자가 앞으로 당겨졌다: wave2 R1 겹침의 원인).
        th_ = s['tz'] / 100.0
        tot = sum(float(c.get('adv') or 0) for c in cs) + s['n'] * s['tc'] * th_ - s['kern'] / 1000.0 * s['tfs'] * th_
        seg_tj.append(round(-tot / (s['tfs'] * th_) * 1000.0, 4) if s['tfs'] * th_ else 0.0)
        if not cs: continue
        col, why = text_color(cs[0], rp)                  # BT 밖·rg·sc/scn까지 반영된 실제 채우기 색(R5, wave4)
        for c in cs[1:]:
            if text_color(c, rp)[0] != col: col, why = None, '한 덩어리 안에서 글자 색이 바뀜'; break
        run = {'text': ''.join(c['text'] for c in cs), 'x': cs[0]['x0'], 'x1': cs[-1]['x1'], 'top': cs[0]['top'],
               'size': s['size'], 'fill': col, 'why': why, 'jump': s['jump'], 'segs': [si], 'chars': list(cs),
               'tcs': [(s['tc'] / s['tfs'], s['n'])], 'advk': [s['tfs'] * s['tz'] / 100.0] * len(cs),
               'font': cs[0]['fontname'].split('+')[-1], 'ox': cs[0]['matrix'][4], 'oy': cs[0]['matrix'][5]}
        if runs and run['fill'] == runs[-1]['fill'] and run['why'] == runs[-1]['why'] and abs(run['size'] - runs[-1]['size']) < .01 \
                and abs(run['top'] - runs[-1]['top']) < .5 and run['jump'] < 2:
            p_ = runs[-1]
            p_['text'] += run['text']; p_['x1'] = run['x1']; p_['segs'] += run['segs']; p_['chars'] += run['chars']; p_['tcs'] += run['tcs']; p_['advk'] += run['advk']
        else: runs.append(run)
    blocks = ai_private_text(rp)
    aligns = match_alignment([r['text'] for r in runs], blocks)
    PH = float(pg.height)
    for i, r in enumerate(runs):
        x, y = P(r['x'], r['top'])
        cs = r['chars']; m0 = [float(v) for v in cs[0]['matrix']]
        sv = math.hypot(m0[2], m0[3]) or 1.0               # 세로 글자 크기(pt). 가로 배율(Tz·Tm)은 hscale
        ink = [c for c in cs if not c['text'].isspace()] or cs
        # 글자 방향 단위 벡터와 원점에서 잉크 끝까지 거리(뒤쪽 공백 제외): 정렬·겹침 계산용
        ux, uy = (m0[0], m0[1]); un = math.hypot(ux, uy) or 1.0; ux, uy = ux / un, uy / un
        lc = ink[-1]; lm = [float(v) for v in lc['matrix']]
        # pdfminer의 adv는 글자 공간 값(글꼴 크기·가로 배율 포함, Tm 제외) -> 사용자 공간 길이 = adv × |행렬 첫 행| / (Tf × Tz)
        k_ = r['advk'][cs.index(lc)] or 1.0
        end = (lm[4] - m0[4]) * ux + (lm[5] - m0[5]) * uy + float(lc.get('adv') or 0) * math.hypot(lm[0], lm[1]) / k_
        fc = ink[0]; fm = [float(v) for v in fc['matrix']]
        start = (fm[4] - m0[4]) * ux + (fm[5] - m0[5]) * uy
        tc = max(r['tcs'], key=lambda z: z[1])[0] if r['tcs'] else 0.0
        al, kd = aligns[i]
        block = []
        if r['fill'] is None: block.append('글자 색 미확인: %s' % r['why'])
        if kd == 'path': block.append('경로 위 글자')
        if kd == 'mixed': block.append('글자 객체 종류가 섞임')
        if any(abs(float(c['matrix'][k]) - m0[k]) > 1e-3 for c in cs for k in range(4)): block.append('글자마다 크기·회전이 다름')
        # 기울임: 글자 방향과 세로 방향이 직각이 아님(D31). 회전 각도는 angle
        skew = abs(m0[0] * m0[2] + m0[1] * m0[3]) / ((math.hypot(m0[0], m0[1]) * math.hypot(m0[2], m0[3])) or 1) > 1e-3
        fill = r['fill'] if r['fill'] is not None else (0.0, 0.0, 0.0, 1.0)
        layers.append({'kind': 'text', 'name': '텍스트 %d' % (i + 1), 'text': r['text'].strip(),
                       'x': x, 'y': y, 'w': round((r['x1'] - r['x']) * S, 2), 'size': round(r['size'] * S, 2),
                       'fill': cmyk_hex(fill), 'cmyk': list(fill), 'segs': r['segs'], 'font': r['font'],
                       'ox': round(r['ox'], 3), 'oy': round(r['oy'], 3), 'size_pt': round(r['size'], 3), 'w_pt': round(r['x1'] - r['x'], 3),
                       # --- wave4 추가(R4, 겹침 검사): 글자 행렬, 회전, 가로 배율, 자간, 잉크 범위, 정렬, 편집 막는 사유, 글자 상자
                       'matrix': [round(v, 5) for v in m0], 'size_v': round(sv, 4),
                       'angle': round(math.degrees(math.atan2(m0[1], m0[0])), 3),
                       'hscale': round(un / sv, 5), 'tc_em': round(tc, 5),
                       'ink': [round(start, 3), round(end, 3)],
                       'align': al, 'align_src': ('ai-private' if al else ('없음' if blocks is None else '찾지 못함')), 'text_kind': kd,
                       'color_kind': None if r['fill'] is None else {1: 'gray', 3: 'rgb', 4: 'cmyk'}[len(r['fill'])], 'skew': skew,
                       'edit_block': block,
                       'boxes': [[round(float(c['x0']), 2), round(PH - float(c['bottom']), 2), round(float(c['x1']), 2), round(PH - float(c['top']), 2)]
                                 for c in cs if not c['text'].isspace()]})

    # 실태 조사(ds_batch A02)용 사실
    spots, trans, cs_kinds = _resource_facts(rp)
    if probe_ok and any(fa < 1 or sa < 1 for _, _, fa, sa in seq): trans = True
    out_mm = [0.0, 0.0, 0.0, 0.0]
    if art is not None:
        out_mm = [round(max(0.0, v) * PT_MM, 2) for v in (X0 - art[0], T0 - art[1], art[2] - X1, art[3] - B1)]
    rgb = any(isinstance(o.get(k), (tuple, list)) and len(o.get(k)) == 3
              for o in rects + curves + lines + chars for k in ('non_stroking_color', 'stroking_color'))
    ppis = []
    for im in images:
        try:
            sw_, sh_ = im['srcsize']; w_in, h_in = (im['x1'] - im['x0']) / 72.0, (im['bottom'] - im['top']) / 72.0
            if w_in > 0 and h_in > 0: ppis.append(min(sw_ / w_in, sh_ / h_in))
        except Exception:
            pass
    meta = {}
    try: meta = {k: str(v)[:80] for k, v in (reader.metadata or {}).items() if k in ('/Creator', '/Producer')}
    except Exception: pass
    try: ver = reader.pdf_header.replace('%PDF-', '')
    except Exception: ver = None
    info = {'seg_tj': seg_tj, 'segs': len(segs), 'paths': sum(len(l['paths']) for l in layers if l['kind'] == 'group'),
            'texts': sum(1 for l in layers if l['kind'] == 'text'),
            'rasters': len(pg.images), 'page_pt': [float(pg.width), float(pg.height)],
            'area_pt': [round(X0, 2), round(T0, 2), round(X1, 2), round(B1, 2)],
            'fonts': sorted({c['fontname'].split('+')[-1] for c in chars}),
            'pages': len(pdf.pages),
            # --- 추가 키 ---
            'area_src': area_src,
            'area_mm': [round((X1 - X0) * PT_MM, 2), round((B1 - T0) * PT_MM, 2)],
            'art_pt': [round(v, 2) for v in art] if art else None,
            'outside_mm': out_mm,                 # 작업 영역 밖으로 나간 그림 폭(왼, 위, 오른, 아래)
            'chars': len(chars),                  # 0이면 글자를 윤곽선으로 저장한 원본
            'spots': spots, 'transparency': trans, 'rgb': rgb, 'colorspaces': cs_kinds,
            'raster_ppi_min': round(min(ppis), 1) if ppis else None,
            'alpha_probe': probe_ok,
            'creator': meta.get('/Creator') or meta.get('/Producer'),
            'pdf_version': ver}
    tl = [l for l in layers if l['kind'] == 'text']
    info.update({'text_align_known': sum(1 for l in tl if l.get('align')), 'text_align_unknown': sum(1 for l in tl if not l.get('align')),
                 'text_blocked': sum(1 for l in tl if l.get('edit_block')), 'text_rotated': sum(1 for l in tl if abs(l.get('angle') or 0) > 0.05)})
    pdf.close()
    return {'w': W, 'h': Hh, 'scale': S, 'layers': layers}, info


def main():
    src, dst = sys.argv[1], sys.argv[2]
    S = float(sys.argv[3]) if len(sys.argv) > 3 else 4.0
    data, info = convert(src, S)
    json.dump(data, open(dst, 'w', encoding='utf8'), ensure_ascii=False)
    print('saved', dst, data['w'], data['h'], info)


if __name__ == '__main__':
    main()
