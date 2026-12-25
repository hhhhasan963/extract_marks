"""اختبار config.py (تحميل .env). تشغيل: python tests/test_config.py"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, '..'), HERE]

import config


def test_parse():
    text = '\ufeff# تعليق\nA=1\nexport B = two words  # شرح\nC="quoted # not comment"\nD=\'x y\'\nE=\nF=http://h/#frag\n  G=padded  \nbad line\n1X=no\nH=a#b\n'
    got = config.parse_env_text(text.replace('\n', '\r\n'))
    assert got == {'A': '1', 'B': 'two words', 'C': 'quoted # not comment', 'D': 'x y', 'E': '', 'F': 'http://h/#frag',
                   'G': 'padded', 'H': 'a#b'}, got


def test_load_and_getters():
    d = tempfile.mkdtemp()
    p = os.path.join(d, '.env')
    open(p, 'w', encoding='utf-8').write('T_STR=hello\nT_INT=42\nT_BOOL=1\nT_EMPTY=\nT_PATH=sub/dir\nT_KEEP=fromfile\nT_BAD=abc\n')
    os.environ['T_KEEP'] = 'fromshell'
    assert config.load_env(p) == 6                                                # T_KEEP لا يُستبدل
    assert os.environ['T_KEEP'] == 'fromshell'
    assert config.env_str('T_STR') == 'hello' and config.env_int('T_INT') == 42 and config.env_bool('T_BOOL') is True
    assert config.env_str('T_EMPTY', 'dflt') == 'dflt' and config.env_int('T_EMPTY', 7) == 7 and config.env_bool('T_NONE') is False
    assert config.env_path('T_PATH', 'x') == os.path.normpath(os.path.join(config.BASE_DIR, 'sub/dir'))
    assert config.env_path('T_NONE', os.path.abspath(d)) == os.path.abspath(d)
    try:
        config.env_int('T_BAD')
        raise AssertionError('expected SystemExit')
    except SystemExit as e:
        assert 'T_BAD' in str(e)
    assert config.load_env(os.path.join(d, 'missing.env')) == 0
    assert os.path.isabs(config.DATA_DIR)


if __name__ == '__main__':
    test_parse()
    print('ok   test_parse')
    test_load_and_getters()
    print('ok   test_load_and_getters')
    print('2 tests passed')
