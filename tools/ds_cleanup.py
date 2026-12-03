#!/usr/bin/env python3
"""디스(DS) 로컬 보관 정리 (PLAN A18, DECISIONS D10). 표준 라이브러리만 씁니다.

  python3 -I tools/ds_cleanup.py --out endprintfile            # 시험 실행(기본): 지울 목록과 용량만 출력, 아무것도 바꾸지 않음
  python3 -I tools/ds_cleanup.py --out endprintfile --apply    # 실제 실행
  python3 -I tools/ds_cleanup.py init --out endprintfile       # 표식 파일(.ds_endprintfile) 만들기(빈 폴더 또는 결과 폴더 구조일 때만)

규칙 (기간은 환경변수로)
  1단계: 발급 후 DS_KEEP_PDF_DAYS(30)일 지난 print.pdf·print_HOLD.pdf -> 같은 폴더의 .trash/ 로 옮김(옮긴 시각 기록)
  2단계: .trash/에 옮긴 지 DS_TRASH_HOURS(24)시간 지난 파일 -> 실제 삭제
  편집 내용: 발급 후 DS_KEEP_EDITS_DAYS(90)일 지난 job.json -> 글자·그림 번호를 지운 축약본으로 바꿈
  meta.json(발급 기록)과 reissue.json은 남긴다.

안전장치 (데이터 손실 위험 항목)
  - --out 폴더에 표식 파일 .ds_endprintfile(일반 파일)이 없으면 실행을 거부한다(원본 폴더를 잘못 주는 사고 방지).
  - --out 자체나 그 안의 심볼릭 링크는 따라가지 않는다(폴더 링크는 건너뛰고, 파일 링크는 지우지 않음).
  - 건드리는 것은 --out/YYYY/MM/<작업번호>/ 안의 정해진 이름(print.pdf, print_HOLD.pdf, job.json, .trash/의 그 파일들)뿐이다.
    모든 대상은 실제 경로가 --out 안인지 다시 확인한다.
  - 발급 시각은 meta.json의 created. 읽을 수 없으면 그 폴더는 건너뛴다(추측해서 지우지 않음).
"""
import argparse, datetime, json, os, re, stat, sys, tempfile, time

MARKER = '.ds_endprintfile'
TRASH = '.trash'
TRASH_STAMP = '.trashed_at'          # .trash/ 안: {"파일 이름": 옮긴 시각(epoch)}
PDF_NAMES = ('print.pdf', 'print_HOLD.pdf')
YEAR_RE, MONTH_RE = re.compile(r'\d{4}'), re.compile(r'\d{2}')
JOB_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}')     # ds_spec.SAFE_JOB_ID_RE와 같음


class Refuse(Exception):
    """실행 거부(아무것도 바꾸지 않음)"""


def _env_num(name, default):
    v = os.environ.get(name)
    if v is None or v.strip() == '':
        return float(default)
    try:
        x = float(v)
    except ValueError:
        raise Refuse('%s 값이 숫자가 아닙니다' % name)
    if x < 0:
        raise Refuse('%s 값은 0 이상이어야 합니다' % name)
    return x


def load_cfg():
    return {'pdf_days': _env_num('DS_KEEP_PDF_DAYS', 30), 'trash_hours': _env_num('DS_TRASH_HOURS', 24),
            'edits_days': _env_num('DS_KEEP_EDITS_DAYS', 90)}


def _is_regular(path):
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
    except OSError:
        return False


def _is_real_dir(path):
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode)
    except OSError:
        return False


def check_root(out):
    """정리 대상 폴더 확인 -> 실제 경로. 문제가 있으면 Refuse"""
    if not isinstance(out, str) or not out:
        raise Refuse('--out 을 주세요')
    ab = os.path.abspath(out)
    if os.path.islink(ab):
        raise Refuse('--out 이 심볼릭 링크입니다(따라가지 않음): %s' % out)
    if not _is_real_dir(ab):
        raise Refuse('--out 폴더가 없습니다: %s' % out)
    root = os.path.realpath(ab)
    if root in ('/', os.path.realpath(os.path.expanduser('~'))):
        raise Refuse('최상위·홈 폴더는 정리 대상이 될 수 없습니다')
    if not _is_regular(os.path.join(root, MARKER)):
        raise Refuse('표식 파일(%s)이 없는 폴더입니다. endprintfile 폴더가 맞으면 `ds_cleanup.py init --out 폴더`로 만드세요: %s'
                     % (MARKER, out))
    return root


def _inside(path, root):
    rp = os.path.realpath(path)
    return os.path.commonpath([rp, root]) == root


def _parse_time(s):
    if not isinstance(s, str):
        return None
    try:
        d = datetime.datetime.fromisoformat(s)
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.astimezone()
    return d.timestamp()


def _atomic_json(path, obj):
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix='.tmp_', suffix='.json')
    try:
        with os.fdopen(fd, 'w', encoding='utf8') as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
            f.flush(); os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try: os.remove(tmp)
        except OSError: pass
        raise


def job_folders(root, notes):
    """root/YYYY/MM/<작업번호> (실제 폴더만, 링크는 건너뜀)"""
    for y in sorted(os.listdir(root)):
        yp = os.path.join(root, y)
        if not YEAR_RE.fullmatch(y):
            continue
        if not _is_real_dir(yp):
            if os.path.islink(yp): notes.append('링크 건너뜀: %s' % os.path.relpath(yp, root))
            continue
        for m in sorted(os.listdir(yp)):
            mp = os.path.join(yp, m)
            if not MONTH_RE.fullmatch(m):
                continue
            if not _is_real_dir(mp):
                if os.path.islink(mp): notes.append('링크 건너뜀: %s' % os.path.relpath(mp, root))
                continue
            for j in sorted(os.listdir(mp)):
                jp = os.path.join(mp, j)
                if not JOB_RE.fullmatch(j):
                    continue
                if not _is_real_dir(jp):
                    if os.path.islink(jp): notes.append('링크 건너뜀: %s' % os.path.relpath(jp, root))
                    continue
                if _inside(jp, root):
                    yield jp


def redact_job(job):
    """job.json 축약본: 편집한 글자·그림 번호(파일)를 지우고 레이어 이름만 남긴다"""
    ed = job.get('edits') if isinstance(job.get('edits'), dict) else {}
    out = {k: job[k] for k in ('job_id', 'print', 'size') if k in job}
    src = job.get('source')
    if isinstance(src, dict) and src.get('type') in ('ai', 'psd'):
        out['source'] = {'type': src['type']}
    out['edits'] = {
        'texts': [{'name': t.get('name')} for t in ed.get('texts') or [] if isinstance(t, dict)],
        'images': [{'name': i.get('name')} for i in ed.get('images') or [] if isinstance(i, dict)]}
    out['redacted'] = datetime.datetime.now().astimezone().isoformat(timespec='seconds')
    return out


def plan(root, cfg, now):
    """-> (할 일 목록, 메모). 할 일: (종류, 경로, 바이트) 종류 = trash | delete | redact"""
    acts, notes = [], []
    for jp in job_folders(root, notes):
        rel = os.path.relpath(jp, root)
        meta_p = os.path.join(jp, 'meta.json')
        try:
            if not _is_regular(meta_p): raise ValueError
            with open(meta_p, encoding='utf8') as f:
                created = _parse_time(json.load(f).get('created'))
        except (OSError, ValueError, AttributeError):
            created = None
        if created is None:
            notes.append('발급 시각을 알 수 없어 건너뜀: %s' % rel)
            continue
        age = now - created
        if age >= cfg['pdf_days'] * 86400:
            for n in PDF_NAMES:
                p = os.path.join(jp, n)
                if os.path.islink(p):
                    notes.append('링크라 건드리지 않음: %s' % os.path.join(rel, n))
                elif _is_regular(p) and _inside(p, root):
                    acts.append(('trash', p, os.lstat(p).st_size))
        # 2단계: 휴지통
        tp = os.path.join(jp, TRASH)
        if os.path.islink(tp):
            notes.append('링크라 건드리지 않음: %s' % os.path.join(rel, TRASH))
        elif _is_real_dir(tp):
            stamps = _read_stamps(tp)
            for n in PDF_NAMES:
                p = os.path.join(tp, n)
                if os.path.islink(p):
                    notes.append('링크라 건드리지 않음: %s' % os.path.join(rel, TRASH, n))
                elif _is_regular(p) and _inside(p, root):
                    t = stamps.get(n)
                    if not isinstance(t, (int, float)):
                        notes.append('옮긴 시각 기록이 없어 지우지 않음: %s' % os.path.join(rel, TRASH, n))
                    elif now - t >= cfg['trash_hours'] * 3600:
                        acts.append(('delete', p, os.lstat(p).st_size))
        if age >= cfg['edits_days'] * 86400:
            p = os.path.join(jp, 'job.json')
            if os.path.islink(p):
                notes.append('링크라 건드리지 않음: %s' % os.path.join(rel, 'job.json'))
            elif _is_regular(p) and _inside(p, root):
                try:
                    with open(p, encoding='utf8') as f:
                        job = json.load(f)
                except (OSError, ValueError):
                    job = None
                if isinstance(job, dict) and 'redacted' not in job:
                    acts.append(('redact', p, os.lstat(p).st_size))
    return acts, notes


def _read_stamps(tp):
    p = os.path.join(tp, TRASH_STAMP)
    if not _is_regular(p):
        return {}
    try:
        with open(p, encoding='utf8') as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def apply(root, acts, now, log):
    done = 0
    for kind, p, size in acts:
        # 실행 직전에 다시 확인(계획과 실행 사이에 링크로 바뀌었을 수 있음)
        if not _is_regular(p) or not _inside(p, root) or not _inside(os.path.dirname(p), root):
            log('  건너뜀(상태가 바뀜): %s' % os.path.relpath(p, root))
            continue
        if kind == 'trash':
            jp = os.path.dirname(p)
            tp = os.path.join(jp, TRASH)
            if os.path.lexists(tp) and not _is_real_dir(tp):
                log('  건너뜀(.trash가 폴더가 아님): %s' % os.path.relpath(jp, root)); continue
            os.makedirs(tp, exist_ok=True)
            name = os.path.basename(p)
            dst = os.path.join(tp, name)
            if os.path.lexists(dst):
                log('  건너뜀(휴지통에 같은 이름이 있음): %s' % os.path.relpath(dst, root)); continue
            stamps = _read_stamps(tp)
            stamps[name] = now
            _atomic_json(os.path.join(tp, TRASH_STAMP), stamps)   # 시각을 먼저 기록
            os.rename(p, dst)                                     # 같은 폴더 안 이름 바꾸기(링크를 따라가지 않음)
        elif kind == 'delete':
            os.unlink(p)
            tp = os.path.dirname(p)
            stamps = _read_stamps(tp)
            stamps.pop(os.path.basename(p), None)
            if stamps:
                _atomic_json(os.path.join(tp, TRASH_STAMP), stamps)
            else:
                sp = os.path.join(tp, TRASH_STAMP)
                if _is_regular(sp): os.unlink(sp)
                try: os.rmdir(tp)          # 빈 휴지통만
                except OSError: pass
        elif kind == 'redact':
            with open(p, encoding='utf8') as f:
                job = json.load(f)
            _atomic_json(p, redact_job(job))
        done += 1
    return done


def fmt_size(n):
    for u in ('B', 'KB', 'MB', 'GB'):
        if n < 1024 or u == 'GB':
            return ('%d%s' % (n, u)) if u == 'B' else ('%.1f%s' % (n, u))
        n /= 1024.0


def run(out, do_apply=False, now=None, cfg=None, log=print):
    """-> 처리(또는 예정) 건수. Refuse면 아무것도 바꾸지 않는다"""
    root = check_root(out)
    cfg = cfg or load_cfg()
    now = time.time() if now is None else now
    acts, notes = plan(root, cfg, now)
    names = {'trash': '휴지통으로', 'delete': '삭제', 'redact': '편집 내용 지움'}
    for kind in ('trash', 'delete', 'redact'):
        sel = [a for a in acts if a[0] == kind]
        if not sel:
            continue
        log('%s: %d건, %s' % (names[kind], len(sel), fmt_size(sum(a[2] for a in sel))))
        for _, p, size in sel:
            log('  %s (%s)' % (os.path.relpath(p, root), fmt_size(size)))
    for n in notes:
        log('메모:', n)
    if not acts:
        log('정리할 것이 없습니다')
    if not do_apply:
        log('(시험 실행: 아무것도 바꾸지 않았습니다. 실제로 하려면 --apply)')
        return len(acts)
    n = apply(root, acts, now, log)
    log('완료: %d건 처리' % n)
    return n


def init(out, log=print):
    """표식 파일 만들기. 빈 폴더이거나, 결과 폴더 구조(YYYY 폴더와 점으로 시작하는 항목)만 있을 때만"""
    ab = os.path.abspath(out)
    if os.path.islink(ab):
        raise Refuse('--out 이 심볼릭 링크입니다')
    if not os.path.exists(ab):
        os.makedirs(ab)
    if not _is_real_dir(ab):
        raise Refuse('--out 이 폴더가 아닙니다')
    odd = [n for n in os.listdir(ab) if not (n.startswith('.') or (YEAR_RE.fullmatch(n) and _is_real_dir(os.path.join(ab, n))))]
    if odd:
        raise Refuse('결과 폴더 구조가 아닌 항목이 있어 표식을 만들지 않습니다(원본 폴더일 수 있음): %s' % ', '.join(sorted(odd)[:5]))
    mk = os.path.join(ab, MARKER)
    if os.path.lexists(mk) and not _is_regular(mk):
        raise Refuse('표식 이름의 항목이 일반 파일이 아닙니다')
    with open(mk, 'w', encoding='utf8') as f:
        f.write('디스 endprintfile 폴더 표식 (ds_cleanup.py가 확인). 이 파일을 다른 폴더로 옮기지 마세요.\n')
    log('표식을 만들었습니다: %s' % mk)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ['init']:
        ap = argparse.ArgumentParser(prog='ds_cleanup.py init')
        ap.add_argument('--out', required=True)
        a = ap.parse_args(argv[1:])
        try:
            init(a.out)
        except Refuse as e:
            print('거부:', e); return 2
        return 0
    ap = argparse.ArgumentParser(description='디스 로컬 보관 정리 (기본은 시험 실행)')
    ap.add_argument('--out', required=True, help='endprintfile 폴더(표식 파일 필요)')
    g = ap.add_mutually_exclusive_group()
    g.add_argument('--dry-run', action='store_true', help='지울 목록과 용량만 출력(기본)')
    g.add_argument('--apply', action='store_true', help='실제로 옮기고 지움')
    a = ap.parse_args(argv)
    try:
        run(a.out, do_apply=a.apply)
    except Refuse as e:
        print('거부:', e); return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
