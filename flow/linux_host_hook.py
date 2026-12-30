"""
Linux global mouse & keyboard hook for Flow InputHost.

Uses python-evdev (/dev/input/event*) to capture physical mice and keyboards on
both X11 and Wayland, grabbing them exclusively while the cursor is on a Client
and ungrabbing immediately when returning to the Host or exiting.
"""

from __future__ import annotations

import atexit
import ctypes
import ctypes.util
import os
import select
import threading
from typing import Callable, Optional

from flow.linux_input import FLOW_VIRTUAL_DEVICE_NAMES
from flow.linux_keys import (
    BTN_LEFT,
    EV_KEY,
    EV_REL,
    EVDEV_TO_BTN,
    REL_HWHEEL,
    REL_WHEEL,
    REL_X,
    REL_Y,
    evdev_to_vk,
)


class _X11PointerHelper:
    """Optional ctypes helper for XQueryPointer / XWarpPointer on X11 sessions."""

    def __init__(self) -> None:
        self._x11 = None
        self._dpy = None
        self._root = 0
        if not os.environ.get("DISPLAY"):
            return
        try:
            x11_name = ctypes.util.find_library("X11") or "libX11.so.6"
            x11 = ctypes.cdll.LoadLibrary(x11_name)
            x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
            x11.XOpenDisplay.restype = ctypes.c_void_p
            x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
            x11.XCloseDisplay.restype = ctypes.c_int
            x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
            x11.XDefaultRootWindow.restype = ctypes.c_ulong
            x11.XQueryPointer.argtypes = [
                ctypes.c_void_p,
                ctypes.c_ulong,
                ctypes.POINTER(ctypes.c_ulong),
                ctypes.POINTER(ctypes.c_ulong),
                ctypes.POINTER(ctypes.c_int),
                ctypes.POINTER(ctypes.c_int),
                ctypes.POINTER(ctypes.c_int),
                ctypes.POINTER(ctypes.c_int),
                ctypes.POINTER(ctypes.c_uint),
            ]
            x11.XQueryPointer.restype = ctypes.c_int
            x11.XWarpPointer.argtypes = [
                ctypes.c_void_p,
                ctypes.c_ulong,
                ctypes.c_ulong,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_uint,
                ctypes.c_uint,
                ctypes.c_int,
                ctypes.c_int,
            ]
            x11.XWarpPointer.restype = ctypes.c_int
            x11.XFlush.argtypes = [ctypes.c_void_p]
            x11.XFlush.restype = ctypes.c_int

            dpy = x11.XOpenDisplay(None)
            if dpy:
                self._x11 = x11
                self._dpy = dpy
                self._root = int(x11.XDefaultRootWindow(dpy))
        except Exception:
            self._x11 = None
            self._dpy = None

    def query(self) -> Optional[tuple[int, int]]:
        if not self._dpy or not self._x11:
            return None
        root_ret = ctypes.c_ulong()
        child_ret = ctypes.c_ulong()
        rx = ctypes.c_int()
        ry = ctypes.c_int()
        wx = ctypes.c_int()
        wy = ctypes.c_int()
        mask = ctypes.c_uint()
        ok = self._x11.XQueryPointer(
            self._dpy,
            self._root,
            ctypes.byref(root_ret),
            ctypes.byref(child_ret),
            ctypes.byref(rx),
            ctypes.byref(ry),
            ctypes.byref(wx),
            ctypes.byref(wy),
            ctypes.byref(mask),
        )
        if ok:
            return int(rx.value), int(ry.value)
        return None

    def warp(self, x: int, y: int) -> None:
        if not self._dpy or not self._x11:
            return
        try:
            self._x11.XWarpPointer(self._dpy, 0, self._root, 0, 0, 0, 0, int(x), int(y))
            self._x11.XFlush(self._dpy)
        except Exception:
            pass

    def close(self) -> None:
        if self._dpy and self._x11:
            try:
                self._x11.XCloseDisplay(self._dpy)
            except Exception:
                pass
            self._dpy = None


class LinuxEvdevHostHook:
    """
    Captures physical Linux input devices via python-evdev.
    Grabs devices while controlling a Client so Host apps do not receive remote input.
    """

    def __init__(
        self,
        host_bounds: tuple[int, int, int, int],
        on_mouse_move: Callable[[int, int, int, int], None],
        on_mouse_button: Callable[[int, bool], None],
        on_mouse_wheel: Callable[[int, bool], None],
        on_key: Callable[[int, bool], None],
    ) -> None:
        self._hx, self._hy, self._hw, self._hh = host_bounds
        self._on_mouse_move = on_mouse_move
        self._on_mouse_button = on_mouse_button
        self._on_mouse_wheel = on_mouse_wheel
        self._on_key = on_key

        self._x11 = _X11PointerHelper()
        self._cur_x = self._hx + self._hw // 2
        self._cur_y = self._hy + self._hh // 2
        pos = self._x11.query()
        if pos is not None:
            self._cur_x, self._cur_y = pos

        self._devices: list = []
        self._grabbed = False
        self._lock = threading.Lock()
        atexit.register(self.ungrab_all)

    def _discover_devices(self) -> list:
        from evdev import InputDevice, list_devices  # type: ignore[import-not-found]

        opened = []
        for path in list_devices():
            try:
                dev = InputDevice(path)
                if dev.name in FLOW_VIRTUAL_DEVICE_NAMES:
                    dev.close()
                    continue
                caps = dev.capabilities()
                keys = caps.get(EV_KEY, [])
                rels = caps.get(EV_REL, [])
                is_mouse = BTN_LEFT in keys and REL_X in rels and REL_Y in rels
                # Typical keyboard has Enter (28) and Space (57)
                is_kbd = 28 in keys and 57 in keys
                if is_mouse or is_kbd:
                    opened.append(dev)
                else:
                    dev.close()
            except OSError:
                continue
        return opened

    def set_grabbed(self, grabbed: bool) -> None:
        with self._lock:
            if self._grabbed == grabbed:
                return
            self._grabbed = grabbed
            for dev in self._devices:
                try:
                    if grabbed:
                        dev.grab()
                    else:
                        dev.ungrab()
                except OSError:
                    pass

    def ungrab_all(self) -> None:
        self.set_grabbed(False)

    def warp_cursor(self, x: int, y: int) -> None:
        self._cur_x = max(self._hx, min(self._hx + self._hw - 1, int(x)))
        self._cur_y = max(self._hy, min(self._hy + self._hh - 1, int(y)))
        self._x11.warp(self._cur_x, self._cur_y)

    def run(self, stop_event: threading.Event, ready_event: threading.Event) -> None:
        try:
            devices = self._discover_devices()
        except ImportError:
            print(
                "[INPUT] python-evdev não instalado. Execute: pip install evdev "
                "(e adicione seu usuário ao grupo 'input')."
            )
            ready_event.set()
            return
        except Exception as exc:
            print(f"[INPUT] Erro ao abrir /dev/input/event*: {exc}")
            ready_event.set()
            return

        if not devices:
            print(
                "[INPUT] Nenhum teclado/mouse acessível em /dev/input/event*. "
                "Execute: sudo usermod -aG input $USER (e faça login novamente)."
            )
            ready_event.set()
            return

        with self._lock:
            self._devices = devices
        print(f"[INPUT] Host Linux ativo via evdev ({len(devices)} dispositivo(s)).")
        ready_event.set()

        fd_map = {dev.fd: dev for dev in devices}
        try:
            while not stop_event.is_set():
                try:
                    readable, _, _ = select.select(list(fd_map.keys()), [], [], 0.2)
                except (OSError, ValueError):
                    break
                for fd in readable:
                    dev = fd_map.get(fd)
                    if dev is None:
                        continue
                    try:
                        dx = 0
                        dy = 0
                        for ev in dev.read():
                            if ev.type == EV_REL:
                                if ev.code == REL_X:
                                    dx += int(ev.value)
                                elif ev.code == REL_Y:
                                    dy += int(ev.value)
                                elif ev.code == REL_WHEEL:
                                    self._on_mouse_wheel(int(ev.value) * 120, False)
                                elif ev.code == REL_HWHEEL:
                                    self._on_mouse_wheel(int(ev.value) * 120, True)
                            elif ev.type == EV_KEY:
                                if ev.value == 2:
                                    # Key auto-repeat: forward only while controlling a Client
                                    vk = evdev_to_vk(ev.code)
                                    if vk is not None and self._grabbed:
                                        self._on_key(vk, True)
                                    continue
                                is_down = ev.value == 1
                                btn = EVDEV_TO_BTN.get(ev.code)
                                if btn is not None:
                                    self._on_mouse_button(btn, is_down)
                                else:
                                    vk = evdev_to_vk(ev.code)
                                    if vk is not None:
                                        self._on_key(vk, is_down)
                        if dx != 0 or dy != 0:
                            if not self._grabbed:
                                pos = self._x11.query()
                                if pos is not None:
                                    self._cur_x, self._cur_y = pos
                                else:
                                    self._cur_x = max(
                                        self._hx, min(self._hx + self._hw - 1, self._cur_x + dx)
                                    )
                                    self._cur_y = max(
                                        self._hy, min(self._hy + self._hh - 1, self._cur_y + dy)
                                    )
                            self._on_mouse_move(self._cur_x, self._cur_y, dx, dy)
                    except OSError:
                        fd_map.pop(fd, None)
        finally:
            self.ungrab_all()
            with self._lock:
                for dev in self._devices:
                    try:
                        dev.close()
                    except Exception:
                        pass
                self._devices = []
            self._x11.close()
