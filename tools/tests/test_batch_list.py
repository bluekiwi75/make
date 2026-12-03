"""A50(D41 3단계): ds_batch.py run --list 파일 — 상품 번호 또는 원본 경로 목록에 있는 파일만 변환한다.

- 목록에 없는 파일은 건드리지 않는다(상태 pending 그대로).
- 상품 번호는 파일 이름 줄기(같은 번호의 AI·PSD 둘 다), 경로는 그 파일 하나(절대·scan 때 준 경로·원본 폴더 기준 상대).
- 목록에 있으나 scan 결과에 없는 항목, 이미 처리된 항목을 보고한다. 빈 줄·# 줄 무시, CSV면 첫 칸, 머리줄 무시.
- --ext·--limit과 함께 쓸 수 있다. 목록 파일을 못 읽으면 종료 코드 1.
"""
import os, sqlite3, subprocess, sys

import pytest

import ds_batch
import make_fixtures

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run(*args, ok=True):
    r = subprocess.run([sys.executable, '-I', os.path.join(TOOLS, 'ds_batch.py')] + [str(a) for a in args],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=600)
    out = r.stdout.decode('utf8', 'replace')
    assert (r.returncode == 0) == ok, out
    return out


def states(db):
    return {os.path.basename(p): s for p, s in sqlite3.connect(str(db)).execute('SELECT path,status FROM files')}


@pytest.fixture
def src(tmp_path):
    s = tmp_path / 'src'
    (s / 'sub').mkdir(parents=True)
    for n in ('A1', 'B2', 'C3'):
        make_fixtures.make_ai(str(s / (n + '.ai')))
    make_fixtures.make_ai(str(s / 'sub' / 'D4.ai'))
    make_fixtures.make_ai(str(s / 'sub' / 'A1.ai'))           # 같은 상품 번호가 다른 폴더에도(둘 다 대상)
    db = tmp_path / 'ds.sqlite'
    run('scan', s, '--db', db)
    return s, db


def test_list_limits_targets_and_reports_missing(src, tmp_path):
    s, db = src
    lst = tmp_path / 'top.txt'
    lst.write_text('# 상위 상품\n상품번호\nA1\n\n%s\nZZ9\nsub/../nothing.ai\n' % (s / 'sub' / 'D4.ai'), encoding='utf8')
    out = run('run', s, tmp_path / 'out', '--db', db, '--workers', 1, '--list', lst)
    assert '항목 4개 → 파일 3개 일치, 이번 변환 대상 3개' in out
    assert '목록에 있으나 scan 결과에 없는 항목 2개' in out and 'ZZ9' in out
    st = sqlite3.connect(str(db)).execute('SELECT path,status FROM files').fetchall()
    done = sorted(os.path.relpath(p, s) for p, x in st if x != 'pending')
    assert done == ['A1.ai', 'sub/A1.ai', 'sub/D4.ai']
    assert states(db)['B2.ai'] == 'pending' and states(db)['C3.ai'] == 'pending'      # 목록 밖은 그대로
    # 다시 돌리면 이미 처리된 것을 알리고 아무것도 변환하지 않음
    out = run('run', s, tmp_path / 'out', '--db', db, '--workers', 1, '--list', lst)
    assert '이번 변환 대상 0개' in out and '이미 처리된 파일 3개' in out


def test_list_csv_relative_path_and_limit(src, tmp_path):
    s, db = src
    lst = tmp_path / 'l.csv'
    lst.write_text('path,메모\nC3.ai,상대 경로\nB2,번호\n', encoding='utf-8-sig')
    out = run('run', s, tmp_path / 'out', '--db', db, '--workers', 1, '--list', lst, '--limit', 1)
    assert '항목 2개 → 파일 2개 일치' in out and '변환 대상 1개' in out
    assert sum(1 for v in states(db).values() if v != 'pending') == 1


def test_list_file_missing_exits_1(src, tmp_path):
    s, db = src
    out = run('run', s, tmp_path / 'out', '--db', db, '--list', tmp_path / 'none.txt', ok=False)
    assert '목록 파일을 읽지 못했습니다' in out
    assert set(states(db).values()) == {'pending'}


def test_read_list_rules(tmp_path):
    p = tmp_path / 'x.txt'
    p.write_text('﻿product_id\n A1 \n#x\nA1\n"B,2",y\n/abs/C.ai\n', encoding='utf8')
    assert ds_batch.read_list(str(p)) == ['A1', 'B,2', '/abs/C.ai']
