"""A09: 발급번호와 문서 정보(D18, 2.4) — 발급번호 형식, PDF 문서 정보, 개인정보·원본 경로 제거, 최종 파일 해시"""
import hashlib, os, re, shutil, zlib

import pytest

import ds_config
import ds_spec
import make_fixtures
from conftest import needs_render, psd_job, require_chromium, run_render

ISSUE = 'DS-20261203-0123456789AB'
MEMBER = ['M98765432', '김회원비밀', 'secret.member@example.com']     # 회원 번호·이름·이메일(가짜)


def test_new_issue_id_format():
    ids = {ds_spec.new_issue_id() for _ in range(200)}
    assert len(ids) == 200
    assert all(re.fullmatch(r'DS-\d{8}-[0-9A-F]{12}', i) for i in ids)
    assert ds_spec.is_issue_id('DS-20261203-0123456789AB-R2')
    assert ds_spec.is_known_job_id('J20261203-ABCD1234')          # 옛 번호도 조회 가능
    assert not ds_spec.is_known_job_id('DS-20261203-0123456789ab')  # 소문자 아님
    assert not ds_spec.is_known_job_id('../DS-20261203-0123456789AB')


def all_pdf_text(path):
    """PDF 원본 바이트 + 압축을 푼 모든 스트림 (문자열 검색용)"""
    raw = open(path, 'rb').read()
    chunks = [raw]
    from pypdf import PdfReader
    r = PdfReader(path)
    for i in range(1, int(r.trailer.get('/Size', 0))):
        try:
            o = r.get_object(i)
        except Exception:
            continue
        if o is None: continue
        try:
            if hasattr(o, 'get_data'): chunks.append(o.get_data())
        except Exception:
            pass
    # 혹시 pypdf가 놓친 Flate 스트림도 직접 풀어 본다
    for m in re.finditer(rb'stream\r?\n', raw):
        try: chunks.append(zlib.decompressobj().decompress(raw[m.end():m.end() + 5_000_000]))
        except Exception: pass
    return b'\n'.join(chunks)


def forms(s):
    """문자열이 PDF 안에 들어갈 수 있는 여러 인코딩"""
    out = {s.encode('utf8'), s.encode('utf-16-be')}
    try: out.add(s.encode('latin1'))
    except UnicodeEncodeError: pass
    out.add(s.encode('utf-16-be').hex().encode()); out.add(s.encode('utf-16-be').hex().upper().encode())
    if '\\' in s: out.add(s.replace('\\', '\\\\').encode('utf8'))
    return out


def assert_clean(pdf, forbidden):
    blob = all_pdf_text(pdf)
    for s in forbidden:
        for f in forms(s):
            assert f not in blob, '결과 PDF에 남으면 안 되는 문자열: %r' % s


def secret_copy(fx, tmp_path, key, ext):
    """원본 파일 이름·경로에도 표시 문자열이 들어가게 복사"""
    d = tmp_path / 'HongGildongSecret_src'
    d.mkdir(exist_ok=True)
    p = d / (make_fixtures.SECRET_FILENAME + ext)
    shutil.copy(fx[key], p)
    return str(p)


@needs_render
def test_ai_issue_info_and_no_private_data(fx, tmp_path):
    src = secret_copy(fx, tmp_path, 'ai', '.ai')
    # 원본에는 제작자 이름·PC 경로가 실제로 들어 있다(시험 전제 확인)
    for s in (make_fixtures.SECRET_AUTHOR, make_fixtures.SECRET_PATH):
        with pytest.raises(AssertionError):
            assert_clean(src, [s])                 # 검사 방법이 원본의 개인정보를 실제로 찾아낸다
    job = {'job_id': ISSUE, 'sub': MEMBER[0], 'member': {'name': MEMBER[1], 'email': MEMBER[2]},
           'source': {'type': 'ai', 'path': src}, 'edits': {'texts': [{'name': '텍스트 1', 'text': '커피 한잔의 여유'}]}}
    rc, out, meta, folder = run_render(job, tmp_path)
    assert rc == 0, out
    pdf = os.path.join(folder, 'print.pdf')
    from pypdf import PdfReader
    r = PdfReader(pdf)
    info = dict(r.metadata)
    assert info['/Title'] == ISSUE and info['/Creator'] == 'DS' and info['/Producer'].startswith('DS')
    assert info['/CreationDate'].startswith('D:20')
    # /Trapped=/False는 PDF/X 조건(A06)으로 추가됨 — 개인정보가 아니다
    assert set(info) == {'/Title', '/Creator', '/Producer', '/CreationDate', '/ModDate', '/Trapped'}
    assert info['/Trapped'] == '/False'
    assert '/Metadata' not in r.trailer['/Root']                       # 원본 XMP 없음
    assert not any(k in r.pages[0] for k in ('/PieceInfo', '/Metadata', '/Thumb', '/LastModified'))
    assert_clean(pdf, make_fixtures.SECRET_STRINGS + MEMBER + [src, os.path.basename(src), str(tmp_path)])
    # meta: 발급번호, 렌더 버전, 프로파일, 최종 파일 기준 해시
    assert meta['issue_id'] == ISSUE and meta['render_version'] == ds_config.RENDER_VERSION
    assert meta['profile'] == ds_config.print_profile(ds_config.load())
    assert meta['sha256'] == hashlib.sha256(open(pdf, 'rb').read()).hexdigest()


@needs_render
def test_psd_issue_info_and_no_private_data(fx, tmp_path):
    require_chromium()
    src = secret_copy(fx, tmp_path, 'psd', '.psd')
    job = psd_job(fx, job_id=ISSUE, sub=MEMBER[0])
    job['source']['path'] = src
    rc, out, meta, folder = run_render(job, tmp_path)
    assert rc == 0, out
    pdf = os.path.join(folder, 'print.pdf')
    from pypdf import PdfReader
    assert PdfReader(pdf).metadata['/Title'] == ISSUE
    assert_clean(pdf, MEMBER + [src, os.path.basename(src), make_fixtures.SECRET_FILENAME, str(tmp_path), fx['asset']])
    assert meta['sha256'] == hashlib.sha256(open(pdf, 'rb').read()).hexdigest()


@needs_render
def test_issue_id_generated_when_missing(fx, tmp_path):
    from conftest import ai_job
    rc, out, meta, folder = run_render(ai_job(fx), tmp_path)
    assert rc == 0, out
    assert ds_spec.is_issue_id(meta['issue_id']) and folder.endswith(meta['issue_id'])
