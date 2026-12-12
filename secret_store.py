"""Keep service keys on this computer, sealed with the Windows account (DPAPI).

Only the same Windows user on the same machine can open a sealed key again; copying the settings
elsewhere gives nothing usable. On other systems nothing is kept and every call is a no-op.
"""
from __future__ import annotations

import base64
import ctypes
import hashlib
import sys

ENTROPY = b"ComicWorkbench service key v1"
UI_FORBIDDEN = 0x1


def available() -> bool:
    return sys.platform == "win32"


def slot(kind: str, endpoint: str) -> str:
    """The settings key a sealed key for this service lives under; the address itself is not stored."""
    digest = hashlib.sha256(endpoint.strip().encode("utf-8")).hexdigest()[:16]
    return f"saved_keys/{kind}_{digest}"


if available():
    from ctypes import wintypes

    class _Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    _crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _crypt32.CryptProtectData.argtypes = [ctypes.POINTER(_Blob), wintypes.LPCWSTR, ctypes.POINTER(_Blob),
                                          ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
    _crypt32.CryptProtectData.restype = wintypes.BOOL
    _crypt32.CryptUnprotectData.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.POINTER(_Blob),
                                            ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
    _crypt32.CryptUnprotectData.restype = wintypes.BOOL
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p

    def _blob(data: bytes):
        buffer = ctypes.create_string_buffer(data, len(data))
        return _Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char))), buffer

    def _run(function, data: bytes, *extra) -> bytes | None:
        source, keep = _blob(data)
        entropy, keep_entropy = _blob(ENTROPY)
        out = _Blob()
        if not function(ctypes.byref(source), *extra, ctypes.byref(entropy), None, None, UI_FORBIDDEN,
                        ctypes.byref(out)):
            return None
        try:
            return ctypes.string_at(out.pbData, out.cbData)
        finally:
            _kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))


def seal(text: str) -> str | None:
    """The key sealed for this Windows account, as text for the settings; None if it cannot be kept."""
    if not available() or not text:
        return None
    sealed = _run(_crypt32.CryptProtectData, text.encode("utf-8"), "ComicWorkbench")
    return base64.b64encode(sealed).decode("ascii") if sealed else None


def unseal(sealed) -> str:
    """The key back from seal(); empty if there is none or it belongs to another account or machine."""
    if not available() or not isinstance(sealed, str) or not sealed:
        return ""
    try:
        data = base64.b64decode(sealed.encode("ascii"), validate=True)
    except (ValueError, UnicodeEncodeError):
        return ""
    opened = _run(_crypt32.CryptUnprotectData, data, None)
    try:
        return opened.decode("utf-8") if opened else ""
    except UnicodeDecodeError:
        return ""
