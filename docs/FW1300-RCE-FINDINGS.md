# Firmware 1300: the `dji_blackbox` RCE is reached, but the shell never binds

Research date: 2026-12-04. Owner's device (see issue #3 for the original
report). This documents the diagnostic session that followed that issue:
what was tested, in what order, and what each result does and does not
establish. No new offset, patch or working exploit for 1300 is claimed.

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
