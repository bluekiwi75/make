#!/usr/bin/env python3
"""디스(DS) 편집 칸 지정 도구 (PLAN A39, DECISIONS D31): 운영자가 상품(템플릿)마다 편집 가능한 글자 칸, 정렬, 글자 수 한도를
정하고 승인한다. 승인한 상품만 make_catalog.py가 공개 카탈로그의 편집 칸으로 내보낸다.

데이터: editable.json 하나(상품 여러 개). 운영자는 JSON을 직접 고치거나 CSV로 내보내 표 프로그램에서 고친 뒤 들여온다.

  python3 -I tools/ds_editable.py init editable.json --catalog catalog.json --layers 결과폴더     # 변환기가 뽑은 글자 목록으로 만들기·갱신
  python3 -I tools/ds_editable.py add editable.json 상품번호 원본.ai|원본.psd                    # 원본 하나를 직접 변환해 넣기(시험·단건)
  python3 -I tools/ds_editable.py export-csv editable.json 칸.csv                                # 표로 내보내기(엑셀 등에서 고침)
  python3 -I tools/ds_editable.py import-csv editable.json 칸.csv                                # 고친 표 들여오기
  python3 -I tools/ds_editable.py check editable.json [--catalog catalog.json --layers 결과폴더]  # 오류 보고(있으면 종료 코드 1)
  python3 -I tools/ds_editable.py preview editable.json 상품번호 --catalog catalog.json --out 폴더  # 긴 예시 글자로 시험 미리보기(PNG)
  python3 -I tools/ds_editable.py preview editable.json 상품번호 --catalog catalog.json --out 폴더 --original  # 원래 글자 재입력 = 원본인가(D36 ④)
  python3 -I tools/ds_editable.py snapshot editable.json --catalog catalog.json --out 새폴더 [--compare 이전폴더]  # 승인 템플릿 시험 그림 일괄
  python3 -I tools/ds_editable.py approved-list catalog_public.json [--out 목록.txt --format txt|csv|json]       # 승인 상품 번호(D35)
  python3 -I tools/ds_editable.py deploy-assets catalog_public.json --src 결과폴더 --dest 배포폴더 [--apply [--prune]]  # 승인 자산만 복사
  python3 -I tools/ds_editable.py approve editable.json 상품번호… --by 이름                         # 오류가 없을 때만 승인
  python3 -I tools/ds_editable.py unapprove editable.json 상품번호…

editable.json 형식
  {"format": "ds-editable", "version": 1, "products": {
     "677252W": {"type": "ai", "layers_id": "…", "fingerprint": "<변환기 글자 목록 해시>",
                 "approved": false, "approved_by": null, "approved_at": null, "approved_fp": null,
                 "fields": [{"name": "텍스트 2", "text": "커피한잔의 여유",                         ← 변환기가 채움(고치지 않음)
                             "excluded": ["RGB 글자색(…)"], "detected_align": "left", "needs_align": false,  ← 변환기가 채움
                             "editable": true, "align": "left", "max_chars": 20, "note": ""}]}}}     ← 운영자가 정함
  - excluded: 자동 제외 사유(D31). RGB·별색 등 글자색, 회전·기울임, 경로 위 글자, 같은 이름 여러 개, 합성 그림만 쓰는 PSD.
    사유가 있는 칸은 editable을 참으로 둘 수 없다(check 오류).
  - needs_align: 원본에서 정렬을 읽지 못한 AI 글자. 편집하려면 운영자가 align(left/center/right)을 정해야 한다.
  - align: 렌더가 원래 글자 상자의 왼쪽 끝/가운데/오른쪽 끝을 고정점으로 새 글자를 놓는다(render_job source.text_align).
  - max_chars: 칸별 글자 수 한도(줄바꿈 제외). 접수 검증(ds_spec.validate)이 카탈로그 text_fields로 막는다.
  - 승인(approve)은 check 오류가 없을 때만 되고, 승인 뒤 칸 설정이나 변환기 목록이 바뀌면 승인이 무효가 된다(approved_fp).
  - font: 원본 글꼴 이름(변환기가 채움). check(D39·A48): 편집으로 연 칸이 대응표(ds-editor/fonts.json)에 없거나 서버에 없어
    대체 글꼴로 그려지면 언제나 오류, 라이선스 미확인(license_checked=false) 글꼴이면 DS_FONT_LICENSE_STRICT=1(운영)에서 오류·0(개발)에서
    경고, 확인된 글꼴인데 대응표에 license_checked_at·license_source가 없으면 경고. 승인·공개(make_catalog)도 같은 판정을 따른다.
  - preview --original(A46): 원래 글자를 그대로 다시 넣은 렌더와 편집 없는 렌더를 비교(칸 상자·페이지의 다른 화소, DS_COMPARE_*).
  - snapshot(A46): 승인 템플릿의 시험 그림을 일괄로 만들고 이전 폴더와 비교(렌더 수정 뒤 재승인할 것만 고르기, D36 재승인 수동 2).

원본 파일은 읽기만 한다(add, preview는 원본을 열고, init은 결과폴더의 layers JSON만 읽는다).
"""
import argparse, csv, datetime, hashlib, json, os, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import ds_config  # noqa: E402
import ds_spec    # noqa: E402

FORMAT, VERSION = 'ds-editable', 1
ALIGNS = ('left', 'center', 'right')
OPERATOR_KEYS = ('editable', 'align', 'max_chars', 'note')
FIELD_KEYS = {'name', 'text', 'font', 'excluded', 'detected_align', 'needs_align'} | set(OPERATOR_KEYS)
PRODUCT_KEYS = {'type', 'layers_id', 'fingerprint', 'approved', 'approved_by', 'approved_at', 'approved_fp', 'fields', 'render'}
CSV_HEAD = ['상품번호', '칸 이름', '원래 글자', '자동 제외 사유', '읽은 정렬', '정렬 지정 필요', '편집(Y/N)', '정렬(left/center/right)',
            '글자 수 한도', '메모']


class EditableError(Exception):
    pass


# ------------------------------------------------------------ 변환기 목록 -> 칸
def fields_from_layers(layers, typ, render=None, cfg=None):
    """변환기(ai_to_ds.convert / ds_batch의 layers JSON)의 레이어 목록 -> 칸 후보 [{name, text, excluded, detected_align, needs_align}]"""
    cfg = cfg or ds_config.load()
    texts = [l for l in (layers or []) if isinstance(l, dict) and l.get('kind') == 'text']
    count = {}
    for l in texts:
        count[l.get('name')] = count.get(l.get('name'), 0) + 1
    out = []
    for l in texts:
        name = l.get('name')
        if not isinstance(name, str) or not name:
            continue
        ex = []
        if typ == 'ai':
            ex += ds_spec.text_edit_block(l, cfg)          # 색을 못 읽음·경로 위 글자·(설정) RGB·회전 — make_catalog·render_ai와 같은 판정
        if count[name] > 1:
            ex.append('같은 이름 %d개' % count[name])
        if render == 'flat':
            ex.append('합성 그림만 쓰는 PSD(반영 못 하는 요소)')
        det = l.get('align') if l.get('align') in ALIGNS else None           # 양쪽 정렬(justify)·못 읽음 -> 운영자가 정함
        needs = det is None and (typ == 'ai' or l.get('align') == 'justify')
        f = {'name': name, 'text': str(l.get('text') or '')[:200], 'excluded': ex, 'detected_align': det, 'needs_align': bool(needs)}
        if l.get('font'):
            f['font'] = str(l['font'])[:100]                 # 원본 글꼴 이름(D39 check: 대응표·라이선스·대체 여부)
        if any(o['name'] == name for o in out):
            continue                                       # 같은 이름은 한 줄로(사유에 개수가 남음)
        out.append(f)
    return out


def fingerprint(typ, fields):
    """변환기가 준 사실(이름·원래 글자·자동 제외·읽은 정렬)의 해시. 원본이 바뀌어 목록이 달라지면 승인을 무효로 한다."""
    d = [typ] + [[f['name'], f['text'], sorted(f['excluded']), f['detected_align'], f['needs_align']] + ([f['font']] if f.get('font') else [])
                 for f in fields]
    return hashlib.sha256(json.dumps(d, ensure_ascii=False, sort_keys=True).encode('utf8')).hexdigest()


def approval_fp(prod):
    """승인 당시의 변환기 목록 + 운영자 설정 해시"""
    d = [prod.get('fingerprint')] + [[f.get('name')] + [f.get(k) for k in OPERATOR_KEYS if k != 'note'] for f in prod.get('fields') or []]
    return hashlib.sha256(json.dumps(d, ensure_ascii=False, sort_keys=True).encode('utf8')).hexdigest()


def new_field(f):
    clean = not f['excluded'] and not f['needs_align']
    return dict(f, editable=clean, align=f['detected_align'] if clean else None, max_chars=None, note='')


def merge_product(old, typ, layers_id, fields, render=None):
    """변환기 목록으로 상품 항목을 만들거나 갱신. 운영자 설정은 이름이 같은 칸에 그대로 둔다. -> (항목, 바뀜 여부)"""
    fp = fingerprint(typ, fields)
    if old and old.get('fingerprint') == fp:
        return old, False
    prev = {f.get('name'): f for f in (old or {}).get('fields') or [] if isinstance(f, dict)}
    out = []
    for f in fields:
        nf = new_field(f)
        p = prev.get(f['name'])
        if p:
            for k in OPERATOR_KEYS:
                if k in p: nf[k] = p[k]
            if nf['excluded']: nf['editable'] = False       # 새로 제외 사유가 생기면 끈다
        out.append(nf)
    prod = {'type': typ, 'layers_id': layers_id, 'fingerprint': fp, 'approved': False, 'approved_by': None, 'approved_at': None,
            'approved_fp': None, 'fields': out}
    if render: prod['render'] = render
    if old and old.get('approved'):
        for f in out:
            f['note'] = (f.get('note') or '') + ('' if '[원본 목록 바뀜' in (f.get('note') or '') else ' [원본 목록 바뀜: 다시 확인 후 승인]')
    return prod, True


# ------------------------------------------------------------ 파일
def empty():
    return {'format': FORMAT, 'version': VERSION, 'products': {}}


def load(path, must_exist=False):
    if not os.path.exists(path):
        if must_exist: raise EditableError('파일이 없습니다: %s' % path)
        return empty()
    with open(path, encoding='utf8') as f:
        try:
            d = json.load(f)
        except ValueError as e:
            raise EditableError('JSON 형식 오류: %s' % e)
    if not isinstance(d, dict) or d.get('format') != FORMAT or d.get('version') != VERSION or not isinstance(d.get('products'), dict):
        raise EditableError('편집 칸 파일 형식이 아닙니다(format=%s, version=%s 필요)' % (FORMAT, VERSION))
    return d


def save(path, d):
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)), prefix='.tmp_', suffix='.json')
    with os.fdopen(fd, 'w', encoding='utf8') as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def catalog_layers(catalog, layers_dir, cfg=None):
    """카탈로그(로컬) + ds_batch 결과폴더 -> {상품번호: (종류, layers_id, 칸 후보, render)}"""
    out = {}
    for pid, e in catalog.items():
        if not isinstance(e, dict): continue
        typ = e.get('primary') or e.get('type')
        lid = e.get('layers_id')
        lay = None
        if lid and layers_dir:
            p = os.path.join(layers_dir, 'layers', lid + '.json')
            try:
                with open(p, encoding='utf8') as f: lay = json.load(f)
            except (OSError, ValueError):
                lay = None
        if lay is None: continue
        out[pid] = (typ, lid, fields_from_layers(lay.get('layers'), typ, e.get('render'), cfg), e.get('render'))
    return out


def layers_of_source(path):
    """원본 하나를 직접 읽어 글자 레이어 목록(add 명령). AI는 ai_to_ds.convert, PSD는 psd-tools의 글자 레이어."""
    ext = os.path.splitext(path)[1].lower()
    if ext in ('.ai', '.pdf'):
        import ai_to_ds
        data, _ = ai_to_ds.convert(path, 4.0)
        return 'ai', data['layers']
    if ext == '.psd':
        from psd_tools import PSDImage
        psd = PSDImage.open(path)
        lays = []
        for l in psd.descendants():
            if l.kind == 'type' and l.is_visible():
                al = None
                try:
                    j = int(l.engine_dict['ParagraphRun']['RunArray'][0]['ParagraphSheet']['Properties'].get('Justification', 0))
                    al = {0: 'left', 1: 'right', 2: 'center'}.get(j)
                except Exception:
                    pass
                try:
                    import ds_batch
                    fnt = ds_batch._psd_text_extra(l).get('font')
                except Exception:
                    fnt = None
                lays.append({'kind': 'text', 'name': l.name, 'text': (l.text or '').replace('\r', '\n'), 'align': al, 'font': fnt})
        return 'psd', lays
    raise EditableError('AI(.ai/.pdf) 또는 PSD만 넣을 수 있습니다: %s' % path)


# ------------------------------------------------------------ 글꼴(D39, A48)
def font_status(font, typ, table):
    """칸의 원본 글꼴이 인쇄 경로에서 어떻게 그려지는가(render_job과 같은 판정).
    -> {'font_id', 'substituted', 'why'(not_in_table/no_ttf/not_installed/None), 'license_checked', 'checked_at', 'source'}
    AI(reportlab)는 대응표 서버 TTF 파일이 있어야, PSD(Chromium)는 fc-list에 그 글꼴 이름이 있어야 대체 없이 그린다.
    확인 날짜·출처는 대응표 항목의 선택 키 license_checked_at, license_source(없어도 됨, 노트 wave8-R)"""
    m = ds_config.map_font(table, font or '', True)
    why = 'not_in_table' if m['substituted'] else None
    if not why:
        s = m['server']
        if typ == 'ai':
            fn = s['bold' if m['bold'] else 'regular']
            why = 'no_ttf' if not fn else (None if ds_config.find_ttf(fn) else 'not_installed')
        elif not ds_config.fc_has_family(s['family']):
            why = 'not_installed'
    fid = table['fallback']['id'] if why else m['id']
    ent = next((f for f in table['fonts'] if f['id'] == fid), table['fallback'])
    return {'font_id': fid, 'substituted': bool(why), 'why': why, 'license_checked': bool(ent.get('license_checked')),
            'checked_at': ent.get('license_checked_at'), 'source': ent.get('license_source')}


FONT_WHY = {'not_in_table': '대응표에 없는 글꼴', 'no_ttf': '서버 TTF가 없는 글꼴', 'not_installed': '서버에 설치되지 않은 글꼴'}


def font_problems(at, f, typ, table, lic_strict):
    """편집으로 연 칸 하나의 글꼴 문제 -> (오류 목록, 경고 목록). D39 5번: 대체 글꼴 칸은 열지 않음(언제나 오류),
    6번 ①: 라이선스 미확인 글꼴 칸은 오류(DS_FONT_LICENSE_STRICT=0인 개발 환경에서는 경고)"""
    errs, warns = [], []
    lic_out = errs if lic_strict else warns
    tail = '' if lic_strict else ' (DS_FONT_LICENSE_STRICT=0이라 경고)'
    if not f.get('font'):
        lic_out.append('%s: 원본 글꼴 정보가 없습니다 — init(또는 add)으로 갱신해야 글꼴을 확인할 수 있습니다%s' % (at, tail))
        return errs, warns
    st = font_status(f['font'], typ, table)
    if st['substituted']:
        errs.append('%s: 대체 글꼴로 그려집니다(%s %s → %s) — 대체가 필요한 칸은 열지 않습니다(D39)' % (at, FONT_WHY[st['why']], f['font'], st['font_id']))
    if not st['license_checked']:
        lic_out.append('%s: 라이선스 미확인 글꼴(%s, 대응표 license_checked=false)%s' % (at, st['font_id'], tail))
    elif not st['checked_at'] or not st['source']:
        warns.append('%s: 글꼴 %s의 확인 날짜·출처(license_checked_at, license_source)가 대응표에 없습니다' % (at, st['font_id']))
    return errs, warns


# ------------------------------------------------------------ 검사
def check(d, cfg=None, current=None, strict=False):
    """-> (오류 목록, 경고 목록). 각 항목은 '상품번호 / 칸: 내용'. current: catalog_layers 결과(있으면 원본 목록과 대조).
    strict: 승인하려는 상품(원본 목록이 바뀌었으면 경고가 아니라 오류)"""
    cfg = cfg or ds_config.load()
    errs, warns = [], []
    lim = int(cfg['spec_max_text_len'])
    lic_strict = ds_config.font_license_strict(cfg)
    try:
        table = ds_config.load_font_table(cfg)
    except ds_config.ConfigError as e:
        table = None
        errs.append('글꼴 대응표를 읽지 못해 칸의 글꼴을 확인할 수 없습니다: %s' % e)
    for pid, p in sorted(d.get('products', {}).items()):
        if not isinstance(p, dict):
            errs.append('%s: 항목 형식 오류' % pid); continue
        if ds_spec.PRODUCT_ID_RE.fullmatch(str(pid)) is None:
            errs.append('%s: 상품 번호 형식 오류' % pid)
        unk = set(p) - PRODUCT_KEYS
        if unk: errs.append('%s: 모르는 항목 %s' % (pid, ', '.join(sorted(unk))))
        fields = p.get('fields')
        if not isinstance(fields, list):
            errs.append('%s: fields가 목록이 아닙니다' % pid); continue
        seen = set()
        n_edit = 0
        for f in fields:
            if not isinstance(f, dict) or not isinstance(f.get('name'), str):
                errs.append('%s: 칸 형식 오류' % pid); continue
            nm = f['name']
            at = '%s / %s' % (pid, nm)
            if nm in seen: errs.append('%s: 같은 칸이 두 번 있습니다' % at)
            seen.add(nm)
            unk = set(f) - FIELD_KEYS
            if unk: errs.append('%s: 모르는 항목 %s' % (at, ', '.join(sorted(unk))))
            ed = f.get('editable')
            if not isinstance(ed, bool):
                errs.append('%s: editable은 true/false' % at); continue
            al, mc = f.get('align'), f.get('max_chars')
            if al is not None and al not in ALIGNS:
                errs.append('%s: align은 left/center/right 중 하나(지금 %r)' % (at, al))
            if mc is not None and (isinstance(mc, bool) or not isinstance(mc, int) or not (1 <= mc <= lim)):
                errs.append('%s: max_chars는 1~%d 정수(지금 %r)' % (at, lim, mc))
            if not ed:
                continue
            n_edit += 1
            if f.get('excluded'):
                errs.append('%s: 자동 제외된 칸은 편집으로 열 수 없습니다(%s)' % (at, '; '.join(map(str, f['excluded']))))
            if f.get('needs_align') and al is None:
                errs.append('%s: 원본 정렬을 읽지 못했습니다 — align(left/center/right)을 정해야 편집으로 열 수 있습니다' % at)
            if mc is None:
                warns.append('%s: 글자 수 한도(max_chars)가 없습니다(전체 한도 %d자만 적용)' % (at, lim))
            if table is not None:
                e_, w_ = font_problems(at, f, p.get('type'), table, lic_strict)
                errs += e_; warns += w_
        if current is not None:
            cur = current.get(pid)
            if cur is None:
                warns.append('%s: 카탈로그·변환 결과에 없는 상품입니다(공개되지 않음)' % pid)
            elif fingerprint(cur[0], cur[2]) != p.get('fingerprint'):
                (errs if p.get('approved') or strict else warns).append('%s: 변환기 글자 목록이 바뀌었습니다 — init으로 갱신한 뒤 다시 확인하세요' % pid)
        if p.get('approved'):
            if p.get('approved_fp') != approval_fp(p):
                errs.append('%s: 승인 뒤 칸 설정이나 원본 목록이 바뀌었습니다 — 확인 후 approve를 다시 하세요' % pid)
            if n_edit == 0:
                warns.append('%s: 승인했지만 편집 칸이 없습니다(템플릿 모드 대상 아님)' % pid)
    return errs, warns


def published(prod, cur_fp=None, cfg=None):
    """make_catalog가 쓰는 판정: 승인이 유효하면 (편집 칸 이름 목록, 칸별 선택 사항), 아니면 None.
    유효 = approved이고 승인 해시가 맞고, (cur_fp를 주면) 변환기 목록이 그대로이며, 편집 칸에 오류가 없음."""
    if not isinstance(prod, dict) or not prod.get('approved') or prod.get('approved_fp') != approval_fp(prod):
        return None
    if cur_fp is not None and prod.get('fingerprint') != cur_fp:
        return None
    errs, _ = check({'products': {'X0': prod}}, cfg)
    if errs:
        return None
    names, opts = [], {}
    for f in prod.get('fields') or []:
        if f.get('editable'):
            names.append(f['name'])
            o = {'align': f.get('align') or f.get('detected_align') or None, 'max_chars': f.get('max_chars')}
            opts[f['name']] = {k: v for k, v in o.items() if v is not None}
    return names, opts


# ------------------------------------------------------------ CSV
def export_csv(d, path):
    with open(path, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(CSV_HEAD)
        for pid, p in sorted(d['products'].items()):
            for x in p.get('fields') or []:
                w.writerow([pid, x['name'], x.get('text', '').replace('\n', '⏎'), '; '.join(x.get('excluded') or []),
                            x.get('detected_align') or '', 'Y' if x.get('needs_align') else '', 'Y' if x.get('editable') else 'N',
                            x.get('align') or '', '' if x.get('max_chars') is None else x['max_chars'], x.get('note') or ''])


def import_csv(d, path):
    """표의 편집·정렬·글자 수 한도·메모만 들여온다(변환기 칸은 무시). -> (바꾼 칸 수, 오류 목록)"""
    errs, n = [], 0
    with open(path, encoding='utf-8-sig', newline='') as f:
        rows = list(csv.reader(f))
    if not rows or rows[0][:2] != CSV_HEAD[:2]:
        raise EditableError('머리줄이 다릅니다: export-csv로 만든 표를 쓰세요')
    for i, r in enumerate(rows[1:], start=2):
        if not r or not any(c.strip() for c in r): continue
        r = (r + [''] * len(CSV_HEAD))[:len(CSV_HEAD)]
        pid, nm = r[0].strip(), r[1]
        p = d['products'].get(pid)
        f = next((x for x in (p or {}).get('fields') or [] if x.get('name') == nm), None)
        if f is None:
            errs.append('%d행: 없는 상품·칸 %s / %s' % (i, pid, nm)); continue
        ed = r[6].strip().upper()
        if ed not in ('Y', 'N'):
            errs.append('%d행: 편집은 Y 또는 N' % i); continue
        al = r[7].strip().lower() or None
        mc = r[8].strip()
        try:
            mc = int(mc) if mc else None
        except ValueError:
            errs.append('%d행: 글자 수 한도는 숫자' % i); continue
        new = {'editable': ed == 'Y', 'align': al, 'max_chars': mc, 'note': r[9]}
        if any(f.get(k) != v for k, v in new.items()):
            f.update(new); n += 1
    return n, errs


# ------------------------------------------------------------ 시험 미리보기(긴 예시 글자)
def long_sample(f, cfg):
    """칸의 글자 수 한도(없으면 원래 글자의 1.5배)만큼 원래 글자를 되풀이한 예시(글꼴에 있는 글자만 쓰도록)"""
    base = (f.get('text') or '가나다').replace('\n', ' ').strip() or '가나다'
    n = f.get('max_chars') or max(len(base), int(len(base) * 1.5 + 0.5))
    n = min(n, int(cfg['spec_max_text_len']))
    s = ((base + ' ') * (n // (len(base) + 1) + 2))[:n]
    return s[:-1] + base[0] if s.endswith(' ') else s


MODE_TAG = {'sample': 'E', 'original': 'O', 'blank': 'B'}


def preview_job(pid, prod, catalog, cfg=None, mode='sample'):
    """시험 미리보기 렌더 명세. mode: sample(칸마다 한도만큼 긴 예시 글자) / original(원래 글자를 그대로 다시 입력, A46) /
    blank(편집 없음 = 원본 그대로)"""
    cfg = cfg or ds_config.load()
    e = catalog.get(pid)
    if not isinstance(e, dict): raise EditableError('카탈로그에 없는 상품: %s' % pid)
    src = ds_spec.entry_source(e)
    opened = [f for f in prod.get('fields') or [] if f.get('editable')]
    if mode == 'sample':
        texts = [{'name': f['name'], 'text': long_sample(f, cfg)} for f in opened]
    elif mode == 'original':
        texts = [{'name': f['name'], 'text': f.get('text') or ''} for f in opened]
    else:
        texts = []
    al = {f['name']: f.get('align') or f.get('detected_align') for f in opened if (f.get('align') or f.get('detected_align')) in ALIGNS}
    if al and texts: src['text_align'] = al
    if src['type'] == 'psd' and e.get('render'): src['render'] = e['render']
    tag = MODE_TAG[mode] + hashlib.sha256(pid.encode()).hexdigest()[:11].upper()
    return {'job_id': 'DS-%s-%s' % (datetime.date.today().strftime('%Y%m%d'), tag),
            'source': src, 'edits': {'texts': texts, 'images': []}, 'print': {'bleed_mm': 0}}


def run_job_preview(job, out, env=None):
    os.makedirs(out, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='dse_') as td:
        jp, rp = os.path.join(td, 'job.json'), os.path.join(td, 'r.json')
        with open(jp, 'w', encoding='utf8') as f: json.dump(job, f, ensure_ascii=False)
        r = subprocess.run([sys.executable, '-I', os.path.join(HERE, 'render_job.py'), jp, '--preview', '--out', out, '--work', td,
                            '--result-json', rp], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=1800,
                           env=dict(os.environ, **(env or {})))
        try:
            with open(rp, encoding='utf8') as f: res = json.load(f)
        except (OSError, ValueError):
            raise EditableError('미리보기 렌더가 결과 없이 끝났습니다: %s' % r.stdout.decode('utf8', 'replace')[-300:])
    return res


def run_preview(pid, prod, catalog, out, mode='sample', env=None):
    job = preview_job(pid, prod, catalog, mode=mode)
    return job, run_job_preview(job, out, env)


# 시험 그림 비교용 렌더: 워터마크 설정이 바뀌어도 그림이 같도록 워터마크를 끈다
TEST_ENV = {'DS_PREVIEW_WATERMARK': ''}


# ------------------------------------------------------------ A46: 원래 글자 재입력 비교(preview --original)
def original_check(pid, prod, catalog, out, cfg=None):
    """원래 글자를 그대로 다시 넣은 렌더와 편집 없는 렌더(원본 그대로)를 같은 해상도 PNG로 만들어 비교한다(D36 기준 ④).
    -> dict(ok, page_pct, fields{칸: %}, blocking, warnings, png_original, png_blank, diff_png, notes)
    판정: 칸마다(칸 상자 + 2px) 다른 화소가 DS_COMPARE_MAX_PCT 이하이고 페이지 전체도 그 이하, 원래 글자 렌더에 보류 사유 없음."""
    import compare_pdfx
    cfg = cfg or ds_config.load()
    opened = [f for f in prod.get('fields') or [] if f.get('editable')]
    if not opened: raise EditableError('%s: 편집으로 연 칸이 없습니다' % pid)
    notes = ['%s: 원래 글자가 200자에서 잘려 있어 정확히 다시 넣지 못했습니다' % f['name'] for f in opened if len(f.get('text') or '') >= 200]
    _, ro = run_preview(pid, prod, catalog, os.path.join(out, 'original'), 'original', TEST_ENV)
    _, rb = run_preview(pid, prod, catalog, os.path.join(out, 'blank'), 'blank', TEST_ENV)
    for r_, what in ((ro, '원래 글자'), (rb, '원본 그대로')):
        if r_.get('status') != 'preview':
            raise EditableError('%s 렌더 실패: %s' % (what, r_.get('error')))
    po, pb = ro['preview_png'], rb['preview_png']
    boxes = {n: v['box_px'] for n, v in (ro.get('fields') or {}).items() if v.get('box_px')}
    diff = os.path.join(out, '%s.original-diff.png' % pid)
    c = compare_pdfx.compare_png(pb, po, cfg, boxes=boxes, diff_png=diff)
    ok = c['same'] and not ro.get('blocking')
    return {'ok': ok, 'page_pct': c['page_pct'], 'fields': c['boxes'], 'size': [c['size_a'], c['size_b']],
            'blocking': ro.get('blocking') or [], 'warnings': ro.get('warnings') or [], 'png_original': po, 'png_blank': pb,
            'diff_png': diff, 'notes': notes, 'limit_pct': cfg['compare_max_pct'], 'tol': cfg['compare_tol']}


# ------------------------------------------------------------ A46: 승인 템플릿 시험 그림 일괄 재생성·비교(snapshot)
SNAP_FILE = 'snapshot.json'
SNAP_KINDS = ('sample', 'original')


def _sha(path):
    with open(path, 'rb') as f: return hashlib.sha256(f.read()).hexdigest()


def snapshot(d, catalog, out, cfg=None, only=None, include_all=False, log=print):
    """승인이 유효한 상품(include_all이면 편집 칸이 있는 모든 상품)의 시험 그림(긴 예시·원래 글자)을 out/<상품>/에 만들고
    out/snapshot.json에 해시·렌더 판을 남긴다. -> 기록 dict"""
    cfg = cfg or ds_config.load()
    os.makedirs(out, exist_ok=True)
    rec = {'format': 'ds-snapshot', 'version': 1, 'render_version': ds_config.RENDER_VERSION,
           'created': datetime.datetime.now().astimezone().isoformat(timespec='seconds'),
           'compare_tol': cfg['compare_tol'], 'products': {}}
    for pid, p in sorted(d['products'].items()):
        if only and pid not in only: continue
        if not include_all and published(p, cfg=cfg) is None: continue
        if not any(f.get('editable') for f in p.get('fields') or []): continue
        pd = os.path.join(out, pid)
        ent = {'approved_fp': p.get('approved_fp'), 'approved': bool(p.get('approved'))}
        for kind in SNAP_KINDS:
            try:
                job, res = run_preview(pid, p, catalog, os.path.join(pd, 'r'), kind, TEST_ENV)
            except (EditableError, ds_spec.SpecError) as e:
                ent[kind] = {'error': str(e)[:300]}; continue
            if res.get('status') != 'preview':
                ent[kind] = {'error': str(res.get('error'))[:300]}; continue
            dst = os.path.join(pd, kind + '.png')
            os.replace(res['preview_png'], dst)
            ent[kind] = {'png': os.path.relpath(dst, out), 'sha256': _sha(dst), 'blocking': res.get('blocking') or [],
                         'overlaps': len(res.get('overlaps') or []), 'render_version': res.get('render_version')}
        shutil.rmtree(os.path.join(pd, 'r'), ignore_errors=True)
        rec['products'][pid] = ent
        log('  %s: %s' % (pid, ', '.join('%s %s' % (k, 'ok' if 'sha256' in ent.get(k, {}) else '실패') for k in SNAP_KINDS)))
    with open(os.path.join(out, SNAP_FILE), 'w', encoding='utf8') as f:
        json.dump(rec, f, ensure_ascii=False, indent=1)
    return rec


def load_snapshot(folder):
    p = os.path.join(folder, SNAP_FILE)
    try:
        with open(p, encoding='utf8') as f: r = json.load(f)
    except (OSError, ValueError) as e:
        raise EditableError('이전 시험 그림 기록을 읽지 못했습니다(%s): %s' % (p, type(e).__name__))
    if not isinstance(r, dict) or r.get('format') != 'ds-snapshot' or not isinstance(r.get('products'), dict):
        raise EditableError('시험 그림 기록 형식이 아닙니다: %s' % p)
    return r


def compare_snapshots(old_dir, new_dir, cfg=None):
    """이전·새 시험 그림 비교 -> {'changed':[(상품, 종류, %, 이유)], 'same': n, 'added':[], 'removed':[], 'old_rv', 'new_rv'}
    해시가 같으면 같음, 다르면 화소 비교(다른 화소가 DS_COMPARE_MAX_PCT 넘으면 달라짐)"""
    import compare_pdfx
    cfg = cfg or ds_config.load()
    o, n = load_snapshot(old_dir), load_snapshot(new_dir)
    r = {'changed': [], 'same': 0, 'added': sorted(set(n['products']) - set(o['products'])),
         'removed': sorted(set(o['products']) - set(n['products'])), 'old_rv': o.get('render_version'), 'new_rv': n.get('render_version')}
    for pid in sorted(set(o['products']) & set(n['products'])):
        for kind in SNAP_KINDS:
            a, b = o['products'][pid].get(kind) or {}, n['products'][pid].get(kind) or {}
            if 'sha256' not in a or 'sha256' not in b:
                if a.get('error') != b.get('error') or 'sha256' in a or 'sha256' in b:
                    r['changed'].append((pid, kind, None, '렌더 실패: %s' % (b.get('error') or a.get('error'))))
                continue
            if a['sha256'] == b['sha256']:
                if sorted(a.get('blocking') or []) != sorted(b.get('blocking') or []):
                    r['changed'].append((pid, kind, 0.0, '그림은 같고 보류 사유 바뀜'))
                else:
                    r['same'] += 1
                continue
            pa, pb = os.path.join(old_dir, a['png']), os.path.join(new_dir, b['png'])
            os.makedirs(os.path.join(new_dir, pid), exist_ok=True)
            c = compare_pdfx.compare_png(pa, pb, cfg, diff_png=os.path.join(new_dir, pid, kind + '.diff.png'))
            why = []
            if c['size_a'] != c['size_b']: why.append('그림 크기 %s -> %s' % (c['size_a'], c['size_b']))
            if sorted(a.get('blocking') or []) != sorted(b.get('blocking') or []): why.append('보류 사유 바뀜')
            if not c['same'] or why:
                r['changed'].append((pid, kind, c['page_pct'], '; '.join(why) or '다른 화소 %s%%' % c['page_pct']))
            else:
                r['same'] += 1
    return r


# ------------------------------------------------------------ A44(D35): 승인 상품 목록 내보내기, 승인 상품 자산만 복사(배포 보조)
def approved_ids(public):
    """공개 카탈로그(catalog_public.json) -> 승인된 상품 번호 목록(정렬). 승인제가 아닌 공개본(template 없음)이면 EditableError"""
    if not isinstance(public, dict): raise EditableError('공개 카탈로그 형식 오류')
    if public and not any(isinstance(e, dict) and 'template' in e for e in public.values()):
        raise EditableError('승인제(make_catalog --editable)로 만든 공개 카탈로그가 아닙니다: template 항목이 없습니다')
    return sorted(pid for pid, e in public.items() if isinstance(e, dict) and e.get('template') == 'approved')


LAYERS_ID_RE = __import__('re').compile(r'[A-Za-z0-9_-]{1,64}')       # ds_queue.LAYERS_ID_RE와 같은 규칙
ASSET_PARTS = ('layers', 'assets', 'preview')


def _remote_like(p):
    return ('://' in p) or p.startswith('//') or (':' in p.split('/')[0] and not (len(p) > 1 and p[1] == ':' and p[0].isalpha()))


def deploy_plan(public, src, dest):
    """승인된 상품의 템플릿 자산(layers/<id>.json, assets/<id>/…, preview/<id>.png)만 dest로 복사하는 계획과,
    dest에 있으나 승인되지 않은 자산(지울 후보) -> {'copy': [(원본, 대상)], 'skip': [이유], 'stale': [경로], 'approved': [...], 'lids': set}"""
    for p, what in ((src, '--src'), (dest, '--dest')):
        if _remote_like(p): raise EditableError('%s는 로컬 폴더만 됩니다(원격 전송은 하지 않음): %s' % (what, p))
    rs, rd = os.path.realpath(src), os.path.realpath(dest)
    if not os.path.isdir(rs): raise EditableError('--src 폴더가 없습니다: %s' % src)
    if os.path.islink(dest.rstrip('/')): raise EditableError('--dest가 심볼릭 링크입니다: %s' % dest)
    if rd == rs or rd.startswith(rs + os.sep) or rs.startswith(rd + os.sep):
        raise EditableError('--dest와 --src는 서로 겹치지 않는 폴더여야 합니다')
    ids = approved_ids(public)
    plan = {'copy': [], 'skip': [], 'stale': [], 'approved': ids, 'lids': set()}
    for pid in ids:
        lid = public[pid].get('layers_id')
        if not isinstance(lid, str) or not LAYERS_ID_RE.fullmatch(lid):
            plan['skip'].append('%s: layers_id 형식 오류' % pid); continue
        plan['lids'].add(lid)
        lj = os.path.join(rs, 'layers', lid + '.json')
        if not os.path.isfile(lj) or os.path.islink(lj):
            plan['skip'].append('%s: 레이어 JSON이 없습니다(layers/%s.json)' % (pid, lid)); continue
        plan['copy'].append((lj, os.path.join(rd, 'layers', lid + '.json')))
        pv = os.path.join(rs, 'preview', lid + '.png')
        if os.path.isfile(pv) and not os.path.islink(pv):
            plan['copy'].append((pv, os.path.join(rd, 'preview', lid + '.png')))
        ad = os.path.join(rs, 'assets', lid)
        if os.path.isdir(ad) and not os.path.islink(ad):
            for root, dirs, files in os.walk(ad):
                dirs[:] = [x for x in dirs if not os.path.islink(os.path.join(root, x))]
                for fn in files:
                    fp = os.path.join(root, fn)
                    if os.path.islink(fp) or not os.path.isfile(fp): continue
                    plan['copy'].append((fp, os.path.join(rd, 'assets', lid, os.path.relpath(fp, ad))))
    # dest에 남은, 승인되지 않은 상품의 자산(승인 취소·승인 전) — 이름 규칙에 맞는 것만 후보로
    for part in ASSET_PARTS:
        base = os.path.join(rd, part)
        if not os.path.isdir(base): continue
        for nm in sorted(os.listdir(base)):
            fp = os.path.join(base, nm)
            if part == 'layers' and nm.endswith('.json') and os.path.isfile(fp): lid = nm[:-5]
            elif part == 'preview' and nm.endswith('.png') and os.path.isfile(fp): lid = nm[:-4]
            elif part == 'assets' and os.path.isdir(fp) and not os.path.islink(fp): lid = nm
            else: continue                          # 규칙 밖의 파일은 건드리지 않는다
            if LAYERS_ID_RE.fullmatch(lid) and lid not in plan['lids']:
                plan['stale'].append(os.path.join(base, nm))
    return plan


def deploy_apply(plan, prune=False):
    """계획대로 복사(바뀐 파일만, 임시 이름에 쓴 뒤 바꿔치기). prune이면 stale을 지운다. -> (복사 수, 같아서 건너뜀 수, 지운 수)"""
    n_cp = n_same = n_rm = 0
    for s_, d_ in plan['copy']:
        if os.path.isfile(d_) and os.path.getsize(d_) == os.path.getsize(s_) and _sha(d_) == _sha(s_):
            n_same += 1; continue
        os.makedirs(os.path.dirname(d_), exist_ok=True)
        tmp = d_ + '.tmp_ds'
        shutil.copyfile(s_, tmp)
        os.chmod(tmp, 0o644)
        os.replace(tmp, d_)
        n_cp += 1
    if prune:
        for p in plan['stale']:
            if os.path.islink(p) or os.path.isfile(p):
                os.unlink(p)
            else:
                shutil.rmtree(p)
            n_rm += 1
    return n_cp, n_same, n_rm


# ------------------------------------------------------------ CLI
def _catalog(path):
    if not path: return None
    with open(path, encoding='utf8') as f: return json.load(f)


def main(argv=None):
    ap = argparse.ArgumentParser(description='디스 편집 칸 지정 도구(D31)')
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('init', help='카탈로그·변환 결과로 만들기/갱신'); p.add_argument('file'); p.add_argument('--catalog', required=True)
    p.add_argument('--layers', required=True, help='ds_batch run 결과 폴더(layers/가 있는 곳)'); p.add_argument('--only', nargs='*')
    p = sub.add_parser('add', help='원본 하나를 직접 변환해 넣기'); p.add_argument('file'); p.add_argument('product'); p.add_argument('source')
    p = sub.add_parser('export-csv'); p.add_argument('file'); p.add_argument('csv')
    p = sub.add_parser('import-csv'); p.add_argument('file'); p.add_argument('csv')
    p = sub.add_parser('check'); p.add_argument('file'); p.add_argument('--catalog'); p.add_argument('--layers')
    p = sub.add_parser('preview', help='긴 예시 글자로 시험 미리보기'); p.add_argument('file'); p.add_argument('product')
    p.add_argument('--catalog', required=True); p.add_argument('--out', required=True)
    p.add_argument('--original', action='store_true', help='원래 글자를 그대로 다시 넣은 결과와 원본 그대로를 비교(D36 ④, A46)')
    p = sub.add_parser('snapshot', help='승인된 템플릿의 시험 그림 일괄 생성(--compare 이전 폴더와 비교, A46)')
    p.add_argument('file'); p.add_argument('--catalog', required=True); p.add_argument('--out', required=True)
    p.add_argument('--compare', help='이전 snapshot 폴더. 주면 그림이 달라진 상품만 보고(있으면 종료 코드 1)')
    p.add_argument('--only', nargs='*'); p.add_argument('--all', action='store_true', help='승인 전 상품도(편집 칸이 있는 것 전부)')
    p = sub.add_parser('approved-list', help='승인된 상품 번호 목록 내보내기(D35 1번: 위즈홈 단추용)')
    p.add_argument('public', help='make_catalog --editable로 만든 catalog_public.json'); p.add_argument('--out', help='쓸 파일(없으면 화면)')
    p.add_argument('--format', choices=('txt', 'csv', 'json'), default='txt')
    p = sub.add_parser('deploy-assets', help='승인된 상품의 템플릿 자산만 로컬 폴더로 복사(D35 3번, 기본 dry-run)')
    p.add_argument('public', help='catalog_public.json(승인제)'); p.add_argument('--src', required=True, help='ds_batch run 결과 폴더')
    p.add_argument('--dest', required=True, help='웹서버 DS_TEMPLATE_DIR로 보낼 로컬 폴더(원격 주소는 거부)')
    p.add_argument('--apply', action='store_true', help='실제로 복사(없으면 계획만 출력)')
    p.add_argument('--prune', action='store_true', help='dest에 남은 승인되지 않은 상품의 자산을 지움(--apply와 함께)')
    p = sub.add_parser('approve'); p.add_argument('file'); p.add_argument('products', nargs='+'); p.add_argument('--by', required=True)
    p.add_argument('--catalog'); p.add_argument('--layers')
    p = sub.add_parser('unapprove'); p.add_argument('file'); p.add_argument('products', nargs='+')
    a = ap.parse_args(argv)
    try:
        cfg = ds_config.load()
        if a.cmd == 'init':
            d = load(a.file)
            cur = catalog_layers(_catalog(a.catalog), a.layers, cfg)
            n_new = n_chg = 0
            for pid, (typ, lid, fields, render) in sorted(cur.items()):
                if a.only and pid not in a.only: continue
                old = d['products'].get(pid)
                prod, changed = merge_product(old, typ, lid, fields, render)
                if changed:
                    d['products'][pid] = prod
                    n_new += old is None; n_chg += old is not None
            save(a.file, d)
            print('상품 %d개: 새로 %d, 목록 바뀜 %d(승인 풀림) — %s' % (len(d['products']), n_new, n_chg, a.file))
            return 0
        if a.cmd == 'add':
            if ds_spec.PRODUCT_ID_RE.fullmatch(a.product) is None: raise EditableError('상품 번호 형식 오류')
            d = load(a.file)
            typ, lays = layers_of_source(a.source)
            prod, _ = merge_product(d['products'].get(a.product), typ, None, fields_from_layers(lays, typ, None, cfg))
            d['products'][a.product] = prod
            save(a.file, d)
            for f in prod['fields']:
                print('  %-12s %s %s%s' % (f['name'], 'Y' if f['editable'] else 'N', f['text'][:30].replace('\n', '⏎'),
                                           ('  [제외: %s]' % '; '.join(f['excluded'])) if f['excluded'] else
                                           ('  [정렬 지정 필요]' if f['needs_align'] else '')))
            return 0
        if a.cmd == 'export-csv':
            export_csv(load(a.file, True), a.csv); print('내보냄:', a.csv); return 0
        if a.cmd == 'import-csv':
            d = load(a.file, True)
            n, errs = import_csv(d, a.csv)
            for e in errs: print('오류:', e)
            if errs: return 1
            save(a.file, d); print('칸 %d개를 바꿨습니다. check로 확인하세요.' % n); return 0
        if a.cmd in ('check', 'approve'):
            d = load(a.file, True)
            cur = catalog_layers(_catalog(a.catalog), a.layers, cfg) if a.catalog and a.layers else None
            if a.cmd == 'approve':
                missing = [pid for pid in a.products if pid not in d['products']]
                if missing: raise EditableError('없는 상품: %s' % ', '.join(missing))
                sub_d = {'products': {pid: dict(d['products'][pid], approved=False) for pid in a.products}}
                errs, warns = check(sub_d, cfg, cur, strict=True)
                for w in warns: print('경고:', w)
                for e in errs: print('오류:', e)
                if errs:
                    print('오류가 있어 승인하지 않았습니다'); return 1
                now = datetime.datetime.now().astimezone().isoformat(timespec='seconds')
                for pid in a.products:
                    p = d['products'][pid]
                    p.update(approved=True, approved_by=a.by[:60], approved_at=now)
                    p['approved_fp'] = approval_fp(p)
                save(a.file, d); print('승인: %s' % ', '.join(a.products)); return 0
            errs, warns = check(d, cfg, cur)
            for w in warns: print('경고:', w)
            for e in errs: print('오류:', e)
            n_ok = sum(1 for p in d['products'].values() if published(p, cfg=cfg) is not None)
            print('상품 %d개, 승인 유효 %d개, 오류 %d, 경고 %d' % (len(d['products']), n_ok, len(errs), len(warns)))
            return 1 if errs else 0
        if a.cmd == 'unapprove':
            d = load(a.file, True)
            for pid in a.products:
                if pid in d['products']:
                    d['products'][pid].update(approved=False, approved_fp=None)
            save(a.file, d); print('승인 취소: %s' % ', '.join(a.products)); return 0
        if a.cmd == 'preview' and a.original:
            d = load(a.file, True)
            prod = d['products'].get(a.product)
            if prod is None: raise EditableError('없는 상품: %s' % a.product)
            r = original_check(a.product, prod, _catalog(a.catalog), a.out, cfg)
            for n, v in sorted(r['fields'].items()):
                print('  칸 %s: 다른 화소 %s%%%s' % (n, v, '' if v <= r['limit_pct'] else '  <- 기준 %g%% 넘음' % r['limit_pct']))
            print('  페이지 전체: 다른 화소 %s%% (채널 차이 > %d)' % (r['page_pct'], r['tol']))
            for b in r['blocking']: print('  [원래 글자인데 보류 사유] %s' % b)
            for x in r['notes']: print('  [알림] %s' % x)
            print('원래 글자 재입력: %s / %s / 비교 %s' % (r['png_original'], r['png_blank'], r['diff_png']))
            print('결과: %s' % ('원본과 같음(기준 이하) — 눈으로도 확인하세요' if r['ok'] else '원본과 다름 — 승인하지 마세요(D36 ④)'))
            return 0 if r['ok'] else 1
        if a.cmd == 'snapshot':
            d = load(a.file, True)
            print('시험 그림 만드는 중 -> %s (렌더 판 %s)' % (a.out, ds_config.RENDER_VERSION))
            rec = snapshot(d, _catalog(a.catalog), a.out, cfg, a.only, a.all)
            print('상품 %d개의 시험 그림을 만들었습니다: %s' % (len(rec['products']), os.path.join(a.out, SNAP_FILE)))
            if not a.compare:
                return 0
            r = compare_snapshots(a.compare, a.out, cfg)
            print('비교: 이전 렌더 판 %s -> 지금 %s' % (r['old_rv'], r['new_rv']))
            for pid, kind, pc, why in r['changed']: print('  [달라짐] %s %s: %s' % (pid, kind, why))
            for pid in r['added']: print('  [새로 생김] %s' % pid)
            for pid in r['removed']: print('  [없어짐] %s(승인 취소 또는 --only)' % pid)
            print('같음 %d, 달라짐 %d — 달라진 상품만 눈으로 보고 다시 승인하세요(D36 재승인 수동 2)' % (r['same'], len(r['changed'])))
            return 1 if r['changed'] else 0
        if a.cmd == 'approved-list':
            ids = approved_ids(_catalog(a.public))
            if a.format == 'json':
                txt = json.dumps({'approved': ids, 'count': len(ids)}, ensure_ascii=False, indent=1) + '\n'
            elif a.format == 'csv':
                txt = 'product_id\n' + ''.join(x + '\n' for x in ids)
            else:
                txt = ''.join(x + '\n' for x in ids)
            if a.out:
                with open(a.out, 'w', encoding='utf8', newline='') as f: f.write(txt)
                print('승인된 상품 %d개 -> %s' % (len(ids), a.out))
            else:
                sys.stdout.write(txt)
            return 0
        if a.cmd == 'deploy-assets':
            if a.prune and not a.apply: raise EditableError('--prune은 --apply와 함께만 씁니다')
            plan = deploy_plan(_catalog(a.public), a.src, a.dest)
            for x in plan['skip']: print('  [건너뜀] %s' % x)
            for x in plan['stale']: print('  [승인 안 됨, %s] %s' % ('지움' if a.prune else '지울 후보(--prune)', x))
            if not a.apply:
                for s_, d_ in plan['copy'][:20]: print('  [복사 예정] %s' % d_)
                if len(plan['copy']) > 20: print('  … 그 밖 %d개' % (len(plan['copy']) - 20))
                print('dry-run: 승인된 상품 %d개, 복사할 파일 %d개, 지울 후보 %d개 — 실제로 하려면 --apply' % (
                    len(plan['approved']), len(plan['copy']), len(plan['stale'])))
                return 0
            n_cp, n_same, n_rm = deploy_apply(plan, a.prune)
            print('복사 %d개, 같아서 건너뜀 %d개, 지움 %d개 -> %s' % (n_cp, n_same, n_rm, a.dest))
            print('알림: 이 폴더를 웹서버로 보내는 일(rsync 등)은 운영자가 합니다. 이 도구는 원격 전송을 하지 않습니다')
            return 1 if plan['skip'] else 0
        if a.cmd == 'preview':
            d = load(a.file, True)
            prod = d['products'].get(a.product)
            if prod is None: raise EditableError('없는 상품: %s' % a.product)
            job, res = run_preview(a.product, prod, _catalog(a.catalog), a.out)
            for t in job['edits']['texts']: print('  예시 %s: %s' % (t['name'], t['text']))
            if res.get('status') != 'preview':
                print('미리보기 실패:', res.get('error')); return 1
            print('미리보기:', res['preview_png'])
            for o in res.get('overlaps') or []: print('  [칸 문제] %s %s: %s' % (o['name'], o['reason'], o.get('detail')))
            for b in res.get('blocking') or []: print('  [발급이면 보류] %s' % b)
            return 0
    except (EditableError, ds_config.ConfigError, ds_spec.SpecError, OSError, ValueError) as e:
        print('오류:', e)
        return 1


if __name__ == '__main__':
    sys.exit(main())
