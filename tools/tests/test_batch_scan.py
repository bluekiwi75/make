"""PLAN A02: ds_batch scan/run/report 실태 조사 확장 시험 (합성 파일만 사용)."""
import json, os, sqlite3, subprocess, sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
for p in (TOOLS, HERE):
    if p not in sys.path: sys.path.insert(0, p)

import ds_batch  # noqa: E402
import test_batch_synth as synth  # noqa: E402

OLD_SCHEMA = """CREATE TABLE files(
  path TEXT PRIMARY KEY, ext TEXT, kind TEXT, size INTEGER, status TEXT DEFAULT 'pending',
  note TEXT, secs REAL, paths INTEGER, texts INTEGER, rasters INTEGER, fonts TEXT, out_id TEXT, updated REAL)"""


def cli(*args):
    r = subprocess.run([sys.executable, '-I', os.path.join(TOOLS, 'ds_batch.py')] + [str(a) for a in args],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=600)
    out = r.stdout.decode('utf8', 'replace')
    assert r.returncode == 0, out
    return out


@pytest.mark.parametrize('mode,size,ppi', [('RGB', (600, 200), 300), ('CMYK', (300, 300), 150), ('RGB', (800, 120), 72)])
def test_psd_header_matches(tmp_path, mode, size, ppi):
    p = synth.make_psd(str(tmp_path / 'x.psd'), size=size, mode=mode, ppi=ppi, n_layers=3)
    h = ds_batch.psd_header(p)
    assert h['mode'] == mode and h['px'] == list(size) and h['ppi'] == ppi and h['depth'] == 8
    assert h['layers_raw'] == 3


def test_psd_header_rejects_non_psd(tmp_path):
    p = tmp_path / 'bad.psd'; p.write_bytes(b'not a psd' * 5)
    assert ds_batch.psd_header(str(p)) is None


def test_work_psd_meta_and_hidden_group(tmp_path):
    """C5: 숨긴 그룹 안의 레이어는 편집기 JSON에 들어가지 않는다. 색 모드·ppi·화소 크기가 기대값과 같다."""
    p = synth.make_psd(str(tmp_path / 'h.psd'), size=(600, 200), mode='CMYK', ppi=150, n_layers=2, hidden_group=True)
    out = tmp_path / 'out'
    for d in ('layers', 'preview', 'assets'): (out / d).mkdir(parents=True)
    st, note, info = ds_batch.work_psd(p, str(out), 'oid1', 4.0)
    names = [l['name'] for l in json.load(open(out / 'layers' / 'oid1.json', encoding='utf8'))['layers']]
    assert 'in_hidden' not in names and 'layer0' in names
    m = info['meta']
    assert m['mode'] == 'CMYK' and m['ppi'] == 150 and m['px'] == [600, 200]
    assert m['hidden'] == 1 and m['groups'] == 1 and m['layers'] == 3
    assert m['tac_p99'] is not None and 0 <= m['tac_p99'] <= 400


def test_cmyk_psd_tac(tmp_path):
    """잉크 총량(D05) 근사: 화면 전체가 C100인 CMYK PSD는 약 100%, 흰 바탕만 있으면 0%."""
    from psd_tools import PSDImage
    from psd_tools.api.layers import PixelLayer
    from PIL import Image
    out = tmp_path / 'out'
    for d in ('layers', 'preview', 'assets'): (out / d).mkdir(parents=True)
    psd = PSDImage.new('CMYK', (200, 100), color=255)
    psd.append(PixelLayer.frompil(Image.new('CMYK', (200, 100), (255, 0, 0, 0)), psd, 'c100'))
    psd.save(str(tmp_path / 'c.psd'))
    _, _, info = ds_batch.work_psd(str(tmp_path / 'c.psd'), str(out), 'c', 4.0)
    assert abs(info['meta']['tac_p99'] - 100) <= 1
    _, _, info = ds_batch.work_psd(synth.make_psd(str(tmp_path / 'w.psd'), mode='CMYK', n_layers=0), str(out), 'w', 4.0)
    assert info['meta']['tac_p99'] <= 1


def test_old_db_gets_new_columns(tmp_path):
    """기존 DB(새 열 없음)로 실행해도 오류 없이 열이 추가되고 기존 행·상태가 유지된다."""
    src = tmp_path / 'src'; src.mkdir()
    p = synth.make_psd(str(src / 'P1.psd'), mode='RGB', ppi=300)
    db = tmp_path / 'old.sqlite'
    con = sqlite3.connect(db); con.execute(OLD_SCHEMA)
    con.execute("INSERT INTO files(path,ext,kind,size,status,fonts) VALUES(?,?,?,?,?,?)", (p, 'psd', 'psd', os.path.getsize(p), 'ok', '[]'))
    con.commit(); con.close()
    cli('scan', src, '--db', db)
    con = sqlite3.connect(db)
    cols = {r[1] for r in con.execute('PRAGMA table_info(files)')}
    assert {'stem', 'hdr', 'meta'} <= cols
    status, hdr, stem = con.execute('SELECT status,hdr,stem FROM files').fetchone()
    assert status == 'ok' and stem == 'P1' and json.loads(hdr)['ppi'] == 300
    out = tmp_path / 'out'
    rep = cli('report', out, '--db', db)                         # meta 없는 옛 성공 건이 있어도 보고서가 나온다
    assert 'report.html' in rep
    assert '--resurvey' in (out / 'report.html').read_text(encoding='utf8')


@pytest.fixture(scope='module')
def flow(tmp_path_factory):
    """합성 폴더 60개로 scan → run --pilot 40 → run(나머지) → report 전체 흐름"""
    base = tmp_path_factory.mktemp('flow')
    src, out, db = base / 'src', base / 'out', base / 'ds.sqlite'
    exp = synth.make_tree(str(src), 60, seed=11)
    s1 = cli('scan', src, '--db', db)
    s2 = cli('run', src, out, '--db', db, '--pilot', 40, '--workers', 2, '--psd-workers', 1)
    s3 = cli('run', src, out, '--db', db, '--workers', 2, '--psd-workers', 1)
    s4 = cli('report', out, '--db', db)
    return dict(exp=exp, src=src, out=out, db=db, logs=(s1, s2, s3, s4),
                survey=json.load(open(out / 'survey.json', encoding='utf8')),
                html=(out / 'report.html').read_text(encoding='utf8'))


def test_flow_scan_counts(flow):
    f = flow['survey']['facts']; e = flow['exp']
    assert f['ai'] == e['ai'] and f['psd'] == e['psd']
    assert f['psd_modes'].get('CMYK', 0) == e['cmyk']             # 머리 정보로 센 CMYK 수 = 만든 수
    assert 'PSD 색 모드(머리 정보)' in flow['logs'][0]


def test_flow_pairs_and_ratio(flow):
    f = flow['survey']['facts']
    assert f['pairs'] == flow['exp']['pairs'] > 0
    assert f['pairs_compared'] == f['pairs'] and f['pairs_same_ratio'] == f['pairs']   # 180×60mm AI ↔ 900×300px PSD


def test_flow_report_tables(flow):
    h = flow['html']
    for t in ('결정 점검 요약', 'PSD 색 모드', 'PSD 저장 ppi 분포', 'PSD 화소 크기(긴 변)', 'PSD 실제 크기', 'PSD 레이어 수',
              '글자 레이어 있음', '스마트 오브젝트 있음', '레이어 효과 있음', '마스크 있음',
              'AI 작업 영역(아트보드) 크기', '작업 영역 밖에 그림 있음', 'AI 글자 수', '래스터 그림 포함', '별색',
              '글꼴 이름별 사용 파일 수', '같은 이름줄기의 AI·PSD 짝', '상태별 개수', '실패 사유 상위 10', 'AI 판'):
        assert t in h, t
    assert str(flow['src']) not in h                              # 보고서 본문에 원본 경로를 싣지 않는다


def test_flow_statuses(flow):
    f = flow['survey']['facts']
    st = f['status']
    assert sum(v for k, v in st.items() if k.endswith('/pending')) == 0
    assert f['done'] + st.get('ai/skip', 0) + st.get('psd/skip', 0) == f['ai'] + f['psd']
    con = sqlite3.connect(flow['db'])
    # 실패·건너뜀(또는 빈 옛 AI의 "추출된 객체 없음")은 일부러 넣은 깨진 파일뿐이다(CMYK PSD도 변환되어야 함)
    nbad = con.execute("SELECT COUNT(*) FROM files WHERE status IN ('fail','skip') OR note='추출된 객체 없음'").fetchone()[0]
    assert nbad == flow['exp']['broken']
    bad = con.execute("SELECT COUNT(*) FROM files WHERE status IN ('ok','partial') AND meta IS NULL").fetchone()[0]
    assert bad == 0
    outl = con.execute("SELECT COUNT(*) FROM files WHERE ext='ai' AND json_extract(meta,'$.chars')=0 AND json_extract(meta,'$.paths')>0").fetchone()[0]
    assert outl == flow['exp']['outlined'] == f['ai_outlined']


def test_flow_pilot_sampled_subset(flow):
    import re
    n = int(re.search(r'변환 대상 (\d+)개', flow['logs'][1]).group(1))
    assert 37 <= n <= 43                                          # 확장자 비율대로 약 40개
