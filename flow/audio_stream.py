"""Speaker loopback audio streaming (Clients -> Host) with low-latency buffering: WASAPI on Windows, PipeWire/PulseAudio on Linux."""

from __future__ import annotations

import array
from collections import deque
import shutil
import socket
import struct
import subprocess
import sys
import threading
from typing import Optional

from flow.protocol import ProtocolError, recv_exact

_IS_WIN = sys.platform == "win32"

try:
    import pyaudiowpatch as pyaudio  # type: ignore[import-not-found]
except ImportError:
    pyaudio = None  # type: ignore[assignment]

try:
    import audioop  # type: ignore[import-not-found]
except ImportError:
    audioop = None  # type: ignore[assignment]

AUDIO_MAGIC = b"SAUD"
AUDIO_HEADER_STRUCT = struct.Struct("!4sIBBBH")  # magic, sample_rate, channels, sample_width, reserved, name_len
CHUNK_HEADER_STRUCT = struct.Struct("!I")
FRAMES_PER_BUFFER = 256          # ~5.3 ms @ 48 kHz (low latency)
MAX_PLAYBACK_BUFFER_SEC = 0.045  # ~45 ms ceiling; older chunks dropped on drift/jitter
AUDIO_SOCK_BUF_BYTES = 16 * 1024

_GAIN_LUT_CACHE: dict[int, tuple[int, ...]] = {}
_GAIN_LUT_LOCK = threading.Lock()


def _linux_audio_tools_available() -> bool:
    return shutil.which("parec") is not None and shutil.which("pacat") is not None


def _detect_linux_default_monitor() -> Optional[str]:
    """Return the PulseAudio/PipeWire .monitor source name for the default speaker."""
    if shutil.which("pactl"):
        try:
            res = subprocess.run(
                ["pactl", "get-default-sink"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=2.0,
                check=False,
            )
            sink = res.stdout.strip()
            if res.returncode == 0 and sink and not sink.startswith("@"):
                return f"{sink}.monitor"
        except (OSError, subprocess.SubprocessError):
            pass

        try:
            res = subprocess.run(
                ["pactl", "info"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=2.0,
                check=False,
            )
            for line in res.stdout.splitlines():
                if line.lower().startswith("default sink:"):
                    sink = line.split(":", 1)[1].strip()
                    if sink:
                        return f"{sink}.monitor"
        except (OSError, subprocess.SubprocessError):
            pass

        try:
            res = subprocess.run(
                ["pactl", "list", "short", "sources"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=2.0,
                check=False,
            )
            for line in res.stdout.splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[1].endswith(".monitor"):
                    return parts[1]
        except (OSError, subprocess.SubprocessError):
            pass
    return None


def _pa_format_from_width(sample_width: int) -> str:
    return {1: "u8", 2: "s16le", 3: "s24le", 4: "s32le"}.get(sample_width, "s16le")


def is_audio_available() -> bool:
    if _IS_WIN:
        return pyaudio is not None
    return _linux_audio_tools_available()


def pack_audio_header(sample_rate: int, channels: int, sample_width: int, name: str) -> bytes:
    name_bytes = name.encode("utf-8")[:65535]
    return AUDIO_HEADER_STRUCT.pack(
        AUDIO_MAGIC, sample_rate, channels, sample_width, 0, len(name_bytes)
    ) + name_bytes


def unpack_audio_header(sock: socket.socket) -> tuple[int, int, int, str]:
    raw = recv_exact(sock, AUDIO_HEADER_STRUCT.size)
    magic, sample_rate, channels, sample_width, _, name_len = AUDIO_HEADER_STRUCT.unpack(raw)
    if magic != AUDIO_MAGIC:
        raise ProtocolError(f"Cabeçalho de áudio inválido: {magic!r}")
    name = recv_exact(sock, name_len).decode("utf-8", errors="replace") if name_len > 0 else ""
    return sample_rate, channels, sample_width, name


def _tune_audio_socket(sock: socket.socket) -> None:
    """Apply low-latency TCP options to prevent kernel bufferbloat."""
    try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except OSError:
        pass
    for opt in (socket.SO_RCVBUF, socket.SO_SNDBUF):
        try:
            sock.setsockopt(socket.SOL_SOCKET, opt, AUDIO_SOCK_BUF_BYTES)
        except OSError:
            pass


def _find_default_loopback(pa) -> dict:
    wasapi_info = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
    default_speakers = pa.get_device_info_by_index(wasapi_info["defaultOutputDevice"])
    if default_speakers.get("isLoopbackDevice"):
        return default_speakers
    for loopback in pa.get_loopback_device_info_generator():
        if default_speakers["name"] in loopback["name"]:
            return loopback
    raise RuntimeError("Dispositivo de loopback WASAPI padrão não encontrado.")


def _find_default_wasapi_output_index(pa) -> Optional[int]:
    try:
        wasapi_info = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
        idx = int(wasapi_info.get("defaultOutputDevice", -1))
        return idx if idx >= 0 else None
    except Exception:
        return None


def _get_int16_gain_lut(percent: int) -> tuple[int, ...]:
    with _GAIN_LUT_LOCK:
        lut = _GAIN_LUT_CACHE.get(percent)
        if lut is not None:
            return lut
    gain = percent / 100.0
    computed = tuple(
        max(-32768, min(32767, int((i - 32768) * gain)))
        for i in range(65536)
    )
    with _GAIN_LUT_LOCK:
        if len(_GAIN_LUT_CACHE) > 102:
            _GAIN_LUT_CACHE.clear()
        _GAIN_LUT_CACHE[percent] = computed
    return computed


def apply_pcm_gain(pcm: bytes, gain: float, sample_width: int = 2) -> bytes:
    """Scale raw PCM audio samples by gain (0.0..1.0) with minimal CPU/GIL overhead."""
    if gain <= 0.0:
        return b"\x00" * len(pcm)
    if gain >= 1.0:
        return pcm
    if audioop is not None and sample_width in (1, 2, 4):
        return audioop.mul(pcm, sample_width, gain)
    if sample_width == 2:
        pct = max(0, min(100, int(round(gain * 100))))
        lut = _get_int16_gain_lut(pct)
        samples = array.array("h")
        samples.frombytes(pcm)
        scaled = array.array("h", (lut[s + 32768] for s in samples))
        return scaled.tobytes()
    return pcm


class _BoundedAudioQueue:
    """Low-latency playback queue that drops oldest chunks when backlog exceeds budget."""

    def __init__(self, max_bytes: int) -> None:
        self._max_bytes = max(4096, max_bytes)
        self._buf: deque[bytes] = deque()
        self._buffered_bytes = 0
        self._closed = False
        self._cond = threading.Condition()

    def put(self, pcm: bytes) -> None:
        n = len(pcm)
        with self._cond:
            if self._closed:
                return
            limit = max(self._max_bytes, n * 2)
            while self._buf and (self._buffered_bytes + n) > limit:
                old = self._buf.popleft()
                self._buffered_bytes -= len(old)
            self._buf.append(pcm)
            self._buffered_bytes += n
            self._cond.notify()

    def get(self, timeout: float = 0.5) -> Optional[bytes]:
        with self._cond:
            if not self._buf and not self._closed:
                self._cond.wait(timeout=timeout)
            if not self._buf:
                return None
            chunk = self._buf.popleft()
            self._buffered_bytes -= len(chunk)
            return chunk

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._buf.clear()
            self._buffered_bytes = 0
            self._cond.notify_all()


class AudioReceiver:
    """Runs on the Host: accepts audio streams from multiple Clients and plays them."""

    def __init__(self, audio_port: int = 50507, initial_prefs: Optional[dict[str, dict]] = None) -> None:
        self.audio_port = audio_port
        self._stop_event = threading.Event()
        self._server_sock: Optional[socket.socket] = None
        self._pa = None
        self._clients_lock = threading.Lock()
        self._client_socks: set[socket.socket] = set()
        self._client_threads: set[threading.Thread] = set()
        # Per-client gain preferences: client_name_lower -> (volume_0_100, muted)
        self._prefs_lock = threading.Lock()
        self._gain_prefs: dict[str, tuple[int, bool]] = {}
        if initial_prefs:
            for name, pref in initial_prefs.items():
                if isinstance(pref, dict):
                    self.set_client_audio(
                        name,
                        int(pref.get("volume", 80)),
                        bool(pref.get("muted", False)),
                    )

    def set_client_audio(self, client_name: str, volume: int, muted: bool) -> None:
        """Update volume (0..100) and mute state for a client in real time."""
        key = client_name.strip().lower()
        vol = max(0, min(100, int(volume)))
        with self._prefs_lock:
            self._gain_prefs[key] = (vol, bool(muted))

    def get_client_gain(self, client_name: str, ip: str = "") -> float:
        """Return effective linear gain (0.0..1.0) for a client."""
        with self._prefs_lock:
            entry = self._gain_prefs.get(client_name.strip().lower())
            if entry is None and ip:
                entry = self._gain_prefs.get(ip.strip().lower())
        if entry is None:
            return 1.0
        vol, muted = entry
        if muted or vol <= 0:
            return 0.0
        return vol / 100.0

    def start(self) -> bool:
        if _IS_WIN:
            if pyaudio is None:
                print(
                    "[ÁUDIO] PyAudioWPatch não instalado. Áudio desativado. "
                    "Para ativar, execute: pip install PyAudioWPatch"
                )
                return False
            self._pa = pyaudio.PyAudio()
        else:
            if shutil.which("pacat") is None:
                print(
                    "[ÁUDIO] 'pacat' (pulseaudio-utils) não encontrado. Áudio desativado. "
                    "Instale com: sudo apt install pulseaudio-utils"
                )
                return False

        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("0.0.0.0", self.audio_port))
        srv.listen(16)
        srv.settimeout(1.0)
        self._server_sock = srv
        threading.Thread(target=self._accept_loop, daemon=True).start()
        return True

    def stop(self) -> None:
        self._stop_event.set()
        if self._server_sock:
            try:
                self._server_sock.close()
            except OSError:
                pass
            self._server_sock = None

        with self._clients_lock:
            socks = list(self._client_socks)
            threads = list(self._client_threads)

        for s in socks:
            try:
                s.close()
            except OSError:
                pass

        for t in threads:
            if t is not threading.current_thread():
                t.join(timeout=1.5)

        still_alive = any(t.is_alive() for t in threads if t is not threading.current_thread())
        if self._pa is not None:
            if not still_alive:
                try:
                    self._pa.terminate()
                except Exception:
                    pass
            self._pa = None

    def _accept_loop(self) -> None:
        assert self._server_sock is not None
        while not self._stop_event.is_set():
            try:
                conn, addr = self._server_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            t = threading.Thread(
                target=self._handle_audio_client,
                args=(conn, addr),
                daemon=True,
            )
            with self._clients_lock:
                self._client_socks.add(conn)
                self._client_threads.add(t)
            t.start()

    def _open_low_latency_output(self, fmt: int, channels: int, sample_rate: int):
        assert self._pa is not None
        wasapi_idx = _find_default_wasapi_output_index(self._pa)
        if wasapi_idx is not None:
            try:
                return self._pa.open(
                    format=fmt,
                    channels=channels,
                    rate=sample_rate,
                    output=True,
                    output_device_index=wasapi_idx,
                    frames_per_buffer=FRAMES_PER_BUFFER,
                ), "WASAPI"
            except Exception:
                pass
        return self._pa.open(
            format=fmt,
            channels=channels,
            rate=sample_rate,
            output=True,
            frames_per_buffer=FRAMES_PER_BUFFER,
        ), "default"

    def _handle_audio_client(self, conn: socket.socket, addr: tuple[str, int]) -> None:
        if not _IS_WIN:
            self._handle_audio_client_linux(conn, addr)
            return
        ip = addr[0]
        stream = None
        play_queue: Optional[_BoundedAudioQueue] = None
        writer_thread: Optional[threading.Thread] = None
        label = ip
        try:
            _tune_audio_socket(conn)
            conn.settimeout(15.0)
            sample_rate, channels, sample_width, name = unpack_audio_header(conn)
            if self._stop_event.is_set() or self._pa is None:
                return
            if name:
                label = f"{name} ({ip})"

            fmt = self._pa.get_format_from_width(sample_width)
            stream, backend_tag = self._open_low_latency_output(fmt, channels, sample_rate)
            print(
                f"[ÁUDIO] Ouvindo alto-falante de: {label} "
                f"({sample_rate} Hz, {channels} ch) [{backend_tag}, baixa latência]"
            )

            bytes_per_sec = max(1, sample_rate * channels * sample_width)
            play_queue = _BoundedAudioQueue(int(bytes_per_sec * MAX_PLAYBACK_BUFFER_SEC))
            writer_error: list[Exception] = []

            def _playback_loop() -> None:
                assert stream is not None and play_queue is not None
                try:
                    while not self._stop_event.is_set():
                        chunk = play_queue.get(timeout=0.5)
                        if chunk is None:
                            if play_queue._closed:
                                break
                            continue
                        stream.write(chunk)
                except Exception as exc:
                    writer_error.append(exc)

            writer_thread = threading.Thread(
                target=_playback_loop,
                name=f"FlowAudioPlay-{ip}",
                daemon=True,
            )
            writer_thread.start()

            while not self._stop_event.is_set() and not writer_error:
                len_bytes = recv_exact(conn, CHUNK_HEADER_STRUCT.size)
                (chunk_len,) = CHUNK_HEADER_STRUCT.unpack(len_bytes)
                if chunk_len == 0:
                    continue
                if chunk_len > 4 * 1024 * 1024:
                    raise ProtocolError("Pacote de áudio excede limite.")
                pcm = recv_exact(conn, chunk_len)
                if self._stop_event.is_set():
                    break
                gain = self.get_client_gain(name, ip)
                if gain <= 0.0:
                    pcm = b"\x00" * len(pcm)
                elif gain < 1.0:
                    pcm = apply_pcm_gain(pcm, gain, sample_width)
                play_queue.put(pcm)
        except (OSError, ProtocolError):
            pass
        except Exception as exc:
            if not self._stop_event.is_set():
                print(f"[ÁUDIO ERRO de {label}] {exc}")
        finally:
            print(f"[ÁUDIO] Stream encerrado: {label}")
            if play_queue is not None:
                play_queue.close()
            if writer_thread is not None:
                writer_thread.join(timeout=1.0)
            if stream is not None:
                try:
                    stream.stop_stream()
                    stream.close()
                except Exception:
                    pass
            try:
                conn.close()
            except OSError:
                pass
            with self._clients_lock:
                self._client_socks.discard(conn)
                self._client_threads.discard(threading.current_thread())

    def _handle_audio_client_linux(self, conn: socket.socket, addr: tuple[str, int]) -> None:
        ip = addr[0]
        proc: Optional[subprocess.Popen] = None
        play_queue: Optional[_BoundedAudioQueue] = None
        writer_thread: Optional[threading.Thread] = None
        label = ip
        try:
            _tune_audio_socket(conn)
            conn.settimeout(15.0)
            sample_rate, channels, sample_width, name = unpack_audio_header(conn)
            if self._stop_event.is_set():
                return
            if name:
                label = f"{name} ({ip})"
            print(
                f"[ÁUDIO] Ouvindo alto-falante de: {label} "
                f"({sample_rate} Hz, {channels} ch) [PipeWire/PulseAudio, baixa latência]"
            )

            pa_fmt = _pa_format_from_width(sample_width)
            proc = subprocess.Popen(
                [
                    "pacat",
                    "--playback",
                    f"--format={pa_fmt}",
                    f"--rate={sample_rate}",
                    f"--channels={channels}",
                    "--latency-msec=15",
                    "--process-time-msec=5",
                    "--client-name=Flow",
                    f"--stream-name=Flow ({name or ip})",
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                bufsize=0,
            )
            assert proc.stdin is not None

            bytes_per_sec = max(1, sample_rate * channels * sample_width)
            play_queue = _BoundedAudioQueue(int(bytes_per_sec * MAX_PLAYBACK_BUFFER_SEC))
            writer_error: list[Exception] = []

            def _playback_loop() -> None:
                assert proc is not None and proc.stdin is not None and play_queue is not None
                try:
                    while not self._stop_event.is_set():
                        chunk = play_queue.get(timeout=0.5)
                        if chunk is None:
                            if play_queue._closed:
                                break
                            continue
                        proc.stdin.write(chunk)
                except Exception as exc:
                    writer_error.append(exc)

            writer_thread = threading.Thread(
                target=_playback_loop,
                name=f"FlowAudioPlayLinux-{ip}",
                daemon=True,
            )
            writer_thread.start()

            while not self._stop_event.is_set() and not writer_error:
                len_bytes = recv_exact(conn, CHUNK_HEADER_STRUCT.size)
                (chunk_len,) = CHUNK_HEADER_STRUCT.unpack(len_bytes)
                if chunk_len == 0:
                    continue
                if chunk_len > 4 * 1024 * 1024:
                    raise ProtocolError("Pacote de áudio excede limite.")
                pcm = recv_exact(conn, chunk_len)
                if self._stop_event.is_set():
                    break
                gain = self.get_client_gain(name, ip)
                if gain <= 0.0:
                    pcm = b"\x00" * len(pcm)
                elif gain < 1.0:
                    pcm = apply_pcm_gain(pcm, gain, sample_width)
                play_queue.put(pcm)
        except (OSError, ProtocolError, BrokenPipeError):
            pass
        except Exception as exc:
            if not self._stop_event.is_set():
                print(f"[ÁUDIO ERRO de {label}] {exc}")
        finally:
            print(f"[ÁUDIO] Stream encerrado: {label}")
            if play_queue is not None:
                play_queue.close()
            if writer_thread is not None:
                writer_thread.join(timeout=1.0)
            if proc is not None:
                try:
                    if proc.stdin:
                        proc.stdin.close()
                except Exception:
                    pass
                try:
                    proc.terminate()
                    proc.wait(timeout=1.0)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
            try:
                conn.close()
            except OSError:
                pass
            with self._clients_lock:
                self._client_socks.discard(conn)
                self._client_threads.discard(threading.current_thread())


class AudioSender:
    """Runs on a Client: captures default speaker loopback and streams it to the Host."""

    def __init__(self, host_ip: str, audio_port: int = 50507) -> None:
        self.host_ip = host_ip
        self.audio_port = audio_port
        self.hostname = socket.gethostname()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._active_sock: Optional[socket.socket] = None
        self._active_proc: Optional[subprocess.Popen] = None

    def start(self) -> bool:
        if _IS_WIN:
            if pyaudio is None:
                print(
                    "[ÁUDIO] PyAudioWPatch não instalado. Transmissão de áudio desativada. "
                    "Para ativar, execute: pip install PyAudioWPatch"
                )
                return False
            target = self._stream_loop
        else:
            if shutil.which("parec") is None:
                print(
                    "[ÁUDIO] 'parec' (pulseaudio-utils) não encontrado. Transmissão de áudio desativada. "
                    "Instale com: sudo apt install pulseaudio-utils"
                )
                return False
            target = self._stream_loop_linux

        self._thread = threading.Thread(target=target, daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop_event.set()
        if self._active_proc is not None:
            try:
                self._active_proc.terminate()
            except Exception:
                pass
            self._active_proc = None
        if self._active_sock is not None:
            try:
                self._active_sock.close()
            except OSError:
                pass
            self._active_sock = None
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=1.5)

    def _stream_loop_linux(self) -> None:
        sample_rate = 48000
        channels = 2
        sample_width = 2
        chunk_bytes = FRAMES_PER_BUFFER * channels * sample_width

        while not self._stop_event.is_set():
            monitor_src = _detect_linux_default_monitor()
            if not monitor_src:
                print(
                    "[ÁUDIO] Dispositivo loopback (.monitor) não encontrado via pactl. "
                    "Tentando novamente em 3s..."
                )
                self._stop_event.wait(3.0)
                continue

            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self._active_sock = sock
            sock.settimeout(10.0)
            proc: Optional[subprocess.Popen] = None
            try:
                sock.connect((self.host_ip, self.audio_port))
                _tune_audio_socket(sock)
                sock.settimeout(10.0)
                sock.sendall(
                    pack_audio_header(sample_rate, channels, sample_width, self.hostname)
                )

                proc = subprocess.Popen(
                    [
                        "parec",
                        "--format=s16le",
                        f"--rate={sample_rate}",
                        f"--channels={channels}",
                        "--latency-msec=15",
                        "--process-time-msec=5",
                        "-d",
                        monitor_src,
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    bufsize=0,
                )
                self._active_proc = proc
                assert proc.stdout is not None
                print(
                    f"[ÁUDIO] Transmitindo alto-falante ({monitor_src}) para Host "
                    f"{self.host_ip}:{self.audio_port} ({sample_rate} Hz, {channels} ch, baixa latência)"
                )

                while not self._stop_event.is_set():
                    pcm = proc.stdout.read(chunk_bytes)
                    if not pcm:
                        break
                    sock.sendall(CHUNK_HEADER_STRUCT.pack(len(pcm)) + pcm)

            except OSError as exc:
                if not self._stop_event.is_set():
                    print(f"[ÁUDIO] Conexão com Host perdida ({exc}). Reconectando em 3s...")
            finally:
                if proc is not None:
                    try:
                        proc.terminate()
                        proc.wait(timeout=1.0)
                    except Exception:
                        try:
                            proc.kill()
                        except Exception:
                            pass
                if self._active_proc is proc:
                    self._active_proc = None
                try:
                    sock.close()
                except OSError:
                    pass
                self._stop_event.wait(3.0)

    def _stream_loop(self) -> None:
        pa = pyaudio.PyAudio()
        try:
            try:
                loopback = _find_default_loopback(pa)
            except Exception as exc:
                print(f"[ÁUDIO] Não foi possível acessar o loopback do alto-falante: {exc}")
                return

            channels = max(1, int(loopback["maxInputChannels"]))
            sample_rate = int(loopback["defaultSampleRate"])
            sample_width = 2  # paInt16

            while not self._stop_event.is_set():
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                self._active_sock = sock
                sock.settimeout(10.0)
                stream = None
                try:
                    sock.connect((self.host_ip, self.audio_port))
                    _tune_audio_socket(sock)
                    sock.settimeout(10.0)
                    sock.sendall(
                        pack_audio_header(sample_rate, channels, sample_width, self.hostname)
                    )

                    stream = pa.open(
                        format=pyaudio.paInt16,
                        channels=channels,
                        rate=sample_rate,
                        input=True,
                        input_device_index=loopback["index"],
                        frames_per_buffer=FRAMES_PER_BUFFER,
                    )
                    print(
                        f"[ÁUDIO] Transmitindo alto-falante para Host {self.host_ip}:{self.audio_port} "
                        f"({sample_rate} Hz, {channels} ch, baixa latência)"
                    )

                    while not self._stop_event.is_set():
                        pcm = stream.read(FRAMES_PER_BUFFER, exception_on_overflow=False)
                        sock.sendall(CHUNK_HEADER_STRUCT.pack(len(pcm)) + pcm)

                except OSError as exc:
                    if not self._stop_event.is_set():
                        print(f"[ÁUDIO] Conexão com Host perdida ({exc}). Reconectando em 3s...")
                finally:
                    if stream is not None:
                        try:
                            stream.stop_stream()
                            stream.close()
                        except Exception:
                            pass
                    try:
                        sock.close()
                    except OSError:
                        pass
                    self._stop_event.wait(3.0)
        finally:
            pa.terminate()
