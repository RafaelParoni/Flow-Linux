"""
Linux input injection & monitor geometry backends for Flow.

Supports:
- Monitor enumeration via ``xrandr --query`` with X11 fallback.
- ``UInputBackend`` (evdev / /dev/uinput): works on both X11 and Wayland.
- ``XTestBackend`` (ctypes libX11 + libXtst): zero-dependency fallback on X11.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import re
import subprocess
import time
from typing import Optional

from flow.linux_keys import (
    ABS_X,
    ABS_Y,
    BTN_TO_EVDEV,
    EV_ABS,
    EV_KEY,
    EV_REL,
    EV_SYN,
    REL_HWHEEL,
    REL_WHEEL,
    REL_X,
    REL_Y,
    VK_TO_EVDEV,
    vk_to_evdev,
    vk_to_x11_keysym,
)

FLOW_VIRTUAL_DEVICE_NAME = "Flow Virtual Input"
FLOW_VIRTUAL_DEVICE_NAMES = frozenset({
    "Flow Virtual Input",
    "Flow Virtual Keyboard",
    "Flow Virtual Pointer",
    "Flow Virtual Mouse",
})
INPUT_PROP_DIRECT = 0x01

_XRANDR_RE = re.compile(
    r"^(\S+)\s+connected\s+(primary\s+)?(\d+)x(\d+)\+(-?\d+)\+(-?\d+)"
)


def _x11_screen_size() -> Optional[tuple[int, int]]:
    try:
        x11_name = ctypes.util.find_library("X11") or "libX11.so.6"
        x11 = ctypes.cdll.LoadLibrary(x11_name)
        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XDefaultScreen.argtypes = [ctypes.c_void_p]
        x11.XDefaultScreen.restype = ctypes.c_int
        x11.XDisplayWidth.argtypes = [ctypes.c_void_p, ctypes.c_int]
        x11.XDisplayWidth.restype = ctypes.c_int
        x11.XDisplayHeight.argtypes = [ctypes.c_void_p, ctypes.c_int]
        x11.XDisplayHeight.restype = ctypes.c_int
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        x11.XCloseDisplay.restype = ctypes.c_int

        dpy = x11.XOpenDisplay(None)
        if not dpy:
            return None
        try:
            scr = x11.XDefaultScreen(dpy)
            w = int(x11.XDisplayWidth(dpy, scr))
            h = int(x11.XDisplayHeight(dpy, scr))
            if w > 0 and h > 0:
                return w, h
        finally:
            x11.XCloseDisplay(dpy)
    except Exception:
        return None
    return None


def list_monitors_linux() -> list[tuple[int, str, int, int, int, int, bool]]:
    """
    Return active monitors as tuples: (index, device, x, y, width, height, is_primary).
    Uses xrandr when available, falling back to X11 display size or 1920x1080.
    """
    found: list[tuple[int, str, int, int, int, int, bool]] = []
    try:
        out = subprocess.check_output(
            ["xrandr", "--query"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2.0,
        )
        for line in out.splitlines():
            m = _XRANDR_RE.match(line.strip())
            if not m:
                continue
            name, prim, w_s, h_s, x_s, y_s = m.groups()
            found.append(
                (
                    len(found) + 1,
                    name,
                    int(x_s),
                    int(y_s),
                    max(1, int(w_s)),
                    max(1, int(h_s)),
                    bool(prim),
                )
            )
    except Exception:
        pass

    if found:
        if not any(m[6] for m in found):
            first = found[0]
            found[0] = (first[0], first[1], first[2], first[3], first[4], first[5], True)
        return found

    x11_sz = _x11_screen_size()
    if x11_sz is not None:
        return [(1, "DISPLAY0", 0, 0, x11_sz[0], x11_sz[1], True)]
    return [(1, "DISPLAY0", 0, 0, 1920, 1080, True)]


def get_virtual_desktop_linux() -> tuple[int, int, int, int]:
    """Return bounding box (x, y, width, height) covering all active Linux monitors."""
    mons = list_monitors_linux()
    min_x = min(m[2] for m in mons)
    min_y = min(m[3] for m in mons)
    max_x = max(m[2] + m[4] for m in mons)
    max_y = max(m[3] + m[5] for m in mons)
    return min_x, min_y, max(1, max_x - min_x), max(1, max_y - min_y)


class UInputBackend:
    """
    Linux virtual input devices via python-evdev (/dev/uinput).
    Splits keyboard, absolute pointer, and relative mouse into separate devices
    so libinput (X11 & Wayland) recognizes absolute pointer motion properly.
    """

    name = "Linux-uinput"

    def __init__(self) -> None:
        from evdev import AbsInfo, UInput  # type: ignore[import-not-found]

        kbd_keys = sorted(set(VK_TO_EVDEV.values()) | {96})
        mouse_btns = sorted(BTN_TO_EVDEV.values())
        abs_info = AbsInfo(value=0, min=0, max=65535, fuzz=0, flat=0, resolution=0)

        self._ui_kbd = UInput(
            {EV_KEY: kbd_keys},
            name="Flow Virtual Keyboard",
        )
        self._ui_abs = UInput(
            {
                EV_KEY: mouse_btns,
                EV_ABS: [(ABS_X, abs_info), (ABS_Y, abs_info)],
                EV_REL: [REL_WHEEL, REL_HWHEEL],
            },
            name="Flow Virtual Pointer",
            input_props=[INPUT_PROP_DIRECT],
        )
        self._ui_rel = UInput(
            {
                EV_KEY: mouse_btns,
                EV_REL: [REL_X, REL_Y, REL_WHEEL, REL_HWHEEL],
            },
            name="Flow Virtual Mouse",
        )
        self._dirty_kbd = False
        self._dirty_abs = False
        self._dirty_rel = False

    def move_absolute(self, nx: int, ny: int) -> None:
        self._ui_abs.write(EV_ABS, ABS_X, max(0, min(65535, int(nx))))
        self._ui_abs.write(EV_ABS, ABS_Y, max(0, min(65535, int(ny))))
        self._dirty_abs = True

    def move_relative(self, dx: int, dy: int) -> None:
        if dx:
            self._ui_rel.write(EV_REL, REL_X, int(dx))
            self._dirty_rel = True
        if dy:
            self._ui_rel.write(EV_REL, REL_Y, int(dy))
            self._dirty_rel = True

    def button(self, button: int, down: bool) -> None:
        code = BTN_TO_EVDEV.get(button)
        if code is None:
            return
        self._ui_abs.write(EV_KEY, code, 1 if down else 0)
        self._dirty_abs = True

    def wheel(self, delta: int, horizontal: bool) -> None:
        steps = int(round(delta / 120.0))
        if steps == 0 and delta != 0:
            steps = 1 if delta > 0 else -1
        if steps == 0:
            return
        axis = REL_HWHEEL if horizontal else REL_WHEEL
        self._ui_abs.write(EV_REL, axis, steps)
        self._dirty_abs = True

    def key(self, vk: int, scan: int, extended: bool, down: bool) -> None:
        code = vk_to_evdev(vk, extended=extended)
        if code is None:
            return
        self._ui_kbd.write(EV_KEY, code, 1 if down else 0)
        self._dirty_kbd = True

    def flush(self) -> int:
        sent = 0
        if self._dirty_abs:
            self._ui_abs.write(EV_SYN, 0, 0)
            self._dirty_abs = False
            sent += 1
        if self._dirty_rel:
            self._ui_rel.write(EV_SYN, 0, 0)
            self._dirty_rel = False
            sent += 1
        if self._dirty_kbd:
            self._ui_kbd.write(EV_SYN, 0, 0)
            self._dirty_kbd = False
            sent += 1
        return sent

    def close(self) -> None:
        for dev in (self._ui_kbd, self._ui_abs, self._ui_rel):
            try:
                dev.close()
            except Exception:
                pass


class XTestBackend:
    """
    Zero-dependency X11 injection backend using libX11 + libXtst via ctypes.
    Used automatically when /dev/uinput is unavailable or evdev is not installed.
    """

    name = "Linux-XTest"

    _X11_BTN_MAP = {
        1: 1,  # Left
        2: 3,  # Right
        3: 2,  # Middle
        4: 8,  # X1 (Back)
        5: 9,  # X2 (Forward)
    }

    def __init__(self) -> None:
        x11_name = ctypes.util.find_library("X11") or "libX11.so.6"
        xtst_name = ctypes.util.find_library("Xtst") or "libXtst.so.6"
        self._x11 = ctypes.cdll.LoadLibrary(x11_name)
        self._xtst = ctypes.cdll.LoadLibrary(xtst_name)

        self._x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        self._x11.XOpenDisplay.restype = ctypes.c_void_p
        self._x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        self._x11.XCloseDisplay.restype = ctypes.c_int
        self._x11.XFlush.argtypes = [ctypes.c_void_p]
        self._x11.XFlush.restype = ctypes.c_int
        self._x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        self._x11.XKeysymToKeycode.restype = ctypes.c_ubyte

        self._xtst.XTestFakeMotionEvent.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_ulong
        ]
        self._xtst.XTestFakeMotionEvent.restype = ctypes.c_int
        self._xtst.XTestFakeRelativeMotionEvent.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_ulong
        ]
        self._xtst.XTestFakeRelativeMotionEvent.restype = ctypes.c_int
        self._xtst.XTestFakeButtonEvent.argtypes = [
            ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong
        ]
        self._xtst.XTestFakeButtonEvent.restype = ctypes.c_int
        self._xtst.XTestFakeKeyEvent.argtypes = [
            ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong
        ]
        self._xtst.XTestFakeKeyEvent.restype = ctypes.c_int

        self._dpy = self._x11.XOpenDisplay(None)
        if not self._dpy:
            raise RuntimeError("Não foi possível abrir o display X11 ($DISPLAY).")
        self._dirty = False
        self._bounds = get_virtual_desktop_linux()
        self._bounds_ts = time.monotonic()

    def _get_bounds(self) -> tuple[int, int, int, int]:
        now = time.monotonic()
        if (now - self._bounds_ts) >= 5.0:
            self._bounds = get_virtual_desktop_linux()
            self._bounds_ts = now
        return self._bounds

    def move_absolute(self, nx: int, ny: int) -> None:
        vx, vy, vw, vh = self._get_bounds()
        px = vx + int(round((max(0, min(65535, nx)) / 65535.0) * max(1, vw - 1)))
        py = vy + int(round((max(0, min(65535, ny)) / 65535.0) * max(1, vh - 1)))
        self._xtst.XTestFakeMotionEvent(self._dpy, -1, px, py, 0)
        self._dirty = True

    def move_relative(self, dx: int, dy: int) -> None:
        self._xtst.XTestFakeRelativeMotionEvent(self._dpy, int(dx), int(dy), 0)
        self._dirty = True

    def button(self, button: int, down: bool) -> None:
        xbtn = self._X11_BTN_MAP.get(button)
        if xbtn is None:
            return
        self._xtst.XTestFakeButtonEvent(self._dpy, xbtn, 1 if down else 0, 0)
        self._dirty = True

    def wheel(self, delta: int, horizontal: bool) -> None:
        steps = int(round(abs(delta) / 120.0))
        if steps == 0 and delta != 0:
            steps = 1
        if steps == 0:
            return
        if horizontal:
            xbtn = 7 if delta > 0 else 6
        else:
            xbtn = 4 if delta > 0 else 5
        for _ in range(steps):
            self._xtst.XTestFakeButtonEvent(self._dpy, xbtn, 1, 0)
            self._xtst.XTestFakeButtonEvent(self._dpy, xbtn, 0, 0)
        self._dirty = True

    def key(self, vk: int, scan: int, extended: bool, down: bool) -> None:
        ks = vk_to_x11_keysym(vk)
        if ks is None:
            return
        kc = int(self._x11.XKeysymToKeycode(self._dpy, ks))
        if kc <= 0:
            return
        self._xtst.XTestFakeKeyEvent(self._dpy, kc, 1 if down else 0, 0)
        self._dirty = True

    def flush(self) -> int:
        if not self._dirty:
            return 0
        self._x11.XFlush(self._dpy)
        self._dirty = False
        return 1

    def close(self) -> None:
        if self._dpy:
            try:
                self._x11.XCloseDisplay(self._dpy)
            except Exception:
                pass
            self._dpy = None


class _NoopLinuxBackend:
    name = "Linux-Noop"

    def move_absolute(self, nx: int, ny: int) -> None:
        pass

    def move_relative(self, dx: int, dy: int) -> None:
        pass

    def button(self, button: int, down: bool) -> None:
        pass

    def wheel(self, delta: int, horizontal: bool) -> None:
        pass

    def key(self, vk: int, scan: int, extended: bool, down: bool) -> None:
        pass

    def flush(self) -> int:
        return 0


def create_linux_injection_backend():
    """
    Create the best available Linux injection backend:
    - On X11 sessions: prefer XTestBackend (instant native cursor movement, zero libinput quirks)
      with fallback to UInputBackend.
    - On Wayland sessions: use UInputBackend (split keyboard / absolute pointer / relative mouse).
    """
    session = os.environ.get("XDG_SESSION_TYPE", "").strip().lower()
    is_wayland = session == "wayland" or bool(os.environ.get("WAYLAND_DISPLAY"))
    has_x11 = bool(os.environ.get("DISPLAY"))

    if has_x11 and not is_wayland:
        try:
            return XTestBackend()
        except Exception as x_exc:
            print(f"[INPUT] Linux XTest indisponível ({x_exc}); tentando uinput...")
        try:
            return UInputBackend()
        except Exception as u_exc:
            print(f"[INPUT] Linux uinput também indisponível ({u_exc}).")
            return _NoopLinuxBackend()

    uinput_err: Optional[Exception] = None
    try:
        return UInputBackend()
    except Exception as exc:
        uinput_err = exc

    if has_x11:
        try:
            return XTestBackend()
        except Exception as x_exc:
            print(f"[INPUT] Linux uinput ({uinput_err}) e XTest ({x_exc}) indisponíveis.")
    else:
        print(
            f"[INPUT] Linux uinput indisponível ({uinput_err}). "
            "Para Wayland/evdev, dê permissão ao grupo 'input' e '/dev/uinput'."
        )
    return _NoopLinuxBackend()
