#!/usr/bin/env python3
"""Linux receiver launcher for the PC -> goggles video tunnel.

Ports the device-side half of the Windows app's "PC video" flow
(app/n3live.py + n3ctl.py) to plain Linux. Everything runs as shell
commands over the root shell spawned by n3duml.py (TCP 192.168.60.2:4444)
— no USB access, no Windows, stdlib only.

What `start` does (same sequence the Windows app runs):
  1. checks the root shell is up
  2. installs the mod loader /vendor/n3mods.so if missing (from assets)
  3. pushes n3h264live.so + hook_overlay.so to /vendor (remounted rw,
     then back to ro; sha256-verified)
  4. writes /data/local/tmp/n3mods.list with the two mods
  5. restarts the UI with LD_PRELOAD=<loader> so the live mod arms the
     vc8000d -> extra_blending hardware tunnel
  6. touches the h264live trigger files (arms the sink)

Then stream from the PC with n3send.py (listens on the goggles, port 5572).

Usage:
  python3 n3live.py start     # deploy receiver + arm the tunnel
  python3 n3live.py status    # what is installed / running on the device
  python3 n3live.py stop      # tear down, restore the stock UI

Safety: writes only to /vendor (the same partition the mods flow uses) and
/data/local/tmp. Never touches /system. Root is session-only: after a
goggles power cycle, re-run n3duml.py spawn before using this script.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shlex
import socket
import sys
import time

DEFAULT_HOST = "192.168.60.2"
ROOT_PORT = 4444          # n3duml.py root shell
RCV_PORT = 9010           # temporary nc receiver used for file pushes

# Device paths — identical to app/n3ctl.py
MODS_LOADER = "/vendor/n3mods.so"
LIVE_SO = "/vendor/n3h264live.so"
HOOK_SO = "/vendor/hook_overlay.so"
MODS_LIST = "/data/local/tmp/n3mods.list"
UI_BIN = "/vendor/dji_glasses_patched"
UI_LIB = "/vendor/libew_gls.so"
STOCK_UI_BIN = "/system/bin/dji_glasses"
BG_HOOK = "/vendor/n3bg.so"
BG_IMAGE = "/vendor/background.jpg"
BG_IMAGE_IDLE = "/vendor/background_idle.jpg"
TINT_HOOK = "/vendor/n3_texttint.so"
EWTRACE_HOOK = "/vendor/n3_ewtrace.so"
BITMAP_HOOK = "/vendor/n3_bitmap.so"
UI_LOG = "/data/local/tmp/dji_glasses.log"

TRIGGERS = ("/data/local/tmp/h264live_sink",
            "/data/local/tmp/h264live_fork",
            "/data/local/tmp/h264live_hw",
            "/data/local/tmp/h264live_tunnel",
            "/data/local/tmp/h264live_uv",
            "/data/local/tmp/h264live_hevc",
            "/data/local/tmp/h264live_on")

STOP_UI = ("setprop ctl.stop dji_glasses; sleep 1; "
           "for p in $(ps -A | grep dji_glasses | tr -s ' ' | cut -d' ' -f2); "
           "do kill -9 $p 2>/dev/null; done; sleep 1")


class Live:
    def __init__(self, host: str):
        self.host = host
        self.assets = self._find_assets()

    # ------------------------------------------------------------ plumbing
    @staticmethod
    def _find_assets() -> str:
        here = os.path.dirname(os.path.abspath(__file__))
        for cand in (os.path.join(here, "assets"),
                     os.path.join(here, os.pardir, "app", "assets")):
            if os.path.isfile(os.path.join(cand, "n3h264live.so")):
                return os.path.abspath(cand)
        raise SystemExit(
            "assets not found: expected n3h264live.so in ./assets or "
            "../app/assets (clone the full repo, not just linux/).")

    def run_root(self, cmd: str, timeout: float = 8.0,
                 retries: int = 4) -> str:
        """Run one command through the root shell (marker protocol,
        same as app/n3ctl.py run_root).

        The root shell is a single-connection-at-a-time busybox nc
        listener that takes ~1s to respawn after each client
        disconnects, so a connect can be momentarily REFUSED while it
        cycles. We therefore retry only the CONNECT phase — never the
        command itself, which may have side effects — with a backoff
        that outlasts that respawn gap.
        """
        last = None
        backoff = 0.4
        for attempt in range(retries + 1):
            s = None
            try:
                s = socket.create_connection((self.host, ROOT_PORT),
                                             timeout=3.0)
            except OSError as exc:
                last = exc
                if attempt < retries:
                    time.sleep(backoff)
                    backoff = min(backoff * 1.6, 1.6)
                continue
            try:
                s.settimeout(timeout)
                marker = "__N3_%d__" % time.time_ns()
                s.sendall((cmd + "\necho " + marker + "\n").encode())
                data = b""
                while True:
                    try:
                        chunk = s.recv(8192)
                    except socket.timeout:
                        break
                    if not chunk:
                        break
                    data += chunk
                    if marker.encode() in data:
                        break
                return data.decode("utf-8", "replace") \
                            .replace(marker, "").strip()
            finally:
                s.close()
        raise SystemExit(
            "root shell not reachable at %s:%d — run `n3duml.py spawn` "
            "first (%s)" % (self.host, ROOT_PORT, last))

    def push_file(self, local: str, remote: str) -> None:
        """Push a file over the RNDIS link through a temporary nc receiver
        (same mechanism as app/n3ctl.py push_file), sha256-verified."""
        size = os.path.getsize(local)
        print("  push %s (%d bytes) -> %s" % (os.path.basename(local),
                                              size, remote))
        self.run_root(
            "(setsid /system/xbin/busybox nc -l -p %d > %s 2>/dev/null "
            "</dev/null &); echo started" % (RCV_PORT, remote),
            timeout=5)
        time.sleep(0.6)
        h = hashlib.sha256()
        # The temporary receiver binds a moment after the run_root above
        # returns; retry the connect so a slow bind isn't fatal.
        s = None
        for _ in range(6):
            try:
                s = socket.create_connection((self.host, RCV_PORT),
                                             timeout=8)
                break
            except OSError:
                time.sleep(0.4)
        if s is None:
            raise SystemExit(
                "file receiver on port %d did not come up on the device"
                % RCV_PORT)
        s.settimeout(60)
        try:
            with open(local, "rb") as f:
                while True:
                    chunk = f.read(1 << 20)
                    if not chunk:
                        break
                    s.sendall(chunk)
                    h.update(chunk)
            try:
                s.shutdown(socket.SHUT_WR)
            except OSError:
                pass
        finally:
            s.close()
        time.sleep(0.3)
        got = self.run_root("sha256sum %s" % remote,
                            timeout=8).split()
        got = got[0] if got else ""
        if got != h.hexdigest():
            raise SystemExit("SHA-256 mismatch on %s (%s != %s)"
                             % (remote, got, h.hexdigest()))
        print("  ok (sha256 %s...)" % h.hexdigest()[:12])

    def dev_exists(self, path: str) -> bool:
        try:
            return self.run_root(
                "test -e %s && echo 1 || echo 0" % shlex.quote(path),
                timeout=6).endswith("1")
        except SystemExit:
            return False

    def _arm_triggers(self) -> None:
        """Touch the h264live trigger files to arm the video sink."""
        self.run_root("rm -f %s %s" % (" ".join(TRIGGERS),
                                       "/data/local/tmp/h264live.stat"),
                      timeout=6)
        self.run_root("echo 0 > /data/local/tmp/h264live_uv; touch %s %s"
                      % (" ".join(TRIGGERS[:4]), TRIGGERS[6]), timeout=6)

    def _wait_for_receiver(self, polls: int = 5,
                           interval: float = 1.5) -> bool:
        """Poll the device until something listens on the receiver port
        (5572). The mod can need a moment to initialise after the
        triggers are touched; on some boots the first arm is missed
        entirely, which is why `start` often has to be run twice."""
        for _ in range(polls):
            try:
                out = self.run_root(
                    "netstat -tln 2>/dev/null | grep -q ':5572 ' "
                    "&& echo UP || echo DOWN", timeout=6)
            except SystemExit:
                out = "DOWN"
            if "UP" in out:
                return True
            time.sleep(interval)
        return False

    # ------------------------------------------------------------ commands
    def start(self) -> int:
        print("[*] root shell: %s:%d" % (self.host, ROOT_PORT))
        self.run_root("echo alive", timeout=5)

        # 1. mod loader (prerequisite for every mod, incl. the live one)
        if not self.dev_exists(MODS_LOADER):
            print("[*] mod loader missing — installing %s" % MODS_LOADER)
            self.run_root("mount -o remount,rw /vendor", timeout=20)
            self.push_file(os.path.join(self.assets, "mods", "n3mods.so"),
                           MODS_LOADER)
            self.run_root("chmod 755 %s" % MODS_LOADER, timeout=10)
        else:
            print("[*] mod loader present")

        # 2. receiver mods
        print("[*] remount /vendor rw, push receiver mods")
        self.run_root("mount -o remount,rw /vendor", timeout=20)
        self.push_file(os.path.join(self.assets, "n3h264live.so"), LIVE_SO)
        self.push_file(os.path.join(self.assets, "hook_overlay.so"), HOOK_SO)
        self.run_root("chmod 755 %s %s" % (LIVE_SO, HOOK_SO), timeout=10)
        self.run_root("sync; mount -o remount,ro /vendor", timeout=20)

        # 3. mod list (order matters: hook first, then the live mod)
        self.run_root("printf '%%s\\n' %s %s > %s"
                      % (HOOK_SO, LIVE_SO, MODS_LIST), timeout=6)

        # 4. restart the UI with the loader preloaded
        have_theme = self.dev_exists(UI_LIB) and self.dev_exists(UI_BIN)
        preloads = []
        for p in (BITMAP_HOOK, TINT_HOOK, EWTRACE_HOOK):
            if self.dev_exists(p):
                preloads.append(p)
        preloads.append(MODS_LOADER)
        if (self.dev_exists(BG_HOOK) and self.dev_exists(BG_IMAGE)
                and self.dev_exists(BG_IMAGE_IDLE)):
            preloads.append(BG_HOOK)
        env = "LD_LIBRARY_PATH=/vendor " if have_theme else ""
        env += "LD_PRELOAD=%s " % ":".join(preloads)
        binary = UI_BIN if have_theme else STOCK_UI_BIN
        print("[*] starting %s UI with %s"
              % ("patched" if have_theme else "stock",
                 ", ".join(os.path.basename(p) for p in preloads)))
        cmd = ("%s; %ssetsid %s -g -f >%s 2>&1 </dev/null & sleep 6; "
               "p=$(ps -A | grep dji_glasses_pat | head -1 | tr -s ' ' | "
               "cut -d' ' -f2); "
               "[ -z \"$p\" ] && p=$(ps -A | grep -E ' dji_glasses$' | "
               "head -1 | tr -s ' ' | cut -d' ' -f2); "
               "echo N3PID=$p; "
               "[ -n \"$p\" ] && grep -a -e libew_gls -e n3mods /proc/$p/maps; "
               "tail -6 %s; "
               "if [ -z \"$p\" ]; then setprop ctl.start dji_glasses; "
               "echo FALLBACK_STOCK; fi"
               % (STOP_UI, env, binary, UI_LOG, UI_LOG))
        out = self.run_root(cmd, timeout=35)
        print(out)
        if "FALLBACK_STOCK" in out or "N3PID=" not in out:
            print("[!] the UI did not come up; stock UI was restarted via "
                  "init. Dumping diagnostics:")
            try:
                diag = self.run_root(
                    "echo '-- log --'; tail -30 %s 2>&1; "
                    "echo '-- ps --'; ps -A | grep -i dji_glasses; "
                    "echo '-- files --'; ls -la %s %s %s %s 2>&1; "
                    "echo '-- init rc --'; cat /system/etc/init/dji_glasses.rc "
                    "2>&1; "
                    "echo '-- ui lib --'; find /system /vendor /odm /product "
                    "-iname '*ew_gls*' 2>/dev/null; "
                    "echo '-- setsid --'; ls -la /system/bin/setsid 2>&1; "
                    "echo '-- ctx --'; id -Z 2>&1"
                    % (UI_LOG, STOCK_UI_BIN, UI_BIN, UI_LIB, MODS_LOADER),
                    timeout=15)
                print(diag)
            except SystemExit as exc:
                print("    (diagnostics unreachable: %s)" % exc)
            return 1

        # 5. arm the tunnel triggers (same as app/n3live.py _arm)
        self._arm_triggers()

        # 6. verify the receiver actually came up. The mod can miss the
        #    first trigger pass (the old "start twice" bug), so re-arm
        #    once and re-check before declaring success.
        if not self._wait_for_receiver():
            print("[*] receiver not listening yet — re-arming...")
            self._arm_triggers()
            if not self._wait_for_receiver():
                print("[-] receiver still not listening after re-arm.")
                print("    Try `python3 n3live.py start` once more, or "
                      "`n3live.py status` for diagnostics.")
                return 1

        print("[+] receiver armed — the goggles now listen on port 5572.")
        print("    Stream from the PC:  python3 n3send.py")
        print("    Teardown:            python3 n3live.py stop")
        return 0

    def stop(self) -> int:
        print("[*] stopping live receiver, restoring stock UI")
        self.run_root(
            "for p in $(pidof n3hlive); do kill -9 $p; done; "
            "for p in $(pidof dji_glasses_patched); do kill -9 $p; done; "
            "rm -f %s /data/local/tmp/h264live.stat; "
            "%s; setprop ctl.start dji_glasses; sleep 3; "
            "echo N3PID=$(ps -A | grep -E ' dji_glasses$' | head -1 | "
            "tr -s ' ' | cut -d' ' -f2)"
            % (" ".join(TRIGGERS), STOP_UI), timeout=25)
        print("[+] stopped. Stock UI restored. (Mods stay installed in "
              "/vendor — they only load when the UI is started with them.)")
        return 0

    def status(self) -> int:
        out = self.run_root(
            "echo LOADER=$(test -f %s && echo 1 || echo 0); "
            "echo LIVE=$(test -f %s && echo 1 || echo 0); "
            "echo HOOK=$(test -f %s && echo 1 || echo 0); "
            "echo THEME=$(test -f %s && echo 1 || echo 0); "
            "echo LIST=$(test -f %s && echo 1 || echo 0); "
            "echo ARMED=$(test -f %s && echo 1 || echo 0); "
            "echo PPID=$(ps -A | grep dji_glasses_pat | head -1 | "
            "tr -s ' ' | cut -d' ' -f2); "
            "echo SPID=$(ps -A | grep -E ' dji_glasses$' | head -1 | "
            "tr -s ' ' | cut -d' ' -f2)"
            % (MODS_LOADER, LIVE_SO, HOOK_SO, UI_LIB, MODS_LIST,
               TRIGGERS[6]), timeout=12)
        print(out)
        return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Deploy + arm the PC->goggles video receiver (Linux).")
    ap.add_argument("action", choices=("start", "stop", "status"),
                    help="start: deploy receiver + arm tunnel; "
                         "stop: tear down + restore stock UI; "
                         "status: show what is installed/running")
    ap.add_argument("--host", default=DEFAULT_HOST,
                    help="goggles RNDIS address (default %(default)s)")
    args = ap.parse_args()
    live = Live(args.host)
    return {"start": live.start, "stop": live.stop,
            "status": live.status}[args.action]()


if __name__ == "__main__":
    sys.exit(main())