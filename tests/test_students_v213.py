import datetime

import config
import local_service
import manage
import students
from extractor import build_result


def test_edit_and_merge(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    paths = (str(tmp_path / 'marks.db'), str(tmp_path / 'unverified.db'))
    monkeypatch.setattr(local_service, 'db_paths', lambda: paths)

    def load(name, number):
        pdf = tmp_path / name
        pdf.write_bytes(name.encode())
        row = {'num': number, 'name': 'احمد علي', 'total': 50, 'row_in_file': 1}
        meta = {'subject': 'مساحة', 'dept_csv': 'topography', 'study_year': 1}
        return local_service.save_result(build_result(str(pdf), [row], meta), str(pdf), 'civil',
                                         arrival_date=datetime.date(2026, 12, 11))

    load('a.pdf', 12345)
    load('b.pdf', 12354)
    target = students.search('12345')[0]['student_id']
    assert len(students.search('احمد')) == 2
    students.merge(target, 12354)
    marks = students.detail(target)['marks']
    assert len(marks) == 2 and not students.search('12354')
    students.edit_mark(marks[0]['mark_id'], '', '', '59.5', 'اعتراض')
    assert students.detail(target)['marks'][0]['total'] == 59.5
