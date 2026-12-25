import datetime

import config
import local_service
import students
import unverified_admin
from extractor import build_result


def test_promote_unknown_row(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    paths = (str(tmp_path / 'marks.db'), str(tmp_path / 'unverified.db'))
    monkeypatch.setattr(local_service, 'db_paths', lambda: paths)
    pdf = tmp_path / 'a.pdf'
    pdf.write_bytes(b'x')
    rows = [{'num': 12345, 'name': 'احمد علي', 'total': 50, 'row_in_file': 1},
            {'num': 7, 'name': 'سارة خالد', 'total': 61, 'row_in_file': 2}]
    meta = {'subject': 'مساحة', 'dept_csv': 'topography', 'study_year': 1}
    out = local_service.save_result(build_result(str(pdf), rows, meta), str(pdf), 'civil',
                                    arrival_date=datetime.date(2026, 12, 11))
    assert out['file_id']
    pending = unverified_admin.listing('unknown_ids')
    assert pending['total'] == 1
    row = pending['rows'][0]
    unverified_admin.promote('unknown_ids', row['id'], '12399', '', '', '', str(row['total']))
    assert unverified_admin.listing('unknown_ids')['total'] == 0
    assert students.detail(students.search('12399')[0]['student_id'])['marks'][0]['total'] == 61
