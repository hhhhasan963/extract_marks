import sqlite3
from contextlib import closing

import pytest

import config
import local_service
import manage
import marks_db


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    paths = (str(tmp_path / 'marks.db'), str(tmp_path / 'unverified.db'))
    monkeypatch.setattr(local_service, 'db_paths', lambda: paths)
    with closing(marks_db.connect(paths[0])) as conn:
        sid = marks_db.add_subject(conn, 'civil', 'topo', 1, 'مساحة', None, 'مساحة')[0]
        for i in range(120):                                              # أكثر من صفحة (50) وأكثر من 100
            note = 'ملاحظة أ' if i < 70 else ('ملاحظة ب' if i < 100 else None)
            year = '2024-2025' if i % 2 else '2025-2026'
            conn.execute("INSERT INTO files (sha256, original_name, source_type, subject_id, academic_year, semester, "
                         "semester_source, semester_note, results_date, results_date_source, rows_in_file, rows_loaded, "
                         "rows_skipped) VALUES (?,?,?,?,?,?,?,?,'2026-01-01','arrival',0,0,0)", (f'h{i}', f'f{i}.pdf', 'pdf', sid, year, 1, 'file', note))
    return paths


def test_groups_cover_all_files_not_only_a_page(db):
    g = manage.note_groups({})['groups']
    assert [(x['note'], x['count']) for x in g] == [('ملاحظة أ', 70), ('ملاحظة ب', 30), (None, 20)]
    assert manage.search({'note_text': 'ملاحظة أ'})['total'] == 70
    only = manage.note_groups({'academic_year': '2024-2025', 'note': 'no'})['groups']   # الفلاتر تُراعى، وفلتر الملاحظة يُتجاهل
    assert sum(x['count'] for x in only) == 60


def test_delete_all_of_one_note_beyond_page_and_cap(db):
    assert manage.delete_by_filter({'note_text': 'ملاحظة أ'}) == {'deleted': 70}
    assert manage.search({})['total'] == 50
    assert [x['note'] for x in manage.note_groups({})['groups']] == ['ملاحظة ب', None]


def test_delete_by_filter_respects_other_filters(db):
    r = manage.delete_by_filter({'note_text': 'ملاحظة ب', 'academic_year': '2024-2025'})
    assert r['deleted'] == 15 and manage.search({'note_text': 'ملاحظة ب'})['total'] == 15


def test_delete_by_filter_refuses_without_note(db):
    with pytest.raises(marks_db.DBLoadError):
        manage.delete_by_filter({'academic_year': '2024-2025'})
    assert manage.search({})['total'] == 120


def test_clear_note_from_all_its_files_at_once(db):
    r = local_service.clear_semester_notes(local_service.files_with_notes({'ملاحظة أ'}))
    assert r['main'] == 70
    assert [(x['note'], x['count']) for x in manage.note_groups({})['groups']] == [('ملاحظة ب', 30), (None, 90)]
    assert manage.search({})['total'] == 120                                   # الملفات نفسها لم تُحذف


def test_clear_all_notes_beyond_sqlite_chunk(db):
    with closing(marks_db.connect(db[0])) as conn:                             # أكثر من 500 ملف ← دفعات
        sid = conn.execute("SELECT subject_id FROM subjects").fetchone()[0]
        for i in range(1000):
            conn.execute("INSERT INTO files (sha256, original_name, source_type, subject_id, academic_year, semester, "
                         "semester_source, semester_note, results_date, results_date_source, rows_in_file, rows_loaded, "
                         "rows_skipped) VALUES (?,?,?,?,?,?,?,?,'2026-01-01','arrival',0,0,0)",
                         (f'z{i}', f'z{i}.pdf', 'pdf', sid, '2025-2026', 1, 'file', 'ملاحظة ج'))
    ids = local_service.files_with_notes(None)
    assert len(ids) == 1100
    assert local_service.clear_semester_notes(ids)['main'] == 1100
    assert [x['note'] for x in manage.note_groups({})['groups']] == [None]
