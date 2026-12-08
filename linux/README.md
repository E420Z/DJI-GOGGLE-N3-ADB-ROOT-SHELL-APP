# Linux toolkit — DJI Goggles N3

Everything here runs on Linux — no Windows step anywhere in the pipeline:
root the goggles (`n3duml.py`), deploy and arm the video receiver
(`n3live.py`), stream PC video into them (`n3send.py`), and back up /
restore over ADB (`n3backup.py`).

> **Firmware:** `n3duml.py` does **not** read the firmware version. The root
> path has been exercised on **v01.00.0900**; **v01.00.1000 is untested**. If
> `spawn` fails on any build, see "If the shell does not bind" in section 1 —
> it is usually the payload (nc `-e` support / missing busybox), not the version.
>
> **Safety:** root is **session-only** — it reverts on every power cycle,
> so re-run `n3duml.py spawn` after each reboot. **Never write to
> `/system`** (dm-verity — bricking risk). The video receiver writes only
> to `/vendor` (remounted rw for the push, then back to ro — the same
> partition the stock mods flow uses) and `/data/local/tmp`.

All commands below assume you are in this directory:

```sh
cd n3root/linux
```

### The full flow, in order

(After the one-time setup in section 0. Why this order: the RNDIS interface
appears by itself when you plug in — the stock USB composition already
includes it — but the PC side needs an IP address before it can reach the
goggles; `spawn` now probes `192.168.60.2:4444` itself to confirm the shell
bound, so the network must be up first; `nc`/`n3live.py`/`n3send.py` all
need both.)

```sh
# 1. Plug the goggles in (USB data cable) and power them on.
lsusb | grep -i 2ca3                      # confirm the kernel sees them

# 2. Network to the goggles — PC side, do this before spawning
#    The RNDIS iface name is NOT stable: it is derived from a random MAC that
#    the goggles re-mint on every replug, so grab it live, never hard-code it.
#    Don't match on the name pattern (enx…/usb0 varies by driver/system) —
#    walk from the USB device lsusb found (vendor 2ca3) to its net child instead:
export iface=$(for n in /sys/class/net/*; do
  p=$(udevadm info -q path -p "$n" 2>/dev/null) || continue
  udevadm info -a -p "$p" 2>/dev/null | grep -q 'ATTRS{idVendor}=="2ca3"' && basename "$n"
done | head -1)
sudo ip link set "$iface" up
sudo ip addr add 192.168.60.3/24 dev "$iface"
ping -c3 192.168.60.2                     # goggles must answer

# 3. Root them — USB only, starts the listener on the goggles.
#    spawn deep-probes :4444 (connects AND runs `id`), so "UP and answering"
#    means a real shell, not just an open port. If nothing binds it auto-retries
#    after a full DUML session init. Watch for "[+] root shell is UP and answering".
sudo "$(which python3)" n3duml.py spawn   # plain `python3 n3duml.py spawn` only with the udev rule (section 0)

# 4. Test the root shell
nc 192.168.60.2 4444                      # Ctrl-] to quit; try: id

# 5. Deploy + arm the video receiver on the goggles
python3 n3live.py start

# 6. Stream your PC screen into the goggles
python3 n3send.py                         # add --encoder libx264 if no NVENC
```

After a goggles power cycle, root is gone: repeat steps 2–3 (the network
address does not survive a replug either).

---

## 0. One-time setup

```sh
sudo apt install python3-venv netcat-openbsd   # Debian/Ubuntu; nc = interactive root shell
python3 -m venv ~/.venvs/n3
source ~/.venvs/n3/bin/activate
pip install pyusb av numpy mss   # pyusb: root trigger; PyAV+numpy+mss: video sender
```

`n3duml.py` needs raw USB access to the goggles. Two options:

- **No persistent change (default):** run the trigger with sudo. sudo does
  not keep the venv on PATH, so pass the venv's python explicitly (with the
  venv activated): `sudo "$(which python3)" n3duml.py spawn`.
  If you see `ModuleNotFoundError: No module named 'usb'`, you forgot to
  activate the venv.
- **Optional udev rule** for sudo-free access — note it grants *every* process
  on the machine raw access to the device; skip it if you don't want that:

  ```sh
  echo 'SUBSYSTEM=="usb", ATTR{idVendor}=="2ca3", MODE="0666"' | sudo tee /etc/udev/rules.d/99-dji-n3.rules
  sudo udevadm control --reload-rules && sudo udevadm trigger
  ```

Only `n3duml.py` touches USB — everything else (`n3live.py`, `status`,
`nc`, `n3send.py`, `n3backup.py`) is plain TCP/ADB and needs no sudo.

Connect the goggles with a **USB data cable** and power them on. Confirm the
kernel sees them:

```sh
lsusb | grep -i 2ca3     # expect: Bus ... Device ...: 2ca3 ...
```

---

## 1. Root the goggles — `n3duml.py`

Linux port of the Windows `exploit/spawn_shell.py`. The DUML framing, CRC,
handshake and root-shell trigger are byte-for-byte identical; only the USB
transport changes (pyusb/libusb-1.0 instead of the libusb-win32 ctypes DLL).

```sh
# Spawn a root shell (busybox nc listener on 192.168.60.2:4444).
# spawn now auto-retries: if the minimal handshake yields no listener it
# fires the RCE again after a full DUML session init (the Windows app's
# retry, docs/RELEASE-v1.2.1.md) and probes :4444 itself, printing
# "[+] root shell listener is UP" when it binds.
sudo "$(which python3)" n3duml.py spawn
#   ...or plain `python3 n3duml.py spawn` if you set up the udev rule (section 0)

# Send a single one-shot command (prints the DUML ack, NOT command output —
# the root handler discards stdout; see "If the shell does not bind" below)
sudo "$(which python3)" n3duml.py cmd "id; getenforce"
#   add --full to run it after the full DUML session init instead:
sudo "$(which python3)" n3duml.py cmd "id" --full

# Check whether the root shell is already up (TCP probe, runs `id` — no sudo)
python3 n3duml.py status

# Kill the nc listener (teardown — USB, so sudo)
sudo "$(which python3)" n3duml.py stop
```

If `spawn` reports it cannot claim the interface, unplug/replug the goggles and
retry. Root is lost on power cycle — re-run `spawn` each flight.

### Network to the goggles (RNDIS) — set this up before connecting

The root shell and the video stream run over TCP on the goggles' RNDIS
interface, not over USB. The interface appears **by itself when you plug
in** — the stock USB composition already includes RNDIS
(`rndis,mass_storage,bulk,acm`), so there is no command to "enable" it.

> **The interface name is not stable.** Linux names it after the MAC
> (`enx…` on systemd systems, `usb0` on some others), and the goggles
> re-mint a **random locally-administered MAC on every replug** — so the
> `enx…` name changes each time and any address you added before is now
> orphaned on a dead interface. **Grab the name live, every session:**
>
> Don't match on the name pattern either — `enx…`/`usb0` is just the common
> case, and other drivers/models can name it something else entirely. Instead,
> walk from the USB device `lsusb` found (vendor `2ca3`) to whichever net
> interface sysfs/udev says hangs off it:

```sh
export iface=$(for n in /sys/class/net/*; do
  p=$(udevadm info -q path -p "$n" 2>/dev/null) || continue
  udevadm info -a -p "$p" 2>/dev/null | grep -q 'ATTRS{idVendor}=="2ca3"' && basename "$n"
done | head -1)
sudo ip link set "$iface" up
sudo ip addr add 192.168.60.3/24 dev "$iface"   # anything except .1/.2
ping -c3 192.168.60.2                          # the goggles answer here
```

**If `ping` fails**, check which layer broke before blaming the exploit:

- `ip -br addr | grep 192.168.60` is **empty** → the address was orphaned by
  a replug/rename. Re-run the block above to re-derive the *current* `$iface`.
- `ping` works but you are not sure the shell is up → use the oracle below.

**(The Windows app falls back to the same static scheme when DHCP fails —
`docs/RELEASE-v1.2.1.md`.)** The address does not survive a reboot or replug;
re-add it each session. `status`, `nc`, `n3live.py` and `n3send.py` all need
this link up.

### The oracle: `nc -vz` tells you which layer actually broke

`spawn` and `status` now **deep-probe** the shell — they connect *and* run
`id` — so their output already separates "real shell" from "just an open
port". For an independent bare-TCP ground truth from the PC, use:

```sh
nc -vz -w3 192.168.60.2 4444
```

| result | meaning |
|--------|---------|
| `succeeded` | something **is** bound on 4444 — network is fine, go `nc` in |
| `Connection refused` | the goggles' TCP stack answered (RST) — **USB, link, IP, ARP and routing all work**; nothing is bound on 4444, i.e. the shell did not start |
| `timed out` | no route — the RNDIS link is down or has no IP (fix the network step) |

`Connection refused` is the key one: it **proves the network is healthy** and
points the finger at the payload, not the cable or the IP.

### Connect to the root shell

```sh
nc 192.168.60.2 4444
#   or:  python3 ../exploit/root_shell.py
```

### If the shell does not bind (`ack=c0` but no listener on 4444)

`spawn` prints the DUML ack for the trigger. What it means
(`docs/ROOT-EXPLOIT.md` §4, `docs/ADB-ROOT.md`):

- **`ack=00`** — `system()` returned 0: the injected command **ran**. Listener
  should be up.
- **`ack=e8`** — the handler's `df | grep` probe failed, but the shell **did
  run** ("no usable SD"). Listener should still be up.
- **`ack=c0`** — the handler **accepted the payload only**. This is *not* proof
  the command ran. If `nc 192.168.60.2 4444` then hangs or is refused, the
  shell did not bind.
- **`ack=e0`** — no handler at that (cs,cid): wrong interface/firmware path.

If you get `ack=c0` with no listener, in order:

1. **`spawn` already retried for you.** `spawn` deep-probes `:4444` after the
   first attempt and, if nothing is listening, fires the RCE again after
   the **full DUML session init** (the DJI-Assistant-style init the
   Windows app uses for file reads — `docs/RELEASE-v1.2.1.md`). Watch for
   `spawn(full) -> ack=…` and `[+] root shell is UP and answering`. You can
   also force it manually: `sudo "$(which python3)" n3duml.py cmd "id" --full`.
2. **Read `spawn`/`status` output first — it now names the layer.** The
   deep probe separates the cases for you:
   - `[+] root shell is UP and answering` + an `id` line → real shell, done.
   - `[+] something is bound on 4444 but id returned nothing` → the
     listener bound but is **not exec'ing** a shell (nc lacks `-e`, point 3).
   - `refused` / `timed out` → nothing bound; network or payload issue.
   For an independent bare-TCP check, run `nc -vz -w3 192.168.60.2 4444`
   (table above): `refused` = nothing bound; `succeeded` = bound but maybe
   not exec'ing.
3. **nc path & `-e` support.** The trigger picks the first of
   `/system/xbin/busybox`, `/system/bin/busybox`, `/system/bin/toybox` that
   exists and **loops** it, so the listener survives the spawn probe's own TCP
   connection — a bare `nc -l` serves ONE connection and exits, so the old
   single-shot form let the probe eat it and leave nothing for you. If none of
   those binaries exist, or the one found was built **without `-e` support**,
   `nc` binds and accepts but never execs a shell: you connect, it looks
   interactive, and `id` returns nothing. That is a payload limitation, not a
   cable or IP problem.
4. **Do not loop the exploit.** One `spawn` per power cycle. If all of the
   above fail, the `dji_blackbox` handler path on your build needs re-checking
   against a firmware dump. `n3duml.py` does **not** read the firmware version,
   so treat any "known on vX" advice as a hypothesis, not a verdict.

`cmd "…"` is **not** a way to see command output: the root handler runs the
command with `system()` and discards stdout; `cmd` only echoes the ack byte.
To confirm execution, use a command with an observable side effect (e.g. have
it write a file, or check that `nc` connects).

---

## 2. Stream PC video into the goggles

Two halves, both Linux:

- **Receiver (on the goggles):** the `h264live` mod decodes the stream into
  the hardware video plane. `n3live.py` deploys it from `../app/assets/` and
  arms the tunnel — all over the root shell (plain TCP, no USB, no Windows).
- **Sender (on the PC):** `n3send.py` captures the screen and streams it
  (NVENC or x264) to the receiver's port **5572**.

```sh
# 1. goggles rooted + RNDIS up (section 1)

# 2. deploy receiver + arm the tunnel on the goggles
python3 n3live.py start

# 3. stream from the PC (defaults: 1920x1080@60, 30 Mbps, NVENC)
python3 n3send.py

# Software fallback if you have no NVENC
python3 n3send.py --encoder libx264

# Lower resolution / bitrate
python3 n3send.py --width 1280 --height 720 --fps 30 --bitrate 8000000

# Inspect what is installed / running on the device
python3 n3live.py status

# Tear down: kills the live mod, restores the stock UI
python3 n3live.py stop
```

`n3live.py start` does what the Windows app's "PC video" button does:
installs the mod loader (`/vendor/n3mods.so`) if missing, pushes
`n3h264live.so` + `hook_overlay.so` to `/vendor` (sha256-verified),
restarts the UI with the loader preloaded, and touches the trigger files.
It needs the root shell up — if it says "root shell not reachable", run
`n3duml.py spawn` first. Mods stay installed in `/vendor` after `stop`;
they only load when the UI is started with them, and a power cycle returns
everything to stock.

> **X11 only for `mss`.** On Wayland, `mss` cannot capture the screen — use
> `--encoder libx264` with a different capture source, or run an X11 session.

---

## 3. Switch to ADB — `n3adb.py`

Deploys `app/tools/usb_adb.sh` to the goggles over the root shell and runs
it, which flips the USB gadget composition to add `adb` alongside
RNDIS/mass_storage/bulk/acm — the same thing the Windows app does before
any ADB-based step (e.g. `n3backup.py` below). Everything goes over the
existing root shell TCP connection (`192.168.60.2:4444`); no separate USB
transfer.

```sh
# 1. goggles rooted + RNDIS up (section 1)

# --arm is required: this has a real side effect on the device (the USB
# link drops and re-enumerates while the composition switches). Without
# it, n3adb.py explains this and exits without touching the goggles.
python3 n3adb.py --arm
```

What it does, in order: connects to the root shell, confirms it with `id`,
`mkdir -p`s the destination directory, writes `usb_adb.sh` via a quoted
heredoc (`cat > file <<'DELIM'` — keeps the connection alive, unlike a raw
`cat > file` + stdin-EOF, which would kill the shell session), confirms the
write with `ls -l`, `chmod 755`s it, launches it detached with
`setsid sh ... &`, closes the root-shell connection, waits 7s for the USB
gadget to reinitialize, then runs `adb devices` on the host to confirm it
switched.

> **If it hangs or fails to connect** at step 1 (connecting to
> `192.168.60.2:4444`), the most likely cause is the RNDIS interface being
> down or orphaned again (see "The interface name is not stable" in
> section 1) — re-run the `ip link set "$iface" up` / `ip addr add` block
> against the *current* `$iface` and retry `n3adb.py --arm`, rather than
> assuming the root shell itself died.

---

## 4. Backup / recovery — `n3backup.py` (unchanged)

Works over **ADB** (`adb` runs natively on Linux — install platform-tools).
The Windows app exposes ADB by switching the goggles' USB composition via
`app/tools/usb_adb.sh`, run through the root shell; `n3adb.py` (section 3)
automates exactly that from Linux. *(Untested from Linux; the video
pipeline in section 2 does not need ADB.)*

```sh
python3 n3backup.py info
python3 n3backup.py backup --out ~/n3-backups
python3 n3backup.py restore --from ~/n3-backups/n3-backup-YYYY-mm-dd_HH-MM-SS
python3 n3backup.py reboot
```

- `backup` pulls the `/vendor` mod/theme files and the `/data/local/tmp`
  loader list into a timestamped folder with a manifest.
- `restore` pushes them back. `/vendor` must be writable (root/ADB root); the
  CLI tries `mount -o remount,rw /vendor` and reports failures.
- `reboot` is the simplest recovery: nothing is installed in the boot chain, so
  the stock UI returns after a power cycle.

The 100 MB `/vendor/libew_gls.so` is skipped by default; add
`--with-theme-lib` if you want a full theme rollback.

No `/system`, verity, OTP/RPMB, or bootloader operations are performed.

---

## Files

| file | purpose |
|------|---------|
| `n3duml.py` | Linux root trigger (pyusb DUML exploit) |
| `n3live.py` | Linux receiver deployer/arm (PC→goggles video, device side) |
| `n3send.py` | Linux PC→goggles video sender (NVENC/x264) |
| `n3adb.py` | Switches the USB gadget to the adb composition (root shell → `usb_adb.sh`) |
| `n3backup.py` | ADB backup/recovery CLI |
| `crc_tables.py` | DJI DUML CRC tables (used by `n3duml.py`) |