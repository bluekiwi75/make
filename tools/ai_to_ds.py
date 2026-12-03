#!/usr/bin/env python3
"""PDF 호환 AI 파일 1페이지를 디스 편집기용 레이어 JSON으로 변환한다.

사용: python3 -I tools/ai_to_ds.py 입력.ai 출력.json [배율(px/pt, 기본 4)]
필요: pdfplumber, pypdf
- 배경(사각형), 좌측/우측/중앙 객체(벡터 패스 묶음), 텍스트(문자열·색·크기)를 분리해 낸다.
- 첫 번째 사각형을 작업 영역(클리핑 영역)으로 본다.
"""
import json, re, sys
import pdfplumber
from pypdf import PdfReader

def cmyk_hex(c):
    if c is None: return None
    if len(c) == 1: g = int(round(255 * c[0])); return '#%02x%02x%02x' % (g, g, g)
    if len(c) == 3: return '#%02x%02x%02x' % tuple(int(round(255 * v)) for v in c)
    C, M, Y, K = c
    return '#%02x%02x%02x' % tuple(int(round(255 * (1 - v) * (1 - K))) for v in (C, M, Y))

def tokens(s):
    return re.findall(r'\[.*?\]|<[0-9A-Fa-f\s]*>|/[^\s/\[\]<>()]+|[-+]?\d*\.?\d+|[A-Za-z\*\'"]+', s)

def text_segments(page):
    """BT~ET 블록에서 Tj/TJ 단위 세그먼트를 뽑는다: CID 개수, 색, 크기, 줄 이동량."""
    data = page.get_contents().get_data().decode('latin1')
    segs = []
    fill = (0, 0, 0, 1)
    for blk in re.finditer(r'BT(.*?)ET', data, flags=re.S):
        size = 1; first = True; dx_since = 0.0
        stack = []
        for t in tokens(blk.group(1)):
            if re.fullmatch(r'[A-Za-z\*\'"]+', t):
                op = t
                if op == 'k' and len(stack) >= 4: fill = tuple(float(x) for x in stack[-4:])
                elif op == 'g' and stack: fill = (float(stack[-1]),)
                elif op == 'Tm' and len(stack) >= 6: size = abs(float(stack[3])); dx_since = 99; first = True
                elif op == 'Td' and len(stack) >= 2: dx_since = abs(float(stack[0]))
                elif op in ('Tj', 'TJ'):
                    arg = stack[-1] if stack else ''
                    n = sum(len(h) // 4 for h in re.findall(r'<([0-9A-Fa-f\s]*)>', arg))
                    segs.append({'n': n, 'fill': fill, 'size': size, 'jump': dx_since if dx_since is not None else 0})
                    dx_since = 0.0
                stack = []
            else:
                stack.append(t)
    return segs

def convert(src, S=4.0):
    """PDF(또는 PDF 호환 AI) 1페이지 -> 레이어 dict. 반환: (data, info)"""
    pdf = pdfplumber.open(src)
    pg = pdf.pages[0]
    H = float(pg.height)
    # 작업 영역: 1) 첫 사각형(클리핑 영역) 2) 아트보드(ArtBox/TrimBox) 3) 페이지 전체
    if pg.rects:
        area = pg.rects[0]
        X0, T0, X1, B1 = area['x0'], area['top'], area['x1'], area['bottom']
    else:
        box = None
        try:
            pp = PdfReader(src).pages[0]
            for k in ('/ArtBox', '/TrimBox'):
                if k in pp:
                    b = [float(v) for v in pp[k]]
                    if (b[2] - b[0]) < float(pg.width) - 1 or (b[3] - b[1]) < float(pg.height) - 1:
                        box = (b[0], float(pg.height) - b[3], b[2], float(pg.height) - b[1]); break
        except Exception:
            box = None
        X0, T0, X1, B1 = box or (0.0, 0.0, float(pg.width), float(pg.height))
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

    layers = []
    # 배경: 사각형
    names = ['배경', '하단 띠', '받침']
    rects = pg.rects
    # 곡선(패스)을 위치로 분류. 우측 객체는 반투명 장식(뒤)과 불투명 개체(앞)로 다시 나눈다.
    groups = {}   # 이름 -> {'first': 처음 등장 순서, 'paths': [...]}
    def add(name, idx, p):
        g = groups.setdefault(name, {'first': idx, 'paths': []})
        g['first'] = min(g['first'], idx); g['paths'].append(p)
    for idx, c in enumerate(pg.curves):
        cx = (c['x0'] + c['x1']) / 2
        region = 'L' if cx < X0 + (X1 - X0) * 0.27 else ('R' if cx > X0 + (X1 - X0) * 0.78 else 'C')
        fill = cmyk_hex(c.get('non_stroking_color')) if c.get('fill') else None
        stroke = cmyk_hex(c.get('stroking_color')) if c.get('stroke') else None
        sc = c.get('non_stroking_color')
        # 50% 투명 형태(우측 장식)는 연한 갈색 계열 색으로 구분
        op = 0.5 if (sc and len(sc) == 4 and abs(sc[0] - 0.027) < .001 and sc[3] in (0.42, 0.22)) else 1
        name = '좌측 객체' if region == 'L' else ('중앙 리본' if region == 'C' else ('우측 장식 (뒤)' if op < 1 else '우측 커피콩 (앞)'))
        add(name, idx, {'d': path_d(c['path']), 'fill': fill, 'stroke': stroke,
                        'sw': round((c.get('linewidth') or 0) * S, 2) if stroke else 0,
                        'op': op, 'eo': bool(c.get('evenodd'))})
    for i, r in enumerate(rects):
        x, y = P(r['x0'], r['top'])
        w, h = round((r['x1'] - r['x0']) * S, 2), round((r['bottom'] - r['top']) * S, 2)
        fill = cmyk_hex(r.get('non_stroking_color')) if r.get('fill') else None
        stroke = cmyk_hex(r.get('stroking_color')) if r.get('stroke') else None
        item = {'kind': 'rect', 'name': names[i] if i < len(names) else '도형 %d' % (i + 1),
                'x': x, 'y': y, 'w': w, 'h': h, 'fill': fill, 'stroke': stroke,
                'sw': round((r.get('linewidth') or 0) * S, 2) if stroke else 0}
        if i < 2: layers.append(item)
        else: add('좌측 객체', 10 ** 6, {'d': 'M %s %s L %s %s L %s %s L %s %s Z' % (x, y, x + w, y, x + w, y + h, x, y + h),
                                         'fill': fill, 'stroke': stroke, 'sw': item['sw'], 'op': 1, 'eo': False})
    # 원본의 그리기 순서(처음 등장한 순서)대로 쌓는다
    for name, g in sorted(groups.items(), key=lambda kv: kv[1]['first']):
        layers.append({'kind': 'group', 'name': name, 'paths': g['paths']})

    # 텍스트
    segs = text_segments(PdfReader(src).pages[0])
    chars = pg.chars; pos = 0; runs = []
    for si, s in enumerate(segs):
        cs = chars[pos:pos + s['n']]; pos += s['n']
        if not cs: continue
        run = {'text': ''.join(c['text'] for c in cs), 'x': cs[0]['x0'], 'x1': cs[-1]['x1'], 'top': cs[0]['top'],
               'size': s['size'], 'fill': s['fill'], 'jump': s['jump'], 'segs': [si],
               'font': cs[0]['fontname'].split('+')[-1], 'ox': cs[0]['matrix'][4], 'oy': cs[0]['matrix'][5]}
        if runs and run['fill'] == runs[-1]['fill'] and abs(run['size'] - runs[-1]['size']) < .01 \
                and abs(run['top'] - runs[-1]['top']) < .5 and run['jump'] < 2:
            runs[-1]['text'] += run['text']; runs[-1]['x1'] = run['x1']; runs[-1]['segs'] += run['segs']
        else: runs.append(run)
    for i, r in enumerate(runs):
        x, y = P(r['x'], r['top'])
        layers.append({'kind': 'text', 'name': '텍스트 %d' % (i + 1), 'text': r['text'].strip(),
                       'x': x, 'y': y, 'w': round((r['x1'] - r['x']) * S, 2), 'size': round(r['size'] * S, 2),
                       'fill': cmyk_hex(r['fill']), 'cmyk': list(r['fill']), 'segs': r['segs'], 'font': r['font'],
                       'ox': round(r['ox'], 3), 'oy': round(r['oy'], 3), 'size_pt': round(r['size'], 3), 'w_pt': round(r['x1'] - r['x'], 3)})
    info = {'segs': len(segs), 'paths': sum(len(l['paths']) for l in layers if l['kind'] == 'group'),
            'texts': sum(1 for l in layers if l['kind'] == 'text'),
            'rasters': len(pg.images), 'page_pt': [float(pg.width), float(pg.height)],
            'area_pt': [round(X0, 2), round(T0, 2), round(X1, 2), round(B1, 2)],
            'fonts': sorted({c['fontname'].split('+')[-1] for c in pg.chars}),
            'pages': len(pdf.pages)}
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
