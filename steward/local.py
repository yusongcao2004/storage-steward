"""macOS local adapter: no symlink following, no overwrite, stable device identity."""
import contextlib
import ctypes
import hashlib
import os
import plistlib
import shutil
import stat
import subprocess
import sys
from pathlib import Path, PurePosixPath
from . import xattrs

BLOCK = 1024 * 1024
PACKAGES = {'.app', '.photoslibrary', '.photolibrary', '.bundle', '.framework', '.pvm', '.vmwarevm', '.sparsebundle', '.band', '.logicx'}
SKIP = {'Library', 'node_modules', '.git', '.venv', 'venv', '__pycache__', 'StorageStewardData', 'StorageStewardRuntime'}
PROJECT_MARKERS = {'.git', 'pyvenv.cfg', 'package.json', 'pyproject.toml', 'Cargo.toml'}
SENSITIVE = {'.key', '.pem', '.p12', '.pfx', '.keychain', '.keychain-db', '.sqlite', '.sqlite3', '.db'}
DATALLESS = 0x40000000


def relative(value, empty=False):
    if not isinstance(value, str) or '\\' in value or any(ord(c) < 32 for c in value):
        raise ValueError('路径含不支持的字符')
    if not value and empty:
        return ''
    p = PurePosixPath(value)
    if not value or p.is_absolute() or any(c in ('', '.', '..') for c in value.split('/')):
        raise ValueError('必须使用安全的相对路径，不允许 .. 或绝对路径')
    if any(len(c.encode()) > 240 for c in p.parts):
        raise ValueError('文件名过长')
    if any(c.startswith('.') for c in p.parts):
        raise ValueError('不操作隐藏路径')
    return str(p)


def protected(parts):
    return any(p in SKIP or p.startswith('.') or Path(p).suffix.lower() in PACKAGES for p in parts)


def volume_info(path):
    if sys.platform != 'darwin':
        return {'uuid': str(os.stat(path).st_dev), 'mount': str(path), 'external': False}
    # diskutil accepts a volume/device, not an arbitrary directory inside a volume.
    df = subprocess.run(['/bin/df', '-P', str(path)], capture_output=True, text=True, timeout=10)
    lines = df.stdout.splitlines()
    if df.returncode or len(lines) < 2:
        raise ValueError('无法定位目录所在的磁盘')
    device = lines[-1].split()[0]
    r = subprocess.run(['/usr/sbin/diskutil', 'info', '-plist', device], capture_output=True, timeout=10)
    if r.returncode:
        raise ValueError('无法识别磁盘身份')
    p = plistlib.loads(r.stdout)
    return {'uuid': p.get('VolumeUUID') or p.get('DiskUUID'), 'mount': p.get('MountPoint'), 'external': p.get('Internal') is False}


def snapshot(st):
    return {k: getattr(st, k) for k in ('st_dev', 'st_ino', 'st_size', 'st_mtime_ns', 'st_ctime_ns')}


class Local:
    def __init__(self, storage):
        self.storage = storage
        self.root = Path(storage['root'])

    def check(self):
        if self.storage.get('kind') == 'planned' or not self.root.is_dir():
            raise ValueError('存储设备未连接或目录不可访问')
        if self.root.is_symlink():
            raise ValueError('存储根目录变成了符号链接')
        st = self.root.stat()
        if st.st_dev != self.storage['device'] or st.st_ino != self.storage['root_inode']:
            raise ValueError('存储目录或设备身份变化，请重新绑定')
        if self.storage.get('external'):
            info = volume_info(self.root)
            if not self.storage.get('volume_uuid') or info['uuid'] != self.storage['volume_uuid']:
                raise ValueError('外接盘 UUID 不一致')
        return st

    @contextlib.contextmanager
    def parent(self, rel, create=False):
        rel = relative(rel)
        self.check()
        parts = PurePosixPath(rel).parts
        if protected(parts):
            raise ValueError('应用、隐藏目录或受保护目录不可操作')
        fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            if os.fstat(fd).st_ino != self.storage['root_inode']:
                raise ValueError('根目录发生变化')
            for part in parts[:-1]:
                for marker in PROJECT_MARKERS:
                    try:
                        os.stat(marker, dir_fd=fd, follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    raise ValueError('项目或运行环境作为整体保护，请选择独立文档子目录')
                if create:
                    try:
                        os.mkdir(part, mode=0o700, dir_fd=fd)
                    except FileExistsError:
                        pass
                new = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                os.close(fd)
                fd = new
                if os.fstat(fd).st_dev != self.storage['device']:
                    raise ValueError('路径穿过其他挂载设备')
            for marker in PROJECT_MARKERS:
                try:
                    os.stat(marker, dir_fd=fd, follow_symlinks=False)
                except FileNotFoundError:
                    continue
                raise ValueError('项目或运行环境作为整体保护，请选择独立文档子目录')
            yield fd, parts[-1]
        finally:
            os.close(fd)

    @contextlib.contextmanager
    def read(self, rel, expected=None):
        with self.parent(rel) as (pfd, name):
            st = os.stat(name, dir_fd=pfd, follow_symlinks=False)
            if not stat.S_ISREG(st.st_mode) or getattr(st, 'st_flags', 0) & DATALLESS:
                raise ValueError('仅支持已经下载的普通文件；不会自动下载占位文件')
            if getattr(st, 'st_flags', 0) & 0x60006:
                raise ValueError('锁定或只追加文件需由用户单独处理')
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=pfd)
            with os.fdopen(fd, 'rb') as f:
                st = os.fstat(fd)
                if expected and snapshot(st) != expected:
                    raise ValueError('源文件已变化，请重新生成计划')
                yield f, st
                if snapshot(os.fstat(fd)) != snapshot(st):
                    raise ValueError('读取期间文件发生变化')

    def digest(self, rel, expected=None, tick=lambda: None):
        with self.read(rel, expected) as (f, st):
            h = hashlib.sha256()
            while block := f.read(BLOCK):
                tick()
                h.update(block)
        return h.hexdigest()

    def stat(self, rel):
        with self.parent(rel) as (fd, name):
            st = os.stat(name, dir_fd=fd, follow_symlinks=False)
        if not stat.S_ISREG(st.st_mode) or getattr(st, 'st_flags', 0) & DATALLESS:
            raise ValueError('不是已下载的普通文件')
        return snapshot(st)

    def exists(self, rel):
        try:
            with self.parent(rel) as (fd, name):
                os.stat(name, dir_fd=fd, follow_symlinks=False)
            return True
        except FileNotFoundError:
            return False

    def usage(self):
        self.check()
        u = shutil.disk_usage(self.root)
        return dict(total=u.total, used=u.used, free=u.free)

    def copy_from(self, source, src_rel, dst_rel, expected, job_id, tick=lambda: None):
        # Keep directory file descriptors open across the operation. Final publication is exclusive.
        with source.read(src_rel, expected) as (src, st), self.parent(dst_rel, True) as (pfd, name):
            if os.fstat(pfd).st_dev != self.storage['device']:
                raise ValueError('目标设备已变化')
            if self.exists(dst_rel):
                raise ValueError('目标已存在，不覆盖')
            if self.usage()['free'] < st.st_size + 16 * BLOCK:
                raise ValueError('目标空间不足（保留 16 MiB 余量）')
            temp = '.steward-' + job_id + '.partial'
            fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=pfd)
            h = hashlib.sha256()
            metadata = []
            try:
                with os.fdopen(fd, 'wb') as out:
                    while block := src.read(BLOCK):
                        tick()
                        out.write(block)
                        h.update(block)
                    out.flush()
                    os.fsync(out.fileno())
                    os.fchmod(out.fileno(), stat.S_IMODE(st.st_mode))
                    os.utime(out.fileno(), ns=(st.st_atime_ns, st.st_mtime_ns))
                    # Preserve resource forks, Finder metadata and quarantine attributes too.
                    for key in xattrs.keys(src.fileno()):
                        try:
                            value = xattrs.get(src.fileno(), key)
                            xattrs.set(out.fileno(), key, value)
                        except OSError:
                            metadata.append(key)
                    xattrs.copy_metadata(src.fileno(), out.fileno())
                    xattrs.birth(out.fileno(), int(st.st_birthtime * 10**9))
                if snapshot(os.fstat(src.fileno())) != snapshot(st):
                    raise ValueError('复制过程中源文件变化')
                source.check()
                self.check()
                tick()
                os.link(temp, name, src_dir_fd=pfd, dst_dir_fd=pfd, follow_symlinks=False)
                os.fsync(pfd)
            finally:
                # This is only the temporary file created by this copy, never a user original.
                os.unlink(temp, dir_fd=pfd)
        actual = self.digest(dst_rel, tick=tick)
        if h.hexdigest() != actual:
            raise ValueError('目标 SHA-256 校验失败；保留原件')
        return dict(sha256=actual, method='SHA-256 完整读回', metadata_warnings=metadata)

    def rename(self, src_rel, dst_rel, expected):
        self.stat(src_rel)
        if self.stat(src_rel) != expected:
            raise ValueError('文件变化，停止重命名')
        with self.parent(src_rel) as (a, an), self.parent(dst_rel, True) as (b, bn):
            if sys.platform != 'darwin':
                raise ValueError('原子重命名目前仅支持 macOS')
            libc = ctypes.CDLL(None, use_errno=True)
            fn = libc.renameatx_np
            fn.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
            fn.restype = ctypes.c_int
            if fn(a, os.fsencode(an), b, os.fsencode(bn), 4):  # Darwin RENAME_EXCL
                raise OSError(ctypes.get_errno(), '重命名失败；目标可能已存在')

    def remove_verified(self, rel, expected, digest):
        if self.digest(rel, expected) != digest:
            raise ValueError('本地原件与校验记录不一致')
        with self.parent(rel) as (fd, name):
            if snapshot(os.stat(name, dir_fd=fd, follow_symlinks=False)) != expected:
                raise ValueError('原件在确认后变化')
            os.unlink(name, dir_fd=fd)
            os.fsync(fd)
