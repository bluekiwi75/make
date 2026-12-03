#!/usr/bin/env python3
"""디스(DS) 카탈로그 생성기 (PLAN A11): ds_batch 결과에서 상품 카탈로그를 만든다.

  python3 -I tools/make_catalog.py 결과폴더 --db ds.sqlite [--map 대응.csv] [--dest 출력폴더] [--editable editable.json]

입력
  - ds.sqlite: ds_batch.py scan/run이 만든 DB (상태, 실태 정보)
  - 결과폴더: ds_batch.py run의 결과 (layers/<번호>.json에서 편집 가능한 레이어 이름을 읽음)
  - 대응.csv(선택): `경로,상품번호[,분류]` (머리줄 있어도 됨). 여기 적힌 파일은 이 번호가 우선, 나머지는 파일 이름줄기.
    분류: small(명함·스티커·쿠폰) / sheet(전단·포스터·리플렛) / large(현수막·배너) / 비우면 unknown
출력 (출력폴더, 기본은 결과폴더)
  - catalog.json         로컬 작업기 전용. 원본 경로(sources)를 담는다. 웹서버에 올리지 말 것.
  - catalog_public.json  웹 공개용 축약본. trim_mm, category, bleed_default_mm, sizes_mm, editable, layers_id만.
  - catalog_approved.txt (--editable일 때만) 승인된 상품 번호 한 줄에 하나(D35 1번: 위즈홈 단추용, 공개해도 되는 값)
  - catalog_issues.csv   상품 번호 겹침, AI·PSD 비율 차이, 같은 레이어 이름 중복, 쓸 수 있는 원본 없음 등

규칙 (DECISIONS D03, D11, D12)
  - primary: AI 변환이 ok/partial이면 AI. 단 AI에 그림이 래스터뿐(글자·도형 0)이고 PSD가 ok면 PSD. 그 밖에는 PSD(ok/partial).
    둘 다 못 쓰면 카탈로그에서 빼고 issues에 남긴다.
  - 한 상품 번호에 같은 형식 파일이 둘 이상이면(폴더만 다른 사본 등) 어느 것이 맞는지 알 수 없으므로 그 형식은 쓰지 않는다
    (issues에 남김. 대응 CSV로 하나를 골라 주면 해결).
  - editable: 글자 레이어 이름(PSD는 그림 레이어 이름도). 한 상품 안에서 같은 이름이 둘 이상이면 빼고 issues에 센다.
    글자 색을 못 읽은 글자·경로 위 글자(edit_block)와 D31의 RGB·회전 글자(DS_AI_RGB_TEXT·DS_AI_ROTATED_TEXT=exclude, 기본)는 뺀다. 정렬을 못 읽은 AI 글자는 DS_UNALIGNED_TEXT=exclude일 때 뺀다.
  - render(로컬 catalog.json만, PSD): layers / flat(반영 못 하는 PSD 요소가 있어 저장된 합성 그림만 씀, editable 비움).
    disabled(색 모드·합성 그림 없음)는 카탈로그에서 빼고 issues에 남긴다(A35).
  - --editable(승인제, D31·A39): 편집 칸 지정 도구(ds_editable.py)에서 승인이 유효한 상품만 editable.texts를 공개하고
    공개본에 template("approved"|"pending")과 text_fields({칸: {align, max_chars}})를 더한다. 로컬 catalog.json에는
    text_align({칸: 정렬})도 넣어 작업기가 렌더 명세 source.text_align으로 넘긴다. 승인 전·무효인 상품은 편집 칸(글자·그림)을 비운다.
  - bleed_default_mm: 분류별 기본값(아래 BLEED_DEFAULT_MM, 잠정 결정). 분류를 모르면 0.
  - sizes_mm: 규격 목록이 없으므로 원본 크기 하나(D12).
원본 파일은 열지 않는다(DB와 결과폴더만 읽음).
"""
import argparse, csv, json, os, re, sqlite3, sys, unicodedata

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# D03 잠정 결정(가정). ds_config(A03)에 같은 이름이 있으면 그 값을 쓴다.
BLEED_DEFAULT_MM = {'small': 1, 'sheet': 3, 'large': 0, 'unknown': 0}
RATIO_TOL = 0.02          # AI·PSD 비율 일치 허용 차이(ds_batch report와 같은 기준)
PUBLIC_KEYS = ('trim_mm', 'category', 'bleed_default_mm', 'sizes_mm', 'editable', 'layers_id')
APPROVAL_KEYS = ('template', 'text_fields')   # 승인제(--editable)일 때만: template approved|pending, text_fields {칸: {align, max_chars}}
USABLE = ('ok', 'partial')
_CFG = {}
UNALIGNED = 'keep'        # 정렬을 못 읽은 AI 글자: keep(편집 허용, 왼쪽 정렬로 그림) / exclude(편집 목록에서 뺌). ds_config.unaligned_text
try:
    import ds_config  # noqa: E402  (A03에서 생김. 없으면 위 기본값)
    BLEED_DEFAULT_MM = dict(BLEED_DEFAULT_MM, **(getattr(ds_config, 'BLEED_DEFAULT_MM', None) or {}))
    _CFG = ds_config.load()
    UNALIGNED = _CFG['unaligned_text']
except Exception:
    pass


def _edit_block(l, cfg=None):
    try:
        import ds_spec
        return ds_spec.text_edit_block(l, cfg or _CFG)
    except ImportError:
        return list(l.get('edit_block') or [])


def product_id(s):
    """상품 번호 정규화: NFC, 앞뒤 공백 제거. 제어 문자·경로 문자·'.'으로 시작하는 값은 거부(None)."""
    s = unicodedata.normalize('NFC', (s or '').strip())
    if not s or len(s) > 100 or s.startswith('.') or re.search(r'[\x00-\x1f\x7f/\\]', s):
        return None
    return s


def stem_of(path):
    nm = os.path.basename(path)
    return nm.rsplit('.', 1)[0] if '.' in nm else nm


def read_map(path):
    """대응 CSV -> {원본경로: (상품번호, 분류)}"""
    m = {}
    with open(path, encoding='utf-8-sig', newline='') as f:
        for row in csv.reader(f):
            if len(row) < 2 or not row[0].strip(): continue
            if row[0].strip() in ('경로', 'path'): continue
            cat = (row[2].strip() if len(row) > 2 else '') or 'unknown'
            m[row[0].strip()] = (row[1], cat if cat in BLEED_DEFAULT_MM else 'unknown')
    return m


def source_of(entry):
    """카탈로그 항목 하나 -> (종류 'ai'|'psd', 원본 경로). 옛 형식 {"type","path"}와 새 형식(2.2) 모두 읽는다.
    작업기(ds_worker.py)가 이 함수를 가져다 쓰면 두 형식을 함께 지원할 수 있다."""
    if 'sources' in entry:
        t = entry.get('primary')
        src = entry['sources'].get(t) if t else None
        if not src: raise KeyError('카탈로그 항목에 primary 원본이 없습니다')
        return t, src['path']
    return entry['type'], entry['path']


def _load_layers(out, oid):
    if not oid: return None
    p = os.path.join(out, 'layers', oid + '.json')
    try:
        with open(p, encoding='utf8') as f: return json.load(f)
    except (OSError, ValueError):
        return None


def _trim(f):
    """파일 행 -> (재단 mm [w,h], 비율, 메모). AI는 작업 영역, PSD는 화소 ÷ 저장 ppi."""
    m, h = f['meta'] or {}, f['hdr'] or {}
    if f['ext'] == 'ai':
        a = m.get('area_mm')
        if not a: return None, None, 'AI 작업 영역 정보 없음(ds_batch run을 이 판으로 다시 실행: --resurvey)'
        return [round(a[0], 1), round(a[1], 1)], a[0] / max(a[1], 1e-6), ''
    px = m.get('px') or h.get('px')
    if not px: return None, None, 'PSD 화소 정보 없음'
    ppi = m.get('ppi') or h.get('ppi'); note = ''
    if not ppi: ppi, note = 72.0, 'PSD에 ppi 정보가 없어 72ppi로 가정'
    return [round(px[0] / ppi * 25.4, 1), round(px[1] / ppi * 25.4, 1)], px[0] / max(px[1], 1), note


def build(con, out, mapping=None, ratio_tol=RATIO_TOL, unaligned=None, cfg=None, editable=None):
    """반환: (catalog, public, issues[[종류, 상품번호, 경로, 내용]], stats)
    editable: 편집 칸 지정 도구(ds_editable.py)의 editable.json 내용. 주면 승인제(D31): 승인이 유효한 상품만 편집 칸을 공개하고
    (칸별 정렬·글자 수 한도 = text_fields, 로컬 text_align), 나머지는 편집 칸을 비우고 template=pending."""
    mapping = mapping or {}
    ua = unaligned or UNALIGNED
    ld = lambda x: (json.loads(x) if x else None) or None
    rows = con.execute('SELECT path,ext,status,out_id,hdr,meta FROM files').fetchall()
    issues, prods = [], {}
    for path, ext, status, oid, hdr, meta in rows:
        if path in mapping:
            pid, cat = product_id(mapping[path][0]), mapping[path][1]
        else:
            pid, cat = product_id(stem_of(path)), None
        if pid is None:
            issues.append(['상품번호 형식', '', path, '상품 번호로 쓸 수 없는 이름(제어·경로 문자 등) — 대응 CSV로 지정하세요']); continue
        p = prods.setdefault(pid, {'files': {}, 'cats': set()})
        if cat: p['cats'].add(cat)
        p['files'].setdefault(ext, []).append({'path': path, 'ext': ext, 'status': status, 'oid': oid, 'hdr': ld(hdr), 'meta': ld(meta)})

    cat_out, pub, st = {}, {}, {'products': len(prods), 'catalog': 0, 'no_source': 0, 'not_converted': 0, 'dup_names': 0, 'disabled': 0,
                                'approved': 0, 'pending': 0}
    approval = editable                     # 아래 반복의 지역 변수 editable(자동 목록)과 겹치지 않게
    if approval is not None:
        import ds_editable
        eprods = approval.get('products') if isinstance(approval, dict) else None
        if not isinstance(eprods, dict): raise ValueError('편집 칸 파일 형식 오류')
    for pid in sorted(prods):
        p = prods[pid]; pick = {}
        for ext, fs in p['files'].items():
            if len(fs) > 1:
                for f in fs: issues.append(['상품번호 겹침', pid, f['path'], '%s 파일 %d개가 같은 상품 번호 — 이 형식은 쓰지 않음' % (ext, len(fs))])
                continue
            pick[ext] = fs[0]
        if len(p['cats']) > 1:
            issues.append(['분류 충돌', pid, '', '대응 CSV에 분류가 여러 개: %s → unknown' % ','.join(sorted(p['cats']))])
        ai, psd = pick.get('ai'), pick.get('psd')
        ai_ok = ai is not None and ai['status'] in USABLE
        psd_ok = psd is not None and psd['status'] in USABLE
        ai_raster_only = ai_ok and (ai['meta'] or {}).get('rasters') and not (ai['meta'] or {}).get('paths') and not (ai['meta'] or {}).get('chars')
        if ai is not None and ai['status'] == 'pending':
            st['not_converted'] += 1          # AI 우선(D11)이므로 AI를 변환하기 전에는 정하지 않음
            continue
        if ai_ok and not (ai_raster_only and psd is not None and psd['status'] == 'ok'):
            prim = 'ai'
        elif psd_ok:
            prim = 'psd'
        else:
            if any(f['status'] == 'pending' for f in pick.values()): st['not_converted'] += 1
            else:
                st['no_source'] += 1
                issues.append(['쓸 수 있는 원본 없음', pid, '', '; '.join('%s=%s' % (k, v['status']) for k, v in sorted(pick.items())) or '형식별 파일 겹침'])
            continue
        f = pick[prim]
        trim, ratio, note = _trim(f)
        if trim is None:
            issues.append(['크기 정보 없음', pid, f['path'], note]); continue
        if note: issues.append(['가정', pid, f['path'], note])
        # 짝 비율 비교(D11): 다르면 AI·PSD가 같은 디자인이 아닐 수 있음
        if ai is not None and psd is not None:
            ta, ra, _ = _trim(ai); tp, rp, _ = _trim(psd)
            if ra and rp and abs(ra / rp - 1) > ratio_tol:
                issues.append(['AI·PSD 비율 다름', pid, '%s | %s' % (ai['path'], psd['path']),
                               'AI %.3f(%s mm) / PSD %.3f(%s mm)' % (ra, ta, rp, tp)])
        # A35: PSD 렌더 판정(ds_batch run). flat이면 편집 칸 없음, disabled면 카탈로그에서 뺌
        render = None
        if prim == 'psd':
            render = (f['meta'] or {}).get('psd_render') or 'layers'
            if render == 'disabled':
                issues.append(['자동 렌더 불가', pid, f['path'], (f['meta'] or {}).get('psd_render_why') or '']); st['disabled'] += 1
                continue
            if render == 'flat':
                issues.append(['합성 그림만 사용', pid, f['path'], '반영 못 하는 PSD 요소(%s) — %s — 편집 가능 목록 비움' % (
                    '; '.join((f['meta'] or {}).get('psd_issues') or [])[:200], (f['meta'] or {}).get('psd_render_why') or '')])
        lay = _load_layers(out, f['oid'])
        if lay is None:
            issues.append(['레이어 JSON 없음', pid, f['path'], 'layers/%s.json을 읽지 못함 — 편집 가능 목록 비움' % f['oid']])
        names = {'texts': [], 'images': []}
        blocked, unaligned = [], []
        for l in (lay or {}).get('layers', []):
            if l.get('kind') == 'text':
                why = _edit_block(l, cfg)                    # 글자 색을 못 읽음·경로 위 글자, (D31 설정) RGB·회전 글자
                if why:
                    blocked.append('%s(%s)' % (l.get('name'), '; '.join(why))); continue
                if 'align' in l and l.get('align') is None:
                    unaligned.append(l.get('name'))
                    if ua == 'exclude': continue
                names['texts'].append(l.get('name'))
            elif l.get('kind') == 'image' and prim == 'psd' and l.get('name') != '합성 이미지': names['images'].append(l.get('name'))
        if blocked:
            issues.append(['글자 편집 불가', pid, f['path'], '편집 가능 목록에서 뺌: %s' % ', '.join(blocked)[:300]])
        if unaligned:
            issues.append(['정렬 미확인', pid, f['path'], '글자 %d개(%s) — %s' % (len(unaligned), ', '.join(map(str, unaligned))[:200],
                           '편집 가능 목록에서 뺌' if ua == 'exclude' else '왼쪽 정렬로 그림(DS_UNALIGNED_TEXT=exclude면 뺌)')])
        if render == 'flat': names = {'texts': [], 'images': []}
        editable = {}
        for k, lst in names.items():
            seen = {}
            for n in lst: seen[n] = seen.get(n, 0) + 1
            dup = sorted(n for n, c in seen.items() if c > 1 and n is not None)
            for n in dup:
                st['dup_names'] += 1
                issues.append(['레이어 이름 중복', pid, f['path'], '%s "%s" %d개 — 편집 가능 목록에서 뺌' % ('글자' if k == 'texts' else '그림', n, seen[n])])
            editable[k] = [n for n in lst if n is not None and seen[n] == 1]
        cat = next(iter(p['cats'])) if len(p['cats']) == 1 else 'unknown'
        entry = {'primary': prim,
                 'sources': {k: {'path': v['path']} for k, v in pick.items() if v['status'] in USABLE},
                 'trim_mm': trim, 'category': cat, 'bleed_default_mm': BLEED_DEFAULT_MM.get(cat, 0),
                 'sizes_mm': [trim], 'editable': editable, 'layers_id': f['oid']}
        if render: entry['render'] = render                 # 로컬 전용: 작업기가 job source.render로 넘긴다
        if unaligned: entry['align_unknown'] = unaligned
        keys = PUBLIC_KEYS
        if approval is not None:                            # 승인제(D31, A39)
            keys = PUBLIC_KEYS + APPROVAL_KEYS
            fields = ds_editable.fields_from_layers((lay or {}).get('layers'), prim, render, cfg or _CFG)
            ep = eprods.get(pid)
            ok = ds_editable.published(ep, ds_editable.fingerprint(prim, fields), cfg or _CFG) if lay is not None else None
            if ok:
                names_ok, opts = ok
                entry['editable'] = {'texts': list(names_ok), 'images': editable_imgs(entry)}
                entry['text_fields'] = opts
                al = {n: o['align'] for n, o in opts.items() if o.get('align')}
                if al: entry['text_align'] = al            # 로컬 전용: 작업기가 job source.text_align으로 넘긴다
                entry['template'] = 'approved'; st['approved'] += 1
            else:
                why = '승인 무효(승인 뒤 바뀜 — ds_editable.py check)' if isinstance(ep, dict) and ep.get('approved') else '승인 전'
                issues.append(['템플릿 미승인', pid, f['path'], '%s — 편집 칸을 공개하지 않음(준비 중)' % why])
                entry['editable'] = {'texts': [], 'images': []}
                entry['text_fields'] = {}
                entry['template'] = 'pending'; st['pending'] += 1
        cat_out[pid] = entry
        pub[pid] = {k: entry[k] for k in keys}
    st['catalog'] = len(cat_out)
    return cat_out, pub, issues, st


APPROVED_LIST = 'catalog_approved.txt'


def approved_ids(public):
    """공개본에서 승인된(template=approved) 상품 번호 목록(정렬). ds_editable.py approved-list와 같은 결과"""
    return sorted(pid for pid, e in public.items() if isinstance(e, dict) and e.get('template') == 'approved')


def editable_imgs(entry):
    return list((entry.get('editable') or {}).get('images') or [])


def leak_check(public, roots):
    """공개본에 경로 키나 원본 폴더 문자열이 있으면 그 문자열 목록을 돌려준다(비어 있어야 정상)."""
    bad = []
    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if k in ('path', 'sources'): bad.append('키:' + k)
                walk(v)
        elif isinstance(o, list):
            for v in o: walk(v)
    walk(public)
    txt = json.dumps(public, ensure_ascii=False)
    bad += [r for r in roots if r and r in txt]
    return bad


def scrub(public, roots, issues):
    """편집 가능 이름에 원본 폴더 문자열이 섞여 있으면(레이어 이름에 경로를 적은 경우) 그 이름을 공개본에서 뺀다."""
    for pid, e in public.items():
        for k in ('texts', 'images'):
            keep = []
            for n in e['editable'].get(k, []):
                if any(r and r in n for r in roots):
                    issues.append(['공개본에서 뺀 이름', pid, '', '레이어 이름에 원본 폴더 경로가 들어 있음'])
                else:
                    keep.append(n)
            e['editable'][k] = keep


def src_roots(con):
    """원본 경로들의 공통 상위 폴더(공개본 누출 검사용). 너무 짧은 값('/')은 쓰지 않는다."""
    paths = [r[0] for r in con.execute('SELECT path FROM files')]
    if not paths: return []
    try: root = os.path.commonpath(paths)
    except ValueError: root = ''
    roots = {os.path.dirname(p) for p in paths}
    if len(root) > 3: roots.add(root)
    return sorted(r for r in roots if len(r) > 3)


def main():
    ap = argparse.ArgumentParser(description='디스 카탈로그 생성기')
    ap.add_argument('out', help='ds_batch run 결과 폴더(layers/가 있는 곳)')
    ap.add_argument('--db', default='ds.sqlite')
    ap.add_argument('--map', help='대응 CSV: 경로,상품번호[,분류]')
    ap.add_argument('--dest', help='출력 폴더(기본: 결과 폴더)')
    ap.add_argument('--ratio-tol', type=float, default=RATIO_TOL)
    ap.add_argument('--editable', help='편집 칸 지정 도구(ds_editable.py)의 editable.json. 주면 승인한 상품만 편집 칸 공개(D31)')
    a = ap.parse_args()
    if not os.path.exists(a.db): sys.exit('DB가 없습니다: %s (먼저 ds_batch.py scan/run)' % a.db)
    con = sqlite3.connect('file:%s?mode=ro' % a.db, uri=True)
    mapping = read_map(a.map) if a.map else {}
    ed = None
    if a.editable:
        import ds_editable
        try:
            ed = ds_editable.load(a.editable, must_exist=True)
        except ds_editable.EditableError as e:
            sys.exit('편집 칸 파일: %s' % e)
    else:
        print('알림: --editable 없이 자동 목록을 그대로 공개합니다(D31 승인제 꺼짐)')
    cat, pub, issues, st = build(con, a.out, mapping, a.ratio_tol, editable=ed)
    roots = src_roots(con)
    scrub(pub, roots, issues)
    bad = leak_check(pub, roots)
    if bad: sys.exit('공개본에 원본 경로가 남아 있어 쓰지 않았습니다: %s' % bad[:5])
    dest = a.dest or a.out
    os.makedirs(dest, exist_ok=True)
    for name, obj in (('catalog.json', cat), ('catalog_public.json', pub)):
        tmp = os.path.join(dest, name + '.tmp')
        with open(tmp, 'w', encoding='utf8') as f: json.dump(obj, f, ensure_ascii=False, indent=1)
        os.replace(tmp, os.path.join(dest, name))
    if ed is not None:
        # D35 1번(A44): 승인된 상품 번호 목록(한 줄에 하나). 위즈홈 "디스로 편집" 단추를 달 상품. 승인제가 아니면 만들지 않는다
        tmp = os.path.join(dest, APPROVED_LIST + '.tmp')
        with open(tmp, 'w', encoding='utf8', newline='') as f:
            f.writelines(pid + '\n' for pid in approved_ids(pub))
        os.replace(tmp, os.path.join(dest, APPROVED_LIST))
    with open(os.path.join(dest, 'catalog_issues.csv'), 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f); w.writerow(['종류', '상품번호', '경로', '내용']); w.writerows(issues)
    kinds = {}
    for i in issues: kinds[i[0]] = kinds.get(i[0], 0) + 1
    print('상품 %d개 중 카탈로그 %d개 (미변환 %d, 쓸 원본 없음 %d, 자동 렌더 불가 %d), 이름 중복으로 뺀 레이어 %d' %
          (st['products'], st['catalog'], st['not_converted'], st['no_source'], st['disabled'], st['dup_names']))
    if ed is not None:
        print('승인제: 편집 칸 공개 %d개, 준비 중 %d개 — 승인 상품 번호 목록: %s' % (st['approved'], st['pending'], os.path.join(dest, APPROVED_LIST)))
    print('문제 목록: %s' % (', '.join('%s %d' % kv for kv in sorted(kinds.items())) or '없음'))
    print('출력:', os.path.join(dest, 'catalog.json'), '(로컬 전용) /', os.path.join(dest, 'catalog_public.json'), '(웹 공개용) /',
          os.path.join(dest, 'catalog_issues.csv'))


if __name__ == '__main__':
    main()
