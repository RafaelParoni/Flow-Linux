"""
Linux clipboard reader/writer for Flow (text, images PNG<->DIB, files/folders).

Supports:
- Wayland via ``wl-paste`` / ``wl-copy`` (wl-clipboard)
- X11 via ``xclip`` (preferred, supports images & files) or ``xsel`` (text)
"""

from __future__ import annotations

import hashlib
import io
import os
from pathlib import Path
import shutil
import struct
import subprocess
import threading
from typing import Optional
from urllib.parse import quote, unquote, urlparse

from flow.clipboard_win import ClipboardError

_state_lock = threading.Lock()
_seq_counter = 0
_last_digest: Optional[bytes] = None
_cached_item: Optional[tuple[str, object]] = None
_warned_missing_tool = False


def _detect_backend() -> Optional[str]:
    is_wayland = bool(os.environ.get("WAYLAND_DISPLAY")) or (
        os.environ.get("XDG_SESSION_TYPE", "").strip().lower() == "wayland"
    )
    if is_wayland and shutil.which("wl-paste") and shutil.which("wl-copy"):
        return "wayland"
    if shutil.which("xclip"):
        return "xclip"
    if shutil.which("wl-paste") and shutil.which("wl-copy"):
        return "wayland"
    if shutil.which("xsel"):
        return "xsel"
    return None


def _run_read(cmd: list[str], timeout: float = 0.8) -> Optional[bytes]:
    try:
        res = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        )
        if res.returncode == 0:
            return res.stdout
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def _run_write(cmd: list[str], data: bytes) -> None:
    """
    Write to clipboard without blocking on xclip/wl-copy background owner process.
    """
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        assert proc.stdin is not None
        proc.stdin.write(data)
        proc.stdin.close()
    except OSError as exc:
        raise ClipboardError(f"Falha ao gravar na área de transferência Linux: {exc}") from exc


def png_to_dib(png_bytes: bytes) -> Optional[bytes]:
    """Convert PNG bytes to Windows CF_DIB bytes (BMP without 14-byte file header)."""
    try:
        from PIL import Image  # type: ignore[import-not-found]
    except ImportError:
        return None
    try:
        img = Image.open(io.BytesIO(png_bytes))
        if img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGB")
        elif img.mode == "RGBA":
            bg = Image.new("RGB", img.size, (255, 255, 255))
            bg.paste(img, mask=img.split()[3])
            img = bg
        out = io.BytesIO()
        img.save(out, format="BMP")
        bmp = out.getvalue()
        if len(bmp) > 14 and bmp[:2] == b"BM":
            return bmp[14:]
    except Exception:
        return None
    return None


def dib_to_png(dib_bytes: bytes) -> Optional[bytes]:
    """Convert Windows CF_DIB bytes to PNG bytes for Linux clipboard."""
    if len(dib_bytes) < 40:
        return None
    try:
        from PIL import Image  # type: ignore[import-not-found]
    except ImportError:
        return None
    try:
        header_size = struct.unpack_from("<I", dib_bytes, 0)[0]
        bpp = struct.unpack_from("<H", dib_bytes, 14)[0]
        compression = struct.unpack_from("<I", dib_bytes, 16)[0]
        clr_used = struct.unpack_from("<I", dib_bytes, 32)[0]
        palette_size = 0
        if bpp <= 8:
            palette_size = (clr_used if clr_used else (1 << bpp)) * 4
        elif compression == 3 and header_size == 40:  # BI_BITFIELDS
            palette_size = 12
        pixel_offset = 14 + header_size + palette_size
        file_size = 14 + len(dib_bytes)
        bmp_header = b"BM" + struct.pack("<IHHI", file_size, 0, 0, pixel_offset)
        img = Image.open(io.BytesIO(bmp_header + dib_bytes))
        out = io.BytesIO()
        img.save(out, format="PNG")
        return out.getvalue()
    except Exception:
        return None


def parse_uri_list(raw: bytes) -> list[str]:
    """Parse text/uri-list or x-special/gnome-copied-files into existing local paths."""
    paths: list[str] = []
    text = raw.decode("utf-8", errors="ignore")
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or s in ("copy", "cut"):
            continue
        if s.startswith("file://"):
            parsed = urlparse(s)
            path_str = unquote(parsed.path)
            if path_str and os.path.exists(path_str):
                paths.append(path_str)
    return paths


def format_uri_list(paths: list[str]) -> bytes:
    lines = []
    for p in paths:
        abs_p = str(Path(p).resolve())
        lines.append("file://" + quote(abs_p, safe="/"))
    return ("\r\n".join(lines) + "\r\n").encode("utf-8")


def _compute_digest(kind: str, data: object) -> bytes:
    h = hashlib.sha256()
    h.update(kind.encode("ascii"))
    h.update(b"\x00")
    if kind == "text":
        h.update(str(data).encode("utf-8", errors="replace"))
    elif kind == "image":
        h.update(bytes(data))  # type: ignore[arg-type]
    elif kind == "files":
        for p in list(data):  # type: ignore[arg-type]
            h.update(str(p).encode("utf-8", errors="replace"))
            h.update(b"\x00")
    return h.digest()


def _probe_clipboard() -> Optional[tuple[str, object]]:
    global _warned_missing_tool
    backend = _detect_backend()
    if backend is None:
        if not _warned_missing_tool:
            _warned_missing_tool = True
            print(
                "[CLIPBOARD] Instale 'xclip' (X11) ou 'wl-clipboard' (Wayland) "
                "para sincronizar a área de transferência no Linux."
            )
        return None

    if backend == "wayland":
        targets_raw = _run_read(["wl-paste", "--list-types"])
        if not targets_raw:
            return None
        targets = {line.strip() for line in targets_raw.decode("utf-8", errors="ignore").splitlines()}

        if "text/uri-list" in targets:
            raw = _run_read(["wl-paste", "--no-newline", "--type", "text/uri-list"])
            if raw:
                paths = parse_uri_list(raw)
                if paths:
                    return ("files", paths)

        if "image/png" in targets:
            raw = _run_read(["wl-paste", "--type", "image/png"], timeout=2.0)
            if raw:
                dib = png_to_dib(raw)
                if dib:
                    return ("image", dib)

        if "image/bmp" in targets:
            raw = _run_read(["wl-paste", "--type", "image/bmp"], timeout=2.0)
            if raw and len(raw) > 14 and raw[:2] == b"BM":
                return ("image", raw[14:])

        for mime in ("text/plain;charset=utf-8", "UTF8_STRING", "text/plain"):
            if mime in targets:
                raw = _run_read(["wl-paste", "--no-newline", "--type", mime])
                if raw is not None:
                    text = raw.decode("utf-8", errors="replace")
                    if text:
                        return ("text", text)
                break
        return None

    if backend == "xclip":
        targets_raw = _run_read(["xclip", "-selection", "clipboard", "-t", "TARGETS", "-o"])
        if not targets_raw:
            return None
        targets = {line.strip() for line in targets_raw.decode("utf-8", errors="ignore").splitlines()}

        if "text/uri-list" in targets or "x-special/gnome-copied-files" in targets:
            mime = "text/uri-list" if "text/uri-list" in targets else "x-special/gnome-copied-files"
            raw = _run_read(["xclip", "-selection", "clipboard", "-t", mime, "-o"])
            if raw:
                paths = parse_uri_list(raw)
                if paths:
                    return ("files", paths)

        if "image/png" in targets:
            raw = _run_read(["xclip", "-selection", "clipboard", "-t", "image/png", "-o"], timeout=2.0)
            if raw:
                dib = png_to_dib(raw)
                if dib:
                    return ("image", dib)

        if "image/bmp" in targets:
            raw = _run_read(["xclip", "-selection", "clipboard", "-t", "image/bmp", "-o"], timeout=2.0)
            if raw and len(raw) > 14 and raw[:2] == b"BM":
                return ("image", raw[14:])

        for mime in ("UTF8_STRING", "text/plain;charset=utf-8", "STRING"):
            if mime in targets:
                raw = _run_read(["xclip", "-selection", "clipboard", "-t", mime, "-o"])
                if raw is not None:
                    text = raw.decode("utf-8", errors="replace")
                    if text:
                        return ("text", text)
                break
        return None

    # xsel fallback (text only)
    raw = _run_read(["xsel", "--clipboard", "--output"])
    if raw:
        text = raw.decode("utf-8", errors="replace")
        if text:
            return ("text", text)
    return None


def get_sequence_number() -> int:
    """Poll Linux clipboard and increment sequence number whenever content changes."""
    global _seq_counter, _last_digest, _cached_item
    item = _probe_clipboard()
    with _state_lock:
        if item is None:
            return _seq_counter
        digest = _compute_digest(item[0], item[1])
        if digest != _last_digest:
            _last_digest = digest
            _cached_item = item
            _seq_counter += 1
        return _seq_counter


def read_clipboard() -> Optional[tuple[str, object]]:
    """Return latest clipboard item: ('text', str), ('image', dib_bytes), or ('files', list[str])."""
    with _state_lock:
        if _cached_item is not None:
            return _cached_item
    return _probe_clipboard()


def _record_local_write(kind: str, data: object) -> int:
    global _seq_counter, _last_digest, _cached_item
    digest = _compute_digest(kind, data)
    with _state_lock:
        _last_digest = digest
        _cached_item = (kind, data)
        _seq_counter += 1
        return _seq_counter


def set_text(text: str) -> int:
    backend = _detect_backend()
    if backend is None:
        raise ClipboardError("Nenhum utilitário de clipboard (xclip/wl-copy/xsel) encontrado.")
    raw = text.encode("utf-8")
    if backend == "wayland":
        _run_write(["wl-copy", "--type", "text/plain;charset=utf-8"], raw)
    elif backend == "xclip":
        _run_write(["xclip", "-selection", "clipboard", "-t", "UTF8_STRING", "-i"], raw)
    else:
        _run_write(["xsel", "--clipboard", "--input"], raw)
    return _record_local_write("text", text)


def set_image_dib(dib_bytes: bytes) -> int:
    backend = _detect_backend()
    if backend is None or backend == "xsel":
        raise ClipboardError("Instale xclip (X11) ou wl-clipboard (Wayland) para imagens.")
    png = dib_to_png(dib_bytes)
    if png is None:
        raise ClipboardError("Pillow necessário para converter imagem DIB -> PNG no Linux.")
    if backend == "wayland":
        _run_write(["wl-copy", "--type", "image/png"], png)
    else:
        _run_write(["xclip", "-selection", "clipboard", "-t", "image/png", "-i"], png)
    return _record_local_write("image", dib_bytes)


def set_files(paths: list[str]) -> int:
    backend = _detect_backend()
    if backend is None or backend == "xsel":
        raise ClipboardError("Instale xclip (X11) ou wl-clipboard (Wayland) para arquivos.")
    uri_bytes = format_uri_list(paths)
    if backend == "wayland":
        _run_write(["wl-copy", "--type", "text/uri-list"], uri_bytes)
    else:
        _run_write(["xclip", "-selection", "clipboard", "-t", "text/uri-list", "-i"], uri_bytes)
    return _record_local_write("files", list(paths))
