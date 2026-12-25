from test_local_backend import with_env, item


@with_env
def test_preview_writes_nothing_until_confirmed(e):
    job = e.job({'a.pdf': 'ok:1', 'b.pdf': 'ok:2'}, preview=True)
    job = e.run(job)
    assert job['status'] == 'awaiting' and {i['status'] for i in job['items']} == {'ready'}
    assert 'جاهز للحفظ' in item(job)['message'] and e.files_in_db() == [0, 0]
    e.m.confirm(job['id'], [job['items'][1]['id']])
    assert e.m.wait_idle(60)
    job = e.m.get(job['id'])
    assert job['status'] == 'finished'
    assert [i['status'] for i in job['items']] == ['done', 'cancelled']
    assert e.files_in_db()[0] == 1


@with_env
def test_cancel_during_preview_saves_nothing(e):
    job = e.run(e.job({'a.pdf': 'ok:1'}, preview=True))
    e.m.cancel(job['id'])
    assert e.m.get(job['id'])['status'] == 'cancelled' and e.files_in_db() == [0, 0]
