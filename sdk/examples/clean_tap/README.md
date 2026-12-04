# OSD-free clean tap — reference and limits

This example documents the **clean (pre-OSD) video points** on the N3 and why
there is no supported userspace capture API on firmware 0900. Constants are in
[`n3_clean_tap.h`](n3_clean_tap.h); the full investigation is in
[`docs/RAW-VIDEO-TAP.md`](../../../docs/RAW-VIDEO-TAP.md).

**There is no header-only capture path here.** The shipped SDK route is
[`../tunnel_stream/`](../tunnel_stream/), which is the composited LCDC
writeback (OSD included).

## Where the clean video is

```
O4 / Sparrow2 (C5) --USB3 5 Gbps--> AP
    interface 3 "MA Channel", bulk IN 0x84, compressed H.265   <- clean
        -> AP decoder (OMX.dji.video_decoder.hevc.vc8000d)     <- clean
            -> VOP video plane 4 (1440x1080 NV12)              <- clean
                -> VOP gfx0/gfx1 blend (OSD/UI)                <- OSD from here
                    -> VOP writeback plane 7
                        -> zv900_liveview_lcdc_chn             <- shipped stream
```

| Point | Clean | Reachable |
|---|---|---|
| C5 interface 3 (H.265) | yes | only by the single usbfs/media claimer; no usbmon |
| Decoder output | yes | owned by `dji_media_server`; no second input |
| Video plane 4 | yes | no capture/export node; `dumpframe` is a one-shot debug |
| Writeback plane 7 | no | `OMX.dji.video_reader.mdc` (shipped) |

## Why usbfs does not help

The MA channel is a bulk endpoint: each transfer goes to one claimer.
`USBDEVFS_CLAIMINTERFACE` on interface 3 is an **active** claim — it competes
with the vendor media stack and stops the liveview. Passive observation needs
`usbmon`, which this kernel does not build or ship:

- no `/sys/kernel/debug/usb/usbmon`, no `/dev/usbmon*`
- no `usbmon` module in `/proc/modules`, `/sys/module` or `/vendor/lib/modules`
- no tracefs/kprobes (`kprobe_events`, `available_filter_functions` absent)

## Options

1. **Shipped tunnel** — LCDC writeback, 60 Mbps, OSD included, stable.
2. **Air-unit recording** — the clean-footage path; copy the file after flight.
3. `/proc/display/testcmd dumpframe` — debug one-shot of a display plane; needs
   a live feed, not a 60 fps stream, format/path undocumented. Untested.
4. **External USB 3 analyzer** inline on the C5 link — electrically passive and
   the only reliable clean capture found; invasive hardware, out of SDK scope.
5. usbfs claim, kernel `usbmon` injection, or boot/policy changes — active,
   forbidden, or both.

## If a future firmware exposes a tap

- Watch the C5 bus with usbmon, filter interface 3 endpoint 0x84.
- Capture first; validate framing/Annex-B offline with ffmpeg.
- Never claim the interface while the vendor liveview is running.
- Keep the writeback tunnel working as the fallback.

## Safety

- No device writes are required to use these constants.
- Do not write `/system`, the kernel, the boot image or the C5 firmware.
- Do not claim C5 interface 3 on a flying/active unit.
- No RF transmit or decryption. See [`docs/SAFETY.md`](../../../docs/SAFETY.md).
