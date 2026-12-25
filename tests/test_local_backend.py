"""اختبارات محرك المهام المحلي (backend/jobs.py) بقارئ مُحاكى، ونقاط HTTP إن توفّرت FastAPI.
تشغيل: python tests/test_local_backend.py"""
import datetime
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, '..'), HERE]

import test_extractor as T
import local_service
from backend import jobs as J
from backend.jobs import JobError, JobManager

DAY = datetime.date(2026, 12, 9)
HOOK = {}                                               # سلوك قارئ مُحاكى إضافي (بطء، تتبّع التزامن)


def fake_reader(path, faculty):
    """القارئ المُحاكى: نص الملف يحدد النتيجة. ok:N | crash | bad | unmarked | note:N | slow:N"""
    kind, _, n = Path(path).read_text().partition(':')
    if HOOK.get('before'):
        HOOK['before'](path)
    if kind == 'crash':
        raise RuntimeError('ملف PDF تالف: لا جدول')
    if kind == 'bad':
        r = T.build([])
        r['ok'] = False
        r['issues'] = [{'file': 'x', 'reason': 'لم يُعثر على ترويسة الجدول', 'subject_raw': '', 'subject_resolved': '',
                        'dept': '', 'year': '', 'details': ['سطر 1', 'سطر 2']}]
        return r
    num = 1000 + int(n or 0)
    if kind == 'unmarked':
        r = T.build([T.row(1, num, 'طالب بلا علامة', None)])
    elif kind == 'note':                                # دورة مكتوبة (1) تخالف الافتراضية (2)
        r = T.build([T.row(1, num, 'طالب', 50)], file_meta=T.meta(semester=1, semester_raw='الأولى'))
    else:
        r = T.build([T.row(1, num, f'طالب {n}', 50)], file_meta=T.meta(semester=2, semester_raw='الثانية'))
    r['ok'] = True
    return r


class Env:
    def __init__(self):
        self.dir = tempfile.mkdtemp()
        self.keys = ('MARKS_DB_PATH', 'UNVERIFIED_DB_PATH')
        self.saved = {k: os.environ.get(k) for k in self.keys}
        os.environ['MARKS_DB_PATH'] = os.path.join(self.dir, 'marks.db')
        os.environ['UNVERIFIED_DB_PATH'] = os.path.join(self.dir, 'unverified.db')
        self.orig_reader = local_service.process_file
        local_service.process_file = fake_reader
        HOOK.clear()
        self.m = JobManager(self.dir)

    def job(self, files, faculty='adab', **opts):
        job = self.m.create_job(faculty, DAY, '2025-2026', 2, **opts)
        for rel, content in files.items():
            target, rel = self.m.prepare_upload(job['id'], rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content)
            self.m.commit_upload(job['id'], rel, target)
        return job

    def run(self, job):
        self.m.start(job['id'])
        assert self.m.wait_idle(60), 'انتهت مهلة الطابور'
        return self.m.get(job['id'])

    def files_in_db(self):
        import sqlite3
        out = []
        for name, table in (('marks.db', 'files'), ('unverified.db', 'files')):
            p = os.path.join(self.dir, name)
            out.append(sqlite3.connect(p).execute(f'select count(*) from {table}').fetchone()[0] if os.path.exists(p) else 0)
        return out

    def close(self):
        local_service.process_file = self.orig_reader
        for k, v in self.saved.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        shutil.rmtree(self.dir, ignore_errors=True)


def with_env(fn):
    def wrapper():
        e = Env()
        try:
            fn(e)
        finally:
            e.close()
    wrapper.__name__ = fn.__name__
    return wrapper


def item(job, i=0):
    return job['items'][i]


@with_env
def test_no_telegram_dependency(e):
    assert 'telebot' not in sys.modules


@with_env
def test_many_files_in_batches(e):
    files = {f'مجلد/{i // 100}/f{i}.pdf': f'ok:{i}' for i in range(1100)}      # أكثر من 1000 ملف: رفع ملف لكل طلب
    job = e.job(files)
    job = e.run(job)
    assert job['status'] == 'finished' and job['summary']['files'] == 1100
    assert job['summary']['by_status']['done'] == 1100, job['summary']['by_status']
    assert job['summary']['loaded'] == 1100
    assert e.files_in_db()[0] == 1100


@with_env
def test_upload_persist_is_throttled_but_flushed_on_start(e):
    import time
    files = {f'd/f{i}.pdf': f'ok:{i}' for i in range(300)}
    t0 = time.time()
    job = e.job(files)                                                           # 300 رفعاً بلا كتابة سجل لكل ملف
    path = e.m.jobs_dir / f"{job['id']}.json"
    assert time.time() - t0 < 20
    e.m.start(job['id'])                                                         # البدء يفرض الكتابة الكاملة
    data = json.loads(path.read_text(encoding='utf-8'))
    assert len(data['items']) == 300 and data['status'] in ('queued', 'processing', 'finished')
    assert not any(k.startswith('_') for k in data)                              # لا مفاتيح داخلية في السجل
    assert not any(k.startswith('_') for k in e.m.public(e.m.get(job['id'])))
    e.m.cancel(job['id']); e.m.wait_idle(60)


@with_env
def test_reupload_same_path_replaces_item(e):
    job = e.job({'a.pdf': 'ok:1'})
    target, rel = e.m.prepare_upload(job['id'], 'a.pdf')
    target.write_text('ok:2')
    e.m.commit_upload(job['id'], rel, target)
    assert len(e.m.get(job['id'])['items']) == 1


@with_env
def test_failure_reason_visible(e):
    job = e.run(e.job({'a.pdf': 'crash', 'b.pdf': 'bad', 'c.pdf': 'ok:1'}))
    a, b, c = job['items']
    assert a['status'] == 'failed' and a['message'] == 'ملف PDF تالف: لا جدول'
    assert b['status'] == 'issue' and b['message'] == 'لم يُعثر على ترويسة الجدول', b
    assert b['issues'][0]['details'] == ['سطر 1', 'سطر 2']
    assert c['status'] == 'done'
    detail = e.m.item_detail(job['id'], b['id'])
    assert detail['issues'] and 'stored_path' not in detail
    report = (e.m.outputs / job['id'] / 'report.txt').read_text(encoding='utf-8')
    assert 'ملف PDF تالف' in report and 'لم يُعثر على ترويسة الجدول' in report


@with_env
def test_semester_note_in_row_and_report(e):
    job = e.run(e.job({'n.pdf': 'note:5'}))
    it = item(job)
    assert it['status'] == 'warn' and it['loaded'] == 1
    assert any('تخالف دورة وقت وصول الملف' in i['reason'] for i in it['issues']), it['issues']
    assert 'تخالف دورة وقت وصول الملف' in (e.m.outputs / job['id'] / 'report.txt').read_text(encoding='utf-8')


def db_sem(e, file_id=1):
    import sqlite3
    r = sqlite3.connect(os.path.join(e.dir, 'marks.db')).execute(
        'select semester, semester_source, semester_note from files where file_id = ?', (file_id,)).fetchone()
    return r


@with_env
def test_semester_pref_and_note_saving(e):
    # auto (adab): المكتوب في الملف (1) يُعتمد مع ملاحظة
    j = e.run(e.job({'n.pdf': 'note:1'}))
    assert db_sem(e)[0] == 1 and db_sem(e)[2]
    # arrival: دورة الوصول (2) رغم المكتوب، بلا ملاحظة اختلاف
    e2 = e.job({'n2.pdf': 'note:2'}, semester_pref='arrival')
    e.run(e2)
    sem, src, note = db_sem(e, 2)
    assert (sem, src) == (2, 'arrival') and note is None
    # file بلا دورة مكتوبة ← دورة الوصول الافتراضية
    e.run(e.job({'n3.pdf': 'ok:3'}, semester_pref='file'))
    assert db_sem(e, 3)[0] == 2 and db_sem(e, 3)[2] is None
    # عدم الحفظ: لا ملاحظة في القاعدة لكنها تظهر في نتيجة المعالجة
    j4 = e.run(e.job({'n4.pdf': 'note:4'}, save_semester_note=False))
    assert db_sem(e, 4)[2] is None
    assert item(j4)['notes'] and item(j4)['status'] == 'warn'
    assert e.m.public(j4)['files'][0]['notes']
    for bad in ('x', ''):
        try:
            e.m.create_job('adab', DAY, '2025-2026', 2, semester_pref=bad); assert False
        except JobError as exc:
            assert exc.status == 400


@with_env
def test_clear_semester_notes_by_ids_and_text(e):
    e.run(e.job({'a.pdf': 'note:1', 'b.pdf': 'note:2', 'c.pdf': 'ok:3'}))
    files = local_service.list_db_files()
    noted = [f for f in files if f['semester_note']]
    assert len(noted) == 2
    text = noted[0]['semester_note']
    ids = local_service.files_with_note(text)
    assert set(ids) == {f['file_id'] for f in noted}                              # الملاحظة نفسها لكليهما
    r = local_service.clear_semester_notes([noted[0]['file_id']])
    assert r['main'] == 1
    assert sum(1 for f in local_service.list_db_files() if f['semester_note']) == 1
    r = local_service.clear_semester_notes(local_service.files_with_note(text))
    assert r['main'] == 1 and not any(f['semester_note'] for f in local_service.list_db_files())
    assert e.files_in_db()[0] == 3                                                # العلامات لم تُحذف
    assert local_service.clear_semester_notes([]) == {'main': 0, 'unverified': 0}


@with_env
def test_open_item_file_folder_both(e):
    calls = []
    orig = local_service.open_path
    local_service.open_path = lambda path, folder=False: calls.append((Path(path).name, folder))
    try:
        job = e.run(e.job({'sub/a.pdf': 'ok:1'}))
        iid = item(job)['id']
        e.m.open_item(job['id'], iid, 'file')
        e.m.open_item(job['id'], iid, 'folder')
        e.m.open_item(job['id'], iid, 'both')
        assert calls == [('a.pdf', False), ('a.pdf', True), ('a.pdf', False), ('a.pdf', True)], calls
        for bad in ('rm', ''):
            try:
                e.m.open_item(job['id'], iid, bad); assert False
            except JobError as exc:
                assert exc.status == 400
        try:
            e.m.open_item(job['id'], 999, 'file'); assert False
        except JobError as exc:
            assert exc.status == 404
    finally:
        local_service.open_path = orig


def test_open_path_missing_file():
    try:
        local_service.open_path('/nonexistent/zzz.pdf')
        assert False
    except OSError as exc:
        assert 'غير موجود' in str(exc)


@with_env
def test_duplicate_excluded_then_replace(e):
    job = e.run(e.job({'a.pdf': 'ok:7', 'b.pdf': 'ok:7'}))                 # المحتوى نفسه ← بصمة واحدة
    a, b = job['items']
    assert a['status'] == 'done' and b['status'] == 'duplicate' and b['main_id'] == a['main_id']
    assert b['loaded'] == 0 and b['unknown_count'] == 0
    import csv
    rows = list(csv.reader((e.m.outputs / job['id'] / 'marks.csv').open(encoding='utf-8-sig')))[1:]
    assert len(rows) == 1                                                   # علامات المكرر لا تدخل marks.csv
    files_before, old_id = e.files_in_db()[0], a['main_id']
    e.m.reprocess(job['id'], b['id'])
    assert e.m.wait_idle(30)
    job = e.m.get(job['id'])
    b = job['items'][1]
    assert b['status'] == 'done' and b['main_id'] != old_id, b            # حُمّل الجديد برقم ملف جديد
    assert e.files_in_db()[0] == files_before                              # عدد ملفات القاعدة لم يتغير
    assert job['status'] == 'finished'
    try:
        e.m.reprocess(job['id'], b['id'])
        assert False
    except JobError as exc:
        assert exc.status == 409


@with_env
def test_no_trusted_marks_still_recorded_in_main_db(e):
    job = e.run(e.job({'u.pdf': 'unmarked:3'}))
    it = item(job)
    assert it['status'] == 'warn' and it['loaded'] == 0 and it['unmarked_count'] == 1, it
    main_files, unv_files = e.files_in_db()
    assert main_files == 1 and unv_files == 1


@with_env
def test_cancel_before_start_and_midway(e):
    job = e.job({'a.pdf': 'ok:1', 'b.pdf': 'ok:2'})
    e.m.cancel(job['id'])
    job = e.m.get(job['id'])
    assert job['status'] == 'cancelled' and {i['status'] for i in job['items']} == {'cancelled'}
    # أثناء المعالجة: الملف الجاري يكتمل والباقي cancelled
    gate, entered = threading.Event(), threading.Event()
    HOOK['before'] = lambda p: (entered.set(), gate.wait(10))
    job = e.job({'a.pdf': 'ok:11', 'b.pdf': 'ok:12', 'c.pdf': 'ok:13'})
    e.m.start(job['id'])
    assert entered.wait(10)
    e.m.cancel(job['id'])
    gate.set()
    assert e.m.wait_idle(30)
    job = e.m.get(job['id'])
    st = [i['status'] for i in job['items']]
    assert job['status'] == 'cancelled' and st.count('done') == 1 and st.count('cancelled') == 2, st
    assert job['summary']['by_status']['cancelled'] == 2 and job['summary']['completed'] == 3


@with_env
def test_single_worker_across_jobs(e):
    state = {'now': 0, 'max': 0}
    lock = threading.Lock()

    def before(_):
        with lock:
            state['now'] += 1
            state['max'] = max(state['max'], state['now'])
        time.sleep(0.02)
        with lock:
            state['now'] -= 1
    HOOK['before'] = before
    j1 = e.job({f'a{i}.pdf': f'ok:{20 + i}' for i in range(5)})
    j2 = e.job({f'b{i}.pdf': f'ok:{40 + i}' for i in range(5)})
    e.m.start(j1['id'])
    e.m.start(j2['id'])
    assert e.m.get(j2['id'])['status'] in ('queued', 'processing')
    assert e.m.wait_idle(60)
    assert state['max'] == 1, state
    assert e.m.get(j1['id'])['status'] == e.m.get(j2['id'])['status'] == 'finished'


@with_env
def test_priority_html_before_pdf(e):
    assert J.job_priority('x.HTML') == 0 and J.job_priority('x.htm') == 0 and J.job_priority('x.pdf') == 1


@with_env
def test_unsafe_paths_and_formats(e):
    for bad in ('../x.pdf', '/etc/passwd.pdf', 'a/../../x.pdf', 'C:/x.pdf', ''):
        try:
            J.safe_relative(bad)
            assert False, bad
        except JobError as exc:
            assert exc.status == 400
    job = e.m.create_job('elec', DAY, '2025-2026', 2)
    try:
        e.m.prepare_upload(job['id'], 'a.html')                                  # الكهربائية: PDF فقط (التحقق في الخادم)
        assert False
    except JobError as exc:
        assert exc.status == 400
    assert e.m.prepare_upload(job['id'], 'sub/a.PDF')[1] == 'sub/a.PDF'
    for bad_id in ('../x', 'zz', ''):
        try:
            e.m.get(bad_id)
            assert False
        except JobError as exc:
            assert exc.status == 404


@with_env
def test_persistence_and_resume(e):
    job = e.run(e.job({'a.pdf': 'ok:60'}))
    again = JobManager(e.dir)                                                    # إعادة تشغيل الخادم
    assert again.get(job['id'])['status'] == 'finished' and again.latest()['id'] == job['id']
    # مهمة كانت قيد المعالجة عند الانقطاع: processing ← queued وتُستأنف
    j2 = e.job({'b.pdf': 'ok:61', 'c.pdf': 'ok:62'})
    e.m.start(j2['id'])
    assert e.m.wait_idle(30)
    path = e.m.jobs_dir / f"{j2['id']}.json"
    data = json.loads(path.read_text(encoding='utf-8'))
    data['status'] = 'processing'
    data['items'][1]['status'] = 'processing'
    path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
    data['items'][0]['status'] = 'done'
    resumed = JobManager(e.dir)
    assert resumed.wait_idle(30)
    got = resumed.get(j2['id'])
    assert got['status'] == 'finished' and got['resumed'] is True
    assert got['items'][1]['status'] in ('done', 'duplicate')                   # المحتوى سبق حفظه ← مكرر آمن
    assert 'استُؤنفت المهمة' in (resumed.outputs / j2['id'] / 'report.txt').read_text(encoding='utf-8')


@with_env
def test_db_tab_helpers(e):
    job = e.run(e.job({'a.pdf': 'ok:70'}))
    files = local_service.list_db_files()
    assert len(files) == 1 and files[0]['marks'] == 1 and files[0]['semester_name']
    fid = files[0]['file_id']
    assert b'1070' in local_service.export_db_file(fid).getvalue()
    assert local_service.export_db_file(9999) is None
    out = local_service.delete_db_file(fid)
    assert out['marks'] == 1
    assert local_service.list_db_files() == [] and local_service.delete_db_file(fid) is None


@with_env
def test_defaults_single_source(e):
    d = local_service.defaults_for(datetime.date(2026, 6, 15))
    assert d == {'academic_year': '2025-2026', 'semester': 2}


def test_start_helpers():
    """start.py: منفذ حر عند الانشغال، وانتظار /api/health بدل sleep ثابت."""
    import http.server
    import socket
    import importlib.util
    spec = importlib.util.spec_from_file_location('start_mod', os.path.join(HERE, '..', 'start.py'))
    start = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(start)
    with socket.socket() as busy:
        busy.bind(('127.0.0.1', 0))
        busy.listen(1)
        port = busy.getsockname()[1]
        assert start.find_free_port(port) != port
    assert start.wait_for_health('http://127.0.0.1:9', timeout=0.5) is False

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200 if self.path == '/api/health' else 404)
            self.end_headers()
            self.wfile.write(b'{}')

        def log_message(self, *a):
            pass
    srv = http.server.HTTPServer(('127.0.0.1', 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        assert start.wait_for_health(f'http://127.0.0.1:{srv.server_port}', timeout=5) is True
    finally:
        srv.shutdown()


def test_requirements_sync():
    """requirements-core.txt = أسطر requirements.txt ما عدا مكتبة تيليغرام؛ والمحلي لا يطلب تيليغرام."""
    root = os.path.join(HERE, '..')
    lines = lambda f: [l.strip() for l in open(os.path.join(root, f), encoding='utf-8') if l.strip() and not l.startswith('#')]   # noqa: E731
    full, core, local = lines('requirements.txt'), lines('requirements-core.txt'), lines('requirements-local.txt')
    assert core == [l for l in full if not l.lower().startswith('pytelegrambotapi')], (core, full)
    assert '-r requirements-core.txt' in local and not any('telegram' in l.lower() for l in core + local)
    assert not any('[standard]' in l for l in local)


def test_http_endpoints():
    try:
        from fastapi.testclient import TestClient
        import backend.main as M
    except Exception as exc:                                                     # noqa: BLE001
        print('   (تخطّي نقاط HTTP: FastAPI/httpx غير متوفرة هنا:', type(exc).__name__, ')')
        return
    e = Env()
    try:
        M.MANAGER = JobManager(e.dir)
        c = TestClient(M.app, base_url='http://127.0.0.1')
        assert c.get('/api/health').json() == {'status': 'ok'}
        assert c.get('/api/health', headers={'Host': 'evil.example'}).status_code == 400   # DNS rebinding
        assert c.get('/api/defaults', params={'date': '2026-06-15'}).json()['semester'] == 2
        r = c.post('/api/jobs', data={'faculty': 'adab', 'arrival_date': '2026-12-09',
                                      'default_academic_year': '2025-2026', 'default_semester': '2'})
        jid = r.json()['job_id']
        assert c.get('/api/jobs/zzzz').status_code == 404
        bad = c.post(f'/api/jobs/{jid}/files', files={'upload': ('x.pdf', b'ok:1')}, data={'relative_path': '../x.pdf'})
        assert bad.status_code == 400
        assert c.post(f'/api/jobs/{jid}/files', files={'upload': ('x.exe', b'x')}, data={'relative_path': 'x.exe'}).status_code == 400
        for i in range(3):
            ok = c.post(f'/api/jobs/{jid}/files', files={'upload': (f'f{i}.pdf', f'ok:{80 + i}'.encode())},
                        data={'relative_path': f'd/f{i}.pdf'})
            assert ok.status_code == 200
        assert c.post(f'/api/jobs/{jid}/start').json()['files'] == 3
        assert M.MANAGER.wait_idle(30)
        body = c.get(f'/api/jobs/{jid}').json()
        assert body['status'] == 'finished' and body['summary']['by_status']['done'] == 3
        assert c.get(f'/api/jobs/{jid}/files/marks.csv').status_code == 200
        assert c.get(f'/api/jobs/{jid}/files/../x').status_code in (404, 422)
        assert c.get('/api/jobs/latest').json()['id'] == jid
        assert len(c.get('/api/db/files').json()['files']) == 3
    finally:
        e.close()


if __name__ == '__main__':
    fns = [v for k, v in sorted(globals().items()) if k.startswith('test_') and callable(v)]
    for f in fns:
        f()
        print('ok  ', f.__name__)
    print(f'{len(fns)} tests passed')
