import sqlite3
from contextlib import closing

import adab_processor
import civil_processor
import config
import elec_processor
import local_service
import marks_db
import migrate_codes
import unverified_db


def test_no_legacy_csv_codes_left_in_readers():
    codes = set(adab_processor.DEPT_MAPPING_HTML.values()) | set(civil_processor._DEPT_MAP.values())
    codes |= {c for _, c in elec_processor._DEPT_PATTERNS}
    assert codes and not any(str(c).endswith('.csv') for c in codes)
    assert {'persian', 'archaeology', 'statistics', 'topography', 'water', 'civil_general'} <= codes
    assert {'mechatronics', 'medical_electronics', 'computers', 'electronics', 'control_automation', 'electric_drives',
            'communications', 'power_systems', 'electronic_systems'} <= codes


def test_elom_faculty_is_supported():
    assert 'elom' in local_service.FACULTIES
    assert local_service.supported_extensions('elom') == {'.pdf', '.html', '.htm'}
    assert marks_db.FACULTY_NAMES['elom'] == 'كلية العلوم'


def test_migrate_renames_codes_and_names(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    marks, unv = str(tmp_path / 'marks.db'), str(tmp_path / 'unverified.db')
    with closing(marks_db.connect(marks)) as conn:
        a = marks_db.add_subject(conn, 'adab', 'parisan.csv', 1, 'مادة', None, 'parisan.csv')[0]
        marks_db.add_subject(conn, 'civil', 'civil_topo.csv', 1, 'مادة', None, 'الهندسة الطبوغرافية')
        marks_db.add_subject(conn, 'adab', 'history.csv', 1, 'مادة', None, 'التاريخ')
    with closing(unverified_db.connect(unv)) as conn:
        conn.execute("INSERT INTO files (sha256, original_name, source_type, faculty, faculty_name, department_code, "
                     "department_name, subject, study_year, academic_year, semester, semester_source, results_date, "
                     "results_date_source, rows_in_file, unknown_count, unmarked_count) VALUES ('h','f.pdf','pdf','adab','x',"
                     "'archeology.csv','archeology.csv','م',1,'2025-2026',1,'file','2026-01-01','arrival',0,0,0)")
    out = migrate_codes.run((marks, unv))
    assert out['departments'] == 3 and out['unverified_files'] == 1 and not out['skipped']
    with closing(sqlite3.connect(marks)) as c:
        got = dict(c.execute("SELECT code, name FROM departments").fetchall())
    assert got == {'persian': 'اللغة الفارسية', 'topography': 'الهندسة الطبوغرافية', 'history': 'التاريخ'}
    with closing(sqlite3.connect(marks)) as c:
        assert c.execute("SELECT count(*) FROM subjects").fetchone()[0] == 3         # المواد بقيت مربوطة
    with closing(sqlite3.connect(unv)) as c:
        assert c.execute("SELECT department_code, department_name FROM files").fetchone() == ('archaeology', 'الآثار')
    assert migrate_codes.run((marks, unv)) == {'departments': 0, 'unverified_files': 0, 'skipped': []}   # idempotent
    assert any(p.name.startswith('2') or 'before-rename' in p.name for p in (tmp_path / 'backups').iterdir())
