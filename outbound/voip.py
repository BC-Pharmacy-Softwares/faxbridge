"""VoIP fax sender using pyVoIP (SIP + RTP) and SpanDSP (T.30 protocol).

Requirements:
  pip install pyVoIP
  macOS:  brew install spandsp
  Linux:  sudo apt install libspandsp-dev
  Windows: not currently supported (no easy SpanDSP binary)

The app registers as a SIP phone, dials the destination, and runs the
T.30 fax state machine directly over the G.711 RTP audio stream — no
virtual audio cable or external softphone needed.
"""
import ctypes
import ctypes.util
import logging
import os
import platform
import struct
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Optional

logger = logging.getLogger(__name__)

# ── G.711 μ-law codec ────────────────────────────────────────────────────────

try:
    import audioop as _audioop

    def _ulaw2lin(data: bytes) -> bytes:
        return _audioop.ulaw2lin(data, 2)

    def _lin2ulaw(data: bytes) -> bytes:
        return _audioop.lin2ulaw(data, 2)

except ImportError:
    # Pure Python fallback for Python 3.13+ where audioop was removed.
    # Build decode table once at import time.
    _ULAW_DEC: list[int] = []
    for _i in range(256):
        _u = (~_i) & 0xFF
        _sign = (_u >> 7) & 1
        _exp  = (_u >> 4) & 0x07
        _mant = _u & 0x0F
        _mag  = ((_mant << 1) | 1) << (_exp + 2)
        _ULAW_DEC.append(-_mag if _sign else _mag)

    def _ulaw2lin(data: bytes) -> bytes:
        samples = [_ULAW_DEC[b] for b in data]
        return struct.pack(f"<{len(samples)}h",
                           *[max(-32768, min(32767, s)) for s in samples])

    def _lin2ulaw(data: bytes) -> bytes:
        out = bytearray(len(data) // 2)
        for i, s in enumerate(struct.unpack(f"<{len(data)//2}h", data)):
            sign = 0
            if s < 0:
                s, sign = -s, 0x80
            s = min(s, 32767)
            s += 33
            exp = 0
            for e in range(7, -1, -1):
                if s >= (1 << (e + 3)):
                    exp = e
                    break
            mant = (s >> (exp + 3)) & 0x0F
            out[i] = (~(sign | (exp << 4) | mant)) & 0xFF
        return bytes(out)


# ── SpanDSP ctypes wrapper ───────────────────────────────────────────────────

def _load_spandsp() -> Optional[ctypes.CDLL]:
    """Find and load libspandsp; returns None if not installed."""
    candidates: list[str] = []

    if platform.system() == "Windows":
        # Bundled alongside the exe by the installer; also check vendor/ for dev runs.
        if getattr(sys, "frozen", False):
            base = Path(sys.executable).parent
        else:
            base = Path(__file__).parent.parent / "vendor"
        # Register the directory so that spandsp's own MinGW dependencies resolve.
        if hasattr(os, "add_dll_directory"):
            for d in (base, base.parent):
                if d.exists():
                    try:
                        os.add_dll_directory(str(d))
                    except Exception:
                        pass
        for name in ("spandsp.dll", "libspandsp-2.dll", "libspandsp-0.dll"):
            candidates.append(str(base / name))
        candidates.append("spandsp.dll")  # fall back to PATH / system

    elif platform.system() == "Darwin":
        for prefix in ("/opt/homebrew/lib", "/usr/local/lib"):
            candidates += [
                f"{prefix}/libspandsp.dylib",
                f"{prefix}/libspandsp.3.dylib",
            ]
        candidates += ["libspandsp.dylib", "libspandsp.3.dylib"]
    else:
        candidates += ["libspandsp.so.2", "libspandsp.so"]

    found = ctypes.util.find_library("spandsp")
    if found:
        candidates.insert(0, found)

    for name in candidates:
        try:
            lib = ctypes.CDLL(name)
            logger.debug("SpanDSP loaded: %s", name)
            return lib
        except OSError:
            continue
    return None


class _SpanDSP:
    """Thin ctypes wrapper around the SpanDSP fax functions."""

    T30_ERR_OK         = 0
    T30_SUPPORT_V27TER = 0x01
    T30_SUPPORT_V29    = 0x02
    T30_SUPPORT_V17    = 0x04

    def __init__(self, lib: ctypes.CDLL) -> None:
        self._lib = lib
        c16p = ctypes.POINTER(ctypes.c_int16)
        vp   = ctypes.c_void_p

        lib.fax_init.restype  = vp
        lib.fax_init.argtypes = [vp, ctypes.c_int]
        lib.fax_free.restype  = None
        lib.fax_free.argtypes = [vp]

        lib.fax_rx.restype  = ctypes.c_int
        lib.fax_rx.argtypes = [vp, c16p, ctypes.c_int]
        lib.fax_tx.restype  = ctypes.c_int
        lib.fax_tx.argtypes = [vp, c16p, ctypes.c_int]

        lib.fax_get_t30_state.restype  = vp
        lib.fax_get_t30_state.argtypes = [vp]

        lib.t30_set_tx_file.restype  = ctypes.c_int
        lib.t30_set_tx_file.argtypes = [vp, ctypes.c_char_p,
                                        ctypes.c_int, ctypes.c_int]
        lib.t30_set_rx_file.restype  = ctypes.c_int
        lib.t30_set_rx_file.argtypes = [vp, ctypes.c_char_p, ctypes.c_int]

        lib.t30_set_supported_modulations.restype  = ctypes.c_int
        lib.t30_set_supported_modulations.argtypes = [vp, ctypes.c_int]

        self._PHASE_E_CB = ctypes.CFUNCTYPE(None, vp, ctypes.c_int)
        lib.t30_set_phase_e_handler.restype  = None
        lib.t30_set_phase_e_handler.argtypes = [vp, self._PHASE_E_CB, vp]

    def new_fax(self, calling: bool) -> ctypes.c_void_p:
        return self._lib.fax_init(None, 1 if calling else 0)

    def free_fax(self, fax: ctypes.c_void_p) -> None:
        self._lib.fax_free(fax)

    def rx(self, fax: ctypes.c_void_p, pcm: bytes) -> int:
        n   = len(pcm) // 2
        buf = (ctypes.c_int16 * n).from_buffer_copy(pcm)
        return self._lib.fax_rx(fax, buf, n)

    def tx(self, fax: ctypes.c_void_p, n_samples: int) -> bytes:
        buf = (ctypes.c_int16 * n_samples)()
        self._lib.fax_tx(fax, buf, n_samples)
        return bytes(buf)

    def get_t30(self, fax: ctypes.c_void_p) -> ctypes.c_void_p:
        return self._lib.fax_get_t30_state(fax)

    def set_tx_file(self, t30: ctypes.c_void_p, path: str) -> None:
        self._lib.t30_set_tx_file(t30, path.encode(), -1, -1)

    def set_rx_file(self, t30: ctypes.c_void_p, path: str) -> None:
        self._lib.t30_set_rx_file(t30, path.encode(), -1)

    def set_modulations(self, t30: ctypes.c_void_p, mods: int) -> None:
        self._lib.t30_set_supported_modulations(t30, mods)

    def set_phase_e_handler(self, t30: ctypes.c_void_p,
                             callback) -> ctypes.c_void_p:
        cb = self._PHASE_E_CB(callback)
        self._lib.t30_set_phase_e_handler(t30, cb, None)
        return cb  # caller must keep this reference alive


_spandsp_singleton: Optional[_SpanDSP] = None
_spandsp_lock = threading.Lock()


def get_spandsp() -> Optional[_SpanDSP]:
    global _spandsp_singleton
    with _spandsp_lock:
        if _spandsp_singleton is None:
            lib = _load_spandsp()
            if lib:
                try:
                    _spandsp_singleton = _SpanDSP(lib)
                except Exception as e:
                    logger.warning("SpanDSP init failed: %s", e)
        return _spandsp_singleton


# ── Fax session ───────────────────────────────────────────────────────────────

_FRAME_SAMPLES = 160  # 20 ms at 8 kHz


class VoIPFaxSession:
    """
    Runs a T.30 fax exchange over an already-answered pyVoIP call.

    Usage:
        session = VoIPFaxSession(call, spandsp, calling=True)
        session.send_file("/path/to/file.tif")  # or .receive_to()
        session.start()
        ok, msg = session.wait(timeout=180)
        session.close()
    """

    def __init__(self, call, spandsp: _SpanDSP, calling: bool) -> None:
        self._call    = call
        self._spandsp = spandsp
        self._fax     = spandsp.new_fax(calling)
        self._t30     = spandsp.get_t30(self._fax)

        mods = (_SpanDSP.T30_SUPPORT_V27TER |
                _SpanDSP.T30_SUPPORT_V29    |
                _SpanDSP.T30_SUPPORT_V17)
        spandsp.set_modulations(self._t30, mods)

        self._done    = threading.Event()
        self._result: tuple[bool, str] = (False, "Session never started")
        self._running = False
        # Keep callback reference alive (ctypes GC)
        self._phase_e_cb = spandsp.set_phase_e_handler(
            self._t30, self._on_phase_e)

    def _on_phase_e(self, _user_data, result: int) -> None:
        ok  = (result == _SpanDSP.T30_ERR_OK)
        msg = "Fax sent OK" if ok else f"T.30 error {result}"
        logger.info("T.30 phase E: %s", msg)
        self._result  = (ok, msg)
        self._running = False
        self._done.set()

    def send_file(self, tiff_path: str) -> None:
        self._spandsp.set_tx_file(self._t30, tiff_path)

    def receive_to(self, tiff_path: str) -> None:
        self._spandsp.set_rx_file(self._t30, tiff_path)

    def start(self) -> None:
        self._running = True
        threading.Thread(target=self._audio_loop, daemon=True).start()

    def wait(self, timeout: float = 180) -> tuple[bool, str]:
        if not self._done.wait(timeout=timeout):
            self._running = False
            return False, f"Fax timed out after {int(timeout)}s"
        return self._result

    def close(self) -> None:
        self._running = False
        if self._fax:
            self._spandsp.free_fax(self._fax)
            self._fax = None

    def _audio_loop(self) -> None:
        """
        Read G.711 μ-law audio from RTP → decode → SpanDSP rx.
        SpanDSP tx → encode → write to RTP.
        160 samples (20 ms) per tick.
        """
        try:
            from pyVoIP.VoIP import CallState
            active_states = {CallState.ANSWERED, CallState.PROGRESS}
        except ImportError:
            active_states = None

        frame_ms = _FRAME_SAMPLES / 8000.0  # 0.020 s

        while self._running:
            tick_start = time.monotonic()
            try:
                # Receive path: RTP → ulaw → pcm → SpanDSP
                raw_in = self._call.readAudio()
                if raw_in:
                    self._spandsp.rx(self._fax, _ulaw2lin(raw_in))
                else:
                    # Feed silence so SpanDSP's clock keeps ticking
                    silence = bytes(_FRAME_SAMPLES * 2)
                    self._spandsp.rx(self._fax, silence)

                # Transmit path: SpanDSP → pcm → ulaw → RTP
                pcm_out  = self._spandsp.tx(self._fax, _FRAME_SAMPLES)
                self._call.writeAudio(_lin2ulaw(pcm_out))

                # Drop out if the call ended
                if active_states is not None:
                    if self._call.state not in active_states:
                        if not self._done.is_set():
                            self._result = (False, "Call ended before fax finished")
                            self._done.set()
                        break

            except Exception as exc:
                logger.debug("VoIP audio loop: %s", exc)
                if not self._done.is_set():
                    self._result = (False, f"Audio error: {exc}")
                    self._done.set()
                break

            # Pace to ~20 ms per frame
            elapsed = time.monotonic() - tick_start
            sleep   = frame_ms - elapsed
            if sleep > 0:
                time.sleep(sleep)


# ── VoIPFaxSender — public interface (matches ModemSender / SRFaxSender) ──────

class VoIPFaxSender:
    """
    Outbound fax over VoIP: SIP registration + T.30 T.30 protocol over G.711 RTP.

    Required config fields:
      voip_sip_server   — SIP registrar hostname or IP
      voip_sip_port     — SIP registrar port (default "5060")
      voip_username     — SIP account username
      voip_password     — SIP account password
      voip_from_number  — Your fax / caller-ID number (digits only)

    Install:
      pip install pyVoIP
      macOS:  brew install spandsp
      Linux:  sudo apt install libspandsp-dev
    """

    def __init__(self, config) -> None:
        self.config = config
        self._phone      = None
        self._phone_lock = threading.Lock()

    # ── SIP phone lifecycle ──────────────────────────────────────────────────

    def _get_phone(self):
        with self._phone_lock:
            if self._phone is not None:
                return self._phone
            try:
                from pyVoIP.VoIP import VoIPPhone
            except ImportError:
                raise RuntimeError(
                    "pyVoIP not installed — run:  pip install pyVoIP"
                )
            server   = self.config.voip_sip_server
            port     = int(getattr(self.config, "voip_sip_port", "5060") or 5060)
            username = self.config.voip_username
            password = self.config.voip_password

            if not server or not username:
                raise RuntimeError(
                    "VoIP not configured — set SIP server, username and "
                    "password in Settings → VoIP."
                )

            self._phone = VoIPPhone(
                server=server,
                port=port,
                username=username,
                password=password,
                callCallback=self._on_incoming_call,
                myIP=None,
                sipPort=5060,
                rtpPortLow=10000,
                rtpPortHigh=10100,
            )
            self._phone.start()
            time.sleep(1.5)  # allow REGISTER to complete
            logger.info("VoIP registered: %s@%s:%d", username, server, port)
            return self._phone

    def _on_incoming_call(self, call) -> None:
        """Incoming call handler — log for now; receive support is a future feature."""
        logger.info("VoIP: incoming call from %s (not answered — receive not yet implemented)",
                    getattr(call, "caller", "?"))

    def stop(self) -> None:
        """Deregister and stop the SIP phone."""
        with self._phone_lock:
            if self._phone:
                try:
                    self._phone.stop()
                except Exception:
                    pass
                self._phone = None

    # ── Public send() — matches FaxSender / ModemSender interface ────────────

    def send(
        self,
        to_name: str,
        to_fax: str,
        re: str = "",
        notes: str = "",
        attachment: Optional[str] = None,
        include_cover: bool = True,
        on_done: Optional[Callable[[bool, str], None]] = None,
    ) -> None:
        threading.Thread(
            target=self._worker,
            args=(to_name, to_fax, re, notes, attachment, include_cover, on_done),
            daemon=True,
        ).start()

    def _worker(
        self,
        to_name: str,
        to_fax: str,
        re: str,
        notes: str,
        attachment: Optional[str],
        include_cover: bool,
        on_done: Optional[Callable[[bool, str], None]],
    ) -> None:
        tiff_path:  Optional[str] = None
        cover_path: Optional[str] = None
        session:    Optional[VoIPFaxSession] = None
        call = None

        try:
            # 1. SpanDSP must be available
            spandsp = get_spandsp()
            if not spandsp:
                raise RuntimeError(
                    "SpanDSP library not found.\n"
                    "  macOS:  brew install spandsp\n"
                    "  Linux:  sudo apt install libspandsp-dev"
                )

            # 2. Merge documents into a single fax-resolution TIFF
            from outbound.coverpage import generate_cover_page
            from outbound.modem    import _merge_to_tiff

            files: list[str] = []
            if include_cover:
                total      = 1 + (1 if attachment else 0)
                cover_path = generate_cover_page(
                    to_name=to_name, to_fax=to_fax,
                    from_name=self.config.sender_name or self.config.company_name,
                    company_name=self.config.company_name,
                    company_address=self.config.company_address,
                    company_phone=self.config.company_phone,
                    company_fax=self.config.company_fax,
                    re=re, notes=notes, total_pages=total,
                    logo_path=self.config.company_logo or None,
                )
                files.append(cover_path)
            if attachment:
                files.append(attachment)
            if not files:
                raise ValueError("Nothing to send.")

            dpi_map   = {"standard": 200, "fine": 300, "superfine": 400}
            dpi       = dpi_map.get(getattr(self.config, "fax_resolution", "standard"), 200)
            tiff_path = _merge_to_tiff(files, dpi=dpi)

            # 3. Register (or reuse) SIP phone and dial
            phone  = self._get_phone()
            digits = "".join(c for c in to_fax if c.isdigit())
            logger.info("VoIP: dialling %s", digits)
            call   = phone.call(digits)

            # 4. Wait for the remote to answer (up to 60 s)
            try:
                from pyVoIP.VoIP import CallState
                answered_state = CallState.ANSWERED
            except ImportError:
                answered_state = None  # will check by string below

            deadline = time.time() + 60
            while time.time() < deadline:
                st = call.state
                ok_str = str(st).upper()
                if answered_state is not None:
                    if st == answered_state:
                        break
                else:
                    if "ANSWER" in ok_str:
                        break
                if "CANCEL" in ok_str or "TERMINAT" in ok_str or "FAILED" in ok_str:
                    raise RuntimeError(f"Call rejected (state: {st})")
                time.sleep(0.1)
            else:
                raise RuntimeError("Call not answered within 60 s")

            logger.info("VoIP: call answered — starting T.30")

            # 5. Run the fax session
            session = VoIPFaxSession(call, spandsp, calling=True)
            session.send_file(tiff_path)
            session.start()
            ok, msg = session.wait(timeout=180)
            logger.info("VoIP fax done: ok=%s msg=%s", ok, msg)
            if on_done:
                on_done(ok, msg)

        except Exception as exc:
            logger.error("VoIPFaxSender: %s", exc)
            if on_done:
                on_done(False, str(exc))

        finally:
            if session:
                session.close()
            if call:
                try:
                    call.hangup()
                except Exception:
                    pass
            for p in (tiff_path, cover_path):
                if p:
                    try:
                        os.unlink(p)
                    except Exception:
                        pass


# ── Availability check (called from Settings UI) ─────────────────────────────

def check_dependencies() -> tuple[bool, str]:
    """
    Returns (ok, message) summarising which dependencies are present.
    Used by the Settings tab to show the user what to install.
    """
    lines: list[str] = []
    all_ok = True

    try:
        import pyVoIP  # noqa: F401
        lines.append("✓ pyVoIP")
    except ImportError:
        lines.append("✗ pyVoIP  (pip install pyVoIP)")
        all_ok = False

    if get_spandsp() is not None:
        lines.append("✓ SpanDSP")
    else:
        if platform.system() == "Windows":
            lines.append(
                "✗ SpanDSP  (bundled since v1.4.4 — download the latest FaxBridge installer)"
            )
        else:
            lines.append(
                "✗ SpanDSP  "
                "(macOS: brew install spandsp  |  Linux: apt install libspandsp-dev)"
            )
        all_ok = False

    return all_ok, "\n".join(lines)
