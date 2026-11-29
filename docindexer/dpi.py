# DocIndexer — Copyright (C) 2026 Andrea Cumini <andrea@osintinfo.net> — www.osintinfo.net
# Licenza GNU AGPL-3.0 con i termini aggiuntivi del file NOTICE (attribuzione all'autore).
"""DPI awareness, the DPI of the monitor a window is on, and the display diagnostic log.

set_awareness() must run before Tk is imported: the first call in a process wins. Per-monitor v1 is
used on purpose (the mode CustomTkinter is written for): with v2 its windows are known to grow when
they move between monitors with different zooms.
"""
from __future__ import annotations

import ctypes
import os
import sys
import time

IS_WINDOWS = sys.platform == "win32"
_result = "not called"


def set_awareness() -> None:
    global _result
    if not IS_WINDOWS:
        return
    try:
        hr = ctypes.windll.shcore.SetProcessDpiAwareness(2) & 0xFFFFFFFF
        _result = f"SetProcessDpiAwareness(2)=0x{hr:08x}"      # 0x80070005 = already fixed by manifest/override
    except (AttributeError, OSError) as exc:
        _result = f"SetProcessDpiAwareness failed: {exc!r}"


def window_dpi(window) -> int | None:
    """DPI Windows uses for this very window (96 = 100 %); None if unknown."""
    if not IS_WINDOWS:
        return None
    try:
        fn = ctypes.windll.user32.GetDpiForWindow               # Windows 10 1607+
        fn.argtypes, fn.restype = [ctypes.c_void_p], ctypes.c_uint
        return int(fn(window.winfo_id())) or None
    except Exception:  # noqa: BLE001
        return None


def patch_customtkinter() -> None:
    """CustomTkinter reads the monitor's DPI; use the window's own DPI, so that a compatibility override
    or a system-aware process cannot make the two disagree."""
    import customtkinter as ctk

    tracker = ctk.ScalingTracker
    if getattr(tracker, "_docindexer_dpi", False):
        return
    original = tracker.get_window_dpi_scaling.__func__

    def get_window_dpi_scaling(cls, window) -> float:
        if not cls.deactivate_automatic_dpi_awareness:
            dpi = window_dpi(window)
            if dpi:
                return dpi / 96
        return original(cls, window)

    tracker.get_window_dpi_scaling = classmethod(get_window_dpi_scaling)
    tracker._docindexer_dpi = True


# ------------------------------------------------------------------ diagnostics
def _try(fn) -> str:
    try:
        return str(fn())
    except Exception as exc:  # noqa: BLE001
        return f"? ({type(exc).__name__})"


def _awareness() -> str:
    u = ctypes.windll.user32
    u.GetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    u.GetAwarenessFromDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    v = u.GetAwarenessFromDpiAwarenessContext(u.GetThreadDpiAwarenessContext())
    return {0: "0 unaware", 1: "1 system", 2: "2 per-monitor"}.get(v, str(v))


def _monitor_dpi(window, kind: int) -> int:
    u = ctypes.WinDLL("user32")        # private handles: do not change argtypes CustomTkinter relies on
    s = ctypes.WinDLL("shcore")
    u.MonitorFromWindow.argtypes, u.MonitorFromWindow.restype = [ctypes.c_void_p, ctypes.c_uint], ctypes.c_void_p
    s.GetDpiForMonitor.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p]
    x, y = ctypes.c_uint(), ctypes.c_uint()
    hr = s.GetDpiForMonitor(u.MonitorFromWindow(window.winfo_id(), 2), kind, ctypes.byref(x), ctypes.byref(y))
    return x.value if hr == 0 else -1


def _modes() -> str:
    """Current mode and largest listed mode (normally the native one) of every active display."""
    from ctypes import wintypes as w

    class DEVMODE(ctypes.Structure):
        _fields_ = [("name", ctypes.c_wchar * 32), ("ver", w.WORD * 2), ("size", w.WORD), ("extra", w.WORD),
                    ("fields", w.DWORD), ("pos", ctypes.c_long * 2), ("orient", w.DWORD), ("fixed", w.DWORD),
                    ("misc", ctypes.c_short * 5), ("form", ctypes.c_wchar * 32), ("logpix", w.WORD),
                    ("bpp", w.DWORD), ("width", w.DWORD), ("height", w.DWORD), ("flags", w.DWORD),
                    ("freq", w.DWORD), ("tail", w.DWORD * 8)]

    class DEVICE(ctypes.Structure):
        _fields_ = [("cb", w.DWORD), ("name", ctypes.c_wchar * 32), ("desc", ctypes.c_wchar * 128),
                    ("flags", w.DWORD), ("id", ctypes.c_wchar * 128), ("key", ctypes.c_wchar * 128)]

    u, out, i = ctypes.WinDLL("user32"), [], 0
    u.EnumDisplaySettingsW.argtypes = [ctypes.c_wchar_p, w.DWORD, ctypes.c_void_p]
    dev = DEVICE(cb=ctypes.sizeof(DEVICE))
    while u.EnumDisplayDevicesW(None, i, ctypes.byref(dev), 0):
        i += 1
        if not dev.flags & 1:                                   # not part of the desktop
            continue
        m = DEVMODE(size=ctypes.sizeof(DEVMODE))
        u.EnumDisplaySettingsW(dev.name, 0xFFFFFFFF, ctypes.byref(m))
        cur, best, n = (m.width, m.height), (0, 0), 0
        while u.EnumDisplaySettingsW(dev.name, n, ctypes.byref(m)):
            best = max(best, (m.width, m.height), key=lambda t: t[0] * t[1])
            n += 1
        out.append(f"{dev.name} current={cur[0]}x{cur[1]} largest={best[0]}x{best[1]}")
    return "; ".join(out)


def _compat() -> str:
    """Compatibility > "Override high DPI scaling" flags set for this exe."""
    import winreg

    found = []
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, r"Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers") as k:
                found.append(winreg.QueryValueEx(k, sys.executable)[0])
        except OSError:
            pass
    return "; ".join(found) or "none"


def log(window, event: str, user_zoom) -> None:
    """Append one block to display.log, next to config.json. Never raises: it is only a diagnostic."""
    try:
        import json

        import customtkinter as ctk

        from . import __version__, theme
        from .config import CONFIG_PATH, DATA_DIR

        t = ctk.ScalingTracker
        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8")) if CONFIG_PATH.exists() else {}
        rows = [
            ("version", lambda: __version__), ("exe", lambda: sys.executable), ("config", lambda: CONFIG_PATH),
            ("config ui_zoom / ui_scale", lambda: f"{raw.get('ui_zoom')} / {raw.get('ui_scale')}"),
            ("zoom in use / text scale", lambda: f"{user_zoom} / {theme.text_scale_factor()}"),
            ("CTk dpi / widget / window (effective)",
             lambda: f"{t.window_dpi_scaling_dict.get(window)} / {t.get_widget_scaling(window):.3f} / "
                     f"{t.get_window_scaling(window):.3f}"),
            ("tk scaling (1.333 = 100%)", lambda: window.tk.call("tk", "scaling")),
            ("window / screen (px)", lambda: f"{window.winfo_width()}x{window.winfo_height()} / "
                                             f"{window.winfo_screenwidth()}x{window.winfo_screenheight()}"),
        ]
        if IS_WINDOWS:
            u = ctypes.windll.user32
            rows += [
                ("awareness", lambda: f"{_awareness()}, {_result}"),
                ("dpi system / window", lambda: f"{u.GetDpiForSystem()} / {window_dpi(window)}"),
                ("dpi monitor effective / raw", lambda: f"{_monitor_dpi(window, 0)} / {_monitor_dpi(window, 2)}"),
                ("displays", _modes), ("compatibility flags", _compat),
                ("windows build", lambda: sys.getwindowsversion().build),
            ]
        path = DATA_DIR / "display.log"
        if path.exists() and path.stat().st_size > 200_000:     # keep it small
            path.unlink()
        text = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {event} (pid {os.getpid()})\n"
        text += "".join(f"  {name}: {_try(fn)}\n" for name, fn in rows)
        with open(path, "a", encoding="utf-8") as f:
            f.write(text)
    except Exception:  # noqa: BLE001
        pass
