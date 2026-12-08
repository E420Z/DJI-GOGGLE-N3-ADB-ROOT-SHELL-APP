"""N3 ROOT web UI host.

Python backend for the HTML/CSS/JS control deck.  The UI is a pywebview
window; all device access stays in this file and the existing n3ctl/mods
modules.  Static UI files live in app/web/ and never talk to the goggles
directly.
"""
from __future__ import annotations

import base64
import io
import json
import os
import subprocess
import sys
import threading
import time

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

import winhide  # noqa: E402,F401  - 子进程不再闪黑框（必须在其它模块之前）

import webview  # noqa: E402

import n3ctl  # noqa: E402
import mods as modman  # noqa: E402
import background  # noqa: E402
import theme_builder  # noqa: E402
from ui.live import LiveStream, capture_png, SCALE_BY_LABEL  # noqa: E402
from n3live import N3Live  # noqa: E402
from gstream import GogglesStream  # noqa: E402

VERSION = "1.7.0"
PREFS = os.path.join(APP_DIR, "state", "web_prefs.json")
SHOTS = os.path.join(APP_DIR, "state", "screenshots")


def _clip(text: str, limit: int = 4000) -> str:
    text = text or ""
    return text if len(text) <= limit else text[-limit:]


def _ok(message: str = "Done", **extra) -> dict:
    out = {"ok": True, "message": message}
    out.update(extra)
    return out


def _fail(message: str, **extra) -> dict:
    out = {"ok": False, "message": message}
    out.update(extra)
    return out


class Api:
    def __init__(self):
        self._lock = threading.Lock()
        self._live = None
        self._frame = ""
        self._frame_w = 0
        self._frame_h = 0
        self._frame_t = 0.0
        self._fps = 0.0
        self._frames = 0
        self._fps_t0 = time.time()
        self._log = []
        self._status_cache = None
        self._n3 = None
        self._pc = N3Live(note=self._note)
        self._gstream = None

    # ---------------------------------------------------------------- helper
    def _note(self, message: str) -> None:
        line = "[web] %s" % message
        with self._lock:
            self._log.append(line)
            self._log = self._log[-200:]
        print(line, flush=True)

    def _action(self, label: str, fn) -> dict:
        try:
            result = fn()
            if result is False:
                return _fail("%s failed; check the logs." % label)
            return _ok("%s complete." % label)
        except Exception as exc:  # noqa: BLE001
            self._note("%s: %s" % (label, exc))
            return _fail("%s: %s" % (label, exc))

    # ---------------------------------------------------------------- status
    def status(self) -> dict:
        # Both probes take 1-2 s (libusb scan, adb query), so run them together
        # and keep the answer for a couple of seconds.  The UI polls every 5 s.
        now = time.time()
        with self._lock:
            cached = self._status_cache
            if cached and now - cached[0] < 2.0:
                return dict(cached[1])
        try:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=3) as pool:
                st_f = pool.submit(n3ctl.status)
                ui_f = pool.submit(n3ctl.ui_state)
                ass_f = pool.submit(n3ctl.dji_assistant_processes)
                st, ui = st_f.result(), ui_f.result()
                assistant = ass_f.result()
        except Exception as exc:  # noqa: BLE001
            self._note("status: %s" % exc)
            st, ui, assistant = {}, {}, []
        fw = n3ctl.firmware_info(bool(st.get("root")))
        admin = n3ctl.is_admin()
        adb = st.get("adb") or []
        patched = bool(ui.get("patched"))
        pid = str(ui.get("pid") or "")
        theme = "purple" if ui.get("theme") else "stock"
        try:
            menu = bool(modman.find("n3menuinject") and
                        modman.find("n3menuinject").get("installed"))
        except Exception:
            menu = False
        out = {
            "version": VERSION,
            "ui": bool(patched or pid),
            "patched": patched,
            "root": bool(st.get("root")),
            "adb": bool(adb),
            "usb": bool(st.get("usb")),
            "theme": theme,
            "background": bool(ui.get("background")),
            "menu": menu,
            "pid": pid,
            "transport": "ADB + root" if adb and st.get("root") else
                         "ADB" if adb else
                         "USB" if st.get("usb") else "offline",
            "serial": "••••••••",
            "device": "DJI Goggles N3",
            "n3": self._n3,
            "firmware": fw,
            "admin": admin,
            "assistant": assistant,
        }
        with self._lock:
            self._status_cache = (time.time(), dict(out))
        return out

    # --------------------------------------------------------------- actions
    def enable_adb(self) -> dict:
        return self._action("Enable ADB",
                            lambda: n3ctl.enable_adb(log=self._note))

    def start_root(self) -> dict:
        return self._action("Start root",
                            lambda: n3ctl.start_root(log=self._note))

    def relaunch_admin(self) -> dict:
        """Relaunch this app through the Windows UAC elevation prompt."""
        if os.name != "nt":
            return _fail("Administrator relaunch is Windows-only.")
        try:
            import ctypes
            if ctypes.windll.shell32.IsUserAnAdmin():
                return _ok("Already running as administrator.")
            if getattr(sys, "frozen", False):
                params = subprocess.list2cmdline(sys.argv[1:])
            else:
                params = subprocess.list2cmdline(
                    [os.path.abspath(sys.argv[0])] + sys.argv[1:])
            rc = ctypes.windll.shell32.ShellExecuteW(
                None, "runas", sys.executable, params, APP_DIR, 1)
            if rc <= 32:
                return _fail("Windows refused the elevation request (%d)." % rc)
            threading.Timer(1.0, lambda: os._exit(0)).start()
            return _ok("Relaunching as administrator...")
        except Exception as exc:  # noqa: BLE001
            self._note("Relaunch as administrator: %s" % exc)
            return _fail("Relaunch as administrator: %s" % exc)

    def close_dji_assistant(self) -> dict:
        """Close running DJI Assistant 2 processes after user confirmation."""
        if os.name != "nt":
            return _fail("DJI Assistant 2 detection is Windows-only.")
        try:
            procs = n3ctl.close_dji_assistant()
            time.sleep(0.6)
            left = n3ctl.dji_assistant_processes(refresh=True)
            if left:
                names = ", ".join(p["name"] for p in left)
                return _fail("Still running: %s. Close it from the tray or "
                             "Task Manager, then retry." % names)
            if not procs:
                return _ok("DJI Assistant 2 is not running.")
            names = ", ".join(p["name"] for p in procs)
            return _ok("Closed %s." % names)
        except Exception as exc:  # noqa: BLE001
            self._note("Close DJI Assistant 2: %s" % exc)
            return _fail("Close DJI Assistant 2: %s" % exc)

    def find_n3(self) -> dict:
        """Deterministic N3 locator: USB VID/PID -> RNDIS -> port 4444."""
        try:
            info = n3ctl.find_n3(log=self._note)
            self._n3 = {
                "stage": info.get("stage", ""),
                "summary": info.get("summary", ""),
                "adapter": info.get("adapter"),
                "goggles_ip": info.get("goggles_ip", ""),
                "shell_host": info.get("shell_host", ""),
                "candidates": info.get("candidates", []),
            }
            self._status_cache = None
            return _ok(info.get("summary", "N3 scan complete"),
                       n3=info, detail=info.get("detail", ""))
        except Exception as exc:  # noqa: BLE001
            self._note("Find N3: %s" % exc)
            return _fail("Find N3: %s" % exc)

    def stop_root(self) -> dict:
        return self._action("Stop root",
                            lambda: n3ctl.stop_root(log=self._note))

    def start_ui(self) -> dict:
        return self._action(
            "Start patched UI",
            lambda: n3ctl.start_ui(log=self._note,
                                   mods=modman.mods_for_ui()))

    def recover_stock(self) -> dict:
        return self._action("Recover stock UI",
                            lambda: n3ctl.start_stock_ui(log=self._note))

    def open_terminal(self) -> dict:
        try:
            n3ctl.open_terminal()
            return _ok("Opened a root terminal.")
        except Exception as exc:  # noqa: BLE001
            return _fail("Terminal: %s" % exc)

    # ------------------------------------------------------------------ docs
    _DOC_ROOT = os.path.dirname(APP_DIR)

    def open_doc(self, path: str) -> dict:
        """Open a file under docs/ in the desktop's default application.

        Read-only: the file is handed to the OS, never modified.
        """
        rel = (path or "").replace("\\", "/").strip()
        if not rel.startswith("docs/") or ".." in rel:
            return _fail("Only files under docs/ can be opened.")
        root = os.path.abspath(self._DOC_ROOT)
        full = os.path.abspath(os.path.join(root, rel))
        if not full.startswith(root + os.sep):
            return _fail("Refusing to open %s" % rel)
        if not os.path.isfile(full):
            return _fail("Missing file: %s" % rel)
        try:
            if hasattr(os, "startfile"):
                os.startfile(full)  # noqa: S606 - user-requested local doc
            else:
                import subprocess
                subprocess.Popen(["xdg-open", full])
            return _ok("Opened %s." % rel)
        except Exception as exc:  # noqa: BLE001
            return _fail("Could not open %s: %s" % (rel, exc))

    # ------------------------------------------------------------- root shell
    # Hard block: the app must never write /system or touch verity/partitions.
    _SHELL_BLOCK = (
        "/system", "verity", "avb", "fastboot", "rpmb", "otp", "fuse",
        "mkfs", "bootloader", "flash ", "flash_", "dd if=", "dd of=",
        "remount,rw", "setprop.*verity", "setprop.*selinux",
    )

    def run_shell(self, command: str) -> dict:
        cmd = (command or "").strip()
        if not cmd:
            return _fail("Empty command.")
        low = cmd.lower()
        import re
        for bad in self._SHELL_BLOCK:
            if bad in low or re.search(bad, low):
                return _fail("Blocked: this shell will not touch /system, "
                             "verity, partitions or bootloader.")
        try:
            if not n3ctl.is_root():
                return _fail("Start the root shell first.")
            out = n3ctl.run_root(cmd, timeout=30, retries=1)
            return _ok("Command complete.", output=_clip(out, 8000))
        except Exception as exc:  # noqa: BLE001
            return _fail("Shell: %s" % exc)

    # ------------------------------------------------------------------ mods
    def mods_list(self) -> dict:
        try:
            rows = []
            for m in modman.refresh():
                rows.append({
                    "id": m.get("id", ""),
                    "name": m.get("name", m.get("id", "")),
                    "version": m.get("version", ""),
                    "type": m.get("type", ""),
                    "risk": m.get("risk", "medium"),
                    "installed": bool(m.get("installed")),
                    "experimental": bool(m.get("experimental")),
                    "description": m.get("description", ""),
                    "notes": m.get("notes", ""),
                })
            return {"mods": rows}
        except Exception as exc:  # noqa: BLE001
            return {"mods": [], "error": str(exc)}

    def install_mod(self, mod_id: str) -> dict:
        return self._action("Install %s" % mod_id,
                            lambda: modman.install(mod_id, log=self._note))

    def uninstall_mod(self, mod_id: str) -> dict:
        return self._action("Uninstall %s" % mod_id,
                            lambda: modman.uninstall(mod_id, log=self._note))

    # ---------------------------------------------------------------- themes
    def themes(self) -> dict:
        return {"themes": list(theme_builder.PRESETS.keys())}

    def apply_theme(self, name: str) -> dict:
        def build():
            if name not in theme_builder.PRESETS:
                raise RuntimeError("unknown theme: %s" % name)
            stock = theme_builder.find_stock_lib(APP_DIR)
            if not stock or not os.path.exists(stock):
                raise RuntimeError("stock libew_gls.so is missing")
            out = os.path.join(APP_DIR, "state", "build",
                               "libew_gls_%s.so" %
                               name.replace(" ", "_").lower())
            os.makedirs(os.path.dirname(out), exist_ok=True)
            theme_builder.build(theme_builder.PRESETS[name],
                                theme_builder.PRESET_ENABLED[name],
                                stock, out, log=self._note)
            return n3ctl.install_theme(out, log=self._note,
                                       mods=modman.mods_for_ui())
        return self._action("Apply %s theme" % name, build)

    # ------------------------------------------------------------------ logs
    def _tail(self, path: str, lines: int = 120) -> str:
        try:
            if n3ctl.is_root():
                return n3ctl.run_root("tail -n %d %s 2>/dev/null"
                                      % (lines, path), timeout=8, retries=1)
            adb = n3ctl.find_adb()
            if adb:
                return n3ctl.adb_shell("tail -n %d %s 2>/dev/null"
                                       % (lines, path), adb=adb, timeout=8)
        except Exception:
            pass
        return ""

    def logs(self) -> dict:
        return {
            "natartos": _clip(self._tail("/data/local/tmp/natartos.log")),
            "n3mods": _clip(self._tail("/data/local/tmp/n3mods.log")),
            "ui": _clip(self._tail("/data/local/tmp/dji_glasses.log")),
            "capture": _clip(self._tail("/data/local/tmp/screencap.log")),
            "web": _clip("\n".join(self._log[-120:])),
        }

    # ------------------------------------------------------------------ live
    def _on_frame(self, image) -> None:
        try:
            now = time.time()
            if now - self._frame_t < 0.08:      # ~12 fps max
                return
            self._frame_t = now
            buf = io.BytesIO()
            image.convert("RGB").save(buf, format="JPEG", quality=72)
            b64 = base64.b64encode(buf.getvalue()).decode("ascii")
            with self._lock:
                self._frame = "data:image/jpeg;base64," + b64
                self._frame_w, self._frame_h = image.size
                self._frames += 1
                if now - self._fps_t0 >= 1.0:
                    self._fps = self._frames / (now - self._fps_t0)
                    self._frames = 0
                    self._fps_t0 = now
        except Exception:
            pass

    def _on_live_status(self, text: str) -> None:
        self._note("live: %s" % text)

    def live_start(self, scale_label: str = "640x360") -> dict:
        def work():
            if self._live and self._live.running:
                return True
            scale = SCALE_BY_LABEL.get(scale_label, 3)
            self._live = LiveStream(self._note, self._on_frame,
                                    self._on_live_status)
            self._live.start(app_mods=modman.mods_for_ui(), scale=scale)
            return True
        return self._action("Start live preview", work)

    def live_resolutions(self) -> dict:
        from ui.live import RESOLUTIONS
        return {
            "resolutions": [label for label, _scale in RESOLUTIONS],
            "default": "640x360",
        }

    def live_stop(self) -> dict:
        def work():
            if self._live:
                self._live.stop()
            with self._lock:
                self._frame = ""
                self._fps = 0
            return True
        return self._action("Stop live preview", work)

    def live_frame(self) -> dict:
        with self._lock:
            return {
                "ok": bool(self._frame),
                "image": self._frame,
                "width": self._frame_w,
                "height": self._frame_h,
                "fps": round(self._fps, 1),
            }

    def capture_screen(self) -> dict:
        def work():
            os.makedirs(SHOTS, exist_ok=True)
            path = capture_png(modman.mods_for_ui(), SHOTS, log=self._note)
            data = base64.b64encode(open(path, "rb").read()).decode("ascii")
            return {"path": path, "image": "data:image/png;base64," + data}
        try:
            res = work()
            return _ok("Screenshot saved.", **res)
        except Exception as exc:  # noqa: BLE001
            return _fail("Screenshot: %s" % exc)

    # ------------------------------------------------------------ pc video
    def pcvideo_info(self) -> dict:
        return self._pc.info()

    def pcvideo_start(self, codec: str = "h264", bitrate: int = 30000000,
                      cursor: bool = True, auto_display: bool = True) -> dict:
        return self._pc.start(codec=codec, bitrate=bitrate, cursor=cursor,
                              auto_display=auto_display)

    def pcvideo_stop(self) -> dict:
        return self._pc.stop()

    def pcvideo_set(self, codec=None, bitrate=None, cursor=None,
                    auto_display=None) -> dict:
        return self._pc.set_settings(codec=codec, bitrate=bitrate,
                                     cursor=cursor, auto_display=auto_display)

    def pcvideo_display(self, switch_now: bool = False,
                        restore: bool = False) -> dict:
        return self._pc.display_control(switch_now=switch_now,
                                        restore=restore)

    # ------------------------------------------------------------ goggles out
    def _gs(self) -> GogglesStream:
        if self._gstream is None:
            self._gstream = GogglesStream(n3ctl)
        return self._gstream

    def gstream_info(self) -> dict:
        return self._gs().info()

    def gstream_start(self) -> dict:
        result = self._gs().start()
        self._note("gstream: %s" % result.get("message", ""))
        return result

    def gstream_stop(self) -> dict:
        return self._gs().stop()

    def gstream_record(self, on: bool = True) -> dict:
        return self._gs().set_record(bool(on))

    def gstream_set_bitrate(self, mbps: int = 40) -> dict:
        return self._gs().set_bitrate(mbps)

    def gstream_set_mode(self, mode: str = "omx") -> dict:
        return self._gs().set_mode(mode)

    # -------------------------------------------------------------- sparrow2
    S2_DIR = "/data/local/tmp/s2cap"
    S2_SH = "/data/local/tmp/s2cap.sh"
    S2_PULL_DIR = os.path.join(APP_DIR, "state", "s2capture")
    # Link start/stop (wlm 006E0001 / 006E0000) is deliberately not wired yet:
    # the DUML frame for those opcodes has to be confirmed on the bench before
    # anything is sent to the radio.  Capture below never touches the link.
    S2_LIVEVIEW_ENABLED = False

    def _s2_run(self, args: str, timeout: float = 60.0) -> str:
        """Run the on-device helper through the root shell (or ADB)."""
        cmd = "sh %s %s" % (self.S2_SH, args)
        if n3ctl.is_root():
            return n3ctl.run_root(cmd, timeout=timeout, retries=1)
        return n3ctl.adb_shell(cmd, timeout=timeout)

    def _s2_ready(self) -> str:
        """Returns an error message when capture cannot run, else ''."""
        if not n3ctl.is_root() and not n3ctl.adb_devices():
            return "Connect the goggles and start the root shell (or enable ADB)."
        probe = ("ls -l %s 2>/dev/null; ls -l /system/bin/test_wl_vdec "
                 "/data/local/tmp/test_wl_vdec 2>/dev/null" % self.S2_SH)
        text = (n3ctl.run_root(probe, timeout=8, retries=1)
                if n3ctl.is_root() else n3ctl.adb_shell(probe, timeout=8))
        if self.S2_SH not in text:
            return ("The S2 capture helper is not installed. Install the "
                    "\"S2 video capture\" mod on the Mods & UI page first.")
        if "test_wl_vdec" not in text:
            return "This build has no test_wl_vdec, so the vendor decoder path is unavailable."
        return ""

    def s2_probe(self) -> dict:
        """Read-only inventory: decoder, record tools, USB ids, wlm config."""
        err = self._s2_ready()
        if err:
            return _fail(err)
        try:
            return _ok("S2 capture probe (read-only).",
                       text=_clip(self._s2_run("probe", timeout=40), 20000))
        except Exception as exc:  # noqa: BLE001
            return _fail("S2 probe: %s" % exc)

    def s2_capture(self, iface: str = "main", seconds: int = 8) -> dict:
        """Dump the encoded S2 stream for a few seconds.  Receive-only."""
        err = self._s2_ready()
        if err:
            return _fail(err)
        if iface not in ("main", "secondary", "none"):
            return _fail("Unknown stream: %s" % iface)
        secs = max(2, min(int(seconds or 8), 30))
        try:
            text = self._s2_run("start %s %d" % (iface, secs),
                                timeout=secs + 40)
            files = self._s2_files()
            if not files:
                log = text or ""
                if "FORTIFY" in log or "parse command failed" in log:
                    return _fail(
                        "Not supported on this build: the vendor encoded-capture "
                        "path needs a read-only system config (or a flash dump), "
                        "both outside the project safety rules. Use the E420Z "
                        "display mirror or Goggles Stream for decoded video.",
                        text=_clip(text, 12000))
                return _fail(
                    "The decoder produced no file. Check the run log above.",
                    text=_clip(text, 12000))
            return _ok("Captured %d file(s) at %s." % (len(files), self.S2_DIR),
                       text=_clip(text, 12000), files=files)
        except Exception as exc:  # noqa: BLE001
            return _fail("S2 capture: %s" % exc)

    def _s2_files(self):
        try:
            out = self._s2_run("list", timeout=15)
        except Exception:  # noqa: BLE001
            return []
        rows = []
        for line in (out or "").splitlines():
            parts = line.split()
            if len(parts) < 5 or not parts[0].startswith("-"):
                continue
            name = parts[-1]
            if name in ("run.log", ".", "..") or name.endswith("/"):
                continue
            try:
                size = int(parts[4])
            except ValueError:
                continue
            rows.append({"name": name, "size": size})
        rows.sort(key=lambda r: r["size"], reverse=True)
        return rows

    def s2_stop(self) -> dict:
        try:
            text = self._s2_run("stop", timeout=20) if n3ctl.is_root() \
                else "Start the root shell to stop the decoder."
            return _ok("S2 decoder stopped.", text=text)
        except Exception as exc:  # noqa: BLE001
            return _fail("S2 stop: %s" % exc)

    def s2_pull(self, name: str = "") -> dict:
        """Copy one capture to the PC, byte-exact."""
        err = self._s2_ready()
        if err:
            return _fail(err)
        files = self._s2_files()
        if not files:
            return _fail("Nothing to pull yet.")
        pick = next((f for f in files if f["name"] == name), files[0])
        remote = "%s/%s" % (self.S2_DIR, pick["name"])
        if pick["size"] > 256 * 1024 * 1024:
            return _fail("Refusing to pull %d MB; capture a shorter clip."
                         % (pick["size"] // (1024 * 1024)))
        local = os.path.join(self.S2_PULL_DIR, os.path.basename(pick["name"]))
        os.makedirs(self.S2_PULL_DIR, exist_ok=True)
        try:
            adb = n3ctl.find_adb()
            if adb and n3ctl.adb_devices(adb):
                import subprocess
                with open(local, "wb") as fh:
                    subprocess.run([adb, "exec-out", "cat", remote],
                                   stdout=fh, stderr=subprocess.PIPE,
                                   timeout=180, check=True)
            else:
                import base64
                b64 = n3ctl.run_root("base64 %s" % remote, timeout=120,
                                     retries=1)
                with open(local, "wb") as fh:
                    fh.write(base64.b64decode(b64))
            size = os.path.getsize(local)
            with open(local, "rb") as fh:
                head = fh.read(16).hex()
            return _ok("Pulled %s (%d bytes)." % (os.path.basename(local), size),
                       path=local, size=size, head=head)
        except Exception as exc:  # noqa: BLE001
            return _fail("S2 pull: %s" % exc)

    def s2_liveview(self, action: str = "status") -> dict:
        """wlm 006E0001 / 006E0000 link start/stop (not wired yet)."""
        if not self.S2_LIVEVIEW_ENABLED:
            return _fail("Link start/stop is not enabled in this build. Capture "
                         "works without it; the 006E0001/0000 frame still needs "
                         "a bench run with the aircraft off.")
        return _fail("Not implemented.")

    def sparrow_tools(self) -> dict:
        cmd = ("ls -l /system/bin/sdr_shell "
               "/system/bin/test_sparrow2_link.sh "
               "/system/bin/test_sparrow2_tsync.sh "
               "/system/bin/test_sparrow2_hw_ver.sh "
               "/system/bin/test_reset_s2_link.sh "
               "/system/bin/test_sdrlog_e3t_uart5_link.sh "
               "/system/bin/test_rf.sh 2>/dev/null")
        try:
            text = (n3ctl.run_root(cmd, timeout=12, retries=1)
                    if n3ctl.is_root() else
                    n3ctl.adb_shell(cmd, timeout=12))
            return _ok("S2 tool inventory.", text=text)
        except Exception as exc:  # noqa: BLE001
            return _fail("S2 tools: %s" % exc)

    def sparrow_console(self) -> dict:
        # Read-only vendor console help.  This is the only S2 command the web
        # UI runs; it does not start/stop or route video.
        cmd = ("timeout 12 /system/bin/sdr_shell help 2>&1; "
               "echo '---'; dji_mb_ctrl -S test -R diag -m 2304 -o 3000000 "
               "-g 14 -t 0 -s 9 -c 0x55 0064001868656c700d 2>&1 | tail -6")
        try:
            text = (n3ctl.run_root(cmd, timeout=25, retries=1)
                    if n3ctl.is_root() else
                    n3ctl.adb_shell(cmd, timeout=25))
            return _ok("S2 read-only console help.", text=text)
        except Exception as exc:  # noqa: BLE001
            return _fail("S2 console: %s" % exc)

    def sparrow_report(self) -> dict:
        try:
            st = self.status()
            return _ok("Read-only Sparrow2 summary.",
                       data={
                           "status": st,
                           "docs": ["docs/SPARROW2.md",
                                    "docs/SPARROW2-EVIDENCE.md"],
                           "note": "S2 has no AP-side IQ/ADC channel; "
                                   "capture is via the vendor USB vdec only.",
                       })
        except Exception as exc:  # noqa: BLE001
            return _fail("S2 report: %s" % exc)

    # ------------------------------------------------------------- prefs/exit
    def prefs(self) -> dict:
        try:
            with open(PREFS, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            data = {}
        data.setdefault("accent", "purple")
        data.setdefault("motion", True)
        data.setdefault("density", "comfortable")
        data.setdefault("live_scale", "640x360")
        return data

    def set_pref(self, key: str, value) -> dict:
        data = self.prefs()
        data[key] = value
        try:
            os.makedirs(os.path.dirname(PREFS), exist_ok=True)
            with open(PREFS, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            return _ok("Preference saved.")
        except Exception as exc:  # noqa: BLE001
            return _fail("Preference: %s" % exc)

    def quit(self) -> dict:
        try:
            if self._live:
                self._live.stop()
        except Exception:
            pass
        for w in webview.windows:
            try:
                w.destroy()
            except Exception:
                pass
        return _ok("Closing.")


_SELFTEST_JS = r"""
(function () {
  const text = (sel) => {
    const el = document.querySelector(sel);
    return el ? el.textContent.replace(/\s+/g, " ").trim() : null;
  };
  const active = document.querySelector(".page.is-active");
  return JSON.stringify({
    mode: document.body.dataset.mode || null,
    activePage: active ? active.id : null,
    navItems: document.querySelectorAll(".nav-item").length,
    usb: text("#stat-usb [data-field=value]"),
    root: text("#stat-root [data-field=value]"),
    adb: text("#stat-adb [data-field=value]"),
    usbCard: text("#stat-usb"),
    deviceCard: text(".device-summary, #devVersion"),
    scales: Array.from(document.querySelectorAll("#scaleGrid .scale-opt")).map((b) => b.dataset.scale),
    selectedScale: (document.getElementById("scaleSelect") || {}).value || null,
    themes: Array.from(document.querySelectorAll("#themeList .theme-opt")).map((b) => b.dataset.theme),
    hostApi: Boolean(window.pywebview && window.pywebview.api),
    errors: window.__n3errors || [],
  });
})()
"""


_SELFTEST_SETTINGS_JS = r"""
(function () {
  go("settings");
  openPalette();
  const items = document.querySelectorAll("#paletteList .palette-item");
  return JSON.stringify({
    page: (document.querySelector(".page.is-active") || {}).id || null,
    scaleOptions: document.getElementById("scaleSelect").options.length,
    themeOptions: document.querySelectorAll("#themeList .theme-opt").length,
    accentSelected: (document.querySelector('#accentGroup [aria-checked="true"]') || {}).dataset?.accent || null,
    paletteOpen: !document.getElementById("paletteOverlay").hidden,
    paletteItems: items.length,
    paletteFirst: items.length ? items[0].textContent.replace(/\s+/g, " ").trim() : null,
    errors: window.__n3errors || [],
  });
})()
"""


def _selftest(window) -> None:
    """Open the UI, let it boot, dump what it actually rendered, then close."""
    time.sleep(11)
    try:
        print("SELFTEST " + str(window.evaluate_js(_SELFTEST_JS)), flush=True)
        window.evaluate_js("go('settings')")
        time.sleep(2.5)
        print("SELFTEST2 " + str(window.evaluate_js(_SELFTEST_SETTINGS_JS)), flush=True)
    except Exception as exc:  # noqa: BLE001
        print("SELFTEST FAILED: %s" % exc, flush=True)
    finally:
        try:
            window.destroy()
        except Exception:
            pass


def main() -> int:
    api = Api()
    index = os.path.join(APP_DIR, "web", "index.html")
    if not os.path.exists(index):
        print("missing UI:", index)
        return 1
    selftest = "--selftest" in sys.argv
    # N3_LANG=zh 时套一层中文文案（app/web/zh.js），英文原版行为不变。
    zh = os.environ.get("N3_LANG", "").strip().lower().startswith("zh")
    window = webview.create_window(
        "N3 ROOT — DJI 眼镜 N3" if zh else "N3 ROOT — DJI Goggles N3",
        url=index,
        js_api=api,
        width=1360,
        height=880,
        min_size=(1120, 720),
        background_color="#0B0710",
        text_select=True,
    )
    try:
        if zh:
            def _apply_zh() -> None:
                try:
                    window.evaluate_js(
                        "document.documentElement.dataset.lang='zh';"
                        "if(window.n3zh){window.n3zh.apply();}")
                except Exception:  # noqa: BLE001
                    pass
            threading.Timer(1.5, _apply_zh).start()
        webview.start(_selftest if selftest else None, window,
                      http_server=True, debug="--debug" in sys.argv,
                      private_mode=not selftest)
    finally:
        try:
            if api._gstream is not None:
                api._gstream.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            n3ctl.restore_network()
        except Exception:  # noqa: BLE001
            pass
        try:
            # PC -> 眼镜 may have switched the desktop to 1080p; never leave it there.
            import display_mode as _dm
            if _dm.saved():
                _dm.restore()
        except Exception:  # noqa: BLE001
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
