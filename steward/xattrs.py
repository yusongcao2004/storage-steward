"""Darwin extended-attribute API through already-open file descriptors."""
import ctypes
import os
import sys

if sys.platform == 'darwin':
    libc = ctypes.CDLL(None, use_errno=True)
    libc.flistxattr.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int]
    libc.flistxattr.restype = ctypes.c_ssize_t
    libc.fgetxattr.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_int]
    libc.fgetxattr.restype = ctypes.c_ssize_t
    libc.fsetxattr.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_int]
    libc.fsetxattr.restype = ctypes.c_int


def checked(n):
    if n < 0:
        raise OSError(ctypes.get_errno(), 'Mac 文件属性读取或写入失败')
    if n > 4 * 1024**2:
        raise ValueError('Mac 文件属性超过单项 4 MiB 上限，需专用归档')
    return n


def keys(fd):
    if sys.platform != 'darwin':
        return os.listxattr(fd)
    n = checked(libc.flistxattr(fd, None, 0, 0))
    if not n:
        return []
    buf = ctypes.create_string_buffer(n)
    actual = checked(libc.flistxattr(fd, buf, n, 0))
    return [os.fsdecode(k) for k in buf.raw[:actual].split(b'\0') if k]


def get(fd, key):
    if sys.platform != 'darwin':
        return os.getxattr(fd, key)
    k = os.fsencode(key)
    n = checked(libc.fgetxattr(fd, k, None, 0, 0, 0))
    buf = ctypes.create_string_buffer(n)
    actual = checked(libc.fgetxattr(fd, k, buf, n, 0, 0))
    return buf.raw[:actual]


def set(fd, key, value):
    if sys.platform != 'darwin':
        return os.setxattr(fd, key, value)
    buf = ctypes.create_string_buffer(value)
    checked(libc.fsetxattr(fd, os.fsencode(key), buf, len(value), 0, 0))


def acl(fd):
    if sys.platform != 'darwin':
        raise ValueError('完整 Mac 属性保护仅支持 macOS')
    libc.acl_get_fd_np.argtypes = [ctypes.c_int, ctypes.c_int]
    libc.acl_get_fd_np.restype = ctypes.c_void_p
    libc.acl_to_text.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ssize_t)]
    libc.acl_to_text.restype = ctypes.c_void_p
    libc.acl_free.argtypes = [ctypes.c_void_p]
    p = libc.acl_get_fd_np(fd, 0x100)
    if not p:
        if ctypes.get_errno() == 2:  # ENOENT means no extended ACL on Darwin.
            return ''
        raise OSError(ctypes.get_errno(), '无法读取文件 ACL')
    try:
        n = ctypes.c_ssize_t()
        text = libc.acl_to_text(p, ctypes.byref(n))
        if not text:
            raise OSError(ctypes.get_errno(), '无法编码文件 ACL')
        try:
            return ctypes.string_at(text, n.value).decode()
        finally:
            libc.acl_free(text)
    finally:
        libc.acl_free(p)


def set_acl(fd, text):
    libc.acl_from_text.argtypes = [ctypes.c_char_p]
    libc.acl_from_text.restype = ctypes.c_void_p
    libc.acl_set_fd_np.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
    libc.acl_init.argtypes = [ctypes.c_int]
    libc.acl_init.restype = ctypes.c_void_p
    p = libc.acl_from_text(text.encode()) if text else libc.acl_init(0)
    if not p:
        raise OSError(ctypes.get_errno(), '无法解码文件 ACL')
    try:
        checked(libc.acl_set_fd_np(fd, p, 0x100))
    finally:
        libc.acl_free(p)


def birth(fd, ns):
    class Attr(ctypes.Structure):
        _fields_ = [('count',ctypes.c_uint16),('reserved',ctypes.c_uint16),('common',ctypes.c_uint32),('volume',ctypes.c_uint32),('directory',ctypes.c_uint32),('file',ctypes.c_uint32),('fork',ctypes.c_uint32)]
    class Timespec(ctypes.Structure):
        _fields_ = [('sec',ctypes.c_long),('nsec',ctypes.c_long)]
    attrs = Attr(5,0,0x200,0,0,0,0)
    t = Timespec(ns//10**9,ns%10**9)
    libc.fsetattrlist.argtypes = [ctypes.c_int,ctypes.c_void_p,ctypes.c_void_p,ctypes.c_size_t,ctypes.c_ulong]
    checked(libc.fsetattrlist(fd,ctypes.byref(attrs),ctypes.byref(t),ctypes.sizeof(t),0))


def copy_metadata(src_fd, dst_fd):
    libc.fcopyfile.argtypes = [ctypes.c_int,ctypes.c_int,ctypes.c_void_p,ctypes.c_uint32]
    checked(libc.fcopyfile(src_fd,dst_fd,None,7))
