import sqlite3

import admin
import config


def test_backup_restore_and_audit(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    paths = (str(tmp_path / 'marks.db'), str(tmp_path / 'unverified.db'))
    def run(sql):
        conn = sqlite3.connect(paths[0])
        with conn:
            rows = conn.execute(sql).fetchall()
        conn.close()
        return rows
    run('CREATE TABLE t (x)')
    run('INSERT INTO t VALUES (1)')
    name = admin.backup(paths)
    run('DELETE FROM t')
    admin.restore(paths, name)
    assert run('SELECT x FROM t') == [(1,)]
    assert admin.audit_rows()[0]['state'] == 'done'


def test_foreign_origin_rejected():
    from fastapi.testclient import TestClient
    import backend.main as main
    client = TestClient(main.app, base_url='http://127.0.0.1')
    r = client.post('/api/db/notes/clear', headers={'Origin': 'https://evil.example'}, json={'file_ids': []})
    assert r.status_code == 403
