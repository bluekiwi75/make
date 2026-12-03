"""디스(DS) 시험 공통 준비 (PLAN A01).

- 합성 시험 파일은 세션마다 임시 폴더에 새로 만든다(make_fixtures.py). 실제 원본은 쓰지 않는다.
- 외부 프로그램(Ghostscript, poppler, Chromium)이 없으면 해당 시험은 건너뛰고, 그 사실이
  pytest 출력의 건너뜀 요약(-rs, pytest.ini)에 보인다.
- Chromium 경로는 환경변수 DS_CHROMIUM(없으면 playwright 기본 위치)으로 준다.
"""
import functools, json, os, re, shutil, subprocess, sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
REPO = os.path.dirname(TOOLS)
for p in (TOOLS, HERE):
    if p not in sys.path: sys.path.insert(0, p)

import make_fixtures  # noqa: E402


def have(*cmds):
    return all(shutil.which(c) for c in cmds)


@functools.lru_cache(maxsize=1)
def chromium_reason():
    """Chromium을 쓸 수 없으면 그 이유, 쓸 수 있으면 None"""
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return 'playwright 파이썬 패키지 없음'
    exe = os.environ.get('DS_CHROMIUM') or None
    if exe and not os.path.exists(exe):
        return 'DS_CHROMIUM 경로에 Chromium 없음: %s' % exe
    try:
        with sync_playwright() as pw:
            pw.chromium.launch(executable_path=exe).close()
    except Exception as e:
        return 'Chromium 실행 실패: %s' % str(e).splitlines()[0][:120]
    return None


needs_gs = pytest.mark.skipif(not have('gs'), reason='Ghostscript(gs) 없음')
needs_poppler = pytest.mark.skipif(not have('pdffonts', 'pdfimages'), reason='poppler-utils(pdffonts/pdfimages) 없음')
needs_render = pytest.mark.skipif(not have('gs', 'pdffonts', 'pdfimages'), reason='렌더에 필요한 gs 또는 poppler-utils 없음')


def require_chromium():
    r = chromium_reason()
    if r: pytest.skip('PSD 렌더 건너뜀: ' + r)


@pytest.fixture(scope='session')
def fx(tmp_path_factory):
    """합성 시험 파일 dict: ai, psd, type3, asset, psd_has_text"""
    try:
        return make_fixtures.make_all(str(tmp_path_factory.mktemp('fixtures')))
    except SystemExit as e:
        pytest.skip('합성 시험 파일을 만들지 못함: %s' % e)


def run_render(job, tmp, env=None, name='job.json'):
    """render_job.py를 별도 프로세스로 실행. -> (종료 코드, 출력, meta 또는 None, 결과 폴더 또는 None)"""
    tmp = str(tmp)
    jp = os.path.join(tmp, name)
    with open(jp, 'w', encoding='utf8') as f: json.dump(job, f, ensure_ascii=False)
    out = os.path.join(tmp, 'out')
    e = dict(os.environ)
    if env: e.update(env)
    r = subprocess.run([sys.executable, '-I', os.path.join(TOOLS, 'render_job.py'), jp, '--out', out],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=e, timeout=600)
    text = r.stdout.decode('utf8', 'replace')
    m = re.search(r'^작업 \S+: \S+ \([\d.]+초\) -> (.+)$', text, re.M)
    folder = m.group(1).strip() if m else None
    meta = None
    if folder and os.path.exists(os.path.join(folder, 'meta.json')):
        with open(os.path.join(folder, 'meta.json'), encoding='utf8') as f: meta = json.load(f)
    return r.returncode, text, meta, folder


def ai_job(fx, **kw):
    job = {'source': {'type': 'ai', 'path': fx['ai']},
           'edits': {'texts': [{'name': '텍스트 1', 'text': '커피 한잔의 여유'}]},
           'print': {'bleed_mm': 0}}
    job.update(kw)
    return job


def psd_job(fx, **kw):
    job = {'source': {'type': 'psd', 'path': fx['psd']},
           'edits': {'texts': [{'name': 'title', 'text': '여름 세일'}] if fx['psd_has_text'] else [],
                     'images': [{'name': 'photo', 'file': fx['asset']}]},
           'print': {'bleed_mm': 0}}
    job.update(kw)
    return job
