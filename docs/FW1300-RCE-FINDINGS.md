# Firmware 1300: the `dji_blackbox` RCE works (uid 0 confirmed), after fixing three app-side bugs

Research date: 2026-12-04. Owner's device (see issue #3 for the original
report). This documents the diagnostic session that followed that issue:
what was tested, in what order, and what each result does and does not
establish. **Update (same day): after the app-side fixes in section 4
and running as Administrator, the root shell bound successfully —
see section 6. The sections below were written before that success and
are kept for the record; read section 6 for the current conclusion.**

**Firmware note:** sections 1-6 were captured while the device was on
**01.00.1300**, per the owner's own report at the time. The device was
then **downgraded to 01.00.0900** (the firmware the upstream tool was
actually built and tested against) before the debugging in section 7.
Section 7's `enable_adb()`/`push_file()` issue therefore reproduces on
**0900 itself** - the firmware this tool's exploit path was written
for - not only on the untested 1300. That makes it a bug in the tool
independent of the 1300 investigation above, not a firmware-version
mystery. Sections 1-6 stay as a record of what was observed on 1300;
do not read section 7's failure as more evidence about 1300 specifically.

## Summary

On firmware **01.00.1300**, the `dji_blackbox` log-export handler at
`dst=0x5D cs=0x19 cid=0x31` is reachable and responds correctly to a
plain, non-injecting probe string. A string containing a shell
metacharacter (`;`) is accepted at the protocol level (`ack=0xc0`) but
the injected command does not run: no marker file is created, and no
listener ever binds on port 4444, even after a full sweep of every
subnet this project's static-fallback logic tries. This points at the
**injection itself being rejected on 1300**, not at a shifted command
table or a network/USB problem.

## 1. The original symptom (issue #3)

`ack=0xc0 body=0xd6` when sending the shell-spawn payload, with the RNDIS adapter stuck on an
APIPA address (no DHCP lease) and no listener found on any swept subnet.
`body=0xd6` is not one of the response codes documented for firmware
0900 (`docs/ROOT-EXPLOIT.md` lists `00`,
`e8`, `e0`, `d7`).

## 2. Is the command table shifted? (cmd_id sweep)

Firmware 1100 and 1300 repackage their system image behind a `UFIE`
encrypted container instead of the plain image used by 0112 through
1000 (noted independently by a third-party N3 research pack; see
references below). That means nobody has statically unpacked the 1300
`dji_blackbox` binary to confirm its command table layout, so a shifted
`cid` for the same handler was a reasonable first hypothesis.

A read-only sweep of `cid` in `0x1D`-`0x45` (`cid=0x31` plus/minus 20),
using only the non-injecting probe string, was sent to the live
device. Every `cid` in that range answered `e0` ("no handler here")
except two: `0x31` itself, which answered `e8` (the documented 0900
code for "the benign command ran literally, no SD card"), and `0x35`,
which answered an unrelated, unidentified code and was not pursued.

**Conclusion: the handler did not shift.** `cid=0x31` is still the
right slot on 1300, and it still runs the probe string literally. This
rules out the table-shift hypothesis for the specific range tested.

Script: `exploit/probe_cmdid_sweep.py`.

## 3. Is the injected command itself rejected?

The plain probe string answers `e8`. The injection string used by the
marker test (a semicolon followed by a redirect into a file under
`/blackbox/system/`) answers `0xd6`, and a follow-up read of that path
confirms the file was not created. Same destination, same `cid`, only
the payload content differs.

**Working hypothesis: 1300 added input validation against shell
metacharacters in this handler**, rather than (or in addition to) any
offset change. This is a hypothesis, not a confirmed patch: the exact
trigger (the semicolon specifically, a general metacharacter filter, or
something else about the longer string) has not been isolated. A
candidate isolation script exists (`exploit/probe_payload_sweep.py`,
a short no-op-only list: plain length, `.`, `/`, space, `;`, `|`, `&`,
`&&`, `$()`, backtick, redirection) but has not been run on this
device yet; its result is the natural next entry in this report.

Scripts: `exploit/pwn_ext_echo.py` (marker test used here),
`exploit/probe_payload_sweep.py` (written, not yet run).

## 4. Ruling out network and USB as the cause

Three separate app-side problems were found and fixed on this device
during the same session (all already merged to this branch):

1. A one-shot USB-presence check right after `ipconfig /renew` could
   read empty for a moment while Windows' PnP state was mid-transition,
   wrongly reporting "No DJI N3 on USB" before ever sending the
   payload. Fixed by retrying that check briefly before giving up
   (`app/n3ctl.py`, `_n3_usb_devices_settled`).
2. `_ps()` decoded PowerShell's stdout/stderr with the system's default
   locale codec in strict mode. On a Turkish Windows install, DJI's own
   USB device class names (which the OS itself localizes, e.g. "USB
   Composite Device") contain a byte that codec cannot decode, crashing
   the capture thread on every call and making every PnP/adapter query
   silently return empty. Fixed with `errors="replace"` in `_ps()`.
3. **DJI Assistant 2 was itself holding USB interface 4**
   (`cannot claim iface 4`), blocking every root-shell attempt
   regardless of firmware. Closing DJI Assistant 2's background
   service (not just its window) released the interface.

With all three fixed and the app run as Administrator, "Start root"
reached the real failure path: the RCE payload is sent (`ack=0xc0` on
both the minimal and the full DUML init), the RNDIS adapter comes up,
and the app's static-fallback logic successfully adds and sweeps three
full `/24` subnets (`192.168.60.0/24`, `192.168.42.0/24`,
`192.168.137.0/24`, about 750 addresses total) for port 4444. No
listener is found on any of them.

**Conclusion: this is not a network, permissions or USB-contention
problem.** Every known candidate subnet was reachable and fully swept;
the payload reaches the device and is acknowledged; nothing ever binds
port 4444. That leaves the firmware-side handler as the remaining
variable, consistent with section 3.

## 5. What this does and does not establish

Established:
- `cid=0x31` is still the correct, unshifted handler slot on 1300.
- The handler runs a non-injecting string literally (documented `e8`).
- A semicolon-based injection string is rejected (`0xd6`) at the same
  slot, and no file is created.
- The failure is reproducible with the network layer fully ruled out
  (three subnets, full sweep, Administrator privileges).

Not established:
- The exact character or property that triggers the rejection.
- Whether this is a deliberate security patch or an unrelated side
  effect of the 1300 `dji_blackbox` rebuild.
- Any working injection string, offset, or alternate RCE path for 1300.

## References

- Original report: issue #3.
- `docs/ROOT-EXPLOIT.md` — the 0900 write-up this handler and its
  documented response codes come from.
- `docs/ADB-ROOT.md` — the ack=c0 / RNDIS troubleshooting notes this
  session extended.
- Third-party UFIE/version-matrix observation: Zethrus's N3 knowledge
  pack, `docs/research/n3/N3_VERSION_MATRIX.md` in
  `AndriiShramko/shramko-goggles-link` (community measurement, not
  reproduced here).

## 6. Update: the root shell bound successfully

After all three app-side fixes in section 4 were applied and the app
was run as **Administrator**, a later "Start root" attempt produced:

```
Trying 192.168.60/24 on 'Ethernet 3'...
Scanning for the root shell: 192.168.60.2, 192.168.60.129
Sweeping 192.168.60.1-254 on 'Ethernet 3' for port 4444...
Root shell found at 192.168.60.2:4444.
Root shell is up: 192.168.60.2:4444 (uid 0, dji_services).
```

This is the same success signature documented for 0900 in
`docs/ROOT-EXPLOIT.md`. The App UI's own setup checklist also shows
"Start root" complete and moves on to "Enable ADB".

### What this changes

The earlier sections' framing ("the shell never binds",
"injection itself being rejected") was accurate for the specific runs
they describe, but **was not the device's permanent state**. The
dji_blackbox RCE does work on 1300. The failures in sections 1–4 are
now better explained as a mix of:

- Not running as Administrator, so the static-subnet fallback
  (`New-NetIPAddress` on `192.168.60.1`) could never actually be set,
  which left only the APIPA/169.254 addresses to scan — and this
  device's real shell address was the static `192.168.60.2` subnet,
  not an APIPA one.
- The three app bugs in section 4 (USB-presence race, Turkish-locale
  decode crash, DJI Assistant 2 holding the USB interface), any one of
  which alone was enough to stop the flow before the payload, or
  before the static-subnet step, ever ran.
- Possible device-side state (the exporter's documented idle/dedup
  logic in `docs/ROOT-EXPLOIT.md`) causing an intermittent `d6` on some
  attempts independent of firmware version — this was not isolated
  before the working run above, and should not be assumed fixed.

### What is still open

- The `0xd6` responses seen earlier in this session (sections 1 and 3)
  are not retracted; they were real captures. Whether they were
  a transient exporter state, a side effect of the three app bugs
  interacting with retries, or something else specific to certain
  payload strings, is **not resolved** by this one success. The
  payload-content sweep (`exploit/probe_payload_sweep.py`) is still
  worth running to settle that question properly.
- This was one successful run. Reproducing it (fresh power-on,
  Administrator mode, DJI Assistant 2 closed, current `app/n3ctl.py`)
  would confirm it is reliably repeatable rather than a one-off.

**Practical takeaway for this issue: running N3 ROOT as Administrator,
with DJI Assistant 2 fully closed, got a working root shell on
firmware 1300.** That is the fix to lead with; the `d6`/table-shift
investigation above was valuable diagnostic work but turned out not to
be the actual blocker.

## 7. `enable_adb()` / `push_file()`: debugging gotchas to not repeat

After root worked, the next step ("Enable ADB") still failed with
`[WinError 10061] ECONNREFUSED` on `push_file()`'s file transfer. Most
of the time spent chasing this went into two self-inflicted dead ends
in the *manual diagnostic commands*, not in the app code. Recording
them here so a future session does not repeat the same detour.

**Gotcha 1 - backgrounding a process without redirecting its stdin
hangs an interactive root-shell session.** `app/exploit/root_shell.py`
gives an interactive, non-tty shell over the same TCP socket used for
every typed command and its output. Typing something like:

```
setsid /system/xbin/busybox nc -ll -p 9011 -e /system/bin/sh &
```

(no `</dev/null`) appears to background correctly (the shell returns),
but the new `nc` process inherits fd 0/1/2 - the *same* socket the
interactive session is reading/writing on. Every later typed command
then silently goes nowhere (no hang at the OS level, just input/output
racing between two processes sharing one fd). This was mistaken for a
device-level hang across several retries (with/without `setsid`,
with/without `-e`, with/without `(...)` grouping - none of that
mattered). A control test proved plain `&` backgrounding itself is
fine (`sleep 30 &; echo after` returns immediately). The fix for any
manual test over `root_shell.py` is the same full redirection
`push_file()`'s actual code already uses:
`</dev/null >file 2>/dev/null &`. With that, backgrounding returns
immediately and the session stays responsive - confirmed on-device.

**Gotcha 2 - `echo started` after `(cmd &)` only proves the shell
accepted the backgrounding syntax, not that the backgrounded process
actually bound its port yet.** `push_file()` runs the nc-receiver start
command through `run_root()`, which opens a *new* TCP connection per
call, sends the command, waits for a marker, then closes that
connection (`app/n3ctl.py` `run_root()`, ~L524-553) - the receiver
itself is protected from that connection closing by `setsid`, so that
part is fine. But the shell's `echo started` runs right after
`(setsid busybox nc -l -p PORT ... &)`, before `nc` has necessarily
called `bind()`/`listen()`. `push_file()` then only waits a fixed
`time.sleep(0.6)` before connecting. If `nc` has not bound yet, or if a
stale listener from an earlier failed attempt is already holding that
port (its own stderr is sent to `/dev/null`, so any `nc` bind failure
is silent), `echo started` still prints and gives no signal either way.

**How to actually tell which is happening, instead of guessing:**
run the exact command `push_file()` sends, then independently check
with `netstat -tlnp | grep <port>` on the device over the same
interactive root shell:

```
setsid /system/xbin/busybox nc -l -p 9010 > /data/local/tmp/push_test.bin 2>/dev/null </dev/null &
echo started
netstat -tlnp 2>/dev/null | grep 9010
```

If `netstat` shows `LISTEN` on that port, the receiver is up and a
Python-side `ECONNREFUSED` has to be something else (wrong port/host,
a stale process from a previous run still holding the file open, or
the PC-side app still running the pre-fix code - Python does not
reload an edited module in an already-running process, so any app-code
fix needs a full restart of the app, not just retrying the button).
If `netstat` shows nothing, the receiver never bound and the fixed
`0.6s` wait (or a stuck/missing binary) is the next thing to check -
not a network or firmware-level cause.

**Status:** this section records the debugging method, not a
confirmed root cause for the `ECONNREFUSED` yet. The `netstat` test
above is the next concrete step before any further code change to
`push_file()`/`enable_adb()`.
