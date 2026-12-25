import civil_processor as c


def test_decimal_mark_kept():
    assert c._parse_mark_raw('59.5') == 59.5
    assert c._parse_mark_raw('60.0') == 60 and isinstance(c._parse_mark_raw('60.0'), int)


def test_file_without_marks_is_ok(monkeypatch):
    row = {'num': 12345, 'name': 'احمد علي', 'total': None, 'row_in_file': 1}
    meta = {'subject': 'x', 'dept_csv': 'topography', 'study_year': 1}
    monkeypatch.setattr(c, 'read_civil', lambda p: ([row], dict(meta), []))
    result = c.process_civil('a.pdf')
    assert result['ok'] and not result['records'] and len(result['unmarked']) == 1
