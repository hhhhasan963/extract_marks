import datetime

import config
import civil_processor
import local_service
import manage


def test_file_without_students_search_edit_delete(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    paths = (str(tmp_path / 'marks.db'), str(tmp_path / 'unverified.db'))
    monkeypatch.setattr(local_service, 'db_paths', lambda: paths)
    meta = {'subject': 'مساحة', 'dept_csv': 'topography', 'study_year': 1}
    monkeypatch.setattr(civil_processor, 'read_civil', lambda p: ([], dict(meta), []))
    pdf = tmp_path / 'a.pdf'
    pdf.write_bytes(b'x')
    out = local_service.save_result(civil_processor.process_civil(str(pdf)), str(pdf), 'civil',
                                    arrival_date=datetime.date(2026, 12, 11))
    assert out['file_id'], out
    found = manage.search({'q': 'مساحة'})
    assert found['total'] == 1
    assert manage.edit([out['file_id']], {'semester': '3'})['results'][0]['ok']
    assert manage.search({'semester': '3'})['total'] == 1
    assert manage.delete([out['file_id']]) == {'deleted': 1}
    assert manage.search({})['total'] == 0
