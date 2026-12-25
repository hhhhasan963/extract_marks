import datetime
import os
import sqlite3

import config
import local_service
import manage
import marks_db
import students
import unverified_admin
from extractor import build_result


def _setup(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    paths = (str(tmp_path / 'marks.db'), str(tmp_path / 'unverified.db'))
    monkeypatch.setattr(local_service, 'db_paths', lambda: paths)
    return paths


def test_legacy_objects_removed_after_backup(tmp_path, monkeypatch):
    paths = _setup(tmp_path, monkeypatch)
    marks_db.connect(paths[0]).close()
    conn = sqlite3.connect(paths[0])
    conn.executescript("ALTER TABLE files ADD COLUMN uploaded_at TEXT; ALTER TABLE files ADD COLUMN edited INTEGER "
                       "NOT NULL DEFAULT 0; CREATE TABLE student_aliases (x); CREATE TABLE subject_aliases (x); "
                       "CREATE TABLE failed_files (x); CREATE TRIGGER trg_uploaded AFTER INSERT ON files BEGIN "
                       "UPDATE files SET uploaded_at = 'x' WHERE file_id = new.file_id; END;")
    conn.close()
    manage.ensure()
    conn = sqlite3.connect(paths[0])
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
    cols = [r[1] for r in conn.execute("PRAGMA table_info(files)")]
    conn.close()
    assert not ({'student_aliases', 'subject_aliases', 'failed_files', 'trg_uploaded'} & tables)
    assert 'edited' not in cols and 'uploaded_at' not in cols
    assert any('before-cleanup-v219' in b for b in os.listdir(tmp_path / 'backups'))


def test_promote_retry_is_idempotent(tmp_path, monkeypatch):
    paths = _setup(tmp_path, monkeypatch)
    pdf = tmp_path / 'a.pdf'
    pdf.write_bytes(b'x')
    rows = [{'num': 12345, 'name': 'احمد علي', 'total': 50, 'row_in_file': 1},
            {'num': 7, 'name': 'سارة خالد', 'total': 61, 'row_in_file': 2}]
    meta = {'subject': 'مساحة', 'dept_csv': 'topography', 'study_year': 1}
    local_service.save_result(build_result(str(pdf), rows, meta), str(pdf), 'civil',
                              arrival_date=datetime.date(2026, 12, 11))
    row = unverified_admin.listing('unknown_ids')['rows'][0]
    unverified_admin.promote('unknown_ids', row['id'], '12399', '', '', '', '61')
    unv = sqlite3.connect(paths[1])           # نحاكي انقطاع تحديث الصف المعلّق
    unv.execute("UPDATE unknown_ids SET review_status = 'pending' WHERE id = ?", (row['id'],))
    unv.commit()
    unv.close()
    unverified_admin.promote('unknown_ids', row['id'], '12399', '', '', '', '61')   # يُكمل دون خطأ
    assert unverified_admin.listing('unknown_ids')['total'] == 0
    assert len(students.detail(students.search('12399')[0]['student_id'])['marks']) == 1
    import maintenance
    assert maintenance.integrity()['ok']
