"""Windows Application log anchor. Payloads must contain no business or session data."""
import ctypes as _evc
from ctypes import wintypes as _evw
import re as _evre
import time as _evtime
import xml.etree.ElementTree as _evxml

_EV_SOURCE = "SejongPayrollPilotP78"
_EV_ID = 7809


def _evbind(dll, name, result, *args):
    proc = getattr(dll, name)
    proc.argtypes = args
    proc.restype = result
    return proc


def _evscope(scope):
    if type(scope) is not str or not _evre.fullmatch("[0-9a-f]{32}", scope):
        raise ValueError("Invalid P78 audit scope")
    return "P78-scope:" + scope


def _evcheck(payload):
    if type(payload) is not str or not _evre.fullmatch("[ -~]{1,256}", payload):
        raise ValueError("Invalid P78 audit value")
    return payload


def latest(scope: str):
    """Read only the newest matching record. Never interpret a query error as an empty log."""
    marker = _evscope(scope)
    dll = _evc.WinDLL("wevtapi.dll", use_last_error=True, winmode=0x800)
    H, W, D, B = _evw.HANDLE, _evw.LPCWSTR, _evw.DWORD, _evw.BOOL
    PD = _evc.POINTER(D)
    query = _evbind(dll, "EvtQuery", H, H, W, W, D)
    fetch = _evbind(dll, "EvtNext", B, H, D, _evc.POINTER(H), D, D, PD)
    render = _evbind(dll, "EvtRender", B, H, H, D, D, _evc.c_void_p, PD, PD)
    close = _evbind(dll, "EvtClose", B, H)
    xpath = (f"*[System[Provider[@Name='{_EV_SOURCE}'] and EventID={_EV_ID}]"
             f" and EventData[Data='{marker}']]")
    handle = query(None, "Application", xpath, 0x201)  # channel path, reverse order
    if not handle:
        raise _evc.WinError(_evc.get_last_error())
    event, count = H(), D()
    try:
        if not fetch(handle, 1, _evc.byref(event), 3000, 0, _evc.byref(count)):
            error = _evc.get_last_error()
            if error == 259:  # ERROR_NO_MORE_ITEMS
                return None
            raise _evc.WinError(error)
        if count.value != 1 or not event:
            raise OSError("Unexpected P78 audit query count")
        xml, used, props = _evc.create_unicode_buffer(16384), D(), D()
        if not render(None, event, 1, _evc.sizeof(xml), xml, _evc.byref(used), _evc.byref(props)):
            raise _evc.WinError(_evc.get_last_error())
        try:
            data = _evxml.fromstring(xml.value).findall("{*}EventData/{*}Data")
        except _evxml.ParseError:
            raise OSError("Invalid P78 event XML") from None
        if len(data) != 2 or data[0].text != marker or not (data[1].text or "").startswith("P78-value:"):
            raise OSError("Invalid P78 event fields")
        return _evcheck(data[1].text[len("P78-value:"):])
    finally:
        if event:
            close(event)
        close(handle)


def emit(scope: str, payload: str):
    """Append a private-scope witness, then require independent readback by provider and scope."""
    marker = _evscope(scope)
    value = "P78-value:" + _evcheck(payload)
    dll = _evc.WinDLL("advapi32.dll", use_last_error=True, winmode=0x800)
    H, W, D, B, U = _evw.HANDLE, _evw.LPCWSTR, _evw.DWORD, _evw.BOOL, _evw.WORD
    register = _evbind(dll, "RegisterEventSourceW", H, W, W)
    report = _evbind(dll, "ReportEventW", B, H, U, U, D, H, U, D, _evc.POINTER(W), H)
    release = _evbind(dll, "DeregisterEventSource", B, H)
    source = register(None, _EV_SOURCE)
    if not source:
        raise _evc.WinError(_evc.get_last_error())
    try:
        values = (W * 2)(marker, value)
        if not report(source, 4, 0, _EV_ID, None, 2, 0, values, None):
            raise _evc.WinError(_evc.get_last_error())
    finally:
        release(source)
    for pause in (0, .025, .05, .1, .2, .4):
        if pause:
            _evtime.sleep(pause)
        if latest(scope) == payload:
            return
    raise OSError("P78 audit readback failed")
