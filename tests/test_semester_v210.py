import datetime

import marks_db
from status_utils import normalize_semester


def test_summer_is_third():
    assert normalize_semester('الدورة الصيفية') == 3


def test_notes_when_semester_missing_or_unknown():
    day = datetime.date(2026, 12, 11)
    def note(meta):
        return marks_db.resolve_file_dates(meta, day, 'adab', default_semester_override=1, semester_pref='file')[5]
    assert 'لا يوجد نص للفصل' in note({})
    assert 'الدورة الخاصة' in note({'semester_raw': 'الدورة الخاصة', 'semester': None})


def test_difference_note_only_in_auto():
    day = datetime.date(2026, 12, 11)
    meta = {'semester': 2, 'semester_raw': 'الثانية'}
    def note(pref, m=meta):
        return marks_db.resolve_file_dates(m, day, 'adab', default_semester_override=1, semester_pref=pref)[5]
    assert 'تخالف' in note('auto')
    assert note('file') is None and note('arrival') is None
    assert 'لا يوجد نص للفصل' in note('arrival', {})
