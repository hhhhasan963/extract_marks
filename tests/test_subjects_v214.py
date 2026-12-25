import datetime

import config
import local_service
import manage
import subject_admin
from extractor import build_result


def test_rename_merge_import(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    paths = (str(tmp_path / 'marks.db'), str(tmp_path / 'unverified.db'))
    monkeypatch.setattr(local_service, 'db_paths', lambda: paths)

    def load(file, subject, number=1000):
        pdf = tmp_path / file
        pdf.write_bytes(file.encode())
        meta = {'subject': subject, 'dept_csv': 'topography', 'study_year': 1}
        row = {'num': number, 'name': 'احمد علي', 'total': 50, 'row_in_file': 1}
        return local_service.save_result(build_result(str(pdf), [row], meta), str(pdf), 'civil',
                                         arrival_date=datetime.date(2026, 12, 11))

    load('a.pdf', 'مساحة')
    sid = subject_admin.listing()['subjects'][0]['subject_id']
    subject_admin.rename(sid, 'المساحة العامة')
    load('c.pdf', 'المساحة العمة')
    assert len(subject_admin.listing()['subjects']) == 2
    assert subject_admin.duplicates()
    low, high = sorted(s['subject_id'] for s in subject_admin.listing()['subjects'])
    subject_admin.merge(high, low)
    assert [s['files'] for s in subject_admin.listing()['subjects']] == [2]
    csv_text = subject_admin.export_csv()
    assert 'المساحة العامة' in csv_text
    assert subject_admin.import_csv(csv_text)['existing'] == 1


def test_replace_in_subs():
    data = {'a': {'1': ['قديم', 'ثابت'], '2': ['قديم']}}
    assert subject_admin.replace_in_subs(data, 'a', 1, 'قديم', 'جديد')
    assert data['a']['1'] == ['ثابت', 'جديد'] and data['a']['2'] == ['قديم']
    assert subject_admin.replace_in_subs(data, 'a', 1, 'ثابت', 'جديد') and data['a']['1'] == ['جديد']
    assert not subject_admin.replace_in_subs(data, 'b', 1, 'x', 'y')
