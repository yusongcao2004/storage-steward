import base64
import hashlib
import json
import os
import re
import tempfile
import threading
import time
from pathlib import Path
from .store import Store, uid
from . import xattrs
from .local import Local, relative, SENSITIVE, snapshot
from .remote import Rclone
from .catalog import register_local, scan_local, file_id, record, category, sample_content, suggested_name


def digest_json(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class Paused(Exception):
    pass


class Engine:
    def __init__(self, home=None, seed=True):
        self.store = Store(home)
        self.cloud = Rclone(self.store.home)
        self.lock = threading.RLock()
        self.running = set()
        self.controls = {}
        self.scanning = set()
        for p in self.store.all('plan'):
            if p['state'] in ('running', 'releasing'):
                p['state'] = 'interrupted'
                p['error'] = '上次进程中断；请检查记录后继续，原件状态以实际文件为准'
                self.store.put('plan', p)
        if seed and not self.store.all('storage'):
            for name, label in [('Desktop', '桌面'), ('Downloads', '下载'), ('Documents', '文稿')]:
                path = Path.home() / name
                if path.is_dir():
                    register_local(self.store, label, str(path))
            for sid, label, capacity, role in [('google', 'Google Drive', None, 'archive'), ('ssd', '外接存储（待连接）', None, 'media'), ('onedrive', 'OneDrive', None, 'archive')]:
                self.store.put('storage', dict(id=sid, label=label, kind='planned', root='', role=role, advertised_capacity=capacity, note='待连接；容量待连接后查询，不计入可用空间'))

    def storages(self, live=False):
        out = []
        for s in self.store.all('storage'):
            s = dict(s)
            if s['kind'] == 'planned':
                s.update(status='planned', total=None, used=None, free=None)
            elif s['kind'] == 'local':
                try:
                    s.update(Local(s).usage(), status='connected')
                except (OSError, ValueError) as e:
                    s.update(status='offline', total=None, used=None, free=None, error=str(e))
            else:
                s.update(status='configured', **(s.get('usage') or dict(total=None, used=None, free=None)))
                if live:
                    try:
                        self.cloud.listing(s)
                        s.update(status='connected', **self.cloud.usage(s), verified=time.time())
                    except ValueError as e:
                        s.update(status='offline', error=str(e))
            out.append(s)
        return out

    def add_local(self, label, root, role='general', planned_id=None):
        if planned_id and self.store.get('storage', planned_id)['kind'] != 'planned':
            raise ValueError('仅能绑定尚未连接的计划设备')
        return register_local(self.store, label, root, role, planned_id)

    def add_remote(self, label, remote, root='', role='archive', planned_id=None):
        if remote not in self.cloud.remotes():
            raise ValueError('请先在连接设置中完成此云盘授权')
        import configparser
        config = configparser.ConfigParser(interpolation=None)
        config.read(self.cloud.config)
        provider = config.get(remote, 'type', fallback='')
        if provider in ('iclouddrive','icloud','local','alias','union','combine'):
            raise ValueError('本阶段不接入 iCloud 或绕过本地目录保护的组合后端')
        relative(root, True)
        if planned_id and self.store.get('storage', planned_id)['kind'] != 'planned':
            raise ValueError('不能替换已有存储身份')
        s = dict(id=planned_id or uid(), label=label[:80], kind='remote', remote=remote, root=root, role=role)
        self.cloud.listing(s)
        s['usage'] = self.cloud.usage(s)
        s['verified'] = time.time()
        self.store.event('连接云盘', storage=s['id'], remote=remote)
        return self.store.put('storage', s)

    def scan(self, sid):
        with self.lock:
            if sid in self.scanning:
                return {'state': 'scanning'}
            self.scanning.add(sid)
        def run():
            s = self.store.get('storage', sid)
            try:
                if s['kind'] == 'local':
                    files, errors, skipped, truncated = scan_local(s, self.store.home)
                elif s['kind'] == 'remote':
                    files, errors, skipped, truncated = [], [], [], False
                    for item in self.cloud.listing(s, recursive=True):
                        rel = item['Path']
                        try:
                            relative(rel)
                        except ValueError:
                            skipped.append(rel)
                            continue
                        if 'steward-metadata-' in Path(rel).name:
                            continue
                        native = item['Size'] < 0 or str(item.get('MimeType','')).startswith('application/vnd.google-apps.')
                        files.append(dict(id=file_id(sid, rel), storage_id=sid, rel=rel, name=Path(rel).name, size=max(0,item['Size']), native=native, modified=item.get('ModTime'), accessed_before_scan=None, last_opened=None, category=category(rel), importance='待判断', reasons=['原生在线文档需先导出为普通文件' if native else '云端索引；打开时间未知'], snapshot={k: item.get(k) for k in ('Size', 'ModTime', 'ID', 'MimeType')}, indexed=time.time(), placeholder=False))
                else:
                    raise ValueError('存储尚未连接')
                self.store.replace_files(sid, files)
                self.store.put('scan', dict(id=sid, time=time.time(), count=len(files), bytes=sum(f['size'] for f in files), errors=errors[:100], error_count=len(errors), skipped=skipped[:100], skipped_count=len(skipped), truncated=truncated, state='done'))
                self.store.event('完成索引', storage=sid, count=len(files), errors=len(errors), truncated=truncated)
            except Exception as e:
                self.store.put('scan', dict(id=sid, state='failed', error=str(e), time=time.time()))
            finally:
                self.scanning.discard(sid)
        threading.Thread(target=run, daemon=True).start()
        return {'state': 'scanning'}

    def files(self, sid='', query='', limit=200, offset=0):
        total, rows = self.store.search_files(sid, query, min(limit,1000), offset)
        protections = {p['id']: p for p in self.store.all('protection')}
        for f in rows:
            f['protection'] = protections.get(f['id'], {})
        return {'total': total, 'items': rows}

    def inspect(self, fid):
        f = self.store.get('file', fid)
        s = self.store.get('storage', f['storage_id'])
        if Path(f['name']).suffix.lower() in SENSITIVE:
            return {'file': f, 'text': '', 'note': '密钥、数据库等受保护类型不提取内容'}
        if s['kind'] != 'local':
            return {'file': f, 'text': '', 'note': '云端文件先按明确下载计划取回，索引不自动下载内容'}
        return {'file': f, **sample_content(s, f)}

    def protect(self, fid, no_cloud=False, keep_local=False, no_rename=False, no_delete=False):
        self.store.get('file', fid)
        p = dict(id=fid, no_cloud=no_cloud, keep_local=keep_local, no_rename=no_rename, no_delete=no_delete)
        self.store.event('更新文件保护', file_id=fid, protection=p)
        return self.store.put('protection', p)

    def rule(self, source, target, prefix='', category_name='*', mode='suggest', allow_rename=False, rule_id=None):
        if mode not in ('suggest', 'auto'):
            raise ValueError('未知规则模式')
        self.store.get('storage', source)
        self.store.get('storage', target)
        relative(prefix, True)
        r = dict(id=rule_id or uid(), source=source, target=target, prefix=prefix, category=category_name, mode=mode, allow_rename=allow_rename, revision=uid())
        self.store.event('保存整理规则', rule=r)
        return self.store.put('rule', r)

    def _protection(self, fid):
        try:
            return self.store.get('protection', fid)
        except ValueError:
            return {}

    def _enforce(self, row, operation):
        f, target = row['file'], self.store.get('storage', row['target'])
        if f.get('native'):
            raise ValueError('原生在线文档需在原云盘导出为普通文件后再归档')
        p = self._protection(f['id'])
        if (p.get('no_cloud') or p.get('keep_local')) and target['kind'] == 'remote':
            if p.get('no_cloud'):
                raise ValueError('此文件已设置禁止上云')
        if (operation == 'rename' or Path(row['dest']).name != f['name']) and p.get('no_rename'):
            raise ValueError('此文件已设置禁止重命名')
        if Path(f['rel']).suffix.lower() in SENSITIVE:
            raise ValueError('数据库、密钥等受保护类型不参与批量操作')
        if (operation == 'rename' or Path(row['dest']).name != f['name']) and f['category'] == '项目文件':
            raise ValueError('项目文件可能存在路径引用，不能自动重命名')
        if target['kind'] == 'planned':
            raise ValueError('目标尚未连接，计划保留等待')

    def plan(self, file_ids, target, prefix='', proposals=None, operation='copy', rule_id=None):
        if operation not in ('copy', 'rename') or not 1 <= len(file_ids) <= 500 or len(set(file_ids)) != len(file_ids):
            raise ValueError('每批选择 1–500 个不同文件，操作仅限复制或重命名')
        relative(prefix, True)
        pid = uid()
        specs = {p['file_id']: p for p in (proposals or [])}
        rows, destinations = [], set()
        rules = self.store.get('rule', rule_id) if rule_id else None
        for fid in file_ids:
            f = self.store.get('file', fid)
            spec = specs.get(fid, {})
            sid = spec.get('target', target)
            destination = self.store.get('storage', sid)
            src = self.store.get('storage', f['storage_id'])
            name = spec.get('name', f['name'])
            if '/' in name or Path(name).suffix != Path(f['name']).suffix:
                raise ValueError('新名称必须是单个文件名并保留扩展名')
            folder = spec.get('folder', prefix)
            relative(folder, True)
            # Each remote batch gets a fresh namespace; conflicts never trigger overwrite.
            if destination['kind'] == 'remote':
                folder = '/'.join(x for x in [folder, '整理批次_' + pid[:12]] if x)
            rel = relative('/'.join(x for x in (folder, name) if x))
            if operation == 'rename' and (sid != f['storage_id'] or src['kind'] != 'local'):
                raise ValueError('重命名只在同一个本地存储内执行；跨存储请使用复制并另行确认移除原件')
            if sid == f['storage_id'] and rel == f['rel']:
                raise ValueError('源位置和目标位置相同')
            key = (sid, rel.casefold())
            if key in destinations:
                raise ValueError('此批次存在目标重名，请修改文件名或目录')
            destinations.add(key)
            row = dict(id=uid(), file=f, target=sid, dest=rel, reason=str(spec.get('reason', '用户手动指定'))[:1000], confidence=float(spec.get('confidence', 0)), state='pending')
            if rules:
                if f['storage_id'] != rules['source'] or sid != rules['target'] or (rules['prefix'] and not (f['rel'] == rules['prefix'] or f['rel'].startswith(rules['prefix'] + '/'))) or rules['category'] not in ('*', f['category']):
                    raise ValueError('文件或目标超出规则授权范围')
                if name != f['name'] and not rules['allow_rename']:
                    raise ValueError('此规则没有授权改名')
            rows.append(row)
        manifest = dict(operation=operation, rows=[{k: r[k] for k in ('id', 'file', 'target', 'dest', 'reason')} for r in rows], rule=rules)
        p = dict(id=pid, created=time.time(), operation=operation, manifest=manifest, digest=digest_json(manifest), rows=rows,
                 state='draft', approved=False, rule=rules, bytes=sum(r['file']['size'] for r in rows))
        self.store.event('生成操作计划', plan=pid, digest=p['digest'], count=len(rows))
        return self.store.put('plan', p)

    def suggest(self, file_ids, target='', rule_id=None):
        specs = []
        rule = self.store.get('rule', rule_id) if rule_id else None
        if rule:
            target = rule['target']
        if not target:
            raise ValueError('先选择目标存储或建立分配规则')
        for fid in file_ids:
            f = self.store.get('file', fid)
            content = self.inspect(fid)
            name, reason, confidence = suggested_name(f, content.get('text', ''))
            if rule and not rule['allow_rename']:
                name = f['name']
            specs.append(dict(file_id=fid, name=name, folder=category(f['rel'] + ' ' + content.get('text', '')[:300]), reason=reason, confidence=confidence))
        return self.plan(file_ids, target, proposals=specs, rule_id=rule_id)

    def approve(self, pid, digest):
        with self.lock:
            p = self.store.get('plan', pid)
            if p['digest'] != digest or digest_json(p['manifest']) != digest or p['state'] != 'draft':
                raise ValueError('计划已改变或不在待确认状态')
            p.update(approved=True, approved_at=time.time(), state='approved')
            self.store.event('用户批准计划', plan=pid, digest=digest)
            return self.store.put('plan', p)

    def execute(self, pid):
        with self.lock:
            p = self.store.get('plan', pid)
            if pid in self.running:
                raise ValueError('计划正在执行')
            if p['state'] not in ('draft', 'approved', 'paused', 'failed', 'interrupted'):
                raise ValueError('计划状态不允许执行')
            if digest_json(p['manifest']) != p['digest']:
                raise ValueError('计划清单校验失败')
            if [{k:r[k] for k in ('id','file','target','dest','reason')} for r in p['rows']] != p['manifest']['rows']:
                raise ValueError('待执行对象与批准清单不一致')
            if not p['approved']:
                r = p.get('rule')
                current = self.store.get('rule', r['id']) if r else None
                if not r or current != r or r['mode'] != 'auto' or p['operation'] != 'copy' or any(x['confidence'] < .85 for x in p['rows']):
                    raise ValueError('请在面板确认此计划；自动执行需要明确规则及足够依据')
                if r['category'] == '*' and any(x['file']['category'] in ('重要资料','项目文件') for x in p['rows']):
                    raise ValueError('重要资料或项目文件需要明确分类规则或人工确认')
            p['state'] = 'running'
            p.pop('error', None)
            self.store.put('plan', p)
            self.running.add(pid)
            self.controls[pid] = None
            threading.Thread(target=self._execute, args=(pid,), daemon=True).start()
        return p

    def control(self, pid, action):
        if action not in ('pause', 'cancel'):
            raise ValueError('无效控制')
        with self.lock:
            if pid not in self.running:
                p = self.store.get('plan', pid)
                if action == 'cancel' and p['state'] in ('draft', 'approved', 'paused', 'failed', 'interrupted'):
                    p['state'] = 'cancelled'
                    return self.store.put('plan', p)
                raise ValueError('任务未运行')
            self.controls[pid] = action
        return {'requested': action}

    def _tick(self, pid):
        if self.controls.get(pid):
            raise Paused(self.controls[pid])

    def _source_hash(self, storage, f, tick):
        if storage['kind'] == 'local':
            return Local(storage).digest(f['rel'], f['snapshot'], tick)
        if self.cloud.stat(storage, f['rel']) != f['snapshot']:
            raise ValueError('云端源文件发生变化，请重新扫描')
        return self.cloud.digest(storage, f['rel'], tick)

    def _dest_hash(self, storage, rel, tick=lambda: None):
        if storage['kind'] == 'local':
            return Local(storage).digest(rel, tick=tick)
        return self.cloud.digest(storage, rel, tick)

    def _metadata(self, source, f):
        if source['kind'] != 'local':
            return None
        with Local(source).read(f['rel'], f['snapshot']) as (stream, st):
            attrs = {}
            for key in xattrs.keys(stream.fileno()):
                attrs[key] = base64.b64encode(xattrs.get(stream.fileno(), key)).decode()
            if sum(len(v) for v in attrs.values()) > 4 * 1024 * 1024:
                raise ValueError('文件扩展属性过大，需专用归档方案')
            return dict(mode=st.st_mode & 0o777, atime_ns=st.st_atime_ns, mtime_ns=st.st_mtime_ns, birth_ns=getattr(st,'st_birthtime_ns',int(st.st_birthtime * 10**9)), acl=xattrs.acl(stream.fileno()), xattrs=attrs)

    def _execute(self, pid):
        p = self.store.get('plan', pid)
        tick = lambda: self._tick(pid)
        try:
            for row in p['rows']:
                if row['state'] in ('verified', 'renamed', 'released'):
                    continue
                recovering = row['state'] == 'copying' and bool(row.get('sha256'))
                tick()
                self._enforce(row, p['operation'])
                f = row['file']
                source, target = [self.store.get('storage', sid) for sid in (f['storage_id'], row['target'])]
                if recovering and p['operation'] == 'rename':
                    try:
                        Local(source).stat(f['rel'])
                    except FileNotFoundError:
                        dst_stat = Local(target).stat(row['dest'])
                        if any(dst_stat[k] != f['snapshot'][k] for k in ('st_dev','st_ino','st_size','st_mtime_ns')) or self._dest_hash(target,row['dest'],tick) != row['sha256']:
                            raise ValueError('中断后的改名结果无法确认')
                        row.update(state='renamed',method='中断恢复：相同文件身份和 SHA-256',destination_snapshot=dst_stat,completed=time.time())
                        self.store.put('plan',p)
                        self.store.event('改名中断恢复',plan=pid,row=row['id'])
                        continue
                h = self._source_hash(source, f, tick)
                if row.get('sha256') and row['sha256'] != h:
                    raise ValueError('源内容与此前执行不同')
                row.update(sha256=h, state='copying', metadata=self._metadata(source, f))
                self.store.put('plan', p)
                if p['operation'] == 'rename':
                    Local(source).rename(f['rel'], row['dest'], f['snapshot'])
                    if self._dest_hash(target, row['dest'], tick) != h:
                        raise ValueError('改名后校验未完成，请查看实际文件')
                    row.update(state='renamed', method='原子重命名与 SHA-256 校验')
                else:
                    if source['kind'] == target['kind'] == 'local':
                        if recovering and Local(target).exists(row['dest']):
                            if Local(target).digest(row['dest'], tick=tick) != h:
                                raise ValueError('中断后的目标不匹配，不能覆盖')
                            # Metadata must be verified too before treating the interrupted copy as complete.
                            with Local(target).read(row['dest']) as (stream, st):
                                md = row['metadata']
                                warnings = []
                                for key, value in (md or {}).get('xattrs', {}).items():
                                    try:
                                        if xattrs.get(stream.fileno(), key) != base64.b64decode(value):
                                            warnings.append(key)
                                    except OSError:
                                        warnings.append(key)
                                row['metadata_warnings'] = warnings
                        else:
                            result = Local(target).copy_from(Local(source), f['rel'], row['dest'], f['snapshot'], row['id'], tick)
                            row.update(result)
                    else:
                        self._cloud_transfer(source, target, row, p, tick)
                    if self._source_hash(source, f, tick) != h or self._dest_hash(target, row['dest'], tick) != h:
                        raise ValueError('传输前后内容不一致；保留原件')
                    row.update(state='verified', method='SHA-256 源文件与目标完整读回')
                row['completed'] = time.time()
                if target['kind'] == 'local':
                    row['destination_snapshot'] = Local(target).stat(row['dest'])
                self.store.put('plan', p)
                self.store.event('文件完成', plan=pid, row=row['id'], state=row['state'], sha256=h, destination=row['dest'])
            p['state'] = 'completed'
        except Paused as e:
            p['state'] = 'paused' if str(e) == 'pause' else 'cancelled'
        except Exception as e:
            p.update(state='failed', error=str(e))
            self.store.event('任务停止', plan=pid, error=str(e))
        finally:
            self.store.put('plan', p)
            self.running.discard(pid)
            self.controls.pop(pid, None)

    def _cloud_transfer(self, source, target, row, plan, tick):
        f = row['file']
        stage = self.store.home / 'staging'
        stage.mkdir(exist_ok=True, mode=0o700)
        # Remote-to-local downloads are staged in the destination device through rclone, then
        # exclusively copied into the user-selected path by the local adapter.
        with tempfile.TemporaryDirectory(dir=stage) as temp:
            temp = Path(temp)
            if source['kind'] == 'local':
                # Freeze an approved file through the safe local adapter, so rclone never follows
                # a path that another process can exchange for a symlink while uploading.
                ts = temp.stat()
                staging = dict(kind='local', root=str(temp), device=ts.st_dev, root_inode=ts.st_ino, external=False)
                frozen = Local(staging).copy_from(Local(source), f['rel'], 'payload', f['snapshot'], row['id'], tick)
                if frozen['sha256'] != row['sha256']:
                    raise ValueError('上传快照内容不一致')
                source_ref = str(temp / 'payload')
            else:
                source_ref = self.cloud.ref(source, f['rel'])
            if target['kind'] == 'remote':
                dest_ref = self.cloud.ref(target, row['dest'])
                self.cloud.copy(source_ref, dest_ref, tick)
                if row.get('metadata'):
                    side = temp / 'metadata.json'
                    side.write_text(json.dumps(dict(version=1, sha256=row['sha256'], original_name=f['name'], original_relative_path=f['rel'], source_label=source['label'], metadata=row['metadata']), ensure_ascii=False))
                    side_hash = hashlib.sha256(side.read_bytes()).hexdigest()
                    side_rel = str(Path(row['dest']).parent / ('.steward-metadata-' + row['id'] + '.json')).replace('/.steward-', '/steward-')
                    self.cloud.copy(str(side), self.cloud.ref(target, side_rel), tick)
                    if self.cloud.digest(target, side_rel, tick) != side_hash:
                        raise ValueError('Mac 文件属性记录未通过云端校验')
                    row.update(metadata_sidecar=side_rel, metadata_sha256=side_hash, metadata_warnings=[])
            else:
                if Local(target).usage()['free'] < f['size'] * 2 + 16 * 1024**2 or __import__('shutil').disk_usage(stage).free < f['size'] + 16 * 1024**2:
                    raise ValueError('下载和完整校验所需的临时空间不足')
                download = temp / f['name']
                self.cloud.copy(source_ref, str(download), tick)
                if row.get('restore_metadata'):
                    md = row['restore_metadata']
                    os.chmod(download, md['mode'])
                    os.utime(download, ns=(md['atime_ns'], md['mtime_ns']))
                    with download.open('rb') as opened:
                        for key, value in md['xattrs'].items():
                            xattrs.set(opened.fileno(), key, base64.b64decode(value))
                        xattrs.set_acl(opened.fileno(), md['acl'])
                        xattrs.birth(opened.fileno(), md['birth_ns'])
                st = temp.stat()
                staging = dict(kind='local', root=str(temp), device=st.st_dev, root_inode=st.st_ino, external=False)
                result = Local(target).copy_from(Local(staging), download.name, row['dest'], snapshot(download.stat()), row['id'], tick)
                row.update(result)

    def release(self, pid, digest, phrase):
        # Called only by a separate human-confirmation HTTP endpoint, not exposed as an MCP tool.
        with self.lock:
            p = self.store.get('plan', pid)
            if p['state'] != 'completed' or p['operation'] != 'copy' or p['digest'] != digest or pid in self.running:
                raise ValueError('只有完成校验的复制计划才能移除原件')
            candidates = [r for r in p['rows'] if r['state'] == 'verified']
            if not candidates or phrase != f'移除 {len(candidates)} 个本地原件':
                raise ValueError('确认文字不匹配')
            for r in candidates:
                src = self.store.get('storage', r['file']['storage_id'])
                protection = self._protection(r['file']['id'])
                if src['kind'] != 'local' or protection.get('keep_local') or protection.get('no_delete') or r.get('metadata_warnings'):
                    raise ValueError('有云端源文件、必须本地、禁止删除或属性未完整保存的文件；不能移除')
            p['state'] = 'releasing'
            self.store.put('plan', p)
            self.running.add(pid)
            self.store.event('用户确认移除原件', plan=pid, digest=digest, count=len(candidates))
        def remove():
            try:
                for r in candidates:
                    src = self.store.get('storage', r['file']['storage_id'])
                    dst = self.store.get('storage', r['target'])
                    protection = self._protection(r['file']['id'])
                    if protection.get('keep_local') or protection.get('no_delete'):
                        raise ValueError('文件保护已改变，停止移除原件')
                    if self._dest_hash(dst, r['dest']) != r['sha256']:
                        raise ValueError('归档目标发生变化；停止移除原件')
                    if dst['kind'] == 'local':
                        Local(dst).check()
                        md = r.get('metadata') or {}
                        with Local(dst).read(r['dest']) as (stream, st):
                            if xattrs.acl(stream.fileno()) != md.get('acl'):
                                raise ValueError('目标 ACL 权限不一致，停止移除')
                            for key, value in md.get('xattrs', {}).items():
                                if xattrs.get(stream.fileno(), key) != base64.b64decode(value):
                                    raise ValueError('目标文件属性不一致，停止移除')
                        if Path(dst['root']).is_relative_to(Path(src['root']) / r['file']['rel']):
                            raise ValueError('目标与源路径冲突')
                    elif r.get('metadata'):
                        if self.cloud.digest(dst, r['metadata_sidecar']) != r['metadata_sha256']:
                            raise ValueError('云端文件属性记录发生变化')
                    self.store.event('准备移除原件', plan=pid, row=r['id'], source=r['file']['rel'], sha256=r['sha256'])
                    Local(src).remove_verified(r['file']['rel'], r['file']['snapshot'], r['sha256'])
                    r.update(state='released', released=time.time())
                    self.store.put('plan', p)
                    self.store.event('已移除原件', plan=pid, row=r['id'], logical_bytes=r['file']['size'])
                p['state'] = 'completed'
            except Exception as e:
                p.update(state='release_failed', error=str(e))
                self.store.event('原件移除停止', plan=pid, error=str(e))
            finally:
                self.store.put('plan', p)
                self.running.discard(pid)
        threading.Thread(target=remove, daemon=True).start()
        return p

    def restore(self, pid):
        old = self.store.get('plan', pid)
        ids, specs = [], []
        for r in old['rows']:
            if r['state'] not in ('verified', 'released', 'renamed'):
                continue
            target = self.store.get('storage', r['target'])
            if self._dest_hash(target, r['dest']) != r['sha256']:
                raise ValueError('恢复源与原校验记录不同')
            f = dict(r['file'], id=file_id(r['target'], r['dest']), rel=r['dest'], name=Path(r['dest']).name, storage_id=r['target'])
            f['snapshot'] = Local(target).stat(r['dest']) if target['kind'] == 'local' else self.cloud.stat(target, r['dest'])
            self.store.put('file', f)
            ids.append(f['id'])
            parent = str(Path(r['file']['rel']).parent)
            specs.append(dict(file_id=f['id'], name=r['file']['name'], target=r['file']['storage_id'], folder='' if parent == '.' else parent, reason='恢复原路径；同名存在时停止'))
        if not ids:
            raise ValueError('没有可恢复的文件')
        p = self.plan(ids, specs[0]['target'], proposals=specs, operation='rename' if old['operation'] == 'rename' else 'copy')
        for row, original in zip(p['rows'], [r for r in old['rows'] if r['state'] in ('verified', 'released', 'renamed')]):
            row['restore_metadata'] = original.get('metadata')
        return self.store.put('plan', p)

    def duplicates(self, file_ids):
        if len(file_ids) > 100:
            raise ValueError('每次最多校验 100 个文件')
        groups = {}
        for fid in file_ids:
            f = self.store.get('file', fid)
            s = self.store.get('storage', f['storage_id'])
            if s['kind'] != 'local' or f.get('placeholder') or f['size'] > 512 * 1024**2:
                continue
            h = Local(s).digest(f['rel'], f['snapshot'])
            groups.setdefault(h, []).append(f)
        return [dict(sha256=h, files=fs, note='内容相同不代表用途相同；没有自动删除') for h, fs in groups.items() if len(fs) > 1]
