#!/usr/bin/env python3
"""디스(DS) 편집 명세 검증 (PLAN A12, 2.1). 웹 대기열과 로컬 작업기, 렌더가 같은 규칙을 씁니다.

검증은 세 번 합니다(앞 단계가 뚫려도 뒤에서 막도록).
  1) 웹 대기열 접수:      validate(spec, catalog_public)          -> 정규화된 명세 또는 SpecError(400)
  2) 로컬 작업기 수신:    validate(spec, catalog)                 -> 실패하면 렌더하지 않고 실패 보고
                          to_render_job(norm, catalog, job_id, assets=...)  -> render_job.py 작업 명세
  3) render_job.py 시작:  check_render_job(job)                   -> 경로·글자·그림 파일 재확인

회원 입력에는 파일 경로가 없습니다. 그림은 asset_id(번호)로만 받고, 번호 -> 로컬 경로 변환은
작업기 안에서 resolve_asset()으로만 하며, 변환된 경로가 작업용 임시 폴더 밖이면 거부합니다.

  python3 -I tools/ds_spec.py 명세.json 카탈로그.json     # 명세 하나를 검사해 정규화 결과를 출력
"""
import datetime, hashlib, json, math, os, re, secrets, shutil, stat, sys, unicodedata

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ds_config

SPEC_VERSION = 1

# 형식(가정): 번호는 서버가 만든 무작위 영숫자. A20/A22에서 실제 발급 형식이 정해지면 맞춘다.
PRODUCT_ID_RE = re.compile(r'[0-9A-Za-z][0-9A-Za-z_.-]{0,39}')
ASSET_ID_RE = re.compile(r'A[0-9A-Za-z]{8,40}')
DESIGN_ID_RE = re.compile(r'D[0-9A-Za-z]{8,40}')
TERMS_RE = re.compile(r'[0-9A-Za-z._-]{1,20}')
# 발급번호(2.4): DS-YYYYMMDD-무작위 6바이트 16진 대문자. 재발급은 -R1, -R2 …(표시용)
ISSUE_ID_RE = re.compile(r'DS-\d{8}-[0-9A-F]{12}(-R\d{1,3})?')
LEGACY_JOB_ID_RE = re.compile(r'J\d{8}-[0-9A-Za-z]{1,12}')
# 결과 폴더 이름으로 쓰이므로 경로 문자를 막는다(옛 번호·시험 번호 포함)
SAFE_JOB_ID_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}')

TOP_KEYS = {'spec_version', 'product_id', 'design_id', 'size', 'edits', 'print', 'terms_version'}
EDIT_KEYS = {'texts', 'images'}
TEXT_KEYS = {'name', 'text'}
IMAGE_KEYS = {'name', 'asset_id'}
PRINT_KEYS = {'bleed_mm', 'marks'}
SIZE_KEYS = {'w_mm'}
# 글자 방향을 뒤집어 보이는 문자 등(표시 속임)
_BIDI = set('‪‫‬‭‮⁦⁧⁨⁩‎‏')

PNG_MAGIC = b'\x89PNG\r\n\x1a\n'
JPEG_MAGIC = b'\xff\xd8\xff'


class SpecError(ValueError):
    """회원에게 그대로 보여 줄 수 있는 한국어 오류(경로·내부 정보를 담지 않음)"""


# ------------------------------------------------------------ 공통 도우미
def new_issue_id(now=None):
    now = now or datetime.datetime.now()
    return 'DS-%s-%s' % (now.strftime('%Y%m%d'), secrets.token_hex(6).upper())


def is_issue_id(s):
    return isinstance(s, str) and bool(ISSUE_ID_RE.fullmatch(s))


def is_known_job_id(s):
    """새 발급번호 또는 옛 J… 번호(조회·다운로드 호환용)"""
    return isinstance(s, str) and bool(ISSUE_ID_RE.fullmatch(s) or LEGACY_JOB_ID_RE.fullmatch(s))


def parse_json(raw):
    """NaN/Infinity와 중복 키를 거부하는 JSON 읽기 (파이썬 json은 기본으로 NaN을 받아 준다)"""
    def bad_const(c):
        raise SpecError('숫자 형식 오류: %s' % c)

    def no_dup(pairs):
        d = {}
        for k, v in pairs:
            if k in d: raise SpecError('같은 키가 두 번 있습니다: %s' % k[:40])
            d[k] = v
        return d
    if isinstance(raw, bytes):
        try: raw = raw.decode('utf-8')
        except UnicodeDecodeError: raise SpecError('UTF-8 형식이 아닙니다')
    try:
        return json.loads(raw, parse_constant=bad_const, object_pairs_hook=no_dup)
    except SpecError:
        raise
    except ValueError:
        raise SpecError('JSON 형식 오류')


def _num(v, what, lo=None, hi=None):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise SpecError('%s는 숫자여야 합니다' % what)
    v = float(v)
    if not math.isfinite(v):
        raise SpecError('%s 숫자 형식 오류' % what)
    if (lo is not None and v < lo) or (hi is not None and v > hi):
        raise SpecError('%s 범위 밖입니다 (%g~%g)' % (what, lo, hi))
    return v


def _keys(d, allowed, what):
    if not isinstance(d, dict):
        raise SpecError('%s 형식 오류' % what)
    extra = [k for k in d if k not in allowed]
    if extra:
        raise SpecError('%s에 허용되지 않는 항목: %s' % (what, ', '.join(str(k)[:30] for k in extra[:3])))


def _bad_char(s, allow_newline):
    for ch in s:
        if ch == '\n' and allow_newline: continue
        if ch in _BIDI: return True
        if unicodedata.category(ch) in ('Cc', 'Cs'): return True
    return False


def clean_name(n, cfg):
    if not isinstance(n, str) or not n or len(n) > cfg['spec_max_name_len'] or _bad_char(n, False):
        raise SpecError('편집 대상 이름 형식 오류')
    return n


def clean_text(t, cfg):
    if not isinstance(t, str):
        raise SpecError('글자는 문자열이어야 합니다')
    t = unicodedata.normalize('NFC', t.replace('\r\n', '\n').replace('\r', '\n'))
    if len(t) > cfg['spec_max_text_len']:
        raise SpecError('글자는 %d자 이하여야 합니다' % cfg['spec_max_text_len'])
    if _bad_char(t, True):
        raise SpecError('글자에 허용되지 않는 제어 문자가 있습니다 (줄바꿈만 허용)')
    return t


def print_options(pr, cfg, strict=True, default_bleed=0.0):
    """회원이 정할 수 있는 인쇄 옵션(bleed_mm, marks)만 꺼낸다.
    strict=True(접수): 다른 키가 있으면 거부. strict=False(렌더): 다른 키는 무시하고 그 목록을 돌려준다."""
    if pr is None: pr = {}
    if not isinstance(pr, dict):
        raise SpecError('인쇄 옵션 형식 오류')
    ignored = sorted(str(k) for k in pr if k not in PRINT_KEYS)
    if strict and ignored:
        raise SpecError('인쇄 옵션에 허용되지 않는 항목: %s' % ', '.join(k[:30] for k in ignored[:3]))
    bleed = _num(pr['bleed_mm'], '도련(bleed_mm)', 0, cfg['bleed_max_mm']) if 'bleed_mm' in pr else float(default_bleed)
    marks = pr.get('marks', False)
    if not isinstance(marks, bool):
        raise SpecError('재단선(marks)은 참/거짓이어야 합니다')
    if bleed == int(bleed): bleed = int(bleed)
    return {'bleed_mm': bleed, 'marks': marks}, ignored


# ------------------------------------------------------------ 카탈로그
def catalog_entry(catalog, product_id):
    """옛 형식 {"P1": {"type","path"}}과 2.2 형식 {"P1": {"primary","sources",…}}을 모두 읽는다."""
    if not isinstance(product_id, str) or not PRODUCT_ID_RE.fullmatch(product_id):
        raise SpecError('상품 번호 형식 오류')
    if not isinstance(catalog, dict) or product_id not in catalog or not isinstance(catalog[product_id], dict):
        raise SpecError('카탈로그에 없는 상품입니다')
    return catalog[product_id]


def entry_source(entry):
    """카탈로그 항목 -> render_job의 source {"type","path"} (로컬 작업기 전용)"""
    if 'sources' in entry:
        typ = entry.get('primary')
        src = (entry.get('sources') or {}).get(typ) or {}
        path = src.get('path')
    else:
        typ, path = entry.get('type'), entry.get('path')
    if typ not in ('ai', 'psd') or not isinstance(path, str) or not path:
        raise SpecError('카탈로그 항목에 원본 정보가 없습니다')
    return {'type': typ, 'path': path}


# ------------------------------------------------------------ 1)·2) 회원 명세 검증
def validate(spec, catalog, cfg=None):
    """회원 편집 명세(2.1) + 카탈로그 -> 정규화된 명세. 틀리면 SpecError."""
    cfg = cfg or ds_config.load()
    _keys(spec, TOP_KEYS, '명세')
    sv = spec.get('spec_version', SPEC_VERSION)
    if isinstance(sv, bool) or sv != SPEC_VERSION:
        raise SpecError('지원하지 않는 명세 판입니다')
    pid = spec.get('product_id')
    entry = catalog_entry(catalog, pid)
    out = {'spec_version': SPEC_VERSION, 'product_id': pid}

    if 'design_id' in spec:
        if not isinstance(spec['design_id'], str) or not DESIGN_ID_RE.fullmatch(spec['design_id']):
            raise SpecError('디자인 번호 형식 오류')
        out['design_id'] = spec['design_id']
    if 'terms_version' in spec:
        if not isinstance(spec['terms_version'], str) or not TERMS_RE.fullmatch(spec['terms_version']):
            raise SpecError('약관 판 형식 오류')
        out['terms_version'] = spec['terms_version']

    # 크기(D12): 가로 mm만 받고 세로는 비율로
    if spec.get('size') is not None:
        sz = spec['size']
        _keys(sz, SIZE_KEYS, '크기')
        if 'w_mm' not in sz: raise SpecError('크기에 w_mm가 없습니다')
        w = _num(sz['w_mm'], '가로(w_mm)', 0)
        if w <= 0: raise SpecError('가로(w_mm) 범위 밖입니다')
        trim = entry.get('trim_mm')
        if isinstance(trim, (list, tuple)) and len(trim) == 2 and all(isinstance(x, (int, float)) and x > 0 for x in trim):
            tw, th = float(trim[0]), float(trim[1])
            lo, hi = tw * cfg['size_min_pct'] / 100.0, tw * cfg['size_max_pct'] / 100.0
            if not (lo - 1e-6 <= w <= hi + 1e-6):
                raise SpecError('가로(w_mm) 범위 밖입니다 (%.0f~%.0fmm)' % (lo, hi))
            long_side = max(w, w * th / tw)
        else:
            long_side = w
        out['size'] = {'w_mm': round(w, 3)}       # 긴 변 한도(D27)는 도련·여백을 안 뒤 아래에서

    ed = spec.get('edits', {})
    _keys(ed, EDIT_KEYS, '편집 내용')
    editable = entry.get('editable') if isinstance(entry.get('editable'), dict) else None
    texts = ed.get('texts', [])
    if not isinstance(texts, list): raise SpecError('글자 편집 형식 오류')
    if len(texts) > cfg['spec_max_texts']:
        raise SpecError('글자 편집은 %d개까지입니다' % cfg['spec_max_texts'])
    nt, seen = [], set()
    allowed_t = set(editable.get('texts') or []) if editable is not None else None
    for t in texts:
        _keys(t, TEXT_KEYS, '글자 편집')
        if 'name' not in t or 'text' not in t: raise SpecError('글자 편집에 name, text가 필요합니다')
        n = clean_name(t['name'], cfg)
        if allowed_t is not None and n not in allowed_t:
            raise SpecError('편집할 수 없는 글자입니다: %s' % n[:40])
        if n in seen: raise SpecError('같은 글자를 두 번 편집했습니다: %s' % n[:40])
        seen.add(n)
        tx = clean_text(t['text'], cfg)
        mc = field_max_chars(entry, n)
        if mc is not None and len(tx.replace('\n', '')) > mc:
            raise SpecError('"%s" 칸은 %d자까지입니다' % (n[:40], mc))
        nt.append({'name': n, 'text': tx})

    images = ed.get('images', [])
    if not isinstance(images, list): raise SpecError('그림 편집 형식 오류')
    if len(images) > cfg['spec_max_images']:
        raise SpecError('그림 편집은 %d개까지입니다' % cfg['spec_max_images'])
    # 그림 칸은 카탈로그에 명시된 이름만 허용(옛 형식 카탈로그는 그림 편집 불가)
    allowed_i = set((editable or {}).get('images') or [])
    ni, seen = [], set()
    for im in images:
        _keys(im, IMAGE_KEYS, '그림 편집')
        if 'name' not in im or 'asset_id' not in im: raise SpecError('그림 편집에 name, asset_id가 필요합니다')
        n = clean_name(im['name'], cfg)
        if n not in allowed_i:
            raise SpecError('편집할 수 없는 그림입니다: %s' % n[:40])
        if n in seen: raise SpecError('같은 그림 칸을 두 번 편집했습니다: %s' % n[:40])
        seen.add(n)
        a = im['asset_id']
        if not isinstance(a, str) or not ASSET_ID_RE.fullmatch(a):
            raise SpecError('그림 번호 형식 오류')
        ni.append({'name': n, 'asset_id': a})
    out['edits'] = {'texts': nt, 'images': ni}

    db = entry.get('bleed_default_mm', 0)
    if isinstance(db, bool) or not isinstance(db, (int, float)) or not (0 <= db <= cfg['bleed_max_mm']): db = 0
    out['print'], _ = print_options(spec.get('print', {}), cfg, strict=True, default_bleed=db)
    # D27: 한 페이지 한도(page_max_mm, 도련·재단선 여백 포함)를 접수 검증에서 바로 본다(렌더에서야 실패해 발급 건수를 헛되이 쓰지 않게).
    # 원본 크기를 모르면(옛 카탈로그) 가로만으로 본다.
    extra = page_extra_mm(out['print'], cfg)
    if out.get('size'):
        if long_side + extra > cfg['page_max_mm'] + 1e-6:
            raise SpecError(PAGE_LIMIT_MSG % cfg['page_max_mm'])
        if long_side > cfg['size_max_long_mm'] + 1e-6:
            raise SpecError('긴 변이 %.0fmm를 넘습니다' % cfg['size_max_long_mm'])
    else:
        trim = entry.get('trim_mm')
        if isinstance(trim, (list, tuple)) and len(trim) == 2 and all(isinstance(x, (int, float)) and x > 0 for x in trim) \
                and max(trim) + extra > cfg['page_max_mm'] + 1e-6:
            raise SpecError(PAGE_LIMIT_MSG % cfg['page_max_mm'])
    return out


PAGE_LIMIT_MSG = ('PDF 한 페이지로 만들 수 있는 크기는 긴 변 %.0fmm까지입니다(도련·재단선 여백 포함). '
                  '더 크게 출력하려면 같은 비율의 작은 크기로 발급받아 인쇄소에 확대 출력을 요청하세요.')


def page_extra_mm(pr, cfg):
    """페이지에 더해지는 도련·재단선 여백(양쪽 합) mm"""
    pr = pr or {}
    return 2 * float(pr.get('bleed_mm', 0)) + (2 * cfg['marks_slug_mm'] if pr.get('marks') else 0)


def field_max_chars(entry, name):
    """카탈로그의 칸별 글자 수 한도(편집 칸 지정 도구 D31: text_fields.<이름>.max_chars). 없으면 None(전체 한도만)"""
    tf = entry.get('text_fields') if isinstance(entry, dict) else None
    f = tf.get(name) if isinstance(tf, dict) else None
    mc = f.get('max_chars') if isinstance(f, dict) else None
    return mc if isinstance(mc, int) and not isinstance(mc, bool) and mc > 0 else None


SPEC_HASH_KEYS = ('spec_version', 'product_id', 'size', 'edits', 'print')


def spec_hash(norm):
    """정규화된 명세(validate 결과)의 SHA-256. 결과 그림에 영향을 주는 항목만(디자인 번호·약관 판 제외).
    미리보기와 발급이 같은 편집 내용인지 대기열·작업기가 같은 방법으로 비교한다(D30)."""
    d = {k: norm[k] for k in SPEC_HASH_KEYS if k in norm}
    return hashlib.sha256(json.dumps(d, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf8')).hexdigest()


# ------------------------------------------------------------ 2) 작업기: 그림 번호 -> 경로, 렌더 명세
def resolve_asset(asset_id, asset_dir, work_dir, cfg=None):
    """asset_dir/<asset_id>.png|.jpg 를 work_dir/assets/ 로 복사하고 그 경로를 돌려준다.
    번호 형식, 심볼릭 링크, 폴더 밖 경로, 파일 머리 바이트를 모두 확인한다."""
    cfg = cfg or ds_config.load()
    if not isinstance(asset_id, str) or not ASSET_ID_RE.fullmatch(asset_id):
        raise SpecError('그림 번호 형식 오류')
    base = os.path.realpath(asset_dir)
    src = None
    for ext in ('.png', '.jpg'):
        p = os.path.join(base, asset_id + ext)
        if os.path.lexists(p): src = p; break
    if not src:
        raise SpecError('그림을 찾을 수 없습니다: %s' % asset_id)
    st = os.lstat(src)
    if not stat.S_ISREG(st.st_mode) or os.path.dirname(os.path.realpath(src)) != base:
        raise SpecError('그림 파일이 올바르지 않습니다: %s' % asset_id)
    wd = os.path.realpath(work_dir)
    dst_dir = os.path.join(wd, 'assets')
    os.makedirs(dst_dir, exist_ok=True)
    dst = os.path.realpath(os.path.join(dst_dir, os.path.basename(src)))
    if os.path.commonpath([dst, wd]) != wd:
        raise SpecError('그림 경로가 작업 폴더 밖입니다')
    shutil.copyfile(src, dst)
    check_image_file(dst, cfg, inside=wd)
    return dst


def to_render_job(norm, catalog, job_id, assets=None):
    """정규화된 명세 -> render_job.py 작업 명세. assets: asset_id -> 로컬 경로 함수(작업기 안에서만)."""
    entry = catalog_entry(catalog, norm['product_id'])
    imgs = []
    for im in norm['edits']['images']:
        if assets is None: raise SpecError('그림 편집을 처리할 수 없습니다(그림 저장소 없음)')
        imgs.append({'name': im['name'], 'file': assets(im['asset_id'])})
    job = {'job_id': job_id, 'source': entry_source(entry),
           'edits': {'texts': [dict(t) for t in norm['edits']['texts']], 'images': imgs},
           'print': dict(norm['print'])}
    if 'size' in norm: job['size'] = dict(norm['size'])
    return job


# ------------------------------------------------------------ 3) render_job 재확인
def check_image_file(path, cfg=None, inside=None):
    """회원 그림 파일 확인: 일반 파일, 크기, 머리 바이트(PNG/JPEG), 화소 수. -> (형식, 가로, 세로)"""
    cfg = cfg or ds_config.load()
    if not isinstance(path, str) or not path:
        raise SpecError('그림 파일 경로 형식 오류')
    try:
        st = os.lstat(path)
    except OSError:
        raise SpecError('그림 파일이 없습니다')
    if not stat.S_ISREG(st.st_mode):
        raise SpecError('그림 파일이 일반 파일이 아닙니다')
    if inside is not None:
        rp, base = os.path.realpath(path), os.path.realpath(inside)
        if os.path.commonpath([rp, base]) != base:
            raise SpecError('그림 경로가 작업 폴더 밖입니다')
    if st.st_size > cfg['image_max_bytes']:
        raise SpecError('그림 파일이 너무 큽니다')
    with open(path, 'rb') as f:
        head = f.read(8)
    if head.startswith(PNG_MAGIC): fmt = 'PNG'
    elif head.startswith(JPEG_MAGIC): fmt = 'JPEG'
    else: raise SpecError('그림은 PNG, JPEG만 받습니다')
    from PIL import Image
    try:
        with open_image_safely(path, cfg) as im:
            if im.format != fmt: raise SpecError('그림 형식이 머리 바이트와 다릅니다')
            w, h = im.size
    except SpecError:
        raise
    except Exception:
        raise SpecError('그림 파일을 열 수 없습니다')
    return fmt, w, h


def open_image_safely(path, cfg=None):
    """회원 그림을 Pillow로 연다(머리만 읽음). 화소 수·긴 변이 한도를 넘으면 화소를 풀기 전에 SpecError.
    Pillow의 화소 폭탄 "경고"(한도의 1~2배)도 오류로 바꾼다(전에는 경고만 찍히고 지나감). 호출한 쪽이 닫는다."""
    import warnings
    from PIL import Image
    cfg = cfg or ds_config.load()
    old_max = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = cfg['image_max_pixels']
    with warnings.catch_warnings():
        warnings.simplefilter('error', Image.DecompressionBombWarning)
        try:
            im = Image.open(path)
        except (Image.DecompressionBombError, Image.DecompressionBombWarning):
            raise SpecError('그림 화소 수가 너무 많습니다')       # 머리만 읽고 거부(화소를 풀기 전)
        finally:
            Image.MAX_IMAGE_PIXELS = old_max        # 과정 전체의 Pillow 한도를 바꿔 두지 않는다(같은 과정의 다른 그림 처리·시험 순서에 영향)
    w, h = im.size
    if w * h > cfg['image_max_pixels']:
        im.close(); raise SpecError('그림 화소 수가 너무 많습니다')
    if max(w, h) > cfg['image_max_side']:
        im.close(); raise SpecError('그림 긴 변이 너무 깁니다(%d화소, 한도 %d)' % (max(w, h), cfg['image_max_side']))
    if getattr(im, 'n_frames', 1) > 1:
        im.close(); raise SpecError('여러 장이 든 그림(APNG·MPO 등)은 받지 않습니다')
    return im


def text_edit_block(l, cfg):
    """AI 글자 레이어를 편집하면 원래 모양을 지킬 수 없는 사유 목록(D31). 변환기의 사실(edit_block, color_kind, angle, skew)과 설정으로 정한다.
    make_catalog(편집 가능 목록에서 뺌)와 render_ai(편집이 오면 hold)가 같이 쓴다."""
    why = list(l.get('edit_block') or [])
    if cfg.get('ai_rgb_text', 'exclude') == 'exclude' and l.get('color_kind') == 'rgb':
        why.append('RGB 글자색(DS_AI_RGB_TEXT=convert면 ICC로 변환)')
    if cfg.get('ai_rotated_text', 'exclude') == 'exclude' and (abs(float(l.get('angle') or 0)) > 0.05 or l.get('skew')):
        why.append('회전·기울임 글자(DS_AI_ROTATED_TEXT=allow면 그대로 그림)')
    return why


def check_render_job(job, cfg=None):
    """render_job.py가 받은 작업 명세를 렌더 전에 다시 확인한다. 정규화된 edits를 돌려준다."""
    cfg = cfg or ds_config.load()
    if not isinstance(job, dict): raise SpecError('작업 명세 형식 오류')
    jid = job.get('job_id')
    if jid is not None and (not isinstance(jid, str) or not SAFE_JOB_ID_RE.fullmatch(jid)):
        raise SpecError('작업 번호 형식 오류')
    src = job.get('source')
    if not isinstance(src, dict) or src.get('type') not in ('ai', 'psd') or not isinstance(src.get('path'), str):
        raise SpecError('원본 정보 형식 오류')
    ed = job.get('edits', {}) or {}
    _keys(ed, EDIT_KEYS, '편집 내용')
    texts, images = ed.get('texts', []) or [], ed.get('images', []) or []
    if not isinstance(texts, list) or len(texts) > cfg['spec_max_texts']: raise SpecError('글자 편집 형식 오류')
    if not isinstance(images, list) or len(images) > cfg['spec_max_images']: raise SpecError('그림 편집 형식 오류')
    nt = []
    for t in texts:
        _keys(t, TEXT_KEYS | {'fit'}, '글자 편집')
        e = {'name': clean_name(t.get('name'), cfg), 'text': clean_text(t.get('text'), cfg)}
        if 'fit' in t:
            if not isinstance(t['fit'], bool): raise SpecError('fit은 참/거짓이어야 합니다')
            e['fit'] = t['fit']
        nt.append(e)
    ni = []
    for im in images:
        _keys(im, {'name', 'file'}, '그림 편집')
        check_image_file(im.get('file'), cfg)
        ni.append({'name': clean_name(im.get('name'), cfg), 'file': im['file']})
    if job.get('size') is not None:
        _keys(job['size'], SIZE_KEYS, '크기')
        if 'w_mm' not in job['size']: raise SpecError('크기에 w_mm가 없습니다')
        if _num(job['size']['w_mm'], '가로(w_mm)', 0) <= 0: raise SpecError('가로(w_mm) 범위 밖입니다')
    return {'texts': nt, 'images': ni}


def size_scale(w_mm, trim_mm, cfg, extra_mm=0.0):
    """크기 선택(D12) -> 배율. 원본 재단 크기 기준 10%~2000%, 긴 변 한도, PDF 페이지 한도를 확인한다.
    extra_mm: 페이지에 더해지는 도련·여백(양쪽 합). 렌더에서 재확인용(접수는 validate + check_page_limit)."""
    tw, th = float(trim_mm[0]), float(trim_mm[1])
    if tw <= 0 or th <= 0: raise SpecError('원본 크기를 알 수 없습니다')
    w = _num(w_mm, '가로(w_mm)', 0)
    lo, hi = tw * cfg['size_min_pct'] / 100.0, tw * cfg['size_max_pct'] / 100.0
    if not (lo - 1e-6 <= w <= hi + 1e-6):
        raise SpecError('가로(w_mm) 범위 밖입니다 (%.0f~%.0fmm)' % (lo, hi))
    s = w / tw
    long_side = max(tw, th) * s
    if long_side + extra_mm > cfg['page_max_mm'] + 1e-6:
        raise SpecError(PAGE_LIMIT_MSG % cfg['page_max_mm'])
    if long_side > cfg['size_max_long_mm'] + 1e-6:
        raise SpecError('긴 변이 %.0fmm를 넘습니다' % cfg['size_max_long_mm'])
    return s


def check_page_limit(norm, catalog, cfg=None):
    """PDF 페이지 한도 검사(A10). D27 이후 validate()가 같은 한도(page_max_mm, 도련·재단선 여백 포함)를 이미 보므로
    옛 호출(대기열 render_range_error) 호환으로 남긴다. -> 배율 또는 None(원본 크기 모름)"""
    cfg = cfg or ds_config.load()
    entry = catalog_entry(catalog, norm['product_id'])
    trim = entry.get('trim_mm')
    pr = norm.get('print') or {}
    extra = page_extra_mm(pr, cfg)
    if not (isinstance(trim, (list, tuple)) and len(trim) == 2):
        return None
    w = norm['size']['w_mm'] if norm.get('size') else float(trim[0])
    return size_scale(w, trim, cfg, extra)


def main():
    if len(sys.argv) != 3:
        sys.exit('사용: ds_spec.py 명세.json 카탈로그.json')
    try:
        spec = parse_json(open(sys.argv[1], 'rb').read())
        cat = json.load(open(sys.argv[2], encoding='utf8'))
        print(json.dumps(validate(spec, cat), ensure_ascii=False, indent=1))
    except SpecError as e:
        print('거부:', e); sys.exit(2)


if __name__ == '__main__':
    main()
