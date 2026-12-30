"""
Bidirectional key/button translation between Flow's wire protocol (Win32 VK codes)
and Linux evdev keycodes / X11 KeySyms.

Keeping Win32 VK codes on the wire ensures 100% interoperability between
Windows Hosts/Clients and Linux Hosts/Clients.
"""

from __future__ import annotations

from typing import Optional

# Linux input-event-codes.h constants (no external dependency required)
EV_SYN = 0x00
EV_KEY = 0x01
EV_REL = 0x02
EV_ABS = 0x03

REL_X = 0x00
REL_Y = 0x01
REL_HWHEEL = 0x06
REL_WHEEL = 0x08

ABS_X = 0x00
ABS_Y = 0x01

BTN_LEFT = 0x110    # 272
BTN_RIGHT = 0x111   # 273
BTN_MIDDLE = 0x112  # 274
BTN_SIDE = 0x113    # 275 (X1 / Mouse4)
BTN_EXTRA = 0x114   # 276 (X2 / Mouse5)

BTN_TO_EVDEV: dict[int, int] = {
    1: BTN_LEFT,
    2: BTN_RIGHT,
    3: BTN_MIDDLE,
    4: BTN_SIDE,
    5: BTN_EXTRA,
}

EVDEV_TO_BTN: dict[int, int] = {v: k for k, v in BTN_TO_EVDEV.items()}

# Win32 VK -> Linux evdev KEY_* (from linux/input-event-codes.h)
VK_TO_EVDEV: dict[int, int] = {
    # Control / Navigation
    0x08: 14,   # BACKSPACE -> KEY_BACKSPACE
    0x09: 15,   # TAB -> KEY_TAB
    0x0D: 28,   # ENTER -> KEY_ENTER
    0x13: 119,  # PAUSE -> KEY_PAUSE
    0x14: 58,   # CAPSLOCK -> KEY_CAPSLOCK
    0x1B: 1,    # ESC -> KEY_ESC
    0x20: 57,   # SPACE -> KEY_SPACE
    0x21: 104,  # PAGEUP -> KEY_PAGEUP
    0x22: 109,  # PAGEDOWN -> KEY_PAGEDOWN
    0x23: 107,  # END -> KEY_END
    0x24: 102,  # HOME -> KEY_HOME
    0x25: 105,  # LEFT -> KEY_LEFT
    0x26: 103,  # UP -> KEY_UP
    0x27: 106,  # RIGHT -> KEY_RIGHT
    0x28: 108,  # DOWN -> KEY_DOWN
    0x2C: 99,   # PRINTSCREEN -> KEY_SYSRQ
    0x2D: 110,  # INSERT -> KEY_INSERT
    0x2E: 111,  # DELETE -> KEY_DELETE
    0x90: 69,   # NUMLOCK -> KEY_NUMLOCK
    0x91: 70,   # SCROLLLOCK -> KEY_SCROLLLOCK

    # Modifiers (generic + left/right)
    0x10: 42,   # SHIFT -> KEY_LEFTSHIFT
    0xA0: 42,   # LSHIFT -> KEY_LEFTSHIFT
    0xA1: 54,   # RSHIFT -> KEY_RIGHTSHIFT
    0x11: 29,   # CTRL -> KEY_LEFTCTRL
    0xA2: 29,   # LCTRL -> KEY_LEFTCTRL
    0xA3: 97,   # RCTRL -> KEY_RIGHTCTRL
    0x12: 56,   # ALT -> KEY_LEFTALT
    0xA4: 56,   # LALT -> KEY_LEFTALT
    0xA5: 100,  # RALT -> KEY_RIGHTALT
    0x5B: 125,  # LWIN -> KEY_LEFTMETA
    0x5C: 126,  # RWIN -> KEY_RIGHTMETA
    0x5D: 127,  # APPS/MENU -> KEY_COMPOSE

    # Top row digits 0-9
    0x30: 11,   # 0 -> KEY_0
    0x31: 2,    # 1 -> KEY_1
    0x32: 3,    # 2 -> KEY_2
    0x33: 4,    # 3 -> KEY_3
    0x34: 5,    # 4 -> KEY_4
    0x35: 6,    # 5 -> KEY_5
    0x36: 7,    # 6 -> KEY_6
    0x37: 8,    # 7 -> KEY_7
    0x38: 9,    # 8 -> KEY_8
    0x39: 10,   # 9 -> KEY_9

    # Letters A-Z
    0x41: 30,   # A
    0x42: 48,   # B
    0x43: 46,   # C
    0x44: 32,   # D
    0x45: 18,   # E
    0x46: 33,   # F
    0x47: 34,   # G
    0x48: 35,   # H
    0x49: 23,   # I
    0x4A: 36,   # J
    0x4B: 37,   # K
    0x4C: 38,   # L
    0x4D: 50,   # M
    0x4E: 49,   # N
    0x4F: 24,   # O
    0x50: 25,   # P
    0x51: 16,   # Q
    0x52: 19,   # R
    0x53: 31,   # S
    0x54: 20,   # T
    0x55: 22,   # U
    0x56: 47,   # V
    0x57: 17,   # W
    0x58: 45,   # X
    0x59: 21,   # Y
    0x5A: 44,   # Z

    # Function keys F1-F24
    0x70: 59,   # F1
    0x71: 60,   # F2
    0x72: 61,   # F3
    0x73: 62,   # F4
    0x74: 63,   # F5
    0x75: 64,   # F6
    0x76: 65,   # F7
    0x77: 66,   # F8
    0x78: 67,   # F9
    0x79: 68,   # F10
    0x7A: 87,   # F11
    0x7B: 88,   # F12
    0x7C: 183,  # F13
    0x7D: 184,  # F14
    0x7E: 185,  # F15
    0x7F: 186,  # F16
    0x80: 187,  # F17
    0x81: 188,  # F18
    0x82: 189,  # F19
    0x83: 190,  # F20
    0x84: 191,  # F21
    0x85: 192,  # F22
    0x86: 193,  # F23
    0x87: 194,  # F24

    # Numpad
    0x60: 82,   # NUM0 -> KEY_KP0
    0x61: 79,   # NUM1 -> KEY_KP1
    0x62: 80,   # NUM2 -> KEY_KP2
    0x63: 81,   # NUM3 -> KEY_KP3
    0x64: 75,   # NUM4 -> KEY_KP4
    0x65: 76,   # NUM5 -> KEY_KP5
    0x66: 77,   # NUM6 -> KEY_KP6
    0x67: 71,   # NUM7 -> KEY_KP7
    0x68: 72,   # NUM8 -> KEY_KP8
    0x69: 73,   # NUM9 -> KEY_KP9
    0x6A: 55,   # NUMMUL -> KEY_KPASTERISK
    0x6B: 78,   # NUMADD -> KEY_KPPLUS
    0x6D: 74,   # NUMSUB -> KEY_KPMINUS
    0x6E: 83,   # NUMDOT -> KEY_KPDOT
    0x6F: 98,   # NUMDIV -> KEY_KPSLASH

    # OEM / Punctuation (US & ABNT2)
    0xBA: 39,   # ; / Ç -> KEY_SEMICOLON
    0xBB: 13,   # = -> KEY_EQUAL
    0xBC: 51,   # , -> KEY_COMMA
    0xBD: 12,   # - -> KEY_MINUS
    0xBE: 52,   # . -> KEY_DOT
    0xBF: 53,   # / -> KEY_SLASH
    0xC0: 41,   # ` / ' -> KEY_GRAVE
    0xC1: 89,   # ABNT2 / -> KEY_RO
    0xDB: 26,   # [ / ´ -> KEY_LEFTBRACE
    0xDC: 43,   # \ / ] -> KEY_BACKSLASH
    0xDD: 27,   # ] / [ -> KEY_RIGHTBRACE
    0xDE: 40,   # ' / ~ -> KEY_APOSTROPHE
    0xE2: 86,   # ISO < > \ -> KEY_102ND

    # Media keys
    0xAD: 113,  # VOLMUTE -> KEY_MUTE
    0xAE: 114,  # VOLDOWN -> KEY_VOLUMEDOWN
    0xAF: 115,  # VOLUP -> KEY_VOLUMEUP
    0xB0: 163,  # MEDIANEXT -> KEY_NEXTSONG
    0xB1: 165,  # MEDIAPREV -> KEY_PREVIOUSSONG
    0xB2: 166,  # MEDIASTOP -> KEY_STOPCD
    0xB3: 164,  # MEDIAPLAY -> KEY_PLAYPAUSE
}

# Reverse map: Linux evdev KEY_* -> canonical Win32 VK
EVDEV_TO_VK: dict[int, int] = {}
for _vk, _ev in VK_TO_EVDEV.items():
    # Prefer specific left/right modifiers over generic 0x10/0x11/0x12
    if _vk in (0x10, 0x11, 0x12):
        continue
    EVDEV_TO_VK.setdefault(_ev, _vk)
EVDEV_TO_VK[96] = 0x0D  # KEY_KPENTER -> VK_RETURN

# Win32 VK -> X11 KeySym (fallback XTest backend)
VK_TO_X11_KEYSYM: dict[int, int] = {
    0x08: 0xFF08,  # BackSpace
    0x09: 0xFF09,  # Tab
    0x0D: 0xFF0D,  # Return
    0x13: 0xFF13,  # Pause
    0x14: 0xFFE5,  # Caps_Lock
    0x1B: 0xFF1B,  # Escape
    0x20: 0x0020,  # space
    0x21: 0xFF55,  # Page_Up
    0x22: 0xFF56,  # Page_Down
    0x23: 0xFF57,  # End
    0x24: 0xFF50,  # Home
    0x25: 0xFF51,  # Left
    0x26: 0xFF52,  # Up
    0x27: 0xFF53,  # Right
    0x28: 0xFF54,  # Down
    0x2C: 0xFF61,  # Print
    0x2D: 0xFF63,  # Insert
    0x2E: 0xFFFF,  # Delete
    0x90: 0xFF7F,  # Num_Lock
    0x91: 0xFF14,  # Scroll_Lock
    0x10: 0xFFE1,  # Shift_L
    0xA0: 0xFFE1,  # Shift_L
    0xA1: 0xFFE2,  # Shift_R
    0x11: 0xFFE3,  # Control_L
    0xA2: 0xFFE3,  # Control_L
    0xA3: 0xFFE4,  # Control_R
    0x12: 0xFFE9,  # Alt_L
    0xA4: 0xFFE9,  # Alt_L
    0xA5: 0xFFEA,  # Alt_R
    0x5B: 0xFFEB,  # Super_L
    0x5C: 0xFFEC,  # Super_R
    0x5D: 0xFF67,  # Menu
    0xBA: 0x003B,  # semicolon
    0xBB: 0x003D,  # equal
    0xBC: 0x002C,  # comma
    0xBD: 0x002D,  # minus
    0xBE: 0x002E,  # period
    0xBF: 0x002F,  # slash
    0xC0: 0x0060,  # grave
    0xDB: 0x005B,  # bracketleft
    0xDC: 0x005C,  # backslash
    0xDD: 0x005D,  # bracketright
    0xDE: 0x0027,  # apostrophe
    0x6A: 0xFFAA,  # KP_Multiply
    0x6B: 0xFFAB,  # KP_Add
    0x6D: 0xFFAD,  # KP_Subtract
    0x6E: 0xFFAE,  # KP_Decimal
    0x6F: 0xFFAF,  # KP_Divide
    0xAD: 0x1008FF12,  # XF86AudioMute
    0xAE: 0x1008FF11,  # XF86AudioLowerVolume
    0xAF: 0x1008FF13,  # XF86AudioRaiseVolume
    0xB0: 0x1008FF17,  # XF86AudioNext
    0xB1: 0x1008FF16,  # XF86AudioPrev
    0xB2: 0x1008FF15,  # XF86AudioStop
    0xB3: 0x1008FF14,  # XF86AudioPlay
}
for _d in range(10):
    VK_TO_X11_KEYSYM[0x30 + _d] = 0x0030 + _d
    VK_TO_X11_KEYSYM[0x60 + _d] = 0xFFB0 + _d
for _c in range(ord("A"), ord("Z") + 1):
    VK_TO_X11_KEYSYM[_c] = ord(chr(_c).lower())
for _fn in range(1, 25):
    VK_TO_X11_KEYSYM[0x6F + _fn] = 0xFFBD + _fn  # XK_F1 = 0xFFBE


def vk_to_evdev(vk: int, extended: bool = False) -> Optional[int]:
    if vk == 0x0D and extended:
        return 96  # KEY_KPENTER
    return VK_TO_EVDEV.get(vk)


def evdev_to_vk(code: int) -> Optional[int]:
    return EVDEV_TO_VK.get(code)


def vk_to_x11_keysym(vk: int) -> Optional[int]:
    return VK_TO_X11_KEYSYM.get(vk)


def all_supported_evdev_keys() -> list[int]:
    """All keyboard + mouse button evdev codes registered on Flow's virtual UInput device."""
    keys = set(VK_TO_EVDEV.values())
    keys.add(96)  # KEY_KPENTER
    keys.update(BTN_TO_EVDEV.values())
    return sorted(keys)
