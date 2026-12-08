#!/usr/bin/env python3
"""n3adb.py - deploy + arm the on-device USB->adb composition switcher,
then confirm `adb devices` sees the goggles.

Pushes app/tools/usb_adb.sh to the root shell (TCP 192.168.60.2:4444,
spawned by n3duml.py) over a single connection, runs it detached, and
checks the result with the host's own `adb devices`.

The content write uses a quoted heredoc (`cat > file <<'DELIM' ... DELIM`)
rather than a raw `cat > file` + stdin-EOF: EOF on that fd is the same fd
`sh` itself reads its next command from (nc -e /system/bin/sh), so closing
it to end the write would kill the shell -- and the connection -- right
along with it. A heredoc ends on a literal delimiter line instead of true
EOF, so the shell (and the TCP connection) stays alive for the rest of the
sequence.

Sequence (mirrors a manual nc session, one step per numbered comment below):
  1. connect to the root shell:  nc 192.168.60.2 4444
  2. validate the shell is real: write `id`, expect a reply
  2a. `mkdir -p` the destination directory, so the write below can't fail
      on a missing /data/local/tmp (or a custom --remote elsewhere)
  3. write `cat > /data/local/tmp/usb_adb.sh <<'DELIM'`
  4. stream app/tools/usb_adb.sh into the connection, followed by the
     DELIM line -- ends the heredoc without ending the connection
  5. validate the write: `ls -l /data/local/tmp/usb_adb.sh`, same connection
  6. `chmod 755 /data/local/tmp/usb_adb.sh`
  7. `setsid sh /data/local/tmp/usb_adb.sh >/dev/null 2>&1 &` (detached)
  8. close the connection
  9. wait 7s for the USB gadget to reinitialize (switching composition
     tears down and re-enumerates the USB device, which the host needs
     a moment to notice and reconnect to), then run `adb devices` on the
     host to confirm it switched

Usage:
  python3 n3adb.py --arm            # default host 192.168.60.2
  python3 n3adb.py --arm --host 192.168.60.2
  python3 n3adb.py --arm --remote /data/local/tmp/usb_adb.sh --local ../app/tools/usb_adb.sh

--arm is required: this workflow switches the USB gadget composition on
the device (briefly dropping the RNDIS/adb link while it re-enumerates),
so running it has a visible side effect. Without --arm, nothing is sent
to the device at all -- the script just explains that and exits.

Prerequisite: the root shell must already be up -- run `n3duml.py spawn`
first. This script only writes to /data/local/tmp (never /system).
"""
from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import time

DEFAULT_HOST = "192.168.60.2"
ROOT_PORT = 4444          # n3duml.py root shell
REMOTE_SCRIPT = "/data/local/tmp/usb_adb.sh"


def _find_local_script() -> str:
    here = os.path.dirname(os.path.abspath(__file__))
    for cand in (os.path.join(here, os.pardir, "app", "tools", "usb_adb.sh"),
                 os.path.join(here, "usb_adb.sh")):
        if os.path.isfile(cand):
            return os.path.abspath(cand)
    raise SystemExit(
        "usb_adb.sh not found (expected ../app/tools/usb_adb.sh). "
        "Clone the full repo, not just linux/, or pass --local.")


def connect(host: str, port: int = ROOT_PORT, timeout: float = 5.0,
            retries: int = 4) -> socket.socket:
    """Connect to the root shell, retrying the CONNECT phase only.

    The device's nc listener serves one client at a time and takes ~1s to
    respawn after the previous client disconnects, so a connect attempt
    right after a disconnect can be transiently refused. We never retry a
    command itself (it may have side effects) -- only the connect.
    """
    backoff = 0.4
    last = None
    for attempt in range(retries + 1):
        try:
            s = socket.create_connection((host, port), timeout=timeout)
            s.settimeout(timeout)
            return s
        except OSError as exc:
            last = exc
            if attempt < retries:
                time.sleep(backoff)
                backoff = min(backoff * 1.6, 1.6)
    raise SystemExit(
        "root shell not reachable at %s:%d -- run `n3duml.py spawn` first (%s)"
        % (host, port, last))


def run_cmd(sock: socket.socket, cmd: str, timeout: float = 8.0) -> str:
    """Write one line to the shell and read back its reply, delimited by an
    echoed marker so we know the command actually finished (same marker
    protocol as n3live.py's run_root)."""
    marker = "__N3ADB_%d__" % time.time_ns()
    sock.settimeout(timeout)
    sock.sendall((cmd + "\necho " + marker + "\n").encode())
    data = b""
    while True:
        try:
            chunk = sock.recv(8192)
        except socket.timeout:
            break
        if not chunk:
            break
        data += chunk
        if marker.encode() in data:
            break
    return data.decode("utf-8", "replace").replace(marker, "").strip()


def expect_reply(sock: socket.socket, cmd: str, label: str,
                  timeout: float = 8.0) -> str:
    """run_cmd(), but fail loudly if the shell gave back nothing."""
    out = run_cmd(sock, cmd, timeout=timeout)
    if not out:
        raise SystemExit("[-] %s: no reply to `%s` -- shell may be dead"
                         % (label, cmd))
    print("[+] %s:\n%s" % (label, out))
    return out


def push_script(sock: socket.socket, local_path: str, remote_path: str,
                timeout: float = 8.0) -> None:
    """Steps 3+4: `cat > remote_path <<'DELIM'`, stream the file in, DELIM.

    A quoted heredoc ends on a literal delimiter LINE, not on stdin EOF, so
    -- unlike `cat > file` + closing/shutting down our write side -- the
    remote shell keeps reading commands off the same connection afterward.
    The delimiter is quoted (<<'DELIM') so the shell does not expand
    $vars/`backticks` in the script content, and is regenerated if it
    happens to collide with a line already in the file.
    """
    with open(local_path, "rb") as f:
        data = f.read()
    text = data.decode("utf-8")
    delim = "N3ADB_EOF_%d" % time.time_ns()
    while delim in text:
        delim += "_"
    marker = "__N3ADB_%d__" % time.time_ns()

    print("[*] writing %s -> %s" % (os.path.basename(local_path), remote_path))
    payload = "cat > %s <<'%s'\n" % (remote_path, delim)
    payload += text
    if not text.endswith("\n"):
        payload += "\n"
    payload += "%s\necho %s\n" % (delim, marker)

    sock.settimeout(timeout)
    sock.sendall(payload.encode())
    out = b""
    while True:
        try:
            chunk = sock.recv(8192)
        except socket.timeout:
            break
        if not chunk:
            break
        out += chunk
        if marker.encode() in out:
            break
    out = out.decode("utf-8", "replace").replace(marker, "").strip()
    if out:
        # cat writes no stdout on success; anything here is an error
        # (e.g. "Permission denied", "No such file or directory").
        raise SystemExit("[-] write failed: %s" % out)


def main() -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--host", default=DEFAULT_HOST, help="goggles IP (default %(default)s)")
    p.add_argument("--remote", default=REMOTE_SCRIPT,
                  help="on-device destination path (default %(default)s)")
    p.add_argument("--local", default=None,
                  help="local usb_adb.sh path (default: ../app/tools/usb_adb.sh)")
    p.add_argument("--arm", action="store_true",
                  help="required: actually run the workflow against the device")
    args = p.parse_args()

    if not args.arm:
        print("[*] not armed -- nothing was sent to the device.\n"
              "    This switches the USB gadget composition on the goggles "
              "(briefly dropping the\n"
              "    RNDIS/root-shell link while it re-enumerates). Re-run with "
              "--arm to do it:\n"
              "      python3 n3adb.py --arm")
        return 0

    local_path = args.local or _find_local_script()
    if not os.path.isfile(local_path):
        raise SystemExit("local script not found: %s" % local_path)

    # 1+2. connect, validate with `id`.
    print("[*] connecting to %s:%d ..." % (args.host, ROOT_PORT))
    s = connect(args.host)
    expect_reply(s, "id", "shell check (id)")

    # 2a. make sure the destination directory exists before writing to it.
    remote_dir = os.path.dirname(args.remote) or "/"
    run_cmd(s, "mkdir -p %s" % remote_dir)

    # 3+4. `cat > remote <<'DELIM'`, stream content in, DELIM -- heredoc,
    #      so this connection stays alive for the rest of the sequence.
    push_script(s, local_path, args.remote)

    # 5. validate the write landed (same connection).
    expect_reply(s, "ls -l %s" % args.remote, "write check (ls -l)")

    # 6. make it executable.
    run_cmd(s, "chmod 755 %s" % args.remote)

    # 7. launch detached (output discarded; usb_adb.sh logs to
    #    /data/local/tmp/usb_adb.log on its own).
    run_cmd(s, "setsid sh %s >/dev/null 2>&1 &" % args.remote)
    print("[+] launched %s (detached)" % args.remote)

    # 8. done with the root shell.
    s.close()

    # 9. give the USB gadget time to tear down/re-enumerate before asking
    #    the host for it, then confirm it switched to the adb composition.
    print("[*] waiting 7s for the USB gadget to reinitialize ...")
    time.sleep(7)
    print("[*] adb devices")
    try:
        out = subprocess.run(["adb", "devices"], capture_output=True,
                             text=True, timeout=15)
        sys.stdout.write(out.stdout)
        if out.stderr:
            sys.stderr.write(out.stderr)
    except FileNotFoundError:
        raise SystemExit(
            "[-] `adb` not found on PATH -- install android-tools/platform-tools")
    except subprocess.TimeoutExpired:
        raise SystemExit("[-] `adb devices` timed out")

    return 0


if __name__ == "__main__":
    sys.exit(main())
