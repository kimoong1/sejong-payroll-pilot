"""Windows per-user protection for the P78 synthetic store. Never enumerate credentials."""
import ctypes as _ct78
from ctypes import wintypes as _wt78
import functools as _ft78
import os as _os78
import re as _re78


_PREFIX78 = "SejongPayrollPilot/P78/"
_GENERIC78 = 1                # CRED_TYPE_GENERIC
_PERSIST78 = 2                # CRED_PERSIST_LOCAL_MACHINE, current Windows user
_NO_UI78 = 1                  # CRYPTPROTECT_UI_FORBIDDEN, no machine-wide decryption
_NOT_FOUND78 = 1168           # ERROR_NOT_FOUND
_MAX_CRED78 = 5 * 512         # CRED_MAX_CREDENTIAL_BLOB_SIZE
_PBYTE78 = _ct78.POINTER(_ct78.c_ubyte)


class _WinBlob78(_ct78.Structure):
    _fields_ = [("cbData", _wt78.DWORD), ("pbData", _PBYTE78)]


class _WinCred78(_ct78.Structure):
    _fields_ = [
        ("Flags", _wt78.DWORD), ("Type", _wt78.DWORD),
        ("TargetName", _wt78.LPWSTR), ("Comment", _wt78.LPWSTR),
        ("LastWritten", _wt78.FILETIME), ("CredentialBlobSize", _wt78.DWORD),
        ("CredentialBlob", _PBYTE78), ("Persist", _wt78.DWORD),
        ("AttributeCount", _wt78.DWORD), ("Attributes", _ct78.c_void_p),
        ("TargetAlias", _wt78.LPWSTR), ("UserName", _wt78.LPWSTR),
    ]


@_ft78.lru_cache(maxsize=1)
def _win78():
    if _os78.name != "nt":
        raise OSError("P78 requires Windows user protection")
    # LOAD_LIBRARY_SEARCH_SYSTEM32. No process working-directory DLL search.
    adv, crypt, kernel = (_ct78.WinDLL(n, use_last_error=True, winmode=0x800)
                          for n in ("advapi32.dll", "crypt32.dll", "kernel32.dll"))
    ptr = _ct78.c_void_p
    dw = _wt78.DWORD
    wc = _wt78.LPCWSTR
    pc = _ct78.POINTER(_WinCred78)
    pb = _ct78.POINTER(_WinBlob78)
    for func, args, ret in (
        (adv.CredReadW, (wc, dw, dw, _ct78.POINTER(pc)), _wt78.BOOL),
        (adv.CredWriteW, (pc, dw), _wt78.BOOL),
        (adv.CredDeleteW, (wc, dw, dw), _wt78.BOOL),
        (adv.CredFree, (ptr,), None),
        (crypt.CryptProtectData, (pb, wc, pb, ptr, ptr, dw, pb), _wt78.BOOL),
        (crypt.CryptUnprotectData, (pb, _ct78.POINTER(_wt78.LPWSTR), pb, ptr, ptr, dw, pb), _wt78.BOOL),
        (kernel.LocalFree, (ptr,), ptr),
    ):
        func.argtypes = args
        func.restype = ret
    return adv, crypt, kernel


def _target78(scope, *, test_only=False):
    if type(scope) is not str or not _re78.fullmatch(r"(?:test-)?[a-f0-9]{32}", scope):
        raise ValueError("Invalid P78 storage scope")
    if test_only and not scope.startswith("test-"):
        raise ValueError("Only P78 test records may be removed")
    return _PREFIX78 + scope


def _buffer78(data, limit=0xffffffff):
    if type(data) is not bytes or not 1 <= len(data) <= limit:
        raise ValueError("Invalid P78 protection buffer")
    return (_ct78.c_ubyte * len(data)).from_buffer_copy(data)


def cred_read(scope: str) -> bytes | None:
    target = _target78(scope)
    adv = _win78()[0]
    result = _ct78.POINTER(_WinCred78)()
    if not adv.CredReadW(target, _GENERIC78, 0, _ct78.byref(result)):
        code = _ct78.get_last_error()
        if code == _NOT_FOUND78:
            return None
        raise OSError(code, "P78 protected key read failed")
    if not result:
        raise OSError("Missing P78 key response")
    try:
        found = result.contents
        if (found.Type != _GENERIC78 or found.Persist != _PERSIST78
                or found.TargetName != target or not found.CredentialBlob
                or not 1 <= found.CredentialBlobSize <= _MAX_CRED78):
            raise OSError("Invalid P78 protected key")
        try:
            return _ct78.string_at(found.CredentialBlob, found.CredentialBlobSize)
        finally:
            _ct78.memset(found.CredentialBlob, 0, found.CredentialBlobSize)
    finally:
        adv.CredFree(result)


def cred_write(scope: str, blob: bytes):
    target = _target78(scope)
    adv = _win78()[0]
    buf = _buffer78(blob, _MAX_CRED78)
    try:
        item = _WinCred78(Type=_GENERIC78, TargetName=target, Persist=_PERSIST78,
                          UserName="SejongPayrollPilot-P78", CredentialBlobSize=len(buf),
                          CredentialBlob=_ct78.cast(buf, _PBYTE78))
        if not adv.CredWriteW(_ct78.byref(item), 0):
            raise OSError(_ct78.get_last_error(), "P78 protected key write failed")
    finally:
        _ct78.memset(buf, 0, len(buf))


def cred_delete_test(scope: str):
    target = _target78(scope, test_only=True)
    if not _win78()[0].CredDeleteW(target, _GENERIC78, 0):
        code = _ct78.get_last_error()
        if code != _NOT_FOUND78:
            raise OSError(code, "P78 test cleanup failed")


def _dpapi78(data, entropy, *, decrypt):
    _, crypt, kernel = _win78()
    call = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    output = _WinBlob78()
    source = _buffer78(data)
    extra = None
    try:
        extra = _buffer78(entropy)
        inp = _WinBlob78(len(source), _ct78.cast(source, _PBYTE78))
        ent = _WinBlob78(len(extra), _ct78.cast(extra, _PBYTE78))
        ok = call(_ct78.byref(inp), None, _ct78.byref(ent), None, None, _NO_UI78,
                  _ct78.byref(output))
        if not ok or not output.cbData or not output.pbData:
            raise OSError(_ct78.get_last_error(), "P78 user protection failed")
        return _ct78.string_at(output.pbData, output.cbData)
    finally:
        _ct78.memset(source, 0, len(source))
        if extra is not None:
            _ct78.memset(extra, 0, len(extra))
        if output.pbData:
            _ct78.memset(output.pbData, 0, output.cbData)
            kernel.LocalFree(output.pbData)


def protect(data: bytes, entropy: bytes) -> bytes:
    return _dpapi78(data, entropy, decrypt=False)


def unprotect(data: bytes, entropy: bytes) -> bytes:
    return _dpapi78(data, entropy, decrypt=True)
