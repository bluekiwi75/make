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

원본 파일은 읽기만 한다(add, preview는 원본을 열고, init은 결과폴더의 layers JSON만 읽는다).
"""
import argparse, csv, datetime, hashlib, json, os, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import ds_config  # noqa: E402
import ds_spec    # noqa: E402

FORMAT, VERSION = 'ds-editable', 1
ALIGNS = ('left', 'center', 'right')
OPERATOR_KEYS = ('editable', 'align', 'max_chars', 'note')
FIELD_KEYS = {'name', 'text', 'excluded', 'detected_align', 'needs_align'} | set(OPERATOR_KEYS)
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
        if any(o['name'] == name for o in out):
            continue                                       # 같은 이름은 한 줄로(사유에 개수가 남음)
        out.append(f)
    return out


def fingerprint(typ, fields):
    """변환기가 준 사실(이름·원래 글자·자동 제외·읽은 정렬)의 해시. 원본이 바뀌어 목록이 달라지면 승인을 무효로 한다."""
    d = [typ] + [[f['name'], f['text'], sorted(f['excluded']), f['detected_align'], f['needs_align']] for f in fields]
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
                lays.append({'kind': 'text', 'name': l.name, 'text': (l.text or '').replace('\r', '\n'), 'align': al})
        return 'psd', lays
    raise EditableError('AI(.ai/.pdf) 또는 PSD만 넣을 수 있습니다: %s' % path)


# ------------------------------------------------------------ 검사
def check(d, cfg=None, current=None, strict=False):
    """-> (오류 목록, 경고 목록). 각 항목은 '상품번호 / 칸: 내용'. current: catalog_layers 결과(있으면 원본 목록과 대조).
    strict: 승인하려는 상품(원본 목록이 바뀌었으면 경고가 아니라 오류)"""
    cfg = cfg or ds_config.load()
    errs, warns = [], []
    lim = int(cfg['spec_max_text_len'])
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


def preview_job(pid, prod, catalog, cfg=None):
    cfg = cfg or ds_config.load()
    e = catalog.get(pid)
    if not isinstance(e, dict): raise EditableError('카탈로그에 없는 상품: %s' % pid)
    src = ds_spec.entry_source(e)
    texts = [{'name': f['name'], 'text': long_sample(f, cfg)} for f in prod.get('fields') or [] if f.get('editable')]
    al = {f['name']: f.get('align') or f.get('detected_align') for f in prod.get('fields') or []
          if f.get('editable') and (f.get('align') or f.get('detected_align')) in ALIGNS}
    if al: src['text_align'] = al
    if src['type'] == 'psd' and e.get('render'): src['render'] = e['render']
    return {'job_id': 'DS-%s-%s' % (datetime.date.today().strftime('%Y%m%d'), 'E' + hashlib.sha256(pid.encode()).hexdigest()[:11].upper()),
            'source': src, 'edits': {'texts': texts, 'images': []}, 'print': {'bleed_mm': 0}}


def run_preview(pid, prod, catalog, out):
    job = preview_job(pid, prod, catalog)
    os.makedirs(out, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='dse_') as td:
        jp, rp = os.path.join(td, 'job.json'), os.path.join(td, 'r.json')
        with open(jp, 'w', encoding='utf8') as f: json.dump(job, f, ensure_ascii=False)
        r = subprocess.run([sys.executable, '-I', os.path.join(HERE, 'render_job.py'), jp, '--preview', '--out', out, '--result-json', rp],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=1800)
        try:
            with open(rp, encoding='utf8') as f: res = json.load(f)
        except (OSError, ValueError):
            raise EditableError('미리보기 렌더가 결과 없이 끝났습니다: %s' % r.stdout.decode('utf8', 'replace')[-300:])
    return job, res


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
