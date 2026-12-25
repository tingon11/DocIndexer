# DocIndexer — Copyright (C) 2026 Andrea Cumini <andrea@osintinfo.net> — www.osintinfo.net
# Licenza GNU AGPL-3.0 con i termini aggiuntivi del file NOTICE (attribuzione all'autore).
"""DPI awareness, the DPI of the monitor a window is on, and the display diagnostic log.

set_awareness() must run before Tk is imported: the first call in a process wins. Per-monitor v1 is
used on purpose (the mode CustomTkinter is written for): with v2 its windows are known to grow when
they move between monitors with different zooms.
"""
from __future__ import annotations

import ctypes
import functools
import os
import sys
import time
import weakref
from ctypes import wintypes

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


# ------------------------------------------------------------------ zoom of each screen
# {"default": %, "screens": {screen key: %}}: the zoom in use, copied from config.json by set_zooms()
_zooms: dict = {"default": 100, "screens": {}}
_guess: dict[str, int] = {}                # screens never seen before: zoom taken from the same model
_names: dict[str, tuple[float, str]] = {}  # "\\\\.\\DISPLAY1" -> (when it was read, key)
_NAMES_TTL = 10.0


class Screen:
    """The monitor a window follows: key (stays the same after a restart), handle, DPI factor."""
    __slots__ = ("key", "handle", "dpi", "xy")

    def __init__(self, key: str, handle, dpi: float, xy=None):
        self.key, self.handle, self.dpi, self.xy = key, handle, dpi, xy


class _MonitorInfo(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("full", wintypes.RECT), ("work", wintypes.RECT), ("flags", wintypes.DWORD),
                ("name", ctypes.c_wchar * 32)]


class _DisplayDevice(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("name", ctypes.c_wchar * 32), ("desc", ctypes.c_wchar * 128),
                ("flags", wintypes.DWORD), ("id", ctypes.c_wchar * 128), ("key", ctypes.c_wchar * 128)]


@functools.lru_cache(maxsize=None)
def _user32():
    """user32 with its own argument types: CustomTkinter relies on the ones of ctypes.windll."""
    u, ptr, dword = ctypes.WinDLL("user32"), ctypes.c_void_p, wintypes.DWORD
    u.GetMonitorInfoW.argtypes = [ptr, ptr]
    u.EnumDisplayDevicesW.argtypes = [ctypes.c_wchar_p, dword, ptr, dword]
    u.GetParent.argtypes, u.GetParent.restype = [ptr], ptr
    u.MonitorFromWindow.argtypes, u.MonitorFromWindow.restype = [ptr, dword], ptr
    u.MonitorFromRect.argtypes, u.MonitorFromRect.restype = [ptr, dword], ptr
    u.EnumDisplayMonitors.argtypes = [ptr, ptr, ptr, wintypes.LPARAM]
    u.GetAsyncKeyState.argtypes, u.GetAsyncKeyState.restype = [ctypes.c_int], ctypes.c_short
    return u


_followed: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()      # window -> Screen


def _monitor_name(handle) -> str | None:
    """Windows' current name of a monitor (\\\\.\\DISPLAY1); None if it is not connected any more."""
    info = _MonitorInfo(cb=ctypes.sizeof(_MonitorInfo))
    return info.name if handle and _user32().GetMonitorInfoW(handle, ctypes.byref(info)) else None


def _screen_key(name: str) -> str:
    """Key of a monitor that does not change when Windows renumbers the displays: model and connection,
    e.g. "DEL40F4#5&1a2b3c&0&UID4353" (two identical monitors have different keys)."""
    now = time.monotonic()
    if name in _names and now - _names[name][0] < _NAMES_TTL:
        return _names[name][1]
    dev, key = _DisplayDevice(cb=ctypes.sizeof(_DisplayDevice)), name
    if _user32().EnumDisplayDevicesW(name, 0, ctypes.byref(dev), 1):       # 1 = EDD_GET_DEVICE_INTERFACE_NAME
        parts = dev.id.split("#")                                  # \\\\?\\DISPLAY#model#connection#{class}
        if len(parts) >= 3:
            key = f"{parts[1]}#{parts[2]}"
    _names[name] = (now, key)
    return key


def _connected() -> set[str]:
    """Keys of the monitors connected now."""
    found = set()
    proc = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ssize_t)

    def one(handle, _dc, _rect, _data):
        name = _monitor_name(handle)
        if name:
            found.add(_screen_key(name))
        return 1

    callback = proc(one)
    _user32().EnumDisplayMonitors(None, None, callback, 0)
    return found


def _screen_under(window) -> Screen | None:
    """The monitor holding most of the window right now; None if unknown (or not on Windows)."""
    if not IS_WINDOWS:
        return None
    try:
        u = _user32()
        hwnd = window.winfo_id()
        handle = u.MonitorFromWindow(u.GetParent(hwnd) or hwnd, 2)
        name = _monitor_name(handle)
        dpi = window_dpi(window)
        return Screen(_screen_key(name), handle, dpi / 96) if name and dpi else None
    except Exception:  # noqa: BLE001
        return None


def _exists(screen: Screen) -> bool:
    try:
        return _monitor_name(screen.handle) is not None
    except Exception:  # noqa: BLE001
        return False


def _dragging() -> bool:
    """A mouse button is down: the window may be on its way to another screen."""
    if not IS_WINDOWS:
        return False
    state = _user32().GetAsyncKeyState
    return bool((state(1) | state(2)) & 0x8000)


def _xy(window) -> tuple[int, int]:
    return window.winfo_rootx(), window.winfo_rooty()


def screen_of(window) -> Screen | None:
    """The screen a window follows. It changes only when the window has been moved to another one and the
    mouse button is up: rescaling changes the window's size, and with it, between two screens, the one that
    holds most of it; following that would make the window grow and shrink forever."""
    old = _followed.get(window)
    if old is not None and window.state() == "iconic":
        return old                         # Windows parks minimized windows far away
    now = _screen_under(window)
    if now is None:
        return old
    now.xy = _xy(window)
    if old is None:
        parent = window.master.winfo_toplevel() if getattr(window, "master", None) is not None else None
        up = _followed.get(parent) if parent is not None and parent is not window else None
        if up is not None:             # new window: it opens over its parent, not where Tk first creates it
            now = Screen(up.key, up.handle, up.dpi, now.xy)
        _followed[window] = now
    elif now.key == old.key:
        old.handle, old.dpi = now.handle, now.dpi           # also when its Windows zoom is changed
    elif not _exists(old) or (now.xy != old.xy and not _dragging()):
        _followed[window] = now
    return _followed[window]


def follow_at(window, x: int, y: int, w: int, h: int) -> None:
    """A window about to be placed at x, y (pixels) takes the size of that screen before it is shown."""
    if not IS_WINDOWS:
        return
    try:
        import customtkinter as ctk

        rect = wintypes.RECT(int(x), int(y), int(x + w), int(y + h))
        handle = _user32().MonitorFromRect(ctypes.byref(rect), 2)
        name = _monitor_name(handle)
        if not name:
            return
        dx, dy = ctypes.c_uint(), ctypes.c_uint()
        shcore = ctypes.WinDLL("shcore")
        shcore.GetDpiForMonitor.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p]
        if shcore.GetDpiForMonitor(handle, 0, ctypes.byref(dx), ctypes.byref(dy)) != 0:
            return
        screen = _followed[window] = Screen(_screen_key(name), handle, dx.value / 96, _xy(window))
        tracker = ctk.ScalingTracker
        factor = screen.dpi * max(50, min(300, zoom_in(_zooms, screen.key))) / 100
        if factor != tracker.window_dpi_scaling_dict.get(window):
            tracker.window_dpi_scaling_dict[window] = factor
            tracker.update_scaling_callbacks_for_window(window)
    except Exception:  # noqa: BLE001
        pass


def followed_monitor(window):
    """Handle of the monitor a window follows, None if unknown."""
    s = _followed.get(window)
    return s.handle if s is not None else None


def screen_key(window) -> str:
    """Key of the screen a window follows ("" = unknown: the general zoom is used)."""
    s = screen_of(window)
    return s.key if s is not None else ""


def zoom_in(zooms: dict, key: str) -> int:
    """User zoom (%) of a screen. One never set takes the zoom of an identical monitor that is not connected
    now (same monitor on another port), otherwise the general one."""
    screens = zooms["screens"]
    if key in screens:
        return int(screens[key])
    if key and key not in _guess:
        try:
            here = _connected() if any(k.split("#")[0] == key.split("#")[0] for k in screens) else set()
        except Exception:  # noqa: BLE001
            here = set(screens)
        same = [v for k, v in screens.items() if k not in here and k.split("#")[0] == key.split("#")[0]]
        _guess[key] = int(same[-1]) if same else 0
    return _guess.get(key) or int(zooms["default"] or 100)


def set_zooms(default: int, screens: dict) -> None:
    _zooms["default"], _zooms["screens"] = default, dict(screens)


def window_factor(window) -> float | None:
    """Windows zoom x user zoom of the screen a window follows."""
    s = screen_of(window)
    return None if s is None else s.dpi * max(50, min(300, zoom_in(_zooms, s.key))) / 100


def patch_customtkinter() -> None:
    """CustomTkinter reads the monitor's DPI ten times a second for every window. Here it gets the factor of the
    screen the window follows: the window's own DPI (so that a compatibility override or a system-aware
    process cannot make the two disagree) times the user zoom set for that screen."""
    import customtkinter as ctk

    tracker = ctk.ScalingTracker
    if getattr(tracker, "_docindexer_dpi", False):
        return
    original = tracker.get_window_dpi_scaling.__func__

    def get_window_dpi_scaling(cls, window) -> float:
        if not cls.deactivate_automatic_dpi_awareness:
            factor = window_factor(window)
            if factor:
                return factor
        return original(cls, window) * max(50, min(300, int(_zooms["default"] or 100))) / 100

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
            ("screen / zooms", lambda: f"{screen_key(window)} / {_zooms}"),
            ("CTk dpi x zoom / widget / window (effective)",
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
