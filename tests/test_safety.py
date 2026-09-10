import json
import os
import time
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from steward.engine import Engine
from steward import xattrs

def set_attr(path,key,value):
    with path.open("rb") as f: xattrs.set(f.fileno(),key,value)

def get_attr(path,key):
    with path.open("rb") as f: return xattrs.get(f.fileno(),key)

from steward.local import Local, snapshot
from steward.catalog import record, scan_local
from steward.api import create_app


def storage(engine, path, sid):
    path.mkdir()
    st=path.stat()
    return engine.store.put('storage', dict(id=sid, label=sid, kind='local', root=str(path), role='general', device=st.st_dev, root_inode=st.st_ino, external=False))


@pytest.fixture
def env(tmp_path):
    e=Engine(tmp_path/'data',seed=False)
    src=storage(e,tmp_path/'source','source')
    dst=storage(e,tmp_path/'destination','destination')
    p=tmp_path/'source'/'课程.txt'
    p.write_text('电路理论 第三讲\n这是唯一原件。\n',encoding='utf-8')
    f=e.store.put('file',record(src['id'],p.name,p.stat()))
    return e,src,dst,p,f


def wait(e,p):
    deadline=time.time()+15
    while p['id'] in e.running and time.time()<deadline:
        time.sleep(.02)
    assert p['id'] not in e.running,'background operation timed out'
    return e.store.get('plan',p['id'])


def run(e,p):
    e.approve(p['id'],p['digest'])
    e.execute(p['id'])
    return wait(e,p)


def test_copy_release_restore_preserves_bytes_and_xattrs(env):
    e,s,d,path,f=env
    original=path.read_bytes()
    set_attr(path,'com.storage-steward.test',b'metadata')
    f=e.store.put('file',record(s['id'],path.name,path.stat()))
    p=run(e,e.plan([f['id']],d['id'],prefix='学习'))
    assert p['state']=='completed',p
    out=Path(d['root'])/'学习'/path.name
    assert path.read_bytes()==out.read_bytes()==original
    assert get_attr(out,'com.storage-steward.test')==b'metadata'
    e.release(p['id'],p['digest'],'移除 1 个本地原件')
    p=wait(e,p)
    assert p['state']=='completed',p
    assert not path.exists()
    assert p['rows'][0]['state']=='released'
    restored=run(e,e.restore(p['id']))
    assert restored['state']=='completed',restored
    assert path.read_bytes()==original
    assert get_attr(path,'com.storage-steward.test')==b'metadata'


def test_no_approval_no_write(env):
    e,s,d,path,f=env
    p=e.plan([f['id']],d['id'])
    with pytest.raises(ValueError,match='面板确认'):
        e.execute(p['id'])
    assert not list(Path(d['root']).iterdir())


def test_pause_then_resume_keeps_source(env,monkeypatch):
    from steward.engine import Paused
    e,s,d,path,f=env
    p=e.plan([f['id']],d['id'])
    original=e._tick
    monkeypatch.setattr(e,'_tick',lambda pid: (_ for _ in ()).throw(Paused('pause')))
    p=run(e,p)
    assert p['state']=='paused' and path.exists()
    monkeypatch.setattr(e,'_tick',original)
    e.execute(p['id']);p=wait(e,p)
    assert p['state']=='completed' and path.exists()


def test_cancel_never_removes_source(env,monkeypatch):
    from steward.engine import Paused
    e,s,d,path,f=env
    monkeypatch.setattr(e,'_tick',lambda pid: (_ for _ in ()).throw(Paused('cancel')))
    p=run(e,e.plan([f['id']],d['id']))
    assert p['state']=='cancelled'
    assert path.exists() and not list(Path(d['root']).iterdir())


def test_disk_full_blocks_copy(env,monkeypatch):
    e,s,d,path,f=env
    monkeypatch.setattr(Local,'usage',lambda self:dict(total=100,used=100,free=0))
    p=run(e,e.plan([f['id']],d['id']))
    assert p['state']=='failed' and '空间不足' in p['error']
    assert path.exists()


def test_acl_and_birth_time_roundtrip(env):
    import subprocess,pwd
    e,s,d,path,f=env
    subprocess.run(['/bin/chmod','+a','user:'+pwd.getpwuid(os.getuid()).pw_name+' allow read',str(path)],check=True)
    with path.open('rb') as fd:
        before_acl=xattrs.acl(fd.fileno())
    before_birth=path.stat().st_birthtime
    f=e.store.put('file',record(s['id'],path.name,path.stat()))
    p=run(e,e.plan([f['id']],d['id']))
    assert p['state']=='completed',p.get('error')
    out=Path(d['root'])/path.name
    with out.open('rb') as fd:
        assert xattrs.acl(fd.fileno())==before_acl
    assert abs(out.stat().st_birthtime-before_birth)<.000002


def test_metadata_changed_blocks_release(env):
    e,s,d,path,f=env
    set_attr(path,'com.storage-steward.test',b'ORIGINAL')
    f=e.store.put('file',record(s['id'],path.name,path.stat()))
    p=run(e,e.plan([f['id']],d['id']))
    set_attr(Path(d['root'])/path.name,'com.storage-steward.test',b'changed')
    e.release(p['id'],p['digest'],'移除 1 个本地原件')
    p=wait(e,p)
    assert p['state']=='release_failed' and path.exists()


def test_changed_source_invalidates_plan(env):
    e,s,d,path,f=env
    p=e.plan([f['id']],d['id'])
    path.write_text('changed')
    p=run(e,p)
    assert p['state']=='failed'
    assert path.read_text()=='changed'
    assert not list(Path(d['root']).iterdir())


def test_existing_destination_not_overwritten(env):
    e,s,d,path,f=env
    target=Path(d['root'])/f['name']
    target.write_text('other important content')
    p=run(e,e.plan([f['id']],d['id']))
    assert p['state']=='failed'
    assert target.read_text()=='other important content'
    assert path.exists()


def test_symlink_source_and_target_blocked(env,tmp_path):
    e,s,d,path,f=env
    original=path.read_bytes()
    path.unlink();path.symlink_to(tmp_path/'outside')
    p=run(e,e.plan([f['id']],d['id']))
    assert p['state']=='failed'
    path.unlink();path.write_bytes(original)
    f=e.store.put('file',record(s['id'],path.name,path.stat()))
    outside=tmp_path/'outside';outside.mkdir()
    (Path(d['root'])/'escape').symlink_to(outside)
    p=run(e,e.plan([f['id']],d['id'],prefix='escape'))
    assert p['state']=='failed'
    assert not list(outside.iterdir())


@pytest.mark.parametrize('prefix',['../escape','/tmp/escape','a/../../escape','.secret','a\\evil','a\nfile'])
def test_unsafe_paths_rejected(env,prefix):
    e,s,d,path,f=env
    with pytest.raises(ValueError):e.plan([f['id']],d['id'],prefix=prefix)


def test_device_replaced(env):
    e,s,d,path,f=env
    p=e.plan([f['id']],d['id'])
    root=Path(d['root']);root.rename(root.with_name('detached'));root.mkdir()
    p=run(e,p)
    assert p['state']=='failed'
    assert not list(root.iterdir())
    assert path.exists()


def test_release_rechecks_target(env):
    e,s,d,path,f=env
    p=run(e,e.plan([f['id']],d['id']))
    (Path(d['root'])/f['name']).write_text('corrupt')
    e.release(p['id'],p['digest'],'移除 1 个本地原件')
    p=wait(e,p)
    assert p['state']=='release_failed'
    assert path.exists()


def test_release_rechecks_source(env):
    e,s,d,path,f=env
    p=run(e,e.plan([f['id']],d['id']))
    path.write_text('new edits')
    e.release(p['id'],p['digest'],'移除 1 个本地原件')
    p=wait(e,p)
    assert p['state']=='release_failed'
    assert path.read_text()=='new edits'


def test_keep_local_blocks_release(env):
    e,s,d,path,f=env
    p=run(e,e.plan([f['id']],d['id']))
    e.protect(f['id'],keep_local=True)
    with pytest.raises(ValueError):e.release(p['id'],p['digest'],'移除 1 个本地原件')
    assert path.exists()


def test_rename_atomic_and_undo(env):
    e,s,d,path,f=env
    p=run(e,e.plan([f['id']],s['id'],proposals=[dict(file_id=f['id'],name='电路理论.txt',folder='学习')],operation='rename'))
    assert p['state']=='completed',p
    assert not path.exists()
    p2=run(e,e.restore(p['id']))
    assert p2['state']=='completed',p2
    assert path.exists()


def test_rename_collision_keeps_both(env):
    e,s,d,path,f=env
    other=path.with_name('已有.txt');other.write_text('KEEP')
    p=run(e,e.plan([f['id']],s['id'],proposals=[dict(file_id=f['id'],name=other.name)],operation='rename'))
    assert p['state']=='failed'
    assert path.exists() and other.read_text()=='KEEP'


def test_no_rename_rule_also_blocks_renamed_copy(env):
    e,s,d,path,f=env
    e.protect(f['id'],no_rename=True)
    p=run(e,e.plan([f['id']],d['id'],proposals=[dict(file_id=f['id'],name='other.txt')]))
    assert p['state']=='failed'


def test_auto_rule_scope_and_revision(env):
    e,s,d,path,f=env
    rule=e.rule(s['id'],d['id'],mode='auto')
    p=e.plan([f['id']],d['id'],rule_id=rule['id'],proposals=[dict(file_id=f['id'],confidence=.95)])
    e.rule(s['id'],d['id'],mode='suggest',rule_id=rule['id'])
    with pytest.raises(ValueError):e.execute(p['id'])
    rule=e.rule(s['id'],d['id'],mode='auto',rule_id=rule['id'])
    p=e.plan([f['id']],d['id'],rule_id=rule['id'],proposals=[dict(file_id=f['id'],confidence=.95)])
    e.execute(p['id']);p=wait(e,p)
    assert p['state']=='completed',p
    assert path.exists()


def test_manifest_tampering_rejected(env):
    e,s,d,path,f=env
    p=e.plan([f['id']],d['id']);e.approve(p['id'],p['digest'])
    p=e.store.get('plan',p['id']);p['rows'][0]['dest']='not-approved.txt';e.store.put('plan',p)
    with pytest.raises(ValueError,match='不一致'):e.execute(p['id'])


def test_scan_skips_repository_and_placeholders(env):
    e,s,d,path,f=env
    repo=path.parent/'project';repo.mkdir();(repo/'.git').mkdir();(repo/'code.py').write_text('secret')
    app=path.parent/'Thing.app';app.mkdir();(app/'asset').write_text('not user document')
    files,errors,skipped,truncated=scan_local(s,e.store.home)
    assert [x['name'] for x in files]==[path.name]
    assert len(skipped)>=2
    assert not truncated


def test_api_auth_and_cross_origin(tmp_path):
    app=create_app(tmp_path/'data',seed=False)
    with TestClient(app,base_url='http://127.0.0.1') as c:
        assert c.get('/api/state').status_code==401
        headers={'x-steward-token':app.state.token}
        assert c.get('/api/state',headers=headers).status_code==200
        assert c.post('/api/rule',json={},headers={**headers,'Origin':'https://evil.example'}).status_code==403
        assert c.get('/api/state',headers={**headers,'Host':'evil.example'}).status_code==403


@pytest.mark.parametrize('own_client', [False, True])
def test_google_setup_reaches_oauth_without_stdin_or_secret_in_argv(tmp_path, own_client):
    from steward.remote import Rclone
    r=Rclone(tmp_path)
    if not r.available():
        pytest.skip('rclone runtime unavailable')
    with pytest.raises(ValueError,match='共用客户端'):
        r.google_auth_args()
    assert not r.config.exists()
    secret='test-secret-not-a-real-credential'
    args=r.google_auth_args(client_id='123-test.apps.googleusercontent.com' if own_client else '',
                           client_secret=secret if own_client else '', allow_shared=not own_client)
    assert secret not in ' '.join(args)
    assert r.config.stat().st_mode & 0o777 == 0o600
    # Ask rclone for its next non-interactive step, without opening a browser or contacting Google.
    args=[x for x in args if x != '--no-output']
    args=[('config_is_local=false' if x == 'config_is_local=true' else x) for x in args]
    result=json.loads(r.run(args+['--non-interactive'],timeout=10))
    assert result.get('Option',{}).get('Name') == 'config_token', result
    assert not result.get('Error'), result


def test_duplicate_detection_never_deletes(env):
    e,s,d,path,f=env
    other=path.with_name('副本.txt');other.write_bytes(path.read_bytes())
    f2=e.store.put('file',record(s['id'],other.name,other.stat()))
    result=e.duplicates([f['id'],f2['id']])
    assert len(result)==1
    assert path.exists() and other.exists()


def test_cloud_roundtrip_uses_real_rclone_and_metadata(env,tmp_path):
    e,s,d,path,f=env
    if not e.cloud.available():pytest.skip('rclone not installed')
    remote=tmp_path/'remote';remote.mkdir()
    e.cloud.config.write_text('[sandbox]\ntype = local\n')
    # Real rclone local backend as a deterministic stand-in; no network or user cloud writes.
    cloud=dict(id='cloud',label='测试远端',kind='remote',remote='sandbox',root=str(remote).lstrip('/'),role='archive')
    # local backend resolves absolute local root; override only ref for the test transport.
    original_ref=e.cloud.ref
    e.cloud.ref=lambda storage,rel='': 'sandbox:'+str(remote/rel) if storage.get('remote')=='sandbox' else original_ref(storage,rel)
    e.store.put('storage',cloud)
    set_attr(path,'com.storage-steward.test',b'cloud metadata')
    f=e.store.put('file',record(s['id'],path.name,path.stat()))
    p=run(e,e.plan([f['id']],'cloud',prefix='学习'))
    assert p['state']=='completed',p
    assert p['rows'][0]['metadata_sha256']
    e.release(p['id'],p['digest'],'移除 1 个本地原件');p=wait(e,p)
    assert p['state']=='completed',p
    assert not path.exists()
    restore=run(e,e.restore(p['id']))
    assert restore['state']=='completed',restore
    assert get_attr(path,'com.storage-steward.test')==b'cloud metadata'
