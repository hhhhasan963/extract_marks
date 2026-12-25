import datetime

import admin
import config
import local_service
import manage
import students
import undo
from extractor import build_result
from test_local_backend import with_env, item


def _load(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    paths = (str(tmp_path / 'marks.db'), str(tmp_path / 'unverified.db'))
    monkeypatch.setattr(local_service, 'db_paths', lambda: paths)
    pdf = tmp_path / 'a.pdf'
    pdf.write_bytes(b'x')
    rows = [{'num': 12345, 'name': 'احمد علي', 'total': 50, 'row_in_file': 1}]
    meta = {'subject': 'مساحة', 'dept_csv': 'topography', 'study_year': 1}
    return local_service.save_result(build_result(str(pdf), rows, meta), str(pdf), 'civil',
                                     arrival_date=datetime.date(2026, 12, 11))


def test_undo_prune_ids(tmp_path, monkeypatch):
    out = _load(tmp_path, monkeypatch)
    sid = students.search('12345')[0]['student_id']
    mark = students.detail(sid)['marks'][0]['mark_id']
    students.edit_mark(mark, '', '', '77', 'تجربة')
    log = admin.audit_rows()[0]
    assert log['undoable']
    undo.undo(log['id'])
    assert students.detail(sid)['marks'][0]['total'] == 50
    assert not any(r['undoable'] for r in admin.audit_rows() if r['id'] == log['id'])
    for _ in range(4):
        admin.backup(local_service.db_paths(), 'x')
    admin.prune(2)
    assert len(admin.list_backups()) == 2
    assert manage.ids({})['ids'] == [out['file_id']]


@with_env
def test_retry_failed(e):
    from pathlib import Path
    job = e.run(e.job({'a.pdf': 'crash'}))
    assert item(job)['status'] == 'failed'
    Path(item(job)['stored_path']).write_text('ok:1')
    assert e.m.retry_failed(job['id']) == 1
    assert e.m.wait_idle(60)
    job = e.m.get(job['id'])
    assert job['status'] == 'finished' and item(job)['status'] == 'done'
