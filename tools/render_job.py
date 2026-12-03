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

# 글꼴(A23, D13-1): 편집기와 같은 대응표 ds-editor/fonts.json(설정 DS_FONTS_JSON)을 읽는다. 이름 패턴을 여기 적지 않는다.
# 서버 TTF가 없는 글꼴(OTF/TTC)은 PSD(Chromium)에서만 쓰고, AI(reportlab)에서는 대응표의 대체 글꼴(fallback)로 바꾼다.
FONT_DIRS = ds_config.FONT_DIRS
MM = 72.0 / 25.4          # 1mm = pt


# 큰 PSD(수백 MB)로 만든 PDF는 이미지 스트림이 pypdf 기본 안전 한도(75MB)를 넘는다.
# 이 프로그램은 자체 제작 파일(원본과 자체 생성 PDF)만 pypdf로 읽으므로 한도를 올린다(회원 그림은 Pillow로만 연다).
import pypdf.filters as _pf
for _k in ('MAX_DECLARED_STREAM_LENGTH', 'MAX_ARRAY_BASED_STREAM_OUTPUT_LENGTH', 'ZLIB_MAX_OUTPUT_LENGTH'):
    setattr(_pf, _k, 4_000_000_000)


class JobError(Exception):
    pass


class _PreviewDone(Exception):
    """미리보기(--preview) PNG를 다 만들었음: 최종 PDF 단계(문서 정보·검사)로 가지 않는다"""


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
        msg = (r.stderr or b'').decode('utf8', 'replace').strip()[-300:]
        if r.returncode in (-9, -6, 137, 134) or re.search(r'VMerror|out of memory|Cannot allocate|MemoryError|std::bad_alloc', msg, re.I):
            raise MemoryError('%s 메모리 부족(종료 코드 %d): %s' % (cmd[0], r.returncode, msg[-150:]))
        raise JobError('%s 실패: %s' % (cmd[0], msg))
    return r.stdout.decode('utf8', 'replace')


def font_installed(family):
    """fontconfig(fc-list)에 이 이름의 글꼴이 설치되어 있는가(Chromium이 다른 글꼴로 몰래 바꾸지 않게 같은 이름만 인정)"""
    return ds_config.fc_has_family(family)


def _find_ttf(fn):
    return ds_config.find_ttf(fn, FONT_DIRS)


def font_table():
    """글꼴 대응표(설정 DS_FONTS_JSON, 기본 저장소 ds-editor/fonts.json). 없거나 형식이 틀리면 JobError"""
    try:
        return ds_config.load_font_table()
    except ds_config.FontTableError as e:
        raise JobError(str(e))


def map_font(name):
    """원본 글꼴 이름 -> 대응표 항목(인쇄 경로: 서버 글꼴이 있는 항목만). ds_config.map_font 참조"""
    return ds_config.map_font(font_table(), name, True)


def fallback_font():
    """대응표의 대체 글꼴 -> (fc 이름, 굵은 TTF 경로 또는 None, 보통 TTF 경로 또는 None)"""
    s = font_table()['fallback']['server']
    return s['family'], _find_ttf(s['bold']), _find_ttf(s['regular'])


def __getattr__(name):              # 옛 이름 호환(시험·도구): FALLBACK_FAMILY
    if name == 'FALLBACK_FAMILY':
        return fallback_font()[0]
    raise AttributeError(name)


def is_bold(name):
    return map_font(name)['bold']


def resolve_font(name, bold=None):
    """원본 글꼴 이름 -> (설치된 글꼴 family, TTF 경로 또는 None, 대체 여부). bold=None이면 이름에서 굵기를 읽는다(R3)."""
    m = map_font(name)
    if bold is None: bold = m['bold']
    s = m['server']
    ttf = s['bold'] if bold else s['regular']
    return s['family'], (_find_ttf(ttf) if ttf else None), m['substituted']


def as_fallback(m):
    """대응표 결과 m(굵기 유지)을 대체 글꼴 항목으로 바꾼 것"""
    fb = font_table()['fallback']
    return dict(m, id=fb['id'], family=fb['family'], server=fb['server'], license=fb['license'], license_checked=fb['license_checked'],
                substituted=True)


def font_record(layer, src_font, m, used_family, why=None):
    """meta fonts_used 한 줄(A23): 어느 칸이 대응표의 어느 글꼴로 그려졌는지, 대체 이유, 라이선스 확인 여부"""
    return {'name': layer, 'source_font': (src_font or '')[:100], 'font_id': m['id'], 'family': used_family, 'weight': m['weight'],
            'substituted': bool(m['substituted']), 'why': why, 'license': m['license'], 'license_checked': m['license_checked']}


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
    seg_tj = info.get('seg_tj') or []
    if hide and len(seg_tj) != len(ms):
        raise JobError('글자 위치 정보를 해석하지 못했습니다 (%d != %d)' % (len(seg_tj), len(ms)))
    for i in sorted(hide, reverse=True):
        # 교체할 글자는 같은 거리만큼 위치만 옮기는 TJ로 바꾼다(뒤따르는 글자 위치 유지). 예전의 Tr 3(보이지 않게)은
        # Ghostscript 10.02.1이 이동 거리를 빼먹어 뒤 글자가 앞으로 당겨져 바꾼 글자와 겹쳤다(REVIEW R1, wave2 남은 것).
        m = ms[i]
        stream = stream[:m.start()] + '[%s] TJ' % fmt(seg_tj[i]) + stream[m.end():]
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
    pol = cfg['overlap_action']
    new_boxes = {}
    fonts_used = []                     # A23: 바꾼 칸마다 쓴 글꼴(대응표 항목·대체 이유·라이선스)
    issues = []                         # A40: 칸별 문제(넘침·겹침·글자 없음·지원 안 함) — 미리보기가 위치와 함께 보여 준다
    align_override = (job.get('source') or {}).get('text_align') or {}     # D31: 운영자가 칸마다 정한 정렬(카탈로그 -> 작업기)
    for n, e in edits.items():
        l = texts[n]
        why = ds_spec.text_edit_block(l, cfg)
        if why:                                 # 색을 못 읽음, 경로 위 글자, (설정) RGB·회전 글자: 틀리게 그리지 않고 보류(D31 5번)
            checks.append(('글자 편집 가능', 'fail', '%s: 지원하지 않는 글자 속성(%s)' % (n, '; '.join(why))))
            issues.append({'name': n, 'reason': 'unsupported', 'detail': '지원하지 않는 글자 속성(%s)' % '; '.join(why)})
        m_ = map_font(l['font'])
        fam, ttf, subst = resolve_font(l['font'])
        why_ = 'not_in_table' if subst else None
        if not ttf:                         # 표에는 있으나 TTF가 아닌 글꼴(예: Noto CJK OTF)이거나 파일이 없음 -> 대응표의 대체 글꼴
            srv_ttf = m_['server']['bold' if m_['bold'] else 'regular']
            why_ = 'no_ttf' if not srv_ttf else 'not_installed'
            if srv_ttf: warns.append('%s: 서버에 글꼴 파일 %s가 없어 대체 글꼴로 그렸습니다' % (n, srv_ttf))
            m_ = as_fallback(m_)
            fb_ = fallback_font()
            fam, ttf, subst = fb_[0], (fb_[1] if m_['bold'] else fb_[2]), True
        if not ttf:
            raise JobError('대체 글꼴 파일(%s)을 찾지 못했습니다: fonts-nanum 설치 필요' % font_table()['fallback']['server']['regular'])
        elif subst and why_ == 'not_in_table':
            m_ = as_fallback(m_)
        fonts_used.append(font_record(n, l['font'], m_, fam, why_))
        if ttf not in reg:
            f = TTFont(os.path.basename(ttf), ttf); pdfmetrics.registerFont(f); reg[ttf] = (os.path.basename(ttf), f)
        fn, font = reg[ttf]
        txt = e['text']
        # 글꼴에 없는 글자는 빈칸으로 나온다 -> 보류(R1)
        cmap = font.face.charToGlyph
        miss = sorted({ch for ch in txt if not ch.isspace() and ord(ch) not in cmap})
        if miss:
            checks.append(('글꼴에 없는 글자', 'fail', '%s: %s (%s)' % (n, ' '.join('U+%04X' % ord(ch) for ch in miss[:8]), fam)))
            issues.append({'name': n, 'reason': 'missing_glyph', 'detail': '글꼴에 없는 글자 %s' % ' '.join('U+%04X' % ord(ch) for ch in miss[:8])})
        lines = txt.split('\n')
        # 원래 글자 행렬(크기·가로 배율·회전, R4)과 자간(Tc)을 그대로 쓴다. 옛 변환 결과(행렬 없음)는 크기만.
        mtx = l.get('matrix') or [l['size_pt'], 0, 0, l['size_pt'], l['ox'], l['oy']]
        ma, mb_, mc, md, me, mf = [float(v) for v in mtx]
        sv = float(l.get('size_v') or math.hypot(mc, md) or l['size_pt'])
        un = math.hypot(ma, mb_) or sv
        hs = un / sv
        ux, uy = ma / un, mb_ / un
        vx, vy = mc / sv, md / sv
        tcp = float(l.get('tc_em') or 0) * sv
        ink0, ink1 = l.get('ink') or (0.0, l['w_pt'])
        avail = max(0.0, ink1 - ink0) or l['w_pt']

        def adv(s):                         # 사용자 공간 길이(가로 배율 포함, 줄임 전)
            return (pdfmetrics.stringWidth(s, fn, sv) + tcp * len(s)) * hs

        def ink_w(s):                       # 앞뒤 공백을 뺀 잉크 폭(마지막 글자 뒤 자간 제외)
            s2 = s.strip()
            return max(0.0, adv(s2) - tcp * hs) if s2 else 0.0
        wid = max(ink_w(s) for s in lines)
        scale = 100.0
        if e.get('fit', True) and wid > avail and avail > 0:
            scale = max(min_scale, 100.0 * avail / wid)   # 원본 글자 폭보다 길면 가로로 줄임(최대 min_scale%)
        if avail > 0 and wid * scale / 100 > avail * 1.02:
            checks.append(('글자 넘침', 'fail', '%s: %.0f%%로 줄여도 원래 폭의 %.0f%%' % (n, scale, 100.0 * wid * scale / 100 / avail)))
            issues.append({'name': n, 'reason': 'overflow', 'detail': '%.0f%%로 줄여도 원래 폭의 %.0f%%' % (scale, 100.0 * wid * scale / 100 / avail)})
        k = [float(v) for v in l['cmyk']]
        if len(k) == 4: c.setFillColorCMYK(*k)
        elif len(k) == 1: c.setFillGray(k[0])                  # 회색 1값(R5)
        elif len(k) == 3: c.setFillColorRGB(*k)                 # RGB는 뒤에서 ICC로 CMYK가 된다(wave4: ai_to_ds가 rg를 읽음)
        else: raise JobError('%s: 글자 색 형식을 알 수 없습니다' % n)
        align = align_override.get(n) if align_override.get(n) in ('left', 'center', 'right') else l.get('align')
        if align is None and 'align' in l:
            warns.append('%s: 원본 글자 정렬을 읽지 못해 왼쪽 정렬로 그렸습니다(정렬 미확인)' % n)
        align = align or 'left'
        lead = sv * 1.2
        desc = max(-0.35, min(0.0, float(getattr(font.face, 'descent', -200)) / 1000.0))
        boxes = []
        for i, s in enumerate(lines):                           # 줄바꿈은 원래 글자 아래로 이어 그린다(R1)
            s2 = s.strip(); lw = ink_w(s) * scale / 100
            lead_ws = adv(s[:len(s) - len(s.lstrip())]) * scale / 100
            if align == 'center': st = (ink0 + ink1) / 2.0 - lw / 2.0
            elif align == 'right': st = ink1 - lw
            else: st = ink0
            o = st - lead_ws                                    # 그리기 원점(앞 공백 포함)
            ox_, oy_ = me + ux * o - vx * i * lead, mf + uy * o - vy * i * lead
            t = c.beginText()
            t.setTextTransform(ma / sv, mb_ / sv, mc / sv, md / sv, ox_, oy_)
            t.setFont(fn, sv)
            t.setHorizScale(scale)
            if tcp: t.setCharSpace(tcp)
            t.textOut(s)
            c.drawText(t)
            if s2:
                x0_ = st; y0_ = desc * sv - i * lead
                pts = [(me + ux * xx + vx * yy, mf + uy * xx + vy * yy) for xx in (x0_, x0_ + lw) for yy in (y0_, y0_ + sv)]
                boxes.append((min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)))
        new_boxes[n] = boxes
        if align != 'left': warns.append('%s: 원본 정렬(%s)을 따라 그렸습니다' % (n, {'center': '가운데', 'right': '오른쪽', 'justify': '양쪽'}.get(align, align)))
        if abs(float(l.get('angle') or 0)) > 0.05: warns.append('%s: 원본 회전(%.1f도)을 따라 그렸습니다' % (n, float(l['angle'])))
        if len(lines) > 1:
            warns.append('%s: %d줄 글자를 원래 글자 아래로 이어 그렸습니다(줄 간격 120%%)' % (n, len(lines)))
        if subst: warns.append('%s: 글꼴 %s -> %s 로 대체' % (n, l['font'], fam))
    if edits:
        if not any(x[0] == '글자 넘침' for x in checks): checks.append(('글자 넘침', 'ok', '바꾼 글자 %d개' % len(edits)))
        if not any(x[0] == '글꼴에 없는 글자' for x in checks): checks.append(('글꼴에 없는 글자', 'ok', '없음'))
        # 글자 겹침(D30): 바꾼 글자의 새 상자가 다른 글자 상자와 겹치거나 재단선 안쪽 안전 여백 밖으로 나가는지.
        # 원본에서 이미 겹쳐 있던 만큼은 빼고, 편집 때문에 새로 생기거나 늘어난 면적이 새 상자 면적의 overlap_min_pct%를 넘으면 문제.
        if True:                            # 겹침은 늘 계산한다(미리보기용). 검사 항목은 설정(pol)대로
            orig = {nm: [tuple(b) for b in (texts[nm].get('boxes') or [])] for nm in texts}
            now = dict(orig); now.update(new_boxes)
            m_ = cfg['safe_margin_mm'] * MM
            tx0_, ty0_, tx1_, ty1_ = mb[0] + x0, mb[3] - b1, mb[0] + x1, mb[3] - t0
            safe = (tx0_ + m_, ty0_ + m_, tx1_ - m_, ty1_ - m_)
            area = lambda q: max(0.0, q[2] - q[0]) * max(0.0, q[3] - q[1])
            inter = lambda p, q: area((max(p[0], q[0]), max(p[1], q[1]), min(p[2], q[2]), min(p[3], q[3])))
            msg = []
            for n, bs in new_boxes.items():
                A = sum(area(q) for q in bs) or 1.0
                lim = A * cfg['overlap_min_pct'] / 100.0
                for nm in texts:
                    if nm == n: continue
                    grow = sum(inter(p, q) for p in bs for q in now[nm]) - sum(inter(p, q) for p in orig[n] for q in orig[nm])
                    if grow > lim and (nm not in new_boxes or n < nm):
                        msg.append('%s ↔ %s (늘어난 겹침 %.0f%%)' % (n, nm, 100.0 * grow / A))
                        issues.append({'name': n, 'reason': 'overlap', 'other': nm, 'pct': round(100.0 * grow / A, 1),
                                       'detail': '%s와 겹침(늘어난 면적 %.0f%%)' % (nm, 100.0 * grow / A)})
                out_new = sum(area(q) - inter(q, safe) for q in bs)
                out_old = sum(area(q) - inter(q, safe) for q in orig[n])
                if out_new - out_old > lim:
                    msg.append('%s: 안전 여백(%gmm) 밖 %.0f%%' % (n, cfg['safe_margin_mm'], 100.0 * (out_new - out_old) / A))
                    issues.append({'name': n, 'reason': 'safe_margin', 'pct': round(100.0 * (out_new - out_old) / A, 1),
                                   'detail': '재단선 안쪽 안전 여백(%gmm) 밖 %.0f%%' % (cfg['safe_margin_mm'], 100.0 * (out_new - out_old) / A)})
            if pol == 'off':
                pass
            elif msg:
                checks.append(('글자 겹침', 'fail' if pol == 'hold' else 'warn', ', '.join(msg[:6])))
            else:
                checks.append(('글자 겹침', 'ok', '바꾼 글자 %d개, 새로 생긴 겹침 없음' % len(edits)))
    c.showPage(); c.save()
    if edits:
        retag_subset_fonts(ov_path)
        page.merge_page(PdfReader(ov_path).pages[0])
    out = os.path.join(work, 'composed.pdf')
    with open(out, 'wb') as f: w.write(f)
    trim = (mb[0] + x0, mb[3] - b1, mb[0] + x1, mb[3] - t0)        # PDF 좌표(아래쪽 기준)
    trim_mm = ((trim[2] - trim[0]) / MM, (trim[3] - trim[1]) / MM)
    fb = {n: list(bs) for n, bs in new_boxes.items()}
    for n in edits:
        if not fb.get(n): fb[n] = [tuple(b) for b in (texts[n].get('boxes') or [])]
    oth = {}
    for it in issues:
        if it.get('other') and it['other'] not in oth:
            oth[it['other']] = list(new_boxes.get(it['other']) or [tuple(b) for b in (texts[it['other']].get('boxes') or [])])
    return out, trim, trim_mm, {'outside_mm': info.get('outside_mm') or [0, 0, 0, 0], 'rasters': info.get('rasters', 0), 'fit': (1.0, 1.0),
                                'text_boxes': {n: [[round(v, 2) for v in b] for b in bs] for n, bs in new_boxes.items()},
                                'field_boxes': fb, 'other_boxes': oth, 'field_issues': issues, 'fonts_used': fonts_used}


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


PSD_TEXT_FX_OK = ('Stroke', 'OuterGlow')     # Chromium(CSS)으로 흉내 내는 글자 효과(바깥 선, 바깥 광선)
PSD_MODES = {1: 'gray', 3: 'rgb', 4: 'cmyk'}  # 그 밖(Lab, 비트맵, 듀오톤, 다채널, 인덱스)은 지원하지 않음


def psd_ppi(psd):
    ppi = 300.0
    try:
        ri = psd.image_resources.get_data(1005)
        if ri and ri.horizontal_unit == 1: ppi = ri.horizontal / 65536.0
    except Exception:
        pass
    return ppi if 50 <= ppi <= 2400 else 300.0


def _bm(l):
    return str(getattr(l.blend_mode, 'name', l.blend_mode)).upper()


def _effects(l):
    """켜져 있는 레이어 효과 이름 목록"""
    try:
        if not l.has_effects(): return []
        if getattr(l.effects, 'enabled', True) is False: return []
        return sorted({type(e).__name__ for e in l.effects if getattr(e, 'enabled', True)})
    except Exception:
        return ['효과 해석 불가']


def _mask_ok(l):
    """래스터 마스크만 있고(흐림·농도 설정 없음) 켜져 있으면 True. 마스크가 없거나 꺼져 있으면 None."""
    try:
        if not l.has_mask(): return None
        m = l.mask
        if m.disabled: return None
        return not m.parameters
    except Exception:
        return False


def psd_text_pixels_ok(l, mode, t_edits):
    """CMYK PSD의 바꾸지 않는 글자 레이어는 저장된 화소를 그대로 쓴다(원래 CMYK 값 보존, A33)"""
    return mode == 'cmyk' and l.name not in t_edits and not _effects(l)


def psd_support(psd, mode='rgb', t_edits=()):
    """보이는 레이어 중 이 렌더러가 반영하지 못하는 요소 -> [(레이어 이름, 사유)] (A35).
    반영하는 것: 일반(Normal) 혼합, 레이어 불투명도·칠 불투명도, 래스터 마스크, 스마트 오브젝트(저장된 화소),
    글자의 바깥 선·바깥 광선(CSS 근사). 그 밖(다른 효과, 클리핑, 혼합 모드, 벡터 마스크, 조정·채우기 레이어,
    그룹 불투명도·마스크)은 여기 목록에 오른다."""
    out = []
    for l in psd.descendants():
        try:
            if not l.is_visible(): continue
        except Exception:
            continue
        nm = l.name
        if l.is_group():
            if _bm(l) not in ('PASS_THROUGH', 'NORMAL'): out.append((nm, '그룹 혼합 모드 %s' % _bm(l)))
            if (l.opacity if l.opacity is not None else 255) < 255: out.append((nm, '그룹 불투명도 %d%%' % round(l.opacity / 2.55)))
            if _mask_ok(l) is not None: out.append((nm, '그룹 마스크'))
            if _effects(l): out.append((nm, '그룹 효과 %s' % ','.join(_effects(l))))
            continue
        k = l.kind
        if k not in ('pixel', 'type', 'smartobject', 'shape'):
            out.append((nm, '조정·채우기 레이어(%s)' % k)); continue
        try:
            if k == 'shape' and not l.has_pixels(): out.append((nm, '화소 없는 셰이프 레이어'))
        except Exception:
            pass
        if _bm(l) != 'NORMAL': out.append((nm, '혼합 모드 %s' % _bm(l)))
        if getattr(l, 'clipping', False): out.append((nm, '클리핑 마스크'))
        try:
            if l.has_vector_mask(): out.append((nm, '벡터 마스크'))
        except Exception:
            pass
        if _mask_ok(l) is False: out.append((nm, '마스크 흐림·농도 설정'))
        fx = _effects(l)
        if k == 'type' and not psd_text_pixels_ok(l, mode, t_edits):
            fx = [f for f in fx if f not in PSD_TEXT_FX_OK]
        if fx: out.append((nm, '레이어 효과 %s' % ','.join(fx)))
    return out


def _layer_pixels(l, mode, scale=1.0):
    """레이어 화소 -> (색 배열 h×w×n uint8, 알파 h×w uint8 또는 None, left, top). 마스크·불투명도는 알파에 곱한다.
    mode: 'rgb'(회색 PSD도 RGB로) | 'cmyk'. 화소가 없으면 None."""
    import numpy as np
    from PIL import Image
    im = l.topil()
    if im is None or im.width <= 0 or im.height <= 0: return None
    alpha = None
    if mode == 'cmyk':
        if im.mode != 'CMYK': im = im.convert('CMYK')
        try:
            a = l.topil(channel=-1)
            if a is not None and a.size == im.size: alpha = a.convert('L')
        except Exception:
            pass
    else:
        if im.mode in ('RGBA', 'LA', 'PA') or (im.mode == 'P' and 'transparency' in im.info):
            im = im.convert('RGBA'); alpha = im.getchannel('A'); im = im.convert('RGB')
        elif im.mode != 'RGB':
            im = im.convert('RGB')
    left, top = l.left, l.top
    mk = None
    if _mask_ok(l) is not None:
        try:
            m = l.mask
            mim = m.topil()
            mk = Image.new('L', im.size, int(m.background_color or 0))
            if mim is not None: mk.paste(mim.convert('L'), (m.left - left, m.top - top))
        except Exception:
            mk = None
    if scale != 1.0:
        sz = (max(1, round(im.width * scale)), max(1, round(im.height * scale)))
        im = im.resize(sz, Image.BOX)
        if alpha is not None: alpha = alpha.resize(sz, Image.BOX)
        if mk is not None: mk = mk.resize(sz, Image.BOX)
        left, top = round(left * scale), round(top * scale)
    fo = getattr(l, 'fill_opacity', None)
    op = (l.opacity if l.opacity is not None else 255) * (255 if fo is None else fo) / 65025.0
    a = np.asarray(alpha, dtype=np.uint8) if alpha is not None else None
    if mk is not None:
        m_ = np.asarray(mk, dtype=np.uint16)
        a = m_.astype(np.uint8) if a is None else ((a.astype(np.uint16) * m_ + 127) // 255).astype(np.uint8)
    if op < 0.999:
        a = np.full((im.height, im.width), round(255 * op), np.uint8) if a is None else (a * op + 0.5).astype(np.uint8)
    return np.asarray(im, dtype=np.uint8), a, left, top


class Canvas:
    """numpy 캔버스(h, w, 색 n + 알파 1), uint8. 레이어를 행 묶음(strip) 단위로 덮어 그려 임시 메모리를 줄인다(A34).
    opaque=True면 흰 종이 위(알파 255 고정, PDF에 SMask가 없음)."""

    def __init__(self, w, h, mode, opaque, strip=512):
        import numpy as np
        self.w, self.h, self.mode, self.opaque, self.strip = w, h, mode, opaque, max(16, int(strip))
        self.n = 4 if mode == 'cmyk' else 3
        self.a = np.zeros((h, w, self.n + 1), np.uint8)
        if opaque:
            if mode != 'cmyk': self.a[..., :3] = 255
            self.a[..., self.n] = 255
        self.bb = None                      # 그린 영역(x0, y0, x1, y1)

    def over(self, px, alpha, x, y):
        import numpy as np
        h, w = px.shape[:2]
        x0, y0, x1, y1 = max(0, x), max(0, y), min(self.w, x + w), min(self.h, y + h)
        if x0 >= x1 or y0 >= y1: return
        self.bb = (x0, y0, x1, y1) if self.bb is None else (min(self.bb[0], x0), min(self.bb[1], y0), max(self.bb[2], x1), max(self.bb[3], y1))
        n = self.n
        for ys in range(y0, y1, self.strip):
            ye = min(y1, ys + self.strip)
            src = px[ys - y:ye - y, x0 - x:x1 - x]
            dst = self.a[ys:ye, x0:x1]
            if alpha is None:
                dst[..., :n] = src; dst[..., n] = 255; continue
            sa = alpha[ys - y:ye - y, x0 - x:x1 - x].astype(np.float32) * (1 / 255.0)
            if self.opaque:
                d = dst[..., :n].astype(np.float32)
                d += (src.astype(np.float32) - d) * sa[..., None]
                dst[..., :n] = (d + 0.5).astype(np.uint8)
            else:
                da = dst[..., n].astype(np.float32) * (1 / 255.0)
                oa = sa + da * (1 - sa)
                safe = np.where(oa > 0, oa, 1)[..., None]
                c = (src.astype(np.float32) * sa[..., None] + dst[..., :n].astype(np.float32) * (da * (1 - sa))[..., None]) / safe
                dst[..., :n] = (c + 0.5).astype(np.uint8)
                dst[..., n] = (oa * 255 + 0.5).astype(np.uint8)

    def crop(self):
        """-> (색 배열, 알파 또는 None, x, y). 불투명 캔버스는 전체, 아니면 그린 영역만."""
        if self.opaque:
            return self.a[..., :self.n], None, 0, 0
        if self.bb is None: return None
        x0, y0, x1, y1 = self.bb
        return self.a[y0:y1, x0:x1, :self.n], self.a[y0:y1, x0:x1, self.n], x0, y0


def compose_psd_pixels(psd, mode, scale=1.0, strip=512):
    """보이는 모든 레이어를 화소로 합성(글자 레이어도 저장된 화소) -> 흰 바탕 numpy 배열. 원본 합성 그림 비교용(A35)."""
    W, H = max(1, round(psd.width * scale)), max(1, round(psd.height * scale))
    cv = Canvas(W, H, mode, True, strip)
    for l in psd.descendants():
        if l.is_group() or not l.is_visible(): continue
        try:
            r = _layer_pixels(l, mode, scale)
        except Exception:
            r = None
        if r is None: continue
        cv.over(*r)
    return cv.a[..., :cv.n]


def psd_diff(psd, mode, cfg):
    """레이어를 이 렌더러 방식으로 합성한 그림과 PSD에 저장된 합성 그림의 차이 -> (다른 화소 %, 설명) 또는 (None, 이유)"""
    import numpy as np
    from PIL import Image
    try:
        merged = psd.topil() if psd.has_preview() else None
    except Exception:
        merged = None
    if merged is None:
        return None, 'PSD에 저장된 합성 그림이 없음(포토샵 "호환성 최대화" 꺼짐)'
    s = min(1.0, float(cfg['psd_check_px']) / max(psd.width, psd.height))
    ours = compose_psd_pixels(psd, mode, s, cfg['psd_strip_rows'])
    if mode == 'cmyk':
        merged = merged.convert('CMYK')
    else:
        if merged.mode in ('RGBA', 'LA'):
            bg = Image.new('RGB', merged.size, (255, 255, 255)); bg.paste(merged.convert('RGBA'), mask=merged.convert('RGBA').getchannel('A')); merged = bg
        merged = merged.convert('RGB')
    merged = merged.resize((ours.shape[1], ours.shape[0]), Image.BOX)
    ref = np.asarray(merged, dtype=np.int16)
    if mode == 'cmyk' and int(ref.max()) == 0 and int(ours.max()) > 0:
        return None, 'PSD에 저장된 합성 그림이 비어 있음'
    if mode != 'cmyk' and int(ref.min()) == 255 and int(ours.min()) < 255:
        return None, 'PSD에 저장된 합성 그림이 비어 있음'
    d = np.abs(ref - ours.astype(np.int16)).max(axis=2)
    pct = 100.0 * float((d > cfg['psd_diff_tol']).mean())
    return pct, '원본 합성 그림과 다른 화소 %.2f%% (기준 %.1f%%, 채널 차이 %d 초과, 긴 변 %d화소로 비교)' % (
        pct, cfg['psd_diff_max_pct'], cfg['psd_diff_tol'], max(ours.shape[:2]))


def member_image(path, slot_w, slot_h, ppi, cfg, warns, name):
    """회원 그림 -> 칸(slot_w×slot_h 원본 화소)을 덮도록 가운데 자른 그림. 칸의 화소 크기로 줄이지 않는다(해상도 보존, A21).
    -> (색 배열, 알파 또는 None, 'rgb'|'cmyk', 원본 ICC 바이트 또는 None, 재단 크기 기준 유효 ppi)
    CMYK 그림은 RGB를 거치지 않고 그대로 쓴다."""
    import numpy as np
    from PIL import Image
    ds_spec.check_image_file(path, cfg)                   # PNG/JPEG, 크기·화소·긴 변 한도(D20) 재확인
    with ds_spec.open_image_safely(path, cfg) as im0:
        im0.load()
        icc = im0.info.get('icc_profile')
        if im0.mode == 'CMYK':
            im, mode = im0.copy(), 'cmyk'
            if icc: warns.append('%s: CMYK 그림을 변환하지 않고 그대로 넣었습니다(그림에 든 색 프로파일은 쓰지 않음)' % name)
            icc = None
        elif im0.mode in ('RGBA', 'LA', 'PA') or 'transparency' in im0.info:
            im, mode = im0.convert('RGBA'), 'rgb'
        else:
            im, mode = im0.convert('RGB'), 'rgb'
    iw, ih = im.size
    if iw * slot_h > ih * slot_w:                          # 그림이 칸보다 납작: 좌우를 자름
        cw, ch = ih * slot_w / float(slot_h), float(ih)
    else:
        cw, ch = float(iw), iw * slot_h / float(slot_w)
    box = ((iw - cw) / 2.0, (ih - ch) / 2.0, (iw + cw) / 2.0, (ih + ch) / 2.0)
    eff = cw / (slot_w / ppi)                              # 재단 크기 기준 ppi (배율은 main에서 나눔)
    cap = float(cfg['psd_image_max_ppi'])
    if eff > cap:                                          # 지나치게 큰 그림만 줄임(재단 크기 기준 cap ppi)
        tw, th = max(1, round(slot_w / ppi * cap)), max(1, round(slot_h / ppi * cap)); eff = cap
    else:
        tw, th = max(1, round(cw)), max(1, round(ch))
    if (tw, th) != (iw, ih) or box != (0.0, 0.0, float(iw), float(ih)):
        im = im.resize((tw, th), Image.LANCZOS, box=box)
    alpha = None
    if im.mode == 'RGBA':
        alpha = np.asarray(im.getchannel('A'), dtype=np.uint8)
        if int(alpha.min()) == 255: alpha = None
        im = im.convert('RGB')
    return np.asarray(im, dtype=np.uint8), alpha, mode, icc, eff


def image_pdf(path, page_wh, rect, px, alpha, mode, tf=None, strip=512):
    """그림 한 장을 놓은 1쪽 PDF를 바로 파일로 쓴다(큰 그림을 행 묶음 단위로 변환·압축, A34).
    page_wh: (pt, pt). rect: (x, 위쪽 y, w, h) pt(위쪽 기준). mode 'rgb'면 tf(ImageCms RGB->CMYK)가 있을 때 CMYK로 바꿔 쓴다."""
    from PIL import Image
    h, w = px.shape[:2]
    cs = '/DeviceCMYK' if (mode == 'cmyk' or tf is not None) else '/DeviceRGB'
    tmp_img, tmp_a = path + '.img', path + '.a'

    def put(dst, rows):
        z = zlib.compressobj(6)
        with open(dst, 'wb') as f:
            for ys in range(0, h, strip):
                f.write(z.compress(rows(ys, min(h, ys + strip))))
            f.write(z.flush())

    def color_rows(a, b):
        blk = px[a:b]
        if mode == 'rgb' and tf is not None:
            return tf.apply(Image.frombuffer('RGB', (w, b - a), blk.tobytes(), 'raw', 'RGB', 0, 1)).tobytes()
        return blk.tobytes()
    put(tmp_img, color_rows)
    if alpha is not None: put(tmp_a, lambda a, b: alpha[a:b].tobytes())
    W, H = page_wh
    x, yt, rw, rh = rect
    content = ('q %s 0 0 %s %s %s cm /Im0 Do Q\n' % (fmt(rw), fmt(rh), fmt(x), fmt(H - yt - rh))).encode('latin1')
    objs = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
            ('<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %s %s] /Resources << /XObject << /Im0 5 0 R >> >> /Contents 4 0 R >>'
             % (fmt(W), fmt(H))).encode('latin1'),
            b'<< /Length %d >>\nstream\n' % len(content) + content + b'\nendstream']
    img_head = '<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace %s /BitsPerComponent 8 /Filter /FlateDecode /Length %d%s >>' % (
        w, h, cs, os.path.getsize(tmp_img), ' /SMask 6 0 R' if alpha is not None else '')
    with open(path, 'wb') as f:
        f.write(b'%PDF-1.4\n%\xe2\xe3\xcf\xd3\n')
        offs = []
        for i, body in enumerate(objs, 1):
            offs.append(f.tell()); f.write(b'%d 0 obj\n' % i + body + b'\nendobj\n')
        streams = [(img_head, tmp_img)]
        if alpha is not None:
            streams.append(('<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceGray /BitsPerComponent 8 '
                            '/Filter /FlateDecode /Length %d >>' % (w, h, os.path.getsize(tmp_a)), tmp_a))
        for i, (head, src) in enumerate(streams, 5):
            offs.append(f.tell()); f.write(b'%d 0 obj\n' % i + head.encode('latin1') + b'\nstream\n')
            with open(src, 'rb') as s: shutil.copyfileobj(s, f, 1 << 20)
            f.write(b'\nendstream\nendobj\n')
            os.remove(src)
        x_ = f.tell()
        f.write(b'xref\n0 %d\n0000000000 65535 f \n' % (len(offs) + 1))
        for o in offs: f.write(b'%010d 00000 n \n' % o)
        f.write(b'trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % (len(offs) + 1, x_))
    return path


def _psd_text_cmyk(l):
    """CMYK PSD 글자 레이어에 저장된 화소에서 글자 색(가장 많은 불투명 화소의 CMYK, 0~1)을 읽는다. 못 읽으면 None."""
    import numpy as np
    try:
        im = l.topil(); a = l.topil(channel=-1)
        if im is None or a is None or im.mode != 'CMYK': return None
        px = np.asarray(im, dtype=np.uint8).reshape(-1, 4)[np.asarray(a.convert('L'), dtype=np.uint8).reshape(-1) >= 250]
        if len(px) < 4: return None
        vals, cnt = np.unique(px, axis=0, return_counts=True)
        return [round(float(v) / 255.0, 4) for v in vals[int(cnt.argmax())]]
    except Exception:
        return None


def render_psd(job, work, warns, checks, cfg):
    """PSD -> (합성 PDF, 재단 사각형, 재단 mm, 정보).
    그림 레이어는 numpy로 직접 합성해 PDF 그림으로 넣고(RGB는 설정 ICC로 CMYK 변환, CMYK PSD는 값 그대로, A33·A34),
    글자 레이어만 Chromium(네트워크·스크립트 차단)으로 그려 레이어 순서대로 겹친다.
    반영하지 못하는 요소(A35)가 있으면 원본 합성 그림과 비교해, 차이가 기준을 넘을 때 편집이 있으면 hold,
    편집이 없으면 원본 합성 그림을 그대로 쓴다(render 'flat')."""
    from psd_tools import PSDImage
    from pypdf import PdfReader, PdfWriter
    import ds_batch
    tm = {}; t_ = time.time()
    src = job['source']['path']
    psd = PSDImage.open(src)
    W, H = psd.width, psd.height
    try: cmode = int(psd.color_mode)
    except (TypeError, ValueError): cmode = -1
    if cmode not in PSD_MODES:
        raise JobError('지원하지 않는 PSD 색 모드입니다(%s): RGB·CMYK·회색만' % psd.color_mode)
    mode = 'cmyk' if cmode == 4 else 'rgb'
    ppi = psd_ppi(psd)
    tw, th = W / ppi, H / ppi
    Wpt, Hpt = tw * 72.0, th * 72.0
    t_edits = {e['name']: e for e in job.get('edits', {}).get('texts', [])}
    i_edits = {e['name']: e for e in job.get('edits', {}).get('images', [])}
    want = (job.get('source') or {}).get('render') or 'layers'     # 카탈로그 판정(A35)을 작업기가 넘겨주면 따른다
    if want not in ('layers', 'flat', 'disabled'):
        raise JobError('알 수 없는 PSD 렌더 방식: %s' % want)
    if want == 'disabled':
        raise JobError('이 상품은 자동 렌더를 쓰지 않습니다(카탈로그 render=disabled: 반영 못 하는 PSD 요소)')
    strip = cfg['psd_strip_rows']
    # ---- A35: 반영 못 하는 요소 판정
    issues = psd_support(psd, mode, t_edits)
    edits = bool(t_edits or i_edits)
    render = 'layers'; diff = None
    if want == 'flat':
        render = 'flat'
        if edits: checks.append(('PSD 지원 요소', 'fail', '카탈로그에서 합성 그림만 쓰는 상품(render=flat)이라 편집을 반영할 수 없음'))
    elif issues:
        reasons = '; '.join('%s: %s' % (n, r) for n, r in issues[:6]) + (' 외 %d개' % (len(issues) - 6) if len(issues) > 6 else '')
        diff, how = psd_diff(psd, mode, cfg)
        tm['diff'] = round(time.time() - t_, 2)
        if diff is not None and diff <= cfg['psd_diff_max_pct']:
            checks.append(('PSD 지원 요소', 'warn', '반영 못 하는 요소 %d개(%s), %s — 레이어대로 그림' % (len(issues), reasons, how)))
        elif edits:
            checks.append(('PSD 지원 요소', 'fail', '반영 못 하는 요소 %d개(%s), %s' % (len(issues), reasons, how)))
        else:
            if diff is None: raise JobError('PSD에 반영 못 하는 요소가 있고 비교할 합성 그림도 없습니다(%s; %s)' % (reasons, how))
            render = 'flat'
            warns.append('반영 못 하는 PSD 요소(%s)가 있어 PSD에 저장된 합성 그림을 그대로 썼습니다(%s)' % (reasons, how))
    else:
        checks.append(('PSD 지원 요소', 'ok', '반영 못 하는 요소 없음'))
    tf = None
    if cfg['icc']:
        tf = ColorPrep(cfg, cfg['icc']).transform()
    align_override = (job.get('source') or {}).get('text_align') or {}     # D31: 운영자가 칸마다 정한 정렬(편집 칸 지정 도구)
    fboxes, fissues = {}, []          # A40: 바꾼 칸의 사각형(PDF 좌표, 아래 기준)과 칸별 문제
    rect_pt = lambda l: (l.left / ppi * 72, Hpt - (l.top + l.height) / ppi * 72, (l.left + l.width) / ppi * 72, Hpt - l.top / ppi * 72)
    draws, cur = [], None             # draws: ('img', (색, 알파, 'rgb'|'cmyk', icc, x, y)) | ('text', [html 조각])
    seen, names, img_ppi, exact = set(), [], [], {}
    fonts_used = []                   # A23: 바꾼 칸마다 쓴 글꼴

    def push():
        nonlocal cur
        if cur is None: return
        if cur[0] == 'band':
            c = cur[1].crop()
            if c is not None: draws.append(('img', (c[0], c[1], mode, None, c[2], c[3])))
        elif cur[1]:
            draws.append(('text', cur[1]))
        cur = None

    if render == 'flat':
        m = psd.topil()
        if m is None: raise JobError('PSD에 저장된 합성 그림이 없습니다')
        m = m.convert('CMYK' if mode == 'cmyk' else 'RGB')
        import numpy as np
        draws.append(('img', (np.asarray(m, dtype=np.uint8), None, mode, None, 0, 0))); del m
    else:
        for i, l in enumerate(psd.descendants()):
            if l.is_group() or not l.is_visible(): continue
            if l.kind == 'type' and not psd_text_pixels_ok(l, mode, t_edits):
                ex = ds_batch._psd_text_extra(l)
                text = (l.text or '').replace('\r', '\n')
                edited = l.name in t_edits
                if edited: text = t_edits[l.name]['text']; seen.add(('t', l.name)); fboxes[l.name] = [rect_pt(l)]
                if ex['caps']: text = text.upper()
                # A23: 대응표(편집기와 같은 표)로 글꼴·굵기를 정한다. 서버(fc-list)에 없는 글꼴이면 Chromium이 아무 글꼴로나
                # 바꾸지 않게 대응표의 대체 글꼴을 쓰고 경고(meta fonts_used에 이유)를 남긴다.
                m_ = map_font(ex['font'] or '')
                fam, why_ = m_['server']['family'], ('not_in_table' if m_['substituted'] else None)
                if not font_installed(fam):
                    why_ = 'not_installed'
                    if ex['font'] and not m_['substituted']:
                        warns.append('%s: 서버에 글꼴 %s가 설치되어 있지 않아 대체 글꼴로 그렸습니다' % (l.name, fam))
                    m_ = as_fallback(m_); fam = m_['server']['family']
                    if not font_installed(fam):
                        raise JobError('대체 글꼴(%s)이 서버에 설치되어 있지 않습니다: fonts-nanum 설치 필요' % fam)
                elif m_['substituted']:
                    m_ = as_fallback(m_)
                if ex['font'] and m_['substituted']:
                    warns.append('%s: 글꼴 %s -> %s 로 대체' % (l.name, ex['font'], fam))
                weight = m_['weight']
                if edited:
                    fonts_used.append(font_record(l.name, ex['font'], m_, fam, why_))
                    mg = missing_glyphs(text, fam, m_['bold'])
                    if mg is None:
                        warns.append('%s: 글꼴에 없는 글자 검사를 하지 못했습니다' % l.name)
                    else:
                        if mg[0]:
                            checks.append(('글꼴에 없는 글자', 'fail', '%s: %s' % (l.name, ' '.join('U+%04X' % ord(ch) for ch in mg[0][:8]))))
                            fissues.append({'name': l.name, 'reason': 'missing_glyph',
                                            'detail': '글꼴에 없는 글자 %s' % ' '.join('U+%04X' % ord(ch) for ch in mg[0][:8])})
                        if mg[1]: warns.append('%s: 글꼴 %s에 없는 글자 %d개는 다른 글꼴로 보입니다' % (l.name, fam, len(mg[1])))
                color = ex['fill'] or '#000'
                if mode == 'cmyk':        # CSS는 RGB뿐: 글자마다 고유한 임시 RGB 값을 주고 ColorPrep가 원래 CMYK로 바꾼다
                    ck = _psd_text_cmyk(l)
                    if ck is not None:
                        key = (1, 2, 3 + len(exact)); exact[key] = ck; color = '#%02x%02x%02x' % key
                    else:
                        warns.append('%s: CMYK 글자 색을 읽지 못해 RGB 값(%s)을 ICC로 바꿨습니다' % (l.name, color))
                op = (l.opacity / 255.0) if l.opacity is not None else 1
                size_in = (ex['size'] or l.height * 0.8) / ppi
                cx, cy = (l.left + l.width / 2.0) / ppi, (l.top + l.height / 2.0) / ppi
                rad = math.radians(ex['angle'])
                target_in = max(0.05, (l.width / ppi - abs(math.sin(rad)) * size_in) / max(0.5, math.cos(rad)))
                al = align_override.get(l.name) if edited else None
                tx_ = '-50%'
                if al in ('left', 'right') and abs(ex['angle']) < 0.05:     # 운영자가 정한 정렬: 원래 글자 상자의 왼쪽·오른쪽 끝을 고정점으로
                    cx, tx_ = (l.left / ppi, '0%') if al == 'left' else ((l.left + l.width) / ppi, '-100%')
                css = ['position:absolute', 'left:%.5fin' % cx, 'top:%.5fin' % cy,
                       'transform:translate(%s,-50%%) rotate(%.2fdeg)' % (tx_, ex['angle']), 'white-space:pre', 'line-height:1',
                       "font-family:'%s'" % fam, 'font-weight:%d' % weight, 'font-size:%.5fin' % size_in,
                       'color:%s' % color, 'letter-spacing:%.4fem' % (ex['spacing'] / 1000.0), 'opacity:%.2f' % op]
                if ex['stroke'] and ex['sw']:
                    css += ['-webkit-text-stroke:%.5fin %s' % (ex['sw'] * 2 / ppi, ex['stroke']), 'paint-order:stroke fill']
                if ex['glow'] and ex['glow_size']:
                    css.append('text-shadow:0 0 %.5fin %s' % (ex['glow_size'] * 1.5 / ppi, ex['glow']))
                names.append(l.name if edited else None)
                if cur is None or cur[0] != 'text':
                    push(); cur = ('text', [])
                cur[1].append('<div data-w="%.5f" data-n="%d" style="%s">%s</div>'
                              % (target_in, len(names) - 1, html.escape(';'.join(css)), html.escape(text)))
                continue
            if l.width <= 0 or l.height <= 0: continue
            if l.name in i_edits:
                px, al, md, icc, eff = member_image(i_edits[l.name]['file'], l.width, l.height, ppi, cfg, warns, l.name)
                fboxes[l.name] = [rect_pt(l)]
                seen.add(('i', l.name)); img_ppi.append((l.name, eff))
                push()
                draws.append(('img', (px, al, md, icc, (l.left, l.top, l.width, l.height), None)))
                continue
            r = _layer_pixels(l, mode)
            if r is None: continue
            if cur is None or cur[0] != 'band':
                push(); cur = ('band', Canvas(W, H, mode, not draws, strip))
            cur[1].over(*r)
            del r
        push()
    tm['compose'] = round(time.time() - t_, 2)
    for n in (t_edits if render != 'flat' else ()):
        if ('t', n) not in seen: raise JobError('편집 대상 글자 레이어를 찾을 수 없습니다: %s' % n)
    for n in (i_edits if render != 'flat' else ()):
        if ('i', n) not in seen: raise JobError('편집 대상 이미지 레이어를 찾을 수 없습니다: %s' % n)
    # ---- 글자: 글자 묶음마다 한 쪽(레이어 순서상 그림 사이에 끼면 묶음이 여러 개)
    groups = [d[1] for d in draws if d[0] == 'text']
    tpdf, blocked, fit_over = None, 0, []
    if groups:
        ph = th - 2.0 / 96       # Chromium이 쪽 높이를 화소 단위로 잘라 1화소 이하로 작게 낸다: 넘쳐서 빈 쪽이 생기지 않게
        doc = ('<!doctype html><meta charset=utf-8><style>@page{size:%.5fin %.5fin;margin:0}html,body{margin:0;padding:0;background:transparent}'
               '.p{position:relative;width:%.5fin;height:%.5fin;overflow:hidden;break-after:page}.p:last-child{break-after:auto}</style>%s'
               % (tw, th, tw, ph, ''.join('<div class=p>%s</div>' % ''.join(g) for g in groups)))
        hp = os.path.join(work, 'page.html')
        with open(hp, 'w', encoding='utf8') as f: f.write(doc)
        tpdf = os.path.join(work, 'texts.pdf')
        # 글꼴이 달라 원본 글자 폭보다 넓어지면 폭에 맞춰 줄인다(최소 text_min_scale_pct). 그래도 넘치면 보류(R1).
        r = chromium_pdf(hp, tpdf, tw, th, work, cfg, evaluate='() => (%s)(%f)' % (FIT_JS, cfg['text_min_scale_pct'] / 100.0))
        blocked = len(r['blocked'])
        for idx, pct in (r['eval'] or []):
            nm = names[int(idx)] if int(idx) < len(names) else None
            if nm is not None:
                checks.append(('글자 넘침', 'fail', '%s: 줄여도 원래 폭의 %d%%' % (nm, pct)))
                fissues.append({'name': nm, 'reason': 'overflow', 'detail': '줄여도 원래 폭의 %d%%' % pct})
        if len(PdfReader(tpdf).pages) != len(groups):
            raise JobError('글자 덧그림 쪽 수가 맞지 않습니다(%d != %d)' % (len(PdfReader(tpdf).pages), len(groups)))
        tm['chromium'] = round(time.time() - t_, 2)
    if t_edits:
        if not any(x[0] == '글자 넘침' for x in checks): checks.append(('글자 넘침', 'ok', '바꾼 글자 %d개' % len(t_edits)))
        if not any(x[0] == '글꼴에 없는 글자' for x in checks): checks.append(('글꼴에 없는 글자', 'ok', '없음'))
    # ---- 레이어 순서대로 겹치기: 그림은 바로 파일로 쓴 1쪽 PDF, 글자는 Chromium 쪽
    w = PdfWriter()
    base = w.add_blank_page(width=Wpt, height=Hpt)
    treader = PdfReader(tpdf) if tpdf else None
    k = 0
    for j, (kind, d) in enumerate(draws):
        if kind == 'img':
            px, al, md, icc, a4, a5 = d
            if isinstance(a4, tuple):                      # 회원 그림: 칸(레이어 사각형)에 맞춰 놓음
                x, y, sw, sh_ = a4
                rect = (x / ppi * 72, y / ppi * 72, sw / ppi * 72, sh_ / ppi * 72)
            else:
                x, y = a4, a5
                rect = (x / ppi * 72, y / ppi * 72, px.shape[1] / ppi * 72, px.shape[0] / ppi * 72)
            ftf = None
            if md == 'rgb' and cfg['icc']:
                ftf = ColorPrep(cfg, cfg['icc']).transform(icc) if icc else tf
            ip = image_pdf(os.path.join(work, 'img%d.pdf' % j), (Wpt, Hpt), rect, px, al, md, ftf, strip)
            draws[j] = (kind, None); del px, al, d
            base.merge_page(PdfReader(ip).pages[0])
        else:
            tp = treader.pages[k]; k += 1
            base.merge_translated_page(tp, 0, Hpt - float(tp.mediabox.height))
    out = os.path.join(work, 'composed.pdf')
    with open(out, 'wb') as f: w.write(f)
    tm['pdf'] = round(time.time() - t_, 2)
    return out, (0.0, 0.0, Wpt, Hpt), (tw * 25.4, th * 25.4), {
        'px': (W, H), 'ppi': ppi, 'blocked': blocked, 'fit': (1.0, 1.0), 'image_ppi': img_ppi, 'exact_colors': exact,
        'psd_mode': mode, 'psd_render': render, 'psd_issues': ['%s: %s' % x for x in issues], 'psd_diff_pct': None if diff is None else round(diff, 3),
        'timings': tm, 'field_boxes': fboxes, 'other_boxes': {}, 'field_issues': fissues, 'fonts_used': fonts_used}


# ------------------------------------------------------------ 색 준비 (A05 검정, A06 ICC)
class ColorPrep:
    """합성 PDF의 RGB를 CMYK로 바꾼다(이미 CMYK·회색인 값은 손대지 않음).
    - r=g=b<=black_rgb_max 인 RGB 글자·선(rg/RG, RGB 색공간의 sc/scn) -> DeviceGray 검정(Ghostscript가 K 단독으로 냄, D07)
    - 나머지 RGB 벡터 색과 RGB 그림(8비트, Flate/DCT/무압축, Indexed 포함) -> 설정 ICC로 변환(D02)
    - 처리하지 못한 RGB(음영, 인라인 그림, 16비트 등)는 Ghostscript 기본 변환으로 넘어가고 개수를 기록한다."""

    def __init__(self, cfg, icc, exact=None):
        self.cfg, self.icc = cfg, icc
        # exact: {(r, g, b) 0~255: [c, m, y, k] 0~1} — 이 RGB 값은 ICC 대신 정해진 CMYK로 바꾼다(CMYK PSD 글자 색, A33)
        self.exact = {tuple(int(v) for v in k): [float(x) for x in c] for k, c in (exact or {}).items()}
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

    def _exact(self, v):
        if not self.exact: return None
        try: key = tuple(round(min(1.0, max(0.0, float(x))) * 255) for x in v)
        except (TypeError, ValueError): return None
        return self.exact.get(key)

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
                ex = self._exact(operands)
                if ex is not None:
                    out.append((fl(ex), b'k' if fill else b'K')); self.stats['exact'] = self.stats.get('exact', 0) + 1; continue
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
                    ex = self._exact(operands)
                    if ex is not None:
                        out.append((fl(ex), op)); self.stats['exact'] = self.stats.get('exact', 0) + 1; continue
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
    ttf = fallback_font()[2]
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
           '-dDownsampleColorImages=false', '-dDownsampleGrayImages=false', '-dDownsampleMonoImages=false',
           '-dMaxInlineImageSize=0']
    cmd.append('-dNoOutputFonts' if outline else '-dEmbedAllFonts=true')
    if flatten_ppi: cmd.append('-r%d' % flatten_ppi)
    sh(cmd + ['-sOutputFile=' + dst, src], timeout=timeout)


def set_page_blend_cmyk(pdf):
    """투명도를 유지한 결과 PDF의 페이지 투명 그룹에 혼합 색공간 DeviceCMYK를 적는다(wave10).
    PDF 규약상 그룹에 /CS가 없으면 혼합 색공간은 그리는 장치의 것이어서, 화면 렌더러(RGB)는 RGB에서 겹침을 계산하고
    CMYK 장치(평탄화·출력)는 CMYK에서 계산한다. 원본 AI의 페이지 그룹(/CS /DeviceCMYK)은 Ghostscript pdfwrite가 지운다.
    안쪽 그룹(/CS 없음)은 페이지 그룹의 혼합 색공간을 물려받는다. 이미 /CS가 있으면 그대로 둔다.
    -> 기록용 문자열('DeviceCMYK(추가)' | '그대로: …')"""
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import BooleanObject, DictionaryObject, NameObject
    r = PdfReader(pdf)
    p = r.pages[0]
    g = p.get('/Group')
    g = g.get_object() if g is not None else None
    if g is not None and g.get('/CS') is not None:
        cs = g.get('/CS')
        return '그대로: %s' % (str(cs) if not isinstance(cs, list) else str(cs[0]))
    w = PdfWriter(clone_from=r)
    wp = w.pages[0]
    ng = DictionaryObject({NameObject('/Type'): NameObject('/Group'), NameObject('/S'): NameObject('/Transparency'),
                           NameObject('/I'): BooleanObject(False), NameObject('/K'): BooleanObject(False)})
    if g is not None:
        for k, v in g.items(): ng[NameObject(k)] = v
    ng[NameObject('/CS')] = NameObject('/DeviceCMYK')
    wp[NameObject('/Group')] = w._add_object(ng)
    w.pdf_header = r.pdf_header             # Ghostscript가 쓴 판 그대로
    tmp = pdf + '.tmp'
    with open(tmp, 'wb') as f: w.write(f)
    os.replace(tmp, pdf)
    return 'DeviceCMYK(추가)'


def _walk_images(pdf_writer_or_page):
    """페이지 자원(몇 겹의 Form 안까지)의 그림 XObject 목록 -> [(자원 사전, 이름, 그림 객체)]"""
    out, seen = [], set()

    def walk(res, depth):
        res = res.get_object() if hasattr(res, 'get_object') else res
        if not res or depth > 20: return
        xo = res.get('/XObject')
        xo = xo.get_object() if hasattr(xo, 'get_object') else xo
        for name, ref in (xo or {}).items():
            key = getattr(ref, 'idnum', None) or id(ref)
            if key in seen: continue
            seen.add(key)
            x = ref.get_object()
            if x.get('/Subtype') == '/Image': out.append((xo, name, x))
            elif x.get('/Subtype') == '/Form': walk(x.get('/Resources'), depth + 1)
    walk(pdf_writer_or_page.get('/Resources'), 0)
    return out


def hold_big_images(src, dst, min_px):
    """src의 큰 CMYK 그림(8비트, Flate, SMask·Decode 없음)을 서로 다른 크기의 작은 대역 그림으로 바꿔 dst에 쓴다.
    -> {'pdf': dst, 'items': [(대역 가로, 세로, 원래 그림 사전 값, 압축 데이터)]} 또는 None(바꿀 그림 없음)"""
    from pypdf import PdfWriter
    from pypdf.generic import NameObject, NumberObject
    w = PdfWriter(clone_from=src)
    items = []
    for res, name, x in _walk_images(w.pages[0]):
        try:
            filt = x.get('/Filter'); filt = [str(f) for f in (filt if isinstance(filt, list) else [filt] if filt else [])]
            if (str(x.get('/ColorSpace')) != '/DeviceCMYK' or int(x.get('/BitsPerComponent', 0)) != 8 or filt != ['/FlateDecode']
                    or '/SMask' in x or '/Mask' in x or '/Decode' in x or '/DecodeParms' in x or x.get('/ImageMask')):
                continue
            W_, H_ = int(x['/Width']), int(x['/Height'])
        except Exception:
            continue
        if W_ * H_ < min_px: continue
        pw, ph = 61 + len(items), 67                       # 그림마다 다른 크기: 변환 뒤 찾기 위함
        data = x._data
        items.append((pw, ph, W_, H_, data))
        x._data = zlib.compress(bytes([(len(items) * 37) % 256]) * (pw * ph * 4))
        x[NameObject('/Width')] = NumberObject(pw); x[NameObject('/Height')] = NumberObject(ph)
        x[NameObject('/Length')] = NumberObject(len(x._data))
    if not items: return None
    with open(dst, 'wb') as f: w.write(f)
    return {'pdf': dst, 'items': items}


def restore_big_images(pdf, held):
    """Ghostscript 결과에서 대역 그림을 찾아 원래 그림 데이터로 되돌린다. 하나라도 정확히 한 번 찾지 못하면 False(파일 그대로)"""
    from pypdf import PdfWriter
    from pypdf.generic import NameObject, NumberObject
    w = PdfWriter(clone_from=pdf)
    imgs = _walk_images(w.pages[0])
    plan = []
    for pw, ph, W_, H_, data in held['items']:
        hit = [x for _, _, x in imgs if int(x.get('/Width', 0)) == pw and int(x.get('/Height', 0)) == ph]
        if len(hit) != 1 or str(hit[0].get('/ColorSpace')) != '/DeviceCMYK' or '/SMask' in hit[0]: return False
        plan.append((hit[0], W_, H_, data))
    for x, W_, H_, data in plan:
        for k in ('/DecodeParms', '/Decode', '/Filter'):
            if k in x: del x[k]
        x._data = data
        x.update({NameObject('/Width'): NumberObject(W_), NameObject('/Height'): NumberObject(H_),
                  NameObject('/BitsPerComponent'): NumberObject(8), NameObject('/Filter'): NameObject('/FlateDecode'),
                  NameObject('/Length'): NumberObject(len(data))})
    tmp = pdf + '.tmp'
    with open(tmp, 'wb') as f: w.write(f)
    os.replace(tmp, pdf)
    return True


def pdf_date(dt):
    off = dt.utcoffset()
    if off is None:
        return 'D:' + dt.strftime('%Y%m%d%H%M%S')
    m = int(off.total_seconds() // 60)
    return "D:%s%s%02d'%02d'" % (dt.strftime('%Y%m%d%H%M%S'), '+' if m >= 0 else '-', abs(m) // 60, abs(m) % 60)


def finalize_pdf(pdf, trim_mm, bleed_mm, issue_id, created, boxes=None, intent=None, embed_icc=True):
    """재단/도련 박스와 출력 의도를 넣고 문서 정보를 새로 쓴다(D01, D18, A09).
    boxes: {'trim': (x0,y0,x1,y1), 'bleed': …} (없으면 페이지 가장자리에서 bleed_mm 안쪽이 재단선)
    intent: (이름, ICC 바이트) 또는 None. embed_icc=False면 프로파일은 넣지 않고 이름(등록 특성 이름)만 적는다(D29 6번, DS_ICC_EMBED).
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
        oi = DictionaryObject({NameObject('/Type'): NameObject('/OutputIntent'), NameObject('/S'): NameObject('/GTS_PDFX'),
                               NameObject('/OutputConditionIdentifier'): TextStringObject(name),
                               NameObject('/OutputCondition'): TextStringObject(name),
                               NameObject('/Info'): TextStringObject(name),
                               NameObject('/RegistryName'): TextStringObject('http://www.color.org')})
        if embed_icc:
            prof = DecodedStreamObject(); prof.set_data(data); prof[NameObject('/N')] = NumberObject(4)
            oi[NameObject('/DestOutputProfile')] = w._add_object(prof)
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
         'forms': 0, 'inline_rgb': 0, 'images': 0, 'image_widths': [], 'group_cs': []}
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

    def group_cs(g, where):
        """투명 그룹의 혼합 색공간(/CS) 기록(D26 X-4 수준 검사): DeviceCMYK·ICCBased(N=4)·지정 없음(상속)·그 밖"""
        try:
            cs = g.get('/CS')
            if cs is None: k = '지정 없음'
            else:
                cs = cs.get_object() if hasattr(cs, 'get_object') else cs
                if isinstance(cs, list) and cs and str(cs[0]) == '/ICCBased':
                    k = 'ICCBased(N=%s)' % cs[1].get_object().get('/N')
                else:
                    k = cs_name(cs)
        except Exception:
            k = '해석 불가'
        f['group_cs'].append((where, k))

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
                if g is not None and g.get_object().get('/S') == '/Transparency':
                    f['trans'].append('투명 그룹'); group_cs(g.get_object(), '묶음')
                scan(x.get_data(), True)
                walk(x.get('/Resources'), depth + 1)
    g = p.get('/Group')
    if g is not None and g.get_object().get('/S') == '/Transparency':
        f['trans'].append('페이지 투명 그룹'); group_cs(g.get_object(), '페이지')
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
# X-4 수준(D26)에서 문제없다고 보는 투명 그룹 혼합 색공간. '지정 없음'은 상위(페이지·출력 의도 CMYK)를 물려받음
GROUP_CS_OK = ('DeviceCMYK', 'CMYK', 'ICCBased(N=4)', '지정 없음')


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
        src_ = geom.get('psd_eff_src')
        add('유효 해상도', s, '유효 %.0fppi (기준 %d, 절반 미만이면 보류)%s' % (eff, need, (' — 교체 그림 "%s"' % src_) if src_ else ''))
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
    elif pdfx == 'x4':                      # D26: 투명도 유지(X-4 수준) — CMYK·회색만, PDF 1.6 이하, 출력 의도
        add('RGB·Lab·ICC 기반 색 없음', 'ok' if not bad and not fx['rgb_ops'] else 'fail',
            '색공간 %s' % (', '.join(sorted(fx['colorspaces'])) or '장치 CMYK/회색만') + (' / 문제: %s' % ', '.join(bad) if bad else ''))
        add('투명도', 'ok', (', '.join(sorted(set(fx['trans']))) or '없음') + ' (투명도 유지)')
        # 투명 그룹의 혼합 색공간: CMYK가 아니면(RGB 등) 겹침 계산 색이 달라질 수 있음 -> 경고(D26 이유 4번, wave5-R 남은 것)
        gbad = sorted({'%s:%s' % (wh, k) for wh, k in fx['group_cs'] if k not in GROUP_CS_OK})
        add('투명 그룹 색공간', 'warn' if gbad else 'ok',
            ('CMYK가 아닌 투명 그룹 %d개: %s' % (len(gbad), ', '.join(gbad[:6]))) if gbad else
            ('투명 그룹 %d개, 모두 CMYK 또는 지정 없음' % len(fx['group_cs']) if fx['group_cs'] else '투명 그룹 없음'))
        ver = fx['version']
        add('PDF 버전', 'ok' if ver in ('1.3', '1.4', '1.5', '1.6') else 'fail', '%s (X-4: 1.6 이하)' % ver)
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
            emb = geom.get('intent_embed', True)
            good = bool(ois) and ois[0]['id'] == want and (ois[0]['has_profile'] if emb else not ois[0]['has_profile'])
            add('출력 의도', 'ok' if good else 'fail', (ois[0]['id'] if ois else '없음') + ' (설정: %s%s)' % (
                want, '' if emb else ', 프로파일 미내장: 이름만(DS_ICC_EMBED=0)'))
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


# ------------------------------------------------------------ 투명도 규격 (A37, D26)
PDFX_SETTINGS = ('x1a', 'x4', 'auto', 'none')


def pdfx_plan(cfg, typ, out_mm, has_trans, override=None):
    """이 결과를 어떤 규격으로 만들지 정한다(D26 표). -> {'setting','mode','compat','flatten','why'}
    mode: x1a(투명도가 있으면 평탄화) / x4(투명도 유지, PDF 1.6) / none.
    x4·auto의 PDF 버전은 DS_PDF_COMPAT과 무관하게 여기서 정한다(1.3이면 Ghostscript가 x4도 평탄화해 버리는 설정 함정, D26 5번)."""
    setting = override or cfg['pdfx']
    if setting not in PDFX_SETTINGS:
        raise JobError('알 수 없는 PDF 규격 설정: %s' % setting)
    if setting == 'none':
        return {'setting': setting, 'mode': 'none', 'compat': cfg['pdf_compat'], 'flatten': False, 'why': '규격 검사 안 함'}
    large = max(out_mm) >= cfg['large_long_mm']
    if setting == 'x4':
        mode, why = 'x4', '설정 x4: 투명도 유지'
    elif setting == 'x1a':
        mode, why = 'x1a', '설정 x1a: 투명도 평탄화'
    elif not has_trans:
        mode, why = 'x1a', 'auto: 쓰이는 투명도 없음'
    elif typ == 'ai' and not large:
        mode, why = 'x4', 'auto: AI·출력 긴 변 %gmm 미만 — 투명도 유지' % cfg['large_long_mm']
    elif typ == 'ai':
        mode, why = 'x1a', 'auto: AI·실사 출력(긴 변 %gmm 이상) — 평탄화' % cfg['large_long_mm']
    else:
        mode, why = 'x1a', 'auto: PSD — 늘 평탄화'
    compat = '1.6' if mode == 'x4' else (cfg['pdf_compat'] if setting == 'x1a' else '1.3')
    return {'setting': setting, 'mode': mode, 'compat': compat, 'flatten': mode == 'x1a' and bool(has_trans), 'why': why}


def flatten_ppi_for(cfg, out_mm, page_pt):
    """평탄화 해상도: 소형(긴 변 flatten_small_mm 이하)은 flatten_ppi_small, 그 밖은 flatten_ppi. 긴 변 flatten_max_px 상한(D26 3번)."""
    small = cfg['flatten_small_mm'] and max(out_mm) <= cfg['flatten_small_mm']
    base = cfg['flatten_ppi_small'] if small else cfg['flatten_ppi']
    return int(max(72, min(base, cfg['flatten_max_px'] / (max(page_pt) / 72.0))))


# ------------------------------------------------------------ 인쇄 결과 미리보기 (A40, D30)
def box_to_page(box, trim, sc, o):
    """합성 PDF 좌표(아래 기준)의 사각형 -> 결과 페이지 좌표(pt, 아래 기준). layout_page와 같은 변환."""
    x0, y0, x1, y1 = box
    return (o + sc[0] * (x0 - trim[0]), o + sc[1] * (y0 - trim[1]), o + sc[0] * (x1 - trim[0]), o + sc[1] * (y1 - trim[1]))


def preview_png(pdf, png, cfg, icc, page_pt, timeout=300):
    """결과 PDF를 긴 변 preview_max_px 이하 PNG로. CMYK로 그린 뒤 설정 ICC -> sRGB로 바꿔(화면 교정) 워터마크를 넣는다.
    -> (가로 화소, 세로 화소, dpi)"""
    from PIL import Image, ImageCms, ImageDraw, ImageFont
    mx = int(cfg['preview_max_px'])
    dpi = mx / (max(page_pt) / 72.0)
    tif = png + '.tif'
    try:
        sh(['gs', '-q', '-dBATCH', '-dNOPAUSE', '-dSAFER', '-sDEVICE=tiff32nc', '-r%.4f' % dpi, '-dTextAlphaBits=4',
            '-dGraphicsAlphaBits=4', '-sOutputFile=' + tif, pdf], timeout)
        with Image.open(tif) as im:
            im.load()
            if icc:
                im = ImageCms.profileToProfile(im, icc, ImageCms.createProfile('sRGB'), outputMode='RGB',
                                               renderingIntent=ImageCms.Intent.RELATIVE_COLORIMETRIC)
            else:
                im = im.convert('RGB')
    finally:
        if os.path.exists(tif): os.remove(tif)
    if max(im.size) > mx: im.thumbnail((mx, mx))
    wm = cfg.get('preview_watermark')
    if wm:
        ov = Image.new('RGBA', im.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        fs = max(10, int(min(im.size) / 6))
        fb_ = fallback_font()
        ttf = fb_[1] or fb_[2]
        font = ImageFont.truetype(ttf, fs) if ttf else ImageFont.load_default()
        tw_ = d.textlength(wm, font=font) + fs * 2
        for yy in range(0, im.size[1] + fs, fs * 3):
            for xx in range(-int(tw_), im.size[0] + int(tw_), int(tw_)):
                d.text((xx + (yy // (fs * 3)) % 2 * tw_ / 2, yy), wm, font=font, fill=(255, 255, 255, 90), stroke_width=max(1, fs // 30),
                       stroke_fill=(0, 0, 0, 60))
        im = Image.alpha_composite(im.convert('RGBA'), ov).convert('RGB')
    im.save(png, format='PNG')
    return im.size[0], im.size[1], round(dpi, 3)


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
    ap.add_argument('--preview', action='store_true',
                    help='인쇄 결과 미리보기(A40): 같은 경로로 합성·변환하되 PDF는 남기지 않고 --out 폴더에 <번호>.preview.png와 '
                         '칸별 문제 좌표를 --result-json에 쓴다')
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
        # 무거운 모듈은 메모리 상한을 걸기 전에 불러 둔다: 상한 아래에서 numpy(OpenBLAS)가 처음 뜨면 오류 대신
        # 과정을 바로 끝내 버려 결과 파일도 남지 않았다(A34 시험에서 확인). 이렇게 하면 상한에 걸려도 MemoryError로 기록된다.
        os.environ.setdefault('OPENBLAS_NUM_THREADS', '1')
        try:
            import numpy, PIL.Image, pypdf, psd_tools  # noqa: F401
        except Exception:
            pass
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
            # A23: 글꼴 대응표(편집기와 같은 파일). 없거나 형식이 틀리면 렌더 전에 분명한 오류로 실패
            ft_ = font_table()
            with open(ft_['path'], 'rb') as f_: extra['font_table_sha256'] = hashlib.sha256(f_.read()).hexdigest()
            # ICC(D02)·출력 의도(D01): 설정이 없으면 조용히 넘어가지 않고 실패(시험용 allow_no_icc 예외)
            intent = None
            if cfg['icc']:
                name, data = icc_info(cfg['icc'])
                # D29: 해시 고정(DS_ICC_SHA256). 다르거나, 운영인데 고정이 없거나, 시험용 프로파일이면 렌더하지 않는다
                icc_sha, prob = ds_config.icc_pin_problem(cfg, cfg['icc'], data, name)
                if prob: raise JobError(prob)
                extra.update({'icc_sha256': icc_sha, 'icc_pinned': bool(cfg['icc_sha256']), 'icc_profile': name})
                intent = (cfg['icc_name'] or name, data)
            elif cfg['pdfx'] != 'none' and not cfg['allow_no_icc']:
                raise JobError('인쇄 설정에 ICC 프로파일(DS_ICC)이 없습니다: 출력 의도와 RGB 변환에 필요')
            typ = job['source']['type']
            pdfx_over = (job.get('source') or {}).get('pdfx')        # 카탈로그 상품별 덮어쓰기(D26 4번, 작업기가 넘김)
            if pdfx_over is not None and pdfx_over not in ('x1a', 'x4', 'auto'):
                raise JobError('알 수 없는 상품별 PDF 규격: %s' % str(pdfx_over)[:20])
            if typ == 'ai': composed, trim, trim_mm, info = render_ai(job, work, warns, checks, cfg)
            elif typ == 'psd': composed, trim, trim_mm, info = render_psd(job, work, warns, checks, cfg)
            else: raise JobError('지원하지 않는 원본 형식: %s' % typ)
            fu_ = info.get('fonts_used') or []
            extra.update({'fonts_used': fu_, 'font_substituted': any(x['substituted'] for x in fu_),
                          # 라이선스 미확인(license_checked=false) 글꼴로 그린 칸이 있으면 표시(D13-1, 회원 안내 문구에는 넣지 않음)
                          'font_license_unchecked': sorted({x['font_id'] for x in fu_ if not x['license_checked']})})
            # D39 6번 ②(A48): DS_FONT_LICENSE_STRICT(운영 1)이면 바꾼 칸을 미확인 글꼴로 그린 결과는 보류(운영자 확인)
            strict_ = ds_config.font_license_strict(cfg)
            extra['font_license_strict'] = strict_
            if fu_ and strict_:                 # 개발(0)은 meta의 font_license_unchecked 기록만(검사 항목을 늘리지 않음)
                bad_ = [x for x in fu_ if not x['license_checked']]
                if bad_:
                    checks.append(('글꼴 라이선스', 'fail',
                                   '라이선스 미확인 글꼴로 그린 칸: %s' % ', '.join('%s(%s)' % (x['name'], x['font_id']) for x in bad_[:6])))
                else:
                    checks.append(('글꼴 라이선스', 'ok', '바꾼 칸 %d개 모두 확인된 글꼴' % len(fu_)))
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
            st_ = info.setdefault('timings', {}); st_['source'] = round(time.time() - t0, 2)
            cstats = ColorPrep(cfg, cfg['icc'] if intent else None, info.get('exact_colors')).run(composed, prepped)
            st_['colors'] = round(time.time() - t0, 2)
            if cstats['rgb_left']:
                warns.append('ICC로 바꾸지 못한 RGB %d개는 Ghostscript 기본 변환을 썼습니다' % cstats['rgb_left'])
            laid = os.path.join(work, 'laid.pdf')
            mtext = '%s   재단 %.1f x %.1f mm' % (jid, out_mm[0], out_mm[1])
            # 여백은 0.1pt(=1/720인치, Ghostscript 윤곽선 좌표 격자)의 배수로 맞춘다: 재단선 포함본과 없는 본의
            # 재단·도련 영역 그림이 화소 단위로 같도록(5mm -> 14.2pt, 차이 0.01mm)
            slug_pt = round(slug_mm * MM * 10) / 10.0
            g = layout_page(prepped, laid, trim, (scale * info['fit'][0], scale * info['fit'][1]), bleed_mm * MM, slug_pt, fill,
                            marks={'text': mtext} if marks else None, cfg=cfg)
            # 규격(A37, D26): x1a는 투명도가 있으면 Ghostscript가 페이지를 평탄화(PDF 1.3), x4는 유지(1.6), auto는 표대로
            st_['layout'] = round(time.time() - t0, 2)
            flat = None
            lf = pdf_facts(laid)
            plan = pdfx_plan(cfg, typ, out_mm, bool(lf['trans']), pdfx_over)
            if plan['flatten']:
                flat = flatten_ppi_for(cfg, out_mm, g['page'])
                if a.preview: flat = min(flat, 300)          # 미리보기는 화면용: 평탄화 해상도만 낮춘다(나머지는 같은 경로)
            final = os.path.join(work, 'print.pdf')
            held = None
            if not flat and cfg['gs_image_bypass_px']:
                held = hold_big_images(laid, os.path.join(work, 'laid_small.pdf'), cfg['gs_image_bypass_px'])
            if held:
                # A34: 이미 최종 형식(CMYK 8비트 Flate)인 큰 그림은 Ghostscript에 넣지 않고(풀고 다시 압축하는 데 대부분의 시간),
                # 작은 대역 그림으로 바꿔 변환한 뒤 원래 그림 데이터를 되돌려 넣는다. 못 찾으면 원래 방식으로 다시 한다.
                to_cmyk(held['pdf'], final, None, cfg['outline_text'], plan['compat'], cfg['gs_timeout'], flatten_ppi=None)
                if not restore_big_images(final, held):
                    warns.append('큰 그림을 Ghostscript 밖에서 처리하지 못해 원래 방식으로 변환했습니다')
                    held = None
            if not held:
                to_cmyk(laid, final, None, cfg['outline_text'], plan['compat'], cfg['gs_timeout'], flatten_ppi=flat)
            ff = pdf_facts(final)
            if flat and any(wd >= 0.9 * g['page'][0] / 72.0 * flat for wd in ff['image_widths']):
                if not a.preview:
                    warns.append('투명도가 있어 페이지 전체를 %dppi 그림으로 평탄화했습니다(PDF/X-1a 조건, 글자·벡터도 그림이 됨)' % flat)
            else:
                flat = None             # 쓰이지 않는 투명도 자원만 있었던 경우: Ghostscript가 평탄화하지 않음
            transp = 'flattened' if flat else ('kept' if ff['trans'] else 'none')
            if transp == 'kept':
                # wave10: Ghostscript pdfwrite는 투명 그룹의 혼합 색공간(/CS)을 지우고 페이지 그룹도 쓰지 않는다 -> 화면(RGB) 렌더러가
                # RGB에서 겹침을 계산해 평탄화본(CMYK에서 계산)보다 어둡게 보인다. 출력이 CMYK이므로 페이지 그룹에 CMYK를 적는다.
                extra['blend_cs'] = set_page_blend_cmyk(final)
            extra.update({'pdfx_setting': plan['setting'], 'pdfx_mode': plan['mode'], 'pdfx_why': plan['why'],
                          'pdf_version': ff['version'], 'transparency': transp, 'vector_kept': not flat})
            large_out = max(out_mm) >= cfg['large_long_mm']
            if flat:                    # D26: 평탄화 그림의 해상도가 출력 크기 기준에 못 미치면 보류
                need = cfg['min_ppi_large'] if large_out else cfg['min_ppi']
                checks.append(('평탄화 해상도', 'ok' if flat >= need else 'fail', '%dppi (기준 %d%s)' % (flat, need, ', 실사 출력' if large_out else '')))
            st_['ghostscript'] = round(time.time() - t0, 2)
            if a.preview:
                # A40: 같은 경로(합성·색·배치·Ghostscript)로 만든 결과를 PNG로. 최종 PDF·검사·결과 폴더는 만들지 않는다
                os.makedirs(a.out, exist_ok=True)
                png = os.path.join(os.path.abspath(a.out), jid + '.preview.png')
                pw, ph, pdpi = preview_png(final, png, cfg, cfg['icc'] if intent else None, g['page'], cfg['gs_timeout'])
                o_ = slug_pt + bleed_mm * MM
                sc_ = (scale * info['fit'][0], scale * info['fit'][1])
                PWp, PHp = g['page']
                kx, ky = pw / PWp, ph / PHp
                px_ = lambda b: [round(b[0] * kx, 1), round((PHp - b[3]) * ky, 1), round(b[2] * kx, 1), round((PHp - b[1]) * ky, 1)]
                mm_ = lambda b: [round((b[0] - o_) / MM, 2), round((PHp - o_ - b[3]) / MM, 2), round((b[2] - o_) / MM, 2), round((PHp - o_ - b[1]) / MM, 2)]

                def union(bs):
                    bs = [box_to_page(b, trim, sc_, o_) for b in bs]
                    return (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs)) if bs else None
                fields = {}
                for n_, bs in (info.get('field_boxes') or {}).items():
                    u = union(bs)
                    if u: fields[n_] = {'box_px': px_(u), 'box_mm': mm_(u)}
                ov = []
                for it in info.get('field_issues') or []:
                    d_ = {'name': it['name'], 'reason': it['reason'], 'detail': it.get('detail')}
                    if it['name'] in fields: d_.update(fields[it['name']])
                    if it.get('other'):
                        d_['other'] = it['other']
                        u = union((info.get('other_boxes') or {}).get(it['other']) or [])
                        if u: d_.update({'other_box_px': px_(u), 'other_box_mm': mm_(u)})
                    if it.get('pct') is not None: d_['pct'] = it['pct']
                    ov.append(d_)
                T_ = g['trim']
                pv = {'kind': 'preview', 'preview_png': png, 'png_w': pw, 'png_h': ph, 'dpi': pdpi,
                      'page_mm': [round(v / MM, 2) for v in g['page']], 'out_trim_mm': [round(out_mm[0], 2), round(out_mm[1], 2)],
                      'trim_px': px_(T_), 'bleed_mm': bleed_mm, 'marks': bool(marks), 'fields': fields, 'overlaps': ov,
                      'checks': [{'item': k, 'result': s_, 'detail': m} for k, s_, m in checks],
                      'blocking': ['%s: %s' % (k, m) for k, s_, m in checks if s_ == 'fail'],
                      'pdfx_mode': plan['mode'], 'transparency': transp, 'timings': st_,
                      'fonts_used': extra.get('fonts_used'), 'font_substituted': extra.get('font_substituted'),
                      'font_license_unchecked': extra.get('font_license_unchecked')}
                status = 'preview'
                raise _PreviewDone()
            finalize_pdf(final, trim_mm, bleed_mm, jid, now, boxes=g, intent=intent, embed_icc=cfg['icc_embed'])
            st_['finalize'] = round(time.time() - t0, 2)
            size_b = os.path.getsize(final)
            if size_b > cfg['max_output_mb'] * (1 << 20):
                raise JobError('결과 PDF가 너무 큽니다(%.1fMB, 한도 %gMB)' % (size_b / 1048576.0, cfg['max_output_mb']))
            eff, eff_src, img_eff = None, None, {}
            if typ == 'psd':
                eff = min(info['px'][0] / (out_mm[0] / 25.4), info['px'][1] / (out_mm[1] / 25.4))
                # 교체한 회원 그림의 유효 해상도 = 칸에 들어간 그림 화소 / 출력 크기(A21). 가장 낮은 값을 검사에 쓴다.
                for nm_, p_ in info.get('image_ppi') or []:
                    v = p_ / scale; img_eff[nm_] = round(v, 1)
                    if v < eff: eff, eff_src = v, nm_
            geom = {'page_mm': (g['page'][0] / MM, g['page'][1] / MM), 'out_mm': out_mm, 'pdfx': plan['mode'],
                    'intent_name': intent[0] if intent else None, 'intent_embed': cfg['icc_embed'], 'psd_eff_ppi': eff, 'psd_eff_src': eff_src}
            pf = checks + preflight(final, trim_mm, bleed_mm, dict(rprof, bleed_mm=bleed_mm), geom)
            st_['preflight'] = round(time.time() - t0, 2)
            fails = [x for x in pf if x[1] == 'fail']
            status = 'ready' if not fails else 'hold'
            names = {x[0] for x in pf if x[1] != 'ok'}
            x1a_items = ('RGB·Lab·ICC 기반 색 없음', '투명도 없음', 'PDF 버전', '출력 의도', '재단/도련 박스', '글꼴 없음(윤곽선)')
            x4_items = ('RGB·Lab·ICC 기반 색 없음', 'PDF 버전', '출력 의도', '재단/도련 박스', '글꼴 없음(윤곽선)')
            pdfx = None
            if plan['mode'] == 'x1a':
                pdfx = 'x1a-조건충족(선언 없음)' if not names & set(x1a_items) else 'x1a-조건미충족'
            elif plan['mode'] == 'x4':
                pdfx = 'x4-조건충족(선언 없음)' if not names & set(x4_items) else 'x4-조건미충족'
            extra.update({'bleed_fill': fill, 'size': {'w_mm': round(out_mm[0], 2), 'h_mm': round(out_mm[1], 2), 'scale': round(scale, 6)},
                     'out_trim_mm': [round(out_mm[0], 2), round(out_mm[1], 2)], 'page_mm': [round(v / MM, 2) for v in g['page']],
                     'pdfx': pdfx, 'output_intent': intent[0] if intent else None,
                     'icc_embedded': bool(intent) and bool(cfg['icc_embed']), 'flattened_ppi': flat, 'colors': cstats,
                     'outside_mm': info.get('outside_mm'), 'psd_eff_ppi': round(eff, 1) if eff else None})
            if typ == 'psd':
                extra.update({'isolation_blocked': info['blocked'], 'image_eff_ppi': img_eff, 'psd_mode': info.get('psd_mode'),
                              'psd_render': info.get('psd_render'), 'psd_issues': info.get('psd_issues'),
                              'psd_diff_pct': info.get('psd_diff_pct')})
            extra['timings'] = st_
            if typ == 'ai':
                extra.update({'text_boxes': info.get('text_boxes')})
        except _PreviewDone:
            final = None
        except RetryableError as e:
            err, retry, final = '%s: %s' % (type(e).__name__, e), True, None
        except MemoryError as e:
            err, retry, final = 'MemoryError: 메모리 부족(렌더 메모리 상한 %sMB에 걸림)%s' % (
                (cfg or {}).get('render_max_mem_mb'), (': %s' % str(e)[:200]) if str(e) else ''), True, None
        except Exception as e:
            err = '%s: %s' % (type(e).__name__, e)
            final = None
        finally:
            signal.alarm(0)
        if a.preview:
            # 미리보기는 발급이 아니다: 결과 폴더·meta.json·PDF를 만들지 않고 결과 JSON만(발급 한도·보관과 무관)
            secs = round(time.time() - t0, 2)
            r_ = dict(pv) if (not err and status == 'preview') else {'kind': 'preview', 'preview_png': None, 'overlaps': [], 'checks': []}
            r_.update({'job_id': jid, 'status': 'preview' if not err else 'fail', 'folder': None, 'pdf': None, 'meta': None,
                       'error': err, 'retryable': retry, 'warnings': warns, 'seconds': secs, 'render_version': ds_config.RENDER_VERSION})
            write_result(res_path, r_)
            print('미리보기 %s: %s (%.1f초) -> %s' % (jid, r_['status'], secs, r_.get('preview_png')))
            for it in r_.get('overlaps') or []: print('  [칸] %s %s: %s' % (it['name'], it['reason'], it.get('detail')))
            if err: print('  [오류]', err)
            sys.exit(0 if r_['status'] == 'preview' else 2)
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
