# Release notes — v1.7.0

Published: 2026-12-04
Tag: `v1.7.0`
Asset: `N3-ROOT-v1.7.0.zip`

**Tested on DJI Goggles N3 firmware 0900 only.** Firmware 1300 is
**experimental** (one reported success after Administrator + closing DJI
Assistant 2; reproduction pending). Other builds are untested.

## Headline

First-run **firmware / Administrator / DJI Assistant 2** checks, more robust
root start, and a Goggles Stream safety fix. This release does **not** claim
whole-screen 60 Mbps while the goggles' internal recorder is running; see the
limitation below.

## What changed

### First-run environment check

- Connection → **Environment check** reads
  `dji.prop.external_version` (`01.00.09.00` = 0900), the Windows elevation
  state and any running **DJI Assistant 2** process.
- A first-run warning modal repeats the tested-firmware / close-Assistant-2 /
  run-as-Administrator guidance once per app version, and again only if issues
  remain (once per session).
- **Relaunch as administrator** (UAC) and **Close DJI Assistant 2** actions.
- Support table: [`FIRMWARE.md`](FIRMWARE.md). 0900 supported; 1300
  experimental; others untested.
- Tk fallback shows the same operational warning at startup.

### Root-start reliability

- `_ps()` now decodes PowerShell output with `errors="replace"` — fixes the
  Turkish-locale crash that made every PnP/adapter query silently return empty.
- The USB-presence check is retried briefly after `ipconfig /renew`;
  `goggles_adapter()` remains a fallback.
- Failures log `RCE diag` lines: `write_rc`, `frames`, `ack=… body=…`.
- 1300's `body=d6` is **not** chased here; it is the contributor's
  firmware/device to reproduce. The app warns and records it.

### Goggles Stream safety

- Clears a stale `/data/local/tmp/encstream_lock` on Start/Stop. A crashed UI
  used to leave the lock behind, so every later Start exited as
  “duplicate instance.”
- Preflights the goggles' always-on **Graph1 recorder/encoder**. If it owns the
  vc8000e, Start now reports a clear “turn off recording/instant replay” error
  instead of starting a second encoder and crashing the UI in
  `VC8000EVideoEnc::processBuffer`.
- See the limitation below.

## Known limitation: whole-screen 60 Mbps

The goggles' recorder/background record runs the LCDC writeback into the
**vc8000e** continuously, even when no clip is being saved. That encoded output
is not exposed as a live MDC channel (`zv900_app_liveview_chn` reads back as
YUV/empty; the app-liveview pipe is 10 Mbps; the recorder profiles are
30/40 Mbps, observed files ~17 Mbps). A second vc8000e alongside Graph1 crashes
the UI.

Consequences:

- **OSD stream** (current route) works, but while the recorder is active the
  60 Mbps second encoder is refused rather than crashing.
- To use the **60 Mbps second encoder**, stop the goggles' internal
  recording/instant replay (or reboot with it disabled), then Start.
- The guaranteed clean/whole-screen 60 Mbps route is the **passive C5 USB tap**
  (hardware analyzer); it is outside this release.

## Unchanged

- 60 Mbps target tunnel when the recorder is not holding the encoder, TCP 5573,
  NVENC CFR 60 on the PC, original recording and bitrate selector.
- PC → goggles 1080p60 hardware tunnel.
- No `/system`, boot, verity, partition, OTP, fuse or RF changes.

## Safety

- `/vendor` is remounted read-write only for a push, then read-only.
- Writes remain limited to `/vendor` and `/data/local/tmp`.
- Recover stock UI or power-cycle restores the stock UI.
