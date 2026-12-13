"""n3ctl.py - PC-side control for DJI Goggles N3 root shell + ADB.

Everything here is reversible:
  * root shell = the stock dji_blackbox log-export RCE (listener on :4444)
  * ADB       = stock `rndis,mass_storage,bulk,acm,adb` USB composition
  * restore   = stock `rndis,mass_storage,bulk,acm`

No /system or /vendor writes.
"""
from __future__ import annotations

import contextlib
import hashlib
import os
import shlex
import shutil
import socket
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

APP_DIR = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(APP_DIR, "tools")
sys.path.insert(0, TOOLS)

import spawn_shell          # noqa: E402
import libusb0_dji as L     # noqa: E402

_EXPLICIT_HOST = os.environ.get("N3_HOST")
HOST = _EXPLICIT_HOST or "192.168.60.2"
PORT = 4444
RCV_PORT = 9010
VID = 0x2CA3

# Kills the temporary :4444 listener and its respawn subshell without needing# a second root-shell connection. Runs through the same dji_blackbox RCE.
STOP_RCE = (
    r"""foo;for i in 1 2 3;do """
    r"""p=$(netstat -tlnp|grep ':4444 '|head -1|sed 's/.* \([0-9]*\)\/.*/\1/');"""
    r"""[ -z "$p" ]&&break;pp=$(cut -d' ' -f4 /proc/$p/stat);"""
    r"""kill -9 $p $pp;sleep 1;done"""
)

ADB_CANDIDATES = [
    r"C:\platform-tools\adb.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Android\Sdk\platform-tools\adb.exe"),
    os.path.expandvars(r"%USERPROFILE%\Downloads\platform-tools-latest-windows\platform-tools\adb.exe"),
]

UI_BIN = "/vendor/dji_glasses_patched"
UI_LIB = "/vendor/libew_gls.so"
MODS_LOADER = "/vendor/n3mods.so"
MODS_LIST = "/data/local/tmp/n3mods.list"
BG_HOOK = "/vendor/n3bg.so"
TINT_HOOK = "/vendor/n3_texttint.so"
EWTRACE_HOOK = "/vendor/n3_ewtrace.so"
BITMAP_HOOK = "/vendor/n3_bitmap.so"
BG_IMAGE = "/vendor/background.jpg"
BG_IMAGE_IDLE = "/vendor/background_idle.jpg"

STOP_UI = (
    "setprop ctl.stop dji_glasses; sleep 1; "
    "for p in $(ps -A | grep dji_glasses | tr -s ' ' | cut -d' ' -f2); "
    "do kill -9 $p 2>/dev/null; done; sleep 1"
)


def _noop(_msg):
    pass


# ---------------------------------------------------------------- root shell

# The goggles' RNDIS address is not guaranteed to be 192.168.60.2 (a different
# firmware or a Windows ICS adapter can move the subnet). Discover it from the
# PC's own RNDIS/USB IPv4 subnet instead of relying on one hardcoded address.
_LOCAL_IPS = None
_LOCAL_AT = 0.0
_SCAN_LOCK = threading.Lock()
_SCAN_AT = 0.0
_SCANNING = False
_DJ_ADAPTER = None
_DJ_AT = 0.0
_ADDED_IP = None

# Firmware status shown on Connection and in the startup check. 0900 is the
# only build tested by this project; 1300 has one reported success with
# Administrator + DJI Assistant 2 closed, but is not reproduced here.
FIRMWARE_SUPPORT = {
    "0900": ("supported", "Tested by this project."),
    "1300": ("experimental", "One reported success after Administrator + "
                             "closing DJI Assistant 2; reproduction pending."),
}
_FW_CACHE = (0.0, None)
_ASSIST_CACHE = (0.0, [])


def _ps(cmd: str, timeout: float = 8.0):
    try:
        r = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", cmd],
            capture_output=True, text=True, errors="replace", timeout=timeout)
        return (r.stdout or "").strip(), (r.stderr or "").strip()
    except Exception as exc:  # noqa: BLE001
        return "", str(exc)


def goggles_adapter():
    """(name, description) of the network adapter on the DJI USB device."""
    global _DJ_ADAPTER, _DJ_AT
    now = time.time()
    if _DJ_ADAPTER is not None and now - _DJ_AT < 15:
        return _DJ_ADAPTER
    cmd = (
        "Get-NetAdapter -IncludeHidden -ErrorAction SilentlyContinue | "
        "Where-Object { $_.PnpDeviceID -like 'USB\\VID_2CA3*' } | "
        "ForEach-Object { $_.Name + '|' + $_.InterfaceDescription }"
    )
    out, _err = _ps(cmd, 12)
    found = None
    for line in out.splitlines():
        name, _sep, desc = line.partition("|")
        if name.strip():
            found = (name.strip(), desc.strip())
            break
    _DJ_ADAPTER = found
    _DJ_AT = now
    return found


def _adapter_ipv4(name: str):
    safe = name.replace("'", "''")
    out, _err = _ps(
        "Get-NetIPAddress -InterfaceAlias '%s' -AddressFamily IPv4 "
        "-ErrorAction SilentlyContinue | ForEach-Object { $_.IPAddress }" % safe, 8)
    return [x.strip() for x in out.splitlines() if x.strip().count(".") == 3]


def _add_adapter_ip(name: str, ip: str) -> bool:
    safe = name.replace("'", "''")
    _out, err = _ps(
        "New-NetIPAddress -InterfaceAlias '%s' -IPAddress %s -PrefixLength 24 "
        "-ErrorAction Stop | Out-Null" % (safe, ip), 10)
    return not err


def _del_adapter_ip(name: str, ip: str) -> None:
    safe = name.replace("'", "''")
    _ps("Remove-NetIPAddress -InterfaceAlias '%s' -IPAddress %s -Confirm:$false "
        "-ErrorAction SilentlyContinue" % (safe, ip), 8)


def _reset_local_cache() -> None:
    global _LOCAL_IPS, _LOCAL_AT
    _LOCAL_IPS = None
    _LOCAL_AT = 0.0


def ensure_goggles_link(log=_noop) -> bool:
    """Make sure the DJI RNDIS adapter has an IPv4 address (renew DHCP once)."""
    ad = goggles_adapter()
    if not ad:
        return False
    name, _desc = ad
    ips = _adapter_ipv4(name)
    if any(not ip.startswith("169.254.") for ip in ips):
        return True
    log("Goggles RNDIS adapter '%s' has no DHCP lease (%s); renewing..."
        % (name, ", ".join(ips) or "no IPv4"))
    _ps('ipconfig /renew "%s"' % name, 20)
    ips = _adapter_ipv4(name)
    if any(not ip.startswith("169.254.") for ip in ips):
        log("RNDIS lease: %s" % ", ".join(ips))
        return True
    log("Still no DHCP lease; will try static RNDIS subnets after the payload.")
    return False


def try_static_link(log=_noop) -> bool:
    """Add a temporary IP on the DJI adapter and sweep known RNDIS subnets."""
    global _ADDED_IP
    if _EXPLICIT_HOST:
        return False
    ad = goggles_adapter()
    if not ad:
        return False
    name, _desc = ad
    for base in ("192.168.60", "192.168.42", "192.168.137"):
        ip = base + ".1"
        if ip in _adapter_ipv4(name):
            continue
        log("Trying %s/24 on '%s'..." % (base, name))
        if not _add_adapter_ip(name, ip):
            log("Could not set %s. Run N3 ROOT as administrator, or set the "
                "RNDIS adapter manually." % ip)
            return False
        _ADDED_IP = (name, ip)
        _reset_local_cache()
        if find_root(3.0, log, sweep=True):
            return True
        _del_adapter_ip(name, ip)
        _ADDED_IP = None
        _reset_local_cache()
    return False


def restore_network() -> None:
    """Remove any temporary address this session added to the DJI adapter."""
    global _ADDED_IP
    if _ADDED_IP:
        name, ip = _ADDED_IP
        _del_adapter_ip(name, ip)
        _ADDED_IP = None
        _reset_local_cache()


def _adapter_ipv4_info(name: str):
    """[(ip, prefix, origin)] for one adapter, IPv4 only."""
    safe = name.replace("'", "''")
    out, _err = _ps(
        "Get-NetIPAddress -InterfaceAlias '%s' -AddressFamily IPv4 "
        "-ErrorAction SilentlyContinue | ForEach-Object { "
        "$_.IPAddress + '|' + $_.PrefixLength + '|' + $_.PrefixOrigin }"
        % safe, 8)
    res = []
    for line in out.splitlines():
        parts = [p.strip() for p in line.strip().split("|")]
        if len(parts) < 2 or parts[0].count(".") != 3:
            continue
        try:
            prefix = int(parts[1])
        except ValueError:
            prefix = 24
        res.append((parts[0], prefix, parts[2] if len(parts) > 2 else ""))
    return res


def _adapter_neighbors(name: str):
    """[(ip, mac, state)] seen on one adapter, multicast filtered out."""
    safe = name.replace("'", "''")
    out, _err = _ps(
        "Get-NetNeighbor -InterfaceAlias '%s' -AddressFamily IPv4 "
        "-ErrorAction SilentlyContinue | Where-Object { "
        "$_.State -ne 'Unreachable' -and $_.State -ne 'Permanent' -and "
        "$_.State -ne 'Incomplete' -and "
        "$_.IPAddress -notmatch '^(224|239|255|169\\.254)\\.' -and "
        "$_.IPAddress -notmatch '\\.(0|255)$' -and "
        "$_.LinkLayerAddress -ne 'FF-FF-FF-FF-FF-FF' "
        "} | ForEach-Object { "
        "$_.IPAddress + '|' + $_.LinkLayerAddress + '|' + $_.State }"
        % safe, 8)
    res = []
    for line in out.splitlines():
        parts = [p.strip() for p in line.strip().split("|")]
        if parts and parts[0].count(".") == 3:
            res.append((parts[0],
                        parts[1] if len(parts) > 1 else "",
                        parts[2] if len(parts) > 2 else ""))
    return res


def _n3_usb_devices():
    """Present USB interfaces whose instance ID starts USB\\VID_2CA3."""
    out, _err = _ps(
        "Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue | "
        "Where-Object { $_.InstanceId -like 'USB\\VID_2CA3*' } | ForEach-Object { "
        "$_.Class + '|' + $_.FriendlyName + '|' + $_.InstanceId }", 10)
    devs = []
    for line in out.splitlines():
        cls, _sep, rest = line.strip().partition("|")
        name, _sep2, iid = rest.partition("|")
        if iid.count("\\") >= 2:
            devs.append({"class": cls.strip(), "name": name.strip(),
                         "id": iid.strip()})
    return devs


def _n3_usb_devices_settled(tries: int = 3, delay: float = 1.0):
    """_n3_usb_devices(), retried briefly.

    Right after ``ipconfig /renew`` on the DJI adapter, Windows' PnP state can
    be mid-transition and ``Get-PnpDevice -PresentOnly`` misses a device that
    is really still there.  A single empty read is not trusted; only an empty
    read repeated across ``tries`` attempts is treated as "really gone".
    """
    for i in range(tries):
        devs = _n3_usb_devices()
        if devs or i == tries - 1:
            return devs
        time.sleep(delay)
    return []


def is_admin() -> bool:
    """True when the app is elevated (Windows only; other OSes are fine)."""
    if os.name != "nt":
        return True
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


def _firmware_short(raw: str) -> str:
    """01.00.09.00 -> 0900, 01.00.13.00 -> 1300, 0900 -> 0900."""
    text = (raw or "").strip()
    parts = [p for p in text.split(".") if p.isdigit()]
    if len(parts) >= 4:
        return parts[-2].zfill(2) + parts[-1].zfill(2)
    digits = "".join(ch for ch in text if ch.isdigit())
    if len(digits) >= 4:
        return digits[-4:]
    return text


def firmware_info(root=None) -> dict:
    """Read dji.prop.external_version and map it to a support status."""
    global _FW_CACHE
    now = time.time()
    cached = _FW_CACHE[1]
    if cached is not None and now - _FW_CACHE[0] < 10:
        return dict(cached)
    if root is None:
        root = is_root()
    if not root:
        return {
            "raw": "", "short": "", "label": "unknown", "status": "unknown",
            "build": "",
            "note": "Start the root shell to read dji.prop.external_version.",
        }
    try:
        out = run_root(
            "getprop dji.prop.external_version; "
            "getprop ro.build.version.incremental",
            timeout=8, retries=1)
        lines = [ln.strip() for ln in (out or "").splitlines() if ln.strip()]
        raw = lines[0] if lines else ""
        build = lines[1] if len(lines) > 1 else ""
    except Exception:  # noqa: BLE001
        raw, build = "", ""
    short = _firmware_short(raw)
    status, note = FIRMWARE_SUPPORT.get(short, (
        "untested",
        "Untested firmware: the root payload, USB composition and vendor "
        "paths may differ.",
    ))
    out = {
        "raw": raw, "short": short, "label": short or raw or "unknown",
        "status": status, "build": build, "note": note,
    }
    _FW_CACHE = (now, out)
    return dict(out)


def dji_assistant_processes(refresh: bool = False) -> list:
    """Running DJI Assistant 2 processes (Windows only)."""
    global _ASSIST_CACHE
    now = time.time()
    if not refresh and now - _ASSIST_CACHE[0] < 10:
        return list(_ASSIST_CACHE[1])
    if os.name != "nt":
        _ASSIST_CACHE = (now, [])
        return []
    out, _err = _ps(
        "Get-Process -ErrorAction SilentlyContinue | "
        "Where-Object { $_.ProcessName -match 'DJI.*Assistant|Assistant.*DJI|"
        "^DJIBrowser$|^DJIService$|^DJIServiceCore$|^DJIEngine$|^DJIUpgrade$' } | "
        "ForEach-Object { $_.Id.ToString() + '|' + $_.ProcessName }", 10)
    procs = []
    seen = set()
    for line in out.splitlines():
        pid, sep, name = line.strip().partition("|")
        if not sep or not pid.isdigit() or pid in seen:
            continue
        seen.add(pid)
        procs.append({"pid": int(pid), "name": name.strip()})
    _ASSIST_CACHE = (now, procs)
    return list(procs)


def close_dji_assistant() -> list:
    """Stop matching DJI Assistant 2 processes; returns what was closed."""
    procs = dji_assistant_processes(refresh=True)
    if not procs:
        return []
    pids = ",".join(str(p["pid"]) for p in procs)
    _ps("Stop-Process -Id %s -Force -ErrorAction SilentlyContinue" % pids, 10)
    time.sleep(0.6)
    dji_assistant_processes(refresh=True)
    return procs


def _local_ipv4():
    """IPv4 addresses of the N3 RNDIS adapter only (cached 20 s).

    Never falls back to Wi-Fi/LAN. If the goggles are not the adapter the
    answer is empty, and callers must report that instead of scanning a
    home network.
    """
    global _LOCAL_IPS, _LOCAL_AT
    now = time.time()
    if _LOCAL_IPS is not None and now - _LOCAL_AT < 20:
        return _LOCAL_IPS
    ad = goggles_adapter()
    ips = []
    if ad:
        ips = [ip for ip, _p, _o in _adapter_ipv4_info(ad[0])
               if not ip.startswith("169.254.")]
    _LOCAL_IPS = ips
    _LOCAL_AT = now
    return ips


def candidate_hosts():
    """Addresses to try, scoped to the N3 RNDIS adapter only."""
    if _EXPLICIT_HOST:
        return [_EXPLICIT_HOST]
    out = []
    ad = goggles_adapter()
    if ad:
        nbrs = _adapter_neighbors(ad[0])
        nbrs.sort(key=lambda x: (not x[0].endswith(".2"), x[0]))
        for ip, _mac, _state in nbrs:
            if ip not in out:
                out.append(ip)
        for ip, _p, _o in _adapter_ipv4_info(ad[0]):
            base = ".".join(ip.split(".")[:3])
            for last in ("2", "129", "1"):
                host = "%s.%s" % (base, last)
                if host != ip and host not in out:
                    out.append(host)
    if not out:
        out = ["192.168.60.2"]
    return out


def _probe_host(host: str, timeout: float = 0.35) -> bool:
    try:
        s = socket.create_connection((host, PORT), timeout=timeout)
        s.close()
        return True
    except OSError:
        return False


def _scan_hosts(hosts, timeout: float = 0.3):
    """Threaded port probe; returns the first host that answers, or None."""
    with ThreadPoolExecutor(max_workers=64) as ex:
        futs = {ex.submit(_probe_host, h, timeout): h for h in hosts}
        for f in as_completed(futs):
            try:
                if f.result():
                    return futs[f]
            except Exception:  # noqa: BLE001
                pass
    return None


def _sweep_rndis(log=_noop):
    """Full /24 sweep, but only of the N3 RNDIS adapter's subnet."""
    ad = goggles_adapter()
    if not ad:
        log("No N3 RNDIS adapter; refusing to scan other networks.")
        return None
    local = set(_local_ipv4())
    for ip in _local_ipv4():
        base = ".".join(ip.split(".")[:3])
        hosts = ["%s.%d" % (base, n) for n in range(1, 255)
                 if "%s.%d" % (base, n) not in local]
        log("Sweeping %s.1-254 on '%s' for port %d..." % (base, ad[0], PORT))
        found = _scan_hosts(hosts)
        if found:
            return found
    return None


def find_root(timeout: float = 8.0, log=_noop, sweep: bool = True) -> bool:
    """Find the running shell; optionally sweep the RNDIS /24."""
    global HOST
    if _probe_host(HOST):
        return True
    cands = candidate_hosts()
    log("Scanning for the root shell: %s" % ", ".join(cands))
    end = time.time() + timeout
    swept = False
    while time.time() < end:
        for host in cands:
            if host == HOST:
                continue
            if _probe_host(host):
                HOST = host
                log("Root shell found at %s:%d." % (HOST, PORT))
                return True
        if sweep and not _EXPLICIT_HOST and not swept:
            swept = True
            found = _sweep_rndis(log)
            if found:
                HOST = found
                log("Root shell found at %s:%d." % (HOST, PORT))
                return True
        time.sleep(0.25)
    return False


def find_n3(log=_noop) -> dict:
    """Deterministic N3 locator: USB VID/PID -> its RNDIS adapter -> :4444.

    Stages: no_device, no_rndis, no_shell, shell_up. It only ever probes the
    N3's own adapter, never Wi-Fi/LAN.
    """
    usb = _n3_usb_devices()
    info = {
        "usb": usb, "adapter": None, "ipv4": [], "neighbors": [],
        "candidates": [], "goggles_ip": "", "shell_host": "",
        "port": PORT, "stage": "", "summary": "", "detail": "",
    }
    if not usb:
        info["stage"] = "no_device"
        info["summary"] = "No DJI N3 on USB (VID 2CA3 not found)."
        info["detail"] = (
            "Check the cable (it must be data-capable), use a direct USB "
            "port with no hub, and power the goggles on.")
        log(info["summary"])
        return info

    ad = goggles_adapter()
    if not ad:
        info["stage"] = "no_rndis"
        info["summary"] = ("N3 is on USB, but its RNDIS adapter (MI_00) "
                           "is missing.")
        info["detail"] = (
            "The USB device enumerated without the network interface. "
            "Reinstall the RNDIS driver, or use the stock USB composition "
            "(rndis,mass_storage,bulk,acm).")
        log(info["summary"])
        return info

    name, desc = ad
    ips = _adapter_ipv4_info(name)
    nbrs = _adapter_neighbors(name)
    info["adapter"] = {"name": name, "description": desc}
    info["ipv4"] = ips
    info["neighbors"] = nbrs

    # Prefer a .2 neighbor (the goggles' usual RNDIS address), then every
    # neighbor, then the conventional host addresses on the adapter's /24.
    goggles = ""
    for ip, _mac, _state in nbrs:
        if ip.endswith(".2"):
            goggles = ip
            break
    if not goggles and nbrs:
        goggles = nbrs[0][0]
    info["goggles_ip"] = goggles

    cands = []
    if goggles:
        cands.append(goggles)
    for ip, _mac, _state in nbrs:
        if ip not in cands:
            cands.append(ip)
    for ip, _p, _o in ips:
        base = ".".join(ip.split(".")[:3])
        for last in ("2", "129", "1"):
            host = "%s.%s" % (base, last)
            if host != ip and host not in cands:
                cands.append(host)
    if not cands:
        cands = ["192.168.60.2"]
    info["candidates"] = cands

    for host in cands:
        if _probe_host(host):
            info["shell_host"] = host
            info["stage"] = "shell_up"
            break

    addr = ", ".join("%s/%s" % (ip, p) for ip, p, _o in ips) or "no IPv4"
    if info["stage"] == "shell_up":
        info["summary"] = ("N3 found on '%s' (%s); root shell OPEN at %s:%d."
                           % (name, addr, info["shell_host"], PORT))
    else:
        info["stage"] = "no_shell"
        info["summary"] = ("N3 found on '%s' (%s), goggles %s; no root shell "
                           "on port %d."
                           % (name, addr, info["goggles_ip"] or "?", PORT))
    info["detail"] = "\n".join([
        "USB interfaces: %d (VID_2CA3)" % len(usb),
        "RNDIS adapter : %s (%s)" % (name, desc),
        "IPv4          : %s" % addr,
        "Neighbors     : %s" % (", ".join(
            "%s %s" % (ip, mac) for ip, mac, _s in nbrs) or "none"),
        "Probed        : %s" % ", ".join(cands),
        "Port %d: %s" % (PORT, "open on " + info["shell_host"]
                         if info["shell_host"] else "closed everywhere"),
    ])
    for line in info["detail"].splitlines():
        log(line)
    return info


def maybe_discover() -> None:
    """Background scan, throttled, so status can recover a moved address."""
    global _SCAN_AT, _SCANNING
    now = time.time()
    with _SCAN_LOCK:
        if _SCANNING or now - _SCAN_AT < 10:
            return
        _SCAN_AT = now
        _SCANNING = True

    def work():
        global _SCANNING
        try:
            find_root(4.0, _noop, sweep=False)
        finally:
            with _SCAN_LOCK:
                _SCANNING = False

    threading.Thread(target=work, daemon=True).start()


def is_root() -> bool:
    try:
        s = socket.create_connection((HOST, PORT), timeout=1.5)
        s.close()
        return True
    except OSError:
        return False


def run_root(cmd: str, timeout: float = 8.0, retries: int = 0) -> str:
    """Run one command through the root shell and return its output."""
    last = None
    for _attempt in range(retries + 1):
        s = None
        try:
            s = socket.create_connection((HOST, PORT), timeout=3.0)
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
            return data.decode("utf-8", "replace").replace(marker, "").strip()
        except OSError as exc:
            last = exc
            time.sleep(0.35)
        finally:
            if s is not None:
                try:
                    s.close()
                except OSError:
                    pass
    raise last


def start_root(log=_noop) -> bool:
    """Start the root shell via the stock dji_blackbox RCE."""
    ensure_goggles_link(log)
    if find_root(2.0, log, sweep=False):
        log("Root shell is already running on %s:%d." % (HOST, PORT))
        return True
    if not _EXPLICIT_HOST:
        if not _n3_usb_devices_settled() and not goggles_adapter():
            log("No DJI N3 on USB (VID 2CA3). Connect it directly with a "
                "data-capable cable and power it on.")
            return False
        if not goggles_adapter():
            log("N3 is on USB, but its RNDIS adapter (MI_00) is missing; "
                "not scanning other networks.")
            log("Reinstall the RNDIS driver or replug the goggles, then retry.")
            return False

    def attempt(full: bool) -> None:
        label = "full" if full else "minimal"
        try:
            # stop an older one-shot listener first so the persistent -ll
            # server can bind port 4444
            spawn_shell.send(spawn_shell.STOP_CMD, wait_ms=700)
            time.sleep(0.3)
            rc, out = spawn_shell.send(
                spawn_shell.SHELL_CMD,
                wait_ms=2500 if full else 1800,
                full_init=full)
            acks = ", ".join("ack=%02x" % ack for ack, _ in out) or "no reply"
            log("RCE reply (%s init): %s" % (label, acks))
            # Diagnostics: bytes written, frame count and the start of each
            # reply body. Keep these on failures for firmware reports.
            log("RCE diag (%s init): write_rc=%s frames=%d"
                % (label, rc, len(out)))
            for ack, body in out:
                hexbody = body.hex() if isinstance(body, (bytes, bytearray)) else repr(body)
                log("RCE diag (%s init): ack=%02x body=%s"
                    % (label, ack, (hexbody[:48] or "(empty)")))
        except SystemExit as exc:
            # n3_file.Duml.open() raises SystemExit("cannot claim iface 4") when
            # another program owns the vendor interface - in practice DJI
            # Assistant 2 (DJIBrowser / DJIService / DJIServiceCore). Translate
            # it instead of letting a SystemExit kill the whole app.
            if "claim" in str(exc):
                log("USB vendor interface is busy (%s)." % exc)
                log("Another program owns interface 4 - usually DJI Assistant 2 "
                    "(DJIBrowser / DJIService). Close it completely, replug the "
                    "goggles, then press Start root again.")
            else:
                log("RCE send failed (%s init): %s" % (label, exc))
        except Exception as exc:  # noqa: BLE001
            log("RCE send failed (%s init): %s" % (label, exc))

    log("Sending root-shell payload via dji_blackbox...")
    attempt(False)
    if find_root(7.0, log):
        log("Root shell is up: %s:%d (uid 0, dji_services)." % (HOST, PORT))
        return True

    log("No listener; retrying with the full DUML session init...")
    attempt(True)
    if find_root(8.0, log):
        log("Root shell is up: %s:%d (uid 0, dji_services)." % (HOST, PORT))
        return True

    if try_static_link(log):
        log("Root shell is up: %s:%d (uid 0, dji_services)." % (HOST, PORT))
        return True

    ad = goggles_adapter()
    if ad:
        ips = ", ".join("%s/%s" % (ip, p)
                        for ip, p, _o in _adapter_ipv4_info(ad[0])) or "no IPv4"
        log("N3 RNDIS '%s' is up (%s), but nothing is listening on port 4444."
            % (ad[0], ips))
        log("The payload was accepted but did not bind: that points at the "
            "firmware path or nc/SELinux, not at the network.")
    else:
        log("The N3 RNDIS adapter disappeared during the attempt.")
    log("Tried: %s" % ", ".join(candidate_hosts()))
    log("If the DUML handshake reported 1 reply but nothing bound, the 1.09 "
        "dji_blackbox path may differ from 0900; this build is untested and "
        "may need new offsets.")
    return False


def push_file(local: str, remote: str, log=_noop, port: int = RCV_PORT) -> bool:
    """Push a file over the RNDIS link through a temporary nc receiver."""
    if not is_root():
        raise RuntimeError("root shell is not running")
    size = os.path.getsize(local)
    log("Pushing %s (%d bytes)..." % (os.path.basename(local), size))
    run_root(
        "(setsid /system/xbin/busybox nc -l -p %d > %s 2>/dev/null </dev/null &); echo started"
        % (port, remote),
        timeout=5,
        retries=2,
    )
    time.sleep(0.6)
    h = hashlib.sha256()
    s = socket.create_connection((HOST, port), timeout=8)
    s.settimeout(20)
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
    out = run_root("sha256sum %s" % remote, timeout=8, retries=2).strip().split()
    got = out[0] if out else ""
    if got != h.hexdigest():
        raise RuntimeError("SHA-256 mismatch on %s (%s != %s)" % (remote, got, h.hexdigest()))
    log("Verified %s (sha256 %s...)." % (remote, got[:12]))
    return True


def stop_root(log=_noop) -> bool:
    """Kill the temporary root shell and its respawn wrapper."""
    if not is_root():
        log("Root shell is already stopped.")
        restore_network()
        return True
    log("Stopping root shell...")
    try:
        spawn_shell.send(STOP_RCE, wait_ms=1500)
    except Exception as exc:  # noqa: BLE001
        log("RCE stop failed: %s" % exc)
    time.sleep(2.0)
    ok = not is_root()
    log("Root shell stopped." if ok else "Root shell is still answering on :4444.")
    restore_network()
    return ok


# ---------------------------------------------------------------------- ADB

def find_adb():
    p = shutil.which("adb")
    if p:
        return p
    for cand in ADB_CANDIDATES:
        if cand and os.path.exists(cand):
            return cand
    return None


def adb_devices(adb=None):
    adb = adb or find_adb()
    if not adb:
        return []
    try:
        r = subprocess.run([adb, "devices"], capture_output=True, text=True, timeout=12)
    except Exception:
        return []
    out = []
    for line in r.stdout.splitlines():
        line = line.strip()
        if not line or line.startswith("List of devices"):
            continue
        parts = line.split()
        if len(parts) >= 2:
            out.append((parts[0], parts[1]))
    return out


def adb_shell(cmd: str, adb=None, timeout: float = 15.0) -> str:
    adb = adb or find_adb()
    if not adb:
        return ""
    try:
        r = subprocess.run([adb, "shell", cmd], capture_output=True, text=True, timeout=timeout)
        return (r.stdout + r.stderr).strip()
    except Exception as exc:  # noqa: BLE001
        return "adb shell failed: %s" % exc


def enable_adb(log=_noop) -> dict:
    """Switch USB to the adb composition and wait for a root adb shell."""
    if not is_root() and not start_root(log=log):
        raise RuntimeError("root shell is not available")
    push_file(os.path.join(TOOLS, "usb_adb.sh"), "/data/local/tmp/usb_adb.sh", log=log)
    log("Switching USB to rndis,mass_storage,bulk,acm,adb (link will drop)...")
    try:
        run_root(
            "chmod 755 /data/local/tmp/usb_adb.sh; "
            "setsid sh /data/local/tmp/usb_adb.sh >/dev/null 2>&1 &",
            timeout=2,
        )
    except OSError:
        pass

    adb = find_adb()
    if not adb:
        raise RuntimeError(
            "adb.exe not found. Install platform-tools or set PATH, then try again."
        )
    log("Waiting for adb... (%s)" % adb)
    for _ in range(60):
        devs = adb_devices(adb)
        if devs:
            log("ADB device: %s (%s)" % devs[0])
            ident = adb_shell("id", adb)
            log(ident)
            return {"adb": adb, "devices": devs, "id": ident}
        time.sleep(1)
    log("ADB did not appear within 60 s.")
    log("The switch script should have reverted USB. If the goggles show an ADB")
    log("interface without a driver in Device Manager, install WinUSB (Zadig).")
    return {"adb": adb, "devices": [], "id": ""}


def restore_stock(log=_noop) -> bool:
    """Switch USB back to the stock non-adb composition and stop adbd."""
    if not is_root() and not start_root(log=log):
        raise RuntimeError("root shell is not available")
    push_file(os.path.join(TOOLS, "stock_usb.sh"), "/data/local/tmp/stock_usb.sh", log=log)
    log("Restoring stock USB (rndis,mass_storage,bulk,acm)...")
    try:
        run_root(
            "chmod 755 /data/local/tmp/stock_usb.sh; "
            "setsid sh /data/local/tmp/stock_usb.sh >/dev/null 2>&1 &",
            timeout=2,
        )
    except OSError:
        pass
    time.sleep(4.0)
    devs = adb_devices() if find_adb() else []
    log("Stock USB restored; adb devices: %d." % len(devs))
    return not devs


# ------------------------------------------------------- UI / theme / mods

def dev_exists(path: str) -> bool:
    if not is_root():
        return False
    try:
        return run_root("test -e %s && echo 1 || echo 0" % shlex.quote(path),
                        timeout=6, retries=1).strip().endswith("1")
    except Exception:
        return False


def ensure_adb(log=_noop):
    """Return an adb path, switching the USB composition only if needed."""
    if adb_devices():
        return find_adb()
    res = enable_adb(log=log)
    return res.get("adb") or find_adb()


@contextlib.contextmanager
def vendor_write(log=_noop):
    """Remount /vendor rw, provide a dji_services root shell, then undo it."""
    ensure_adb(log)
    log("Remounting /vendor read-write...")
    adb_shell("mount -o remount,rw /vendor", timeout=20)
    if not start_root(log):
        raise RuntimeError("root shell is not available")
    try:
        yield
    finally:
        try:
            stop_root(log)
        except Exception:
            pass
        adb_shell("sync; mount -o remount,ro /vendor", timeout=20)
        try:
            restore_stock(log)
            stop_root(log)
        except Exception as exc:  # noqa: BLE001
            log("USB restore warning: %s" % exc)


def ui_state() -> dict:
    st = {
        "root": is_root(), "pid": "", "patched": False, "stock": False,
        "theme": False, "loader": False, "background": False, "mods": False,
        "tint": False, "ewtrace": False, "bitmap": False,
    }
    if not st["root"]:
        return st
    cmd = (
        "echo THEME=$(test -f %s && echo 1 || echo 0); "
        "echo LOADER=$(test -f %s && echo 1 || echo 0); "
        "echo BG=$(test -f %s && test -f %s && test -f %s && echo 1 || echo 0); "
        "echo MODS=$(test -f %s && echo 1 || echo 0); "
        "echo TINT=$(test -f %s && echo 1 || echo 0); "
        "echo EWTRACE=$(test -f %s && echo 1 || echo 0); "
        "echo BITMAP=$(test -f %s && echo 1 || echo 0); "
        "echo PPID=$(ps -A | grep dji_glasses_pat | head -1 | "
        "tr -s ' ' | cut -d' ' -f2); "
        "echo SPID=$(ps -A | grep -E ' dji_glasses$' | head -1 | "
        "tr -s ' ' | cut -d' ' -f2)"
        % (UI_LIB, UI_BIN, BG_HOOK, BG_IMAGE, BG_IMAGE_IDLE, MODS_LOADER,
           TINT_HOOK, EWTRACE_HOOK, BITMAP_HOOK)
    )
    try:
        out = run_root(cmd, timeout=12, retries=1)
    except Exception:
        return st
    for line in out.splitlines():
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip()
        if k in ("THEME", "LOADER", "BG", "MODS", "TINT", "EWTRACE", "BITMAP"):
            st[{"THEME": "theme", "LOADER": "loader", "BG": "background",
                "MODS": "mods", "TINT": "tint", "EWTRACE": "ewtrace",
                "BITMAP": "bitmap"}[k]] = v.endswith("1")
        elif k == "PPID" and v:
            st["pid"], st["patched"] = v, True
        elif k == "SPID" and v:
            st["pid"], st["stock"] = v, True
    return st


def start_ui(log=_noop, mods=None) -> bool:
    """Start the patched UI (or stock with hooks) and verify it."""
    if not is_root() and not start_root(log):
        return False
    have_theme = dev_exists(UI_LIB) and dev_exists(UI_BIN)
    have_bg = (dev_exists(BG_HOOK) and dev_exists(BG_IMAGE)
               and dev_exists(BG_IMAGE_IDLE))
    have_loader = dev_exists(MODS_LOADER)
    have_tint = dev_exists(TINT_HOOK)
    have_ewtrace = dev_exists(EWTRACE_HOOK)
    have_bitmap = dev_exists(BITMAP_HOOK)

    mods = [m for m in (mods or []) if m]
    if mods and not have_loader:
        log("Mod loader is not installed; starting without mods.")
        mods = []
    if mods:
        args = " ".join(shlex.quote(m) for m in mods)
        run_root("printf '%%s\\n' %s > %s" % (args, MODS_LIST),
                 timeout=6, retries=1)
    else:
        run_root("rm -f %s" % MODS_LIST, timeout=6, retries=1)

    preloads = []
    # The bitmap probe must come before the tint so it sees the real UI caller;
    # it chains to the tint wrapper via RTLD_NEXT.
    if have_bitmap:
        preloads.append(BITMAP_HOOK)
    if have_tint:
        preloads.append(TINT_HOOK)
    if have_ewtrace:
        preloads.append(EWTRACE_HOOK)
    if mods:
        preloads.append(MODS_LOADER)
    if have_bg:
        preloads.append(BG_HOOK)

    env = ""
    if have_theme:
        env += "LD_LIBRARY_PATH=/vendor "
    if preloads:
        env += "LD_PRELOAD=%s " % ":".join(preloads)
    binary = UI_BIN if have_theme else "/system/bin/dji_glasses"
    log("Starting %s%s..." % (
        "patched UI" if have_theme else "stock UI",
        " with " + ", ".join(os.path.basename(x) for x in preloads)
        if preloads else ""))

    cmd = (
        "%s; %ssetsid %s -g -f >/data/local/tmp/dji_glasses.log 2>&1 "
        "</dev/null & sleep 6; "
        "p=$(ps -A | grep dji_glasses_pat | head -1 | tr -s ' ' | "
        "cut -d' ' -f2); "
        "[ -z \"$p\" ] && p=$(ps -A | grep -E ' dji_glasses$' | "
        "head -1 | tr -s ' ' | cut -d' ' -f2); "
        "echo N3PID=$p; "
        "[ -n \"$p\" ] && grep -a -e libew_gls -e n3mods -e n3bg -e n3_texttint -e n3_ewtrace -e n3_bitmap "
        "/proc/$p/maps; "
        "tail -6 /data/local/tmp/dji_glasses.log; "
        "if [ -z \"$p\" ]; then setprop ctl.start dji_glasses; "
        "echo FALLBACK_STOCK; fi"
        % (STOP_UI, env, binary)
    )
    try:
        out = run_root(cmd, timeout=35, retries=1)
    except Exception as exc:  # noqa: BLE001
        log("UI start failed: %s" % exc)
        return False
    log(out)
    pid = ""
    if "N3PID=" in out:
        pid = out.split("N3PID=", 1)[1].splitlines()[0].strip()
    return bool(pid) and "FALLBACK_STOCK" not in out


def start_stock_ui(log=_noop) -> bool:
    if not is_root() and not start_root(log):
        return False
    log("Starting stock UI...")
    out = run_root(
        "%s; setprop ctl.start dji_glasses; sleep 3; "
        "echo N3PID=$(ps -A | grep -E ' dji_glasses$' | head -1 | "
        "tr -s ' ' | cut -d' ' -f2)" % STOP_UI,
        timeout=25, retries=1)
    log(out)
    return "N3PID=" in out and out.split("N3PID=", 1)[1].strip() != ""


def install_theme(lib_path: str, log=_noop, mods=None) -> bool:
    """Deploy a built libew_gls.so, ensure the loader, and restart the UI."""
    if not os.path.exists(lib_path):
        raise RuntimeError("theme lib not found: %s" % lib_path)
    loader = os.path.join(APP_DIR, "assets", "dji_glasses_vendor")
    ensure_adb(log)
    log("Remounting /vendor read-write...")
    adb_shell("mount -o remount,rw /vendor", timeout=20)
    if not start_root(log):
        raise RuntimeError("root shell is not available")
    try:
        log("Stopping the current UI...")
        run_root(STOP_UI, timeout=15, retries=1)
        push_file(lib_path, UI_LIB, log=log)
        if not dev_exists(UI_BIN):
            push_file(loader, UI_BIN, log=log)
        run_root("chmod 755 %s" % UI_BIN, timeout=6, retries=1)
    finally:
        try:
            stop_root(log)
        except Exception:
            pass
        adb_shell("sync; mount -o remount,ro /vendor", timeout=20)
        try:
            restore_stock(log)
            stop_root(log)
        except Exception as exc:  # noqa: BLE001
            log("USB restore warning: %s" % exc)
    return start_ui(log, mods=mods)


def revert_stock(log=_noop) -> bool:
    """Remove the N3 theme/loader/background/mod files and start stock."""
    ensure_adb(log)
    log("Remounting /vendor read-write...")
    adb_shell("mount -o remount,rw /vendor", timeout=20)
    if not start_root(log):
        raise RuntimeError("root shell is not available")
    try:
        run_root(STOP_UI, timeout=15, retries=1)
        run_root(
            "rm -f %s %s %s %s %s %s %s %s %s /vendor/hook_menu.so "
            "/vendor/hook_popen.so /vendor/mod_template.so; "
            "rm -f %s; sync"
            % (UI_LIB, UI_BIN, BG_HOOK, BG_IMAGE, BG_IMAGE_IDLE,
               MODS_LOADER, TINT_HOOK, EWTRACE_HOOK, BITMAP_HOOK, MODS_LIST),
            timeout=20, retries=1)
        log("Removed the N3 vendor UI/background/mod files.")
    finally:
        try:
            stop_root(log)
        except Exception:
            pass
        adb_shell("sync; mount -o remount,ro /vendor", timeout=20)
        try:
            restore_stock(log)
            stop_root(log)
        except Exception as exc:  # noqa: BLE001
            log("USB restore warning: %s" % exc)
    return start_stock_ui(log)


# ------------------------------------------------------------------- status

def status() -> dict:
    st = {
        "usb": False,
        "dll": None,
        "dll_error": None,
        "root": False,
        "adb_path": find_adb(),
        "adb": [],
    }
    try:
        lib = L.Libusb0()
        st["dll"] = lib.path
        # libusb0's descriptor parse is unreliable here, but the device path is
        # always \\.\libusb0-...-0x2ca3-0x0020 -- the same match Duml.open uses.
        st["usb"] = any(
            ("0x%04x" % VID) in (d.get("filename") or "").lower()
            for d in lib.scan()
        )
    except Exception as exc:  # noqa: BLE001
        st["dll_error"] = str(exc)
    st["root"] = is_root()
    st["adb"] = adb_devices(st["adb_path"])
    return st


def open_terminal() -> None:
    """Open an interactive root shell in a new console window."""
    py = sys.executable
    if py.lower().endswith("pythonw.exe"):
        cand = py[: -len("pythonw.exe")] + "python.exe"
        if os.path.exists(cand):
            py = cand
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
    subprocess.Popen([py, os.path.join(TOOLS, "root_shell.py")], creationflags=flags)


def self_test() -> int:
    print("N3 Control Deck self-test")
    print("  python :", sys.version.split()[0], sys.executable)
    print("  app dir :", APP_DIR)
    print("  tools   :", TOOLS)
    try:
        import crc_tables  # noqa: F401
        print("  crc     : embedded tables OK")
    except Exception as exc:  # noqa: BLE001
        print("  crc     : ERROR", exc)
    try:
        lib = L.Libusb0()
        devs = lib.scan()
        dji = [
            d for d in devs
            if ("0x%04x" % VID) in (d.get("filename") or "").lower()
        ]
        print("  libusb0 :", lib.path)
        print("  devices : %d, DJI %04x: %d" % (len(devs), VID, len(dji)))
    except Exception as exc:  # noqa: BLE001
        print("  libusb0 : ERROR", exc)
    print("  adb     :", find_adb() or "NOT FOUND")
    print("  adb dev :", adb_devices())
    print("  root    :", "up" if is_root() else "down")
    return 0


if __name__ == "__main__":
    raise SystemExit(self_test())
