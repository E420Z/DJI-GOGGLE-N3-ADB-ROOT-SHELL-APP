"""Goggles -> PC high-bitrate video.

Owns the device side (deploy/arm n3encstream), the TCP H.264 feed on port
5573, an ffmpeg remux to fragmented MP4, and a loopback HTTP endpoint that the
Goggles Stream page plays with MSE.

n3encstream tunnels the LCDC writeback reader into a second vc8000e at a
60 Mbps target (the old vendor pipe is capped at 10 Mbps by /system).

Device writes are limited to /vendor/n3encstream.so and /data/local/tmp.
"""
from __future__ import annotations

import atexit
import glob
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

APP_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.dirname(APP_DIR)

HOST = "192.168.60.2"
TCP_PORT = 5573
HTTP_PORT = 8771
MOD_LOCAL = os.path.join(REPO_DIR, "mods", "h264", "n3encstream.so")
MOD_REMOTE = "/vendor/n3encstream.so"
MOD_NAME = "n3encstream"
MARKER = "/data/local/tmp/encstream_on"
STAT_PATH = "/data/local/tmp/encstream.stat"
STREAM_RATE = 120          # the LCDC graph emits ~120 buffers/s (60 Hz x2)
STREAM_URL = "http://127.0.0.1:%d/stream.mp4" % HTTP_PORT

# Direct-VENC mode: the feeder mod reads the LCDC writeback into a FIFO, the
# vendor tool encodes it on its own /dev/venc core, and busybox nc serves the
# resulting H.264 on the same TCP port. It does not open an OMX encoder, so it
# can coexist with the goggles' background Graph1 recorder.
LCD_MOD_LOCAL = os.path.join(REPO_DIR, "mods", "h264", "n3lcdcfeed.so")
LCD_MOD_REMOTE = "/vendor/n3lcdcfeed.so"
LCD_MOD_NAME = "n3lcdcfeed"
LCD_MARKER = "/data/local/tmp/lcdcfeed_on"
LCD_STAT = "/data/local/tmp/lcdcfeed.stat"
LCD_IN_FIFO = "/data/local/tmp/lcdc.fifo"
LCD_OUT_FIFO = "/data/local/tmp/lcdc_out.fifo"
LCD_JSON = "/data/local/tmp/lcdc.json"
LCD_LOG = "/data/local/tmp/lcdc.log"
LCD_TOTAL = 216000         # 60 minutes at 60 fps, then the tool exits cleanly
MODE = os.environ.get("N3_GSTREAM_MODE", "omx").strip().lower()

BOX_CAP = 8 * 1024 * 1024


def find_ffmpeg() -> str:
    env = os.environ.get("FFMPEG")
    if env and os.path.exists(env):
        return env
    found = shutil.which("ffmpeg")
    if found:
        return found
    candidates = [
        os.path.join(REPO_DIR, "tools", "ffmpeg.exe"),
        r"C:\ffmpeg\bin\ffmpeg.exe",
        r"C:\Program Files\ffmpeg\bin\ffmpeg.exe",
    ]
    for c in candidates:
        if os.path.exists(c):
            return c
    for base in (os.path.expanduser(r"~\Downloads"),
                 os.path.expanduser(r"~\Desktop")):
        hits = glob.glob(os.path.join(base, "ffmpeg*", "bin", "ffmpeg.exe"))
        if hits:
            return hits[0]
    return ""


class StreamBuffer:
    """Fragmented-MP4 init segment + a bounded list of moof/mdat segments."""

    def __init__(self) -> None:
        self.lock = threading.Condition()
        self.init = b""
        self.segs: list[bytes] = []
        self.sync: list[bool] = []
        self.total = 0
        self.floor = 0
        self.buf = b""
        self.pending = b""
        self.closed = False

    @staticmethod
    def _has_idr(seg: bytes) -> bool:
        """True when the first access unit in the mdat contains an IDR."""
        k = seg.find(b"mdat")
        if k < 0:
            return False
        q = k + 4
        for _ in range(6):
            if q + 5 > len(seg):
                return False
            n = struct.unpack(">I", seg[q:q + 4])[0]
            if n <= 0 or q + 4 + n > len(seg):
                return False
            t = seg[q + 4] & 0x1F
            if t == 5:
                return True
            if t not in (6, 7, 8, 9):
                return False
            q += 4 + n
        return False

    def feed(self, data: bytes) -> None:
        with self.lock:
            self.buf += data
            while True:
                if len(self.buf) < 8:
                    break
                size = struct.unpack(">I", self.buf[:4])[0]
                header = 8
                if size == 1:
                    if len(self.buf) < 16:
                        break
                    size = struct.unpack(">Q", self.buf[8:16])[0]
                    header = 16
                elif size == 0:
                    size = len(self.buf)
                if size < header or len(self.buf) < size:
                    break
                box = self.buf[:size]
                self.buf = self.buf[size:]
                kind = box[4:8]
                if kind in (b"ftyp", b"moov"):
                    self.init += box
                elif kind == b"moof":
                    self.pending = box
                elif kind == b"mdat":
                    if self.pending:
                        seg = self.pending + box
                        self.pending = b""
                        self.segs.append(seg)
                        self.sync.append(self._has_idr(seg))
                        self.total += len(seg)
                        while self.total > BOX_CAP and len(self.segs) > 1:
                            self.total -= len(self.segs.pop(0))
                            self.sync.pop(0)
                            self.floor += 1
                        self.lock.notify_all()
                elif kind in (b"free", b"skip", b"sidx", b"styp"):
                    continue
            if len(self.buf) > BOX_CAP:
                self.buf = self.buf[-BOX_CAP:]

    def start(self, timeout: float = 8.0):
        end = time.time() + timeout
        with self.lock:
            while not (self.init and self.segs) and not self.closed:
                left = end - time.time()
                if left <= 0:
                    return None
                self.lock.wait(left)
            if self.closed:
                return None
            return self.init, self.floor

    def next_seg(self, cursor: int, timeout: float = 5.0):
        end = time.time() + timeout
        with self.lock:
            while True:
                if cursor < self.floor:
                    cursor = self.floor
                idx = cursor - self.floor
                if idx < len(self.segs):
                    return self.segs[idx], cursor + 1
                if self.closed:
                    return None
                left = end - time.time()
                if left <= 0:
                    return False
                self.lock.wait(left)

    def close(self) -> None:
        with self.lock:
            self.closed = True
            self.lock.notify_all()


class _Handler(BaseHTTPRequestHandler):
    server_version = "N3GStream"

    def log_message(self, *_a):
        pass

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "*")

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):
        if self.path.split("?")[0] != "/stream.mp4":
            self.send_error(404)
            return
        buf = self.server.buf
        start = buf.start(8.0)
        if not start:
            self.send_error(503, "stream not ready")
            return
        init, cursor = start
        self.send_response(200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self._cors()
        self.end_headers()
        try:
            self.wfile.write(init)
            while True:
                item = buf.next_seg(cursor, 5.0)
                if item is None:
                    break
                if item is False:
                    continue
                seg, cursor = item
                self.wfile.write(seg)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, handler, buf):
        self.buf = buf
        super().__init__(addr, handler)


class GogglesStream:
    def __init__(self, n3ctl, mode: str | None = None) -> None:
        self.n3 = n3ctl
        want = (mode or MODE or "omx").strip().lower()
        self.mode = want if want in ("omx", "lcd") else "omx"
        self.lock = threading.RLock()
        self.state = "idle"
        self.message = "Idle."
        self.ffmpeg = find_ffmpeg()
        self.nvenc = self._probe_nvenc() if self.ffmpeg else False
        self.error = ""
        self.buf = StreamBuffer()
        self.httpd = None
        self.sock = None
        self.proc = None
        self.threads: list[threading.Thread] = []
        self.bytes = 0
        self.frames = 0
        self.fps = 0.0
        self.kbps = 0.0
        self.dropped = 0
        self.width = 1920
        self.height = 1080
        self.device = {}
        self.last_error = ""
        self._stat_t = 0.0
        self._dev_t = 0.0
        self._dev_frames = 0
        self.bitrate = 40_000_000
        self.rec_file = None
        self.rec_path = ""
        self._rec_lock = threading.Lock()
        self._stop = threading.Event()
        atexit.register(self._on_exit)

    def _on_exit(self) -> None:
        try:
            self.stop()
        except Exception:  # noqa: BLE001
            pass

    # ---------------------------------------------------------------- helpers
    def _sh(self, cmd: str, timeout: float = 20.0) -> str:
        try:
            return self.n3.run_root(cmd, timeout=timeout, retries=1) or ""
        except Exception as exc:  # noqa: BLE001
            return "ERR %s" % exc

    def _deploy(self, local: str, remote: str) -> str:
        if not os.path.exists(local):
            return "missing %s" % local
        have = self._sh("stat -c %%s %s 2>/dev/null" % remote, 10).strip()
        if have.isdigit() and int(have) == os.path.getsize(local):
            return ""
        self._sh("mount -o remount,rw /vendor", 20)
        try:
            self.n3.push_file(local, remote)
        finally:
            self._sh("sync; mount -o remount,ro /vendor", 20)
        self._sh("chmod 755 %s" % remote, 10)
        return ""

    def _ensure_ui(self, mod_name: str, mod_remote: str) -> str:
        st = self.n3.ui_state() or {}
        pid = st.get("pid")
        mapped = self._sh("grep -c %s /proc/%s/maps 2>/dev/null" % (mod_name, pid), 10).strip()
        if pid and mapped and mapped != "0":
            return ""
        if not self.n3.start_ui(log=lambda _m: None,
                                mods=["/vendor/hook_overlay.so", mod_remote]):
            return "The goggles UI did not restart with the 60 Mbps encoder."
        # start_ui returns after ~6 s; give the loader and mod a moment to map
        for _ in range(20):
            st = self.n3.ui_state() or {}
            pid = st.get("pid")
            if pid:
                mapped = self._sh(
                    "grep -c %s /proc/%s/maps 2>/dev/null" % (mod_name, pid), 8).strip()
                if mapped and mapped != "0":
                    return ""
            time.sleep(0.5)
        return "The 60 Mbps encoder did not load into the goggles UI."

    def _read_device(self) -> None:
        path = LCD_STAT if self.mode == "lcd" else STAT_PATH
        out = self._sh("cat %s 2>/dev/null" % path, 8)
        vals = dict(re.findall(r"(\w+)=(-?\d+)", out or ""))
        if vals:
            now = time.time()
            frames = int(vals.get("frames", 0))
            if self._dev_t and frames >= self._dev_frames:
                dt = now - self._dev_t
                if dt > 0:
                    self.fps = (frames - self._dev_frames) / dt
            self._dev_t = now
            self._dev_frames = frames
            self.frames = frames
            self.device = {k: int(v) for k, v in vals.items()}
            self.dropped = int(vals.get("dropped", self.dropped))

    # ------------------------------------------------------------------ start
    def _vendor_encoder_busy(self) -> bool:
        """True when the goggles' Graph1 recorder/encoder is producing frames.

        A single log line can be stale, so compare the encoder's input count
        across two reads. The tag logs once per second while active.
        """
        def count() -> int:
            out = self._sh(
                "logcat -d -s OMXVC8000Enc 2>/dev/null | "
                "grep 'Graph1.*input count' | tail -1", 10)
            m = re.search(r"input count\s+(\d+)", out or "")
            return int(m.group(1)) if m else -1

        a = count()
        if a < 0:
            return False
        time.sleep(1.2)
        b = count()
        return b > a

    def _connect(self) -> socket.socket | None:
        for _ in range(60):
            try:
                return socket.create_connection((HOST, TCP_PORT), timeout=2)
            except OSError:
                time.sleep(0.5)
        return None

    def _start_omx(self) -> socket.socket:
        # The goggles' always-on recorder/background encoder (Graph1) owns the
        # vc8000e. Starting a second OMX encoder alongside it crashes the UI in
        # VC8000EVideoEnc::processBuffer. Detect it and refuse rather than
        # taking the headset down.
        if self._vendor_encoder_busy():
            raise RuntimeError(
                "The goggles' internal recorder/encoder is running "
                "(Graph1 vc8000e). Turn off recording/instant replay in "
                "the goggles, then Start again. The second 60 Mbps encoder "
                "cannot run at the same time as the internal recorder.")
        err = self._deploy(MOD_LOCAL, MOD_REMOTE)
        if err:
            raise RuntimeError(err)
        err = self._ensure_ui(MOD_NAME, MOD_REMOTE)
        if err:
            raise RuntimeError(err)

        self._sh("rm -f %s" % MARKER, 10)
        # A crashed UI can leave the instance lock behind, which makes the
        # next Start exit as a duplicate. Clear it before restarting.
        self._sh("rm -f /data/local/tmp/encstream_lock", 10)
        # The mod supports an optional channel override for experiments;
        # always clear it so a stale file cannot point the stream at a
        # dead channel (e.g. the legacy pigeon channel).
        self._sh("rm -f /data/local/tmp/encstream_chan", 10)
        self._sh("echo %d > /data/local/tmp/encstream_bitrate"
                 % int(self.bitrate), 10)
        self._sh("setprop test.applv.enable 1; setprop test.applv.func.on 1", 10)
        time.sleep(1.8)
        self._sh("touch %s" % MARKER, 10)

        sock = self._connect()
        if sock is None:
            raise RuntimeError("No listener on %s:%d (mod did not arm)." % (HOST, TCP_PORT))
        return sock

    def _start_lcd(self) -> socket.socket:
        """Whole-screen direct-VENC path.

        LCDC writeback -> feeder FIFO -> e3t_venc_test -> H.264 FIFO -> nc.
        The vendor tool uses its own /dev/venc core, so no OMX encoder is
        opened and the background Graph1 recorder cannot crash the UI.
        """
        err = self._deploy(LCD_MOD_LOCAL, LCD_MOD_REMOTE)
        if err:
            raise RuntimeError(err)
        err = self._ensure_ui(LCD_MOD_NAME, LCD_MOD_REMOTE)
        if err:
            raise RuntimeError(err)

        self._sh("rm -f %s %s %s %s %s %s" % (
            LCD_MARKER, LCD_STAT, LCD_LOG, LCD_JSON, LCD_IN_FIFO, LCD_OUT_FIFO), 10)
        self._sh("pkill -f e3t_venc_test; pkill -f \"nc -l -p %d\"" % TCP_PORT, 10)

        cfg = {"venc": {"instance_active_num": 1, "instances": [{
            "total_enc": LCD_TOTAL,
            "input_width": 1920, "input_height": 1080,
            "input_stride": 2048, "input_pix_fmt": "NV12",
            "frame_rate": 60, "idr_interval": 60,
            "bitrate": int(self.bitrate),
            "codec_type": "h264", "enc_mode": "storage",
            "config_num": 1, "hw_core_num": 2,
            "hw_core_set_by_user": 0, "sync": 1,
            "fps_ctrl": 0, "preload_num": 0,
            "in_file": LCD_IN_FIFO, "out_file": LCD_OUT_FIFO,
        }]}}
        self._sh("cat > %s <<'EOF'\n%s\nEOF" % (LCD_JSON, json.dumps(cfg)), 15)
        self._sh("mkfifo %s %s" % (LCD_IN_FIFO, LCD_OUT_FIFO), 10)
        self._sh("(setsid /system/xbin/busybox nc -l -p %d < %s "
                 ">/dev/null 2>&1 &); echo ok" % (TCP_PORT, LCD_OUT_FIFO), 10)
        # The encoder blocks on the input FIFO until the feeder arms, so start
        # it before touching the marker.
        self._sh("(setsid /system/bin/e3t_venc_test %s > %s 2>&1 &); echo ok"
                 % (LCD_JSON, LCD_LOG), 10)
        time.sleep(0.5)
        self._sh("touch %s" % LCD_MARKER, 10)

        sock = self._connect()
        if sock is None:
            log = self._sh("tail -8 %s 2>/dev/null" % LCD_LOG, 10).strip()
            raise RuntimeError("No listener on %s:%d (direct VENC did not arm).%s"
                               % (HOST, TCP_PORT, (" " + log) if log else ""))
        self.sock = sock

        # Confirm the feeder actually opened the LCDC channel.
        for _ in range(20):
            out = self._sh("cat %s 2>/dev/null" % LCD_STAT, 8)
            m = re.search(r"frames=(\d+)", out or "")
            if m and int(m.group(1)) > 0:
                return sock
            time.sleep(0.25)
        tail = self._sh("tail -8 %s 2>/dev/null" % LCD_LOG, 10).strip()
        raise RuntimeError("The direct VENC started but no LCDC frames arrived.%s"
                           % ((" " + tail) if tail else ""))

    def _start_pipeline(self, sock: socket.socket) -> None:
        self.sock = sock
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        self._start_http()
        self._start_ffmpeg()
        self._stop.clear()
        for fn in (self._tcp_loop, self._mp4_loop, self._log_loop):
            t = threading.Thread(target=fn, daemon=True)
            t.start()
            self.threads.append(t)

    def start(self) -> dict:
        with self.lock:
            if self.state in ("starting", "live"):
                return {"ok": True, "message": "Already running.", "state": self.state}
            self.state = "starting"
            self.message = "Starting video out..."
            self.error = ""
            self.bytes = self.frames = 0
            self.fps = self.kbps = 0.0
            self.dropped = 0
            self.buf = StreamBuffer()
            if self.httpd is not None:
                self.httpd.buf = self.buf

        try:
            if not self.ffmpeg:
                raise RuntimeError(
                    "ffmpeg was not found. Install it (winget install ffmpeg) "
                    "or set FFMPEG=C:\\path\\to\\ffmpeg.exe.")

            if not self.n3.is_root() and not self.n3.start_root(log=lambda _m: None):
                raise RuntimeError("Start the root shell first (Connection page).")

            if self.mode == "lcd":
                sock = self._start_lcd()
            else:
                sock = self._start_omx()

            self._start_pipeline(sock)

            self.state = "live"
            if self.mode == "lcd":
                self.message = ("Live: whole-screen 1080p H.264 from the direct "
                                "VENC (%d Mbps target)." % (self.bitrate // 1_000_000))
            else:
                self.message = ("Live: 1080p high-bitrate H.264 (%d Mbps target, "
                                "~%d fps over USB)." % (self.bitrate // 1_000_000,
                                                        STREAM_RATE))
            self.last_error = ""
            return {"ok": True, "message": self.message, "state": self.state,
                    "stream_url": STREAM_URL}
        except Exception as exc:  # noqa: BLE001
            self._cleanup()
            self.state = "error"
            self.message = str(exc)
            return {"ok": False, "message": self.message, "state": self.state}

    # ------------------------------------------------------------------- stop
    def stop(self) -> dict:
        with self.lock:
            if self.state == "idle":
                return {"ok": True, "message": "Already idle."}
            self.state = "idle"
            self.message = "Stopped."
        self._cleanup()
        return {"ok": True, "message": "Stopped.", "stats": self._stats()}

    def _cleanup(self) -> None:
        self._stop.set()
        try:
            self._sh("rm -f %s /data/local/tmp/encstream_lock "
                     "/data/local/tmp/encstream_chan" % MARKER, 10)
            self._sh("setprop test.applv.func.on 0; setprop test.applv.enable 0", 10)
            if self.mode == "lcd":
                self._sh("rm -f %s" % LCD_MARKER, 10)
                self._sh("pkill -f e3t_venc_test", 10)
                self._sh("pkill -f \"nc -l -p %d\"" % TCP_PORT, 10)
        except Exception:  # noqa: BLE001
            pass
        self._finish_record()
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None
        if self.proc is not None:
            try:
                self.proc.kill()
            except OSError:
                pass
            self.proc = None
        for t in self.threads:
            if t is not threading.current_thread():
                t.join(timeout=0.4)
        self.threads = []
        self.buf.close()
        self.fps = self.kbps = 0.0
        self.device = {}

    # --------------------------------------------------------------- recording
    def set_record(self, on: bool) -> dict:
        """Save the raw device H.264 (original quality, no PC encode)."""
        with self._rec_lock:
            if on:
                if self.rec_file is not None:
                    return {"ok": True, "recording": True, "path": self.rec_path}
                try:
                    folder = os.path.join(os.path.expanduser("~"), "Videos", "N3")
                    os.makedirs(folder, exist_ok=True)
                    path = os.path.join(
                        folder, "goggles-%s.h264" % time.strftime("%Y%m%d-%H%M%S"))
                    self.rec_file = open(path, "wb")
                    self.rec_path = path
                    return {"ok": True, "recording": True, "path": path}
                except Exception as exc:  # noqa: BLE001
                    self.rec_file = None
                    return {"ok": False, "recording": False,
                            "message": "Could not open the recording: %s" % exc}
            mp4 = self._finish_record()
            return {"ok": True, "recording": False, "path": self.rec_path,
                    "mp4": mp4}

    def _finish_record(self) -> str:
        with self._rec_lock:
            f = self.rec_file
            path = self.rec_path
            self.rec_file = None
            if f is not None:
                try:
                    f.close()
                except Exception:  # noqa: BLE001
                    pass
            if not (path and os.path.exists(path) and os.path.getsize(path) > 1024):
                return ""
            mp4 = path[:-5] + ".mp4" if path.lower().endswith(".h264") else path + ".mp4"
            if not self.ffmpeg:
                return path
            try:
                tmp = os.path.join(tempfile.gettempdir(),
                                   "n3-rec-%d.mp4" % int(time.time() * 1000))
                subprocess.run(
                    [self.ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                     "-framerate", "60", "-i", path, "-c", "copy", tmp],
                    timeout=180,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    if sys.platform == "win32" else 0)
                if os.path.exists(tmp):
                    shutil.move(tmp, mp4)
                    return mp4
            except Exception:  # noqa: BLE001
                pass
            return path

    # ------------------------------------------------------------------- http
    def _start_http(self) -> None:
        if self.httpd is not None:
            return
        srv = _Server(("127.0.0.1", HTTP_PORT), _Handler, self.buf)
        self.httpd = srv
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    # ----------------------------------------------------------------- ffmpeg
    def _probe_nvenc(self) -> bool:
        try:
            out = subprocess.run(
                [self.ffmpeg, "-hide_banner", "-encoders"],
                capture_output=True, text=True, timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                if sys.platform == "win32" else 0)
            return "h264_nvenc" in (out.stdout or "")
        except Exception:  # noqa: BLE001
            return False

    def _start_ffmpeg(self) -> None:
        flags = 0
        if sys.platform == "win32":
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        common_in = [
            self.ffmpeg, "-hide_banner", "-loglevel", "error",
            "-fflags", "nobuffer+genpts", "-flags", "low_delay",
            "-use_wallclock_as_timestamps", "1",
            "-probesize", "32", "-analyzeduration", "0",
            "-f", "h264", "-i", "pipe:0",
        ]
        if self.nvenc:
            # Normalize the 60/120-buffer graph to a clean CFR 60 fps stream
            # with monotonic timestamps, and keep the high bitrate.
            cmd = common_in + [
                "-vf", "fps=60,format=nv12",
                "-c:v", "h264_nvenc", "-preset", "p1", "-tune", "ull",
                "-rc", "vbr", "-b:v", "50M", "-maxrate", "60M",
                "-bufsize", "60M", "-g", "60", "-bf", "0",
                "-zerolatency", "1",
                "-movflags", "+frag_every_frame+empty_moov+default_base_moof",
                "-flush_packets", "1",
                "-f", "mp4", "pipe:1",
            ]
        else:
            cmd = common_in + [
                "-c", "copy",
                "-movflags", "+frag_every_frame+empty_moov+default_base_moof",
                "-flush_packets", "1",
                "-f", "mp4", "pipe:1",
            ]
        self.proc = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, bufsize=0, creationflags=flags)

    # ----------------------------------------------------------------- reader
    def _tcp_loop(self) -> None:
        last_t = time.time()
        last_bytes = 0
        buf = bytearray(262144)
        while not self._stop.is_set():
            try:
                n = self.sock.recv_into(buf)
            except OSError as exc:
                if not self._stop.is_set():
                    self._fail("Stream stopped: %s" % exc)
                return
            if not n:
                if not self._stop.is_set():
                    self._fail("The goggles closed the stream.")
                return
            chunk = bytes(buf[:n])
            self.bytes += n
            if self.rec_file is not None:
                try:
                    self.rec_file.write(chunk)
                except Exception:  # noqa: BLE001
                    self.rec_file = None
            proc = self.proc
            if proc is not None and proc.stdin is not None:
                try:
                    proc.stdin.write(chunk)
                    proc.stdin.flush()
                except (BrokenPipeError, OSError):
                    if not self._stop.is_set():
                        self._fail("ffmpeg stopped (encoder pipe closed).")
                    return
            now = time.time()
            if now - last_t >= 1.0:
                dt = now - last_t
                self.kbps = (self.bytes - last_bytes) * 8.0 / 1000.0 / dt
                last_t, last_bytes = now, self.bytes
                if now - self._stat_t >= 2.0:
                    self._stat_t = now
                    self._read_device()

    def _mp4_loop(self) -> None:
        proc = self.proc
        if proc is None or proc.stdout is None:
            return
        while not self._stop.is_set():
            data = proc.stdout.read(65536)
            if not data:
                if not self._stop.is_set():
                    self._fail("ffmpeg exited; no MP4 output.")
                return
            self.buf.feed(data)

    def _log_loop(self) -> None:
        proc = self.proc
        if proc is None or proc.stderr is None:
            return
        for line in iter(proc.stderr.readline, b""):
            text = line.decode("utf-8", "replace").strip()
            if text:
                self.last_error = text[-400:]

    def _fail(self, message: str) -> None:
        with self.lock:
            if self.state != "live":
                return
            self.state = "error"
            self.message = message
        self._cleanup()

    # ------------------------------------------------------------------- info
    def set_bitrate(self, mbps: int) -> dict:
        try:
            mbps = int(mbps)
        except (TypeError, ValueError):
            mbps = 40
        mbps = max(10, min(60, mbps))
        self.bitrate = mbps * 1_000_000
        with self.lock:
            live = self.state == "live"
        return {"ok": True,
                "message": ("Bitrate set to %d Mbps; applies on the next Start."
                            % mbps) if live else
                           ("Bitrate set to %d Mbps." % mbps),
                "bitrate": self.bitrate, "bitrate_mbps": mbps,
                "restart": live}

    def set_mode(self, mode: str) -> dict:
        want = (mode or "").strip().lower()
        if want not in ("omx", "lcd"):
            return {"ok": False, "mode": self.mode,
                    "message": "Unknown stream mode: %s" % (mode or "")}
        with self.lock:
            if self.state == "live":
                return {"ok": False, "mode": self.mode,
                        "message": "Stop the stream before changing mode."}
            self.mode = want
        label = "whole-screen direct VENC" if want == "lcd" else "second vc8000e"
        return {"ok": True, "mode": want,
                "message": "Stream mode: %s." % label}

    def _stats(self) -> dict:
        return {
            "fps": round(self.fps, 1),
            "kbps": int(self.kbps),
            "frames": self.frames,
            "dropped": self.dropped,
            "width": self.width,
            "height": self.height,
            "latency_ms": 0,
            "bytes": self.bytes,
            "bitrate": self.bitrate,
        }

    def info(self) -> dict:
        if self.state == "live" and time.time() - self._stat_t > 2.5:
            self._stat_t = time.time()
            self._read_device()
        dev = {
            "mod": bool(self.device),
            "fills": self.device.get("frames", 0),
            "sent": self.device.get("sent", self.device.get("bytes", 0)),
            "drops": self.device.get("dropped", 0),
            "props": self.state == "live",
        }
        return {
            "ok": self.state != "error",
            "state": self.state,
            "message": self.message,
            "mode": self.mode,
            "stream_url": STREAM_URL if self.state == "live" else "",
            "stats": self._stats(),
            "device": dev,
            "recording": self.rec_file is not None,
            "record_path": self.rec_path,
            "bitrate_mbps": self.bitrate // 1_000_000,
            "ffmpeg": {"available": bool(self.ffmpeg), "path": self.ffmpeg},
        }
