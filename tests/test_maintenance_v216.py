import datetime

import config
import local_service
import maintenance
from extractor import build_result


def test_stats_integrity_export_vacuum(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    paths = (str(tmp_path / 'marks.db'), str(tmp_path / 'unverified.db'))
    monkeypatch.setattr(local_service, 'db_paths', lambda: paths)
    pdf = tmp_path / 'a.pdf'
    pdf.write_bytes(b'x')
    meta = {'subject': 'مساحة', 'dept_csv': 'topography', 'study_year': 1}
    rows = [{'num': 12345, 'name': 'احمد علي', 'total': 50, 'row_in_file': 1}]
    local_service.save_result(build_result(str(pdf), rows, meta), str(pdf), 'civil',
                              arrival_date=datetime.date(2026, 12, 11))
    st = maintenance.stats()
    assert st['totals']['marks'] == 1 and st['per_subject'][0]['rows_loaded'] == 1
    assert maintenance.integrity()['ok']
    text = maintenance.export_csv({'q': 'مساحة'})
    assert '12345' in text and 'احمد علي' in text
    assert 'احمد' not in maintenance.export_csv({'q': 'غير موجود'})
    assert maintenance.vacuum()['after'] > 0
