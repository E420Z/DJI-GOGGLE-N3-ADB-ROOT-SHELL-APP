# Goggles Stream — high-bitrate 1080p video out to the PC

The goggles' **LCDC writeback** is re-encoded by a **second vc8000e** at a
60 Mbps target and sent to this PC over the USB link with no PC re-encode.
This replaces the vendor app-liveview pipe, which is capped at **10 Mbps** by a
read-only `/system` file. This is the goggles → PC direction; the PC → Goggles
page is the opposite.

Measured with a DJI O4 live feed (firmware 0900, 2026-12-04).

## What you get

| | |
|---|---|
| Resolution | 1920×1080 |
| Frame rate | ~120 buffers/s (60 Hz content, duplicated by the graph) |
| Bitrate | **57.9 Mbps** (3 s pull), **58.4 Mbps** sustained through the app; 7–13 Mbps on a static UI |
| Codec | H.264 High, level 5.2 (second vc8000e) |
| Transport | TCP 5573 over RNDIS (`192.168.60.2`) |
| PC playback | ffmpeg NVENC CFR **60 fps** normalization (copy fallback) → fragmented MP4 → loopback HTTP 8771 → MSE |
| PC encode | one NVENC generation at ~50 Mbps VBR (copy fallback if no NVENC) |
| Drops | **0** |

The encoder emits no SPS/PPS in-band, so the mod prepends the real 40-byte
sequence header (`00 00 00 01 67 64 00 34 … 00 00 00 01 68 ee 3c b0`) before
**every IDR**, and a new client starts on the next IDR.

## Architecture

```
goggles                                                        PC
─────────────────────────────────────────────────────────────────────────────
OMX.dji.video_reader.mdc                                      app/gstream.py
  channel zv900_liveview_lcdc_chn                              socket reader
        │ OMX_SetupTunnel (reader out -> encoder in)                 │
        ▼                                                             ▼
OMX.dji.video_encoder.avc.vc8000e  (second instance,          ffmpeg -c copy
  60 Mbps port-definition target, vencMode storage)           wallclock PTS
        │ 8 MB ring, SPS/PPS before every IDR                        │
        └──────────── Annex-B H.264 ── TCP 5573 ─────────────>       ▼
                                                       127.0.0.1:8771/stream.mp4
                                                                │
                                                       WebView2 page (MSE)
```

- The vendor `test.applv` properties still create the LCDC writeback channel;
  the old vendor encoder/sender path is not used.
- The mod is a **read-only consumer** of the LCDC channel. It never starts or
  stops the media pipeline.
- The page is `app/web/goggles-stream.*`; the backend is `app/gstream.py`.
- Writes are limited to `/vendor/n3encstream.so` and `/data/local/tmp`
  (`encstream_on`, `encstream.stat`). **Nothing in `/system` is touched.**

## Using it

1. Connect the goggles over USB and start the root shell (Connection page).
2. Install **ffmpeg** on the PC (see Requirements).
3. Open **Goggles Stream** → **Start stream**.
4. The first start restarts the goggles UI to load the mod (~25 s); the encoder
   graph then takes a few seconds to come up.
5. **Stop stream** removes the marker, turns the vendor liveview properties off
   and stops ffmpeg. The page can go fullscreen (button, double-click or `F`).

The status file `/data/local/tmp/encstream.stat` reports what the mod did:
`client`, `frames`, `bytes`, `dropped`, `sent`.

## Recording and bitrate

- **Record original** saves the raw device Annex-B (no PC re-encode) to
  `%USERPROFILE%\Videos\N3\goggles-<timestamp>.h264`, then remuxes it to a
  `.mp4` with ffmpeg (`-c copy`). The remux is written through TEMP because
  Windows Controlled Folder Access blocks ffmpeg from writing directly into
  `Videos`.
- **Bitrate** selects the goggles encoder target: 20/30/40/60 Mbps (default
  40). The value is written to `/data/local/tmp/encstream_bitrate` and applied
  on the next Start. It is a VBR target; high-detail motion can overshoot it.
- If the O4 overheats, the camera link (and the stream) can freeze; the goggles
  screen freezes too because the display pipe is upstream of the encoder.

## OSD limitation

The stream is the **LCDC writeback** (`zv900_liveview_lcdc_chn`), which is the
composited screen, so the goggles OSD is included. The camera itself is VOP
**plane 4 (1440×1080 YUV)**; the OSD/UI is on **gfx0/gfx1**, blended by the VOP
before the writeback. There is no exposed writeback layer mask (only panel
`bld*_uplayer_sel`), the `video_reader.lcdc` component returns the composited
ARGB, `zv900_liveview_pigeon_chn` is a **legacy Pigeon RF-modem channel**
(old goggles; not N3 Sparrow2) and was **unfed in a live O4 test (0 frames)**,
and the UVC sink is a vendor bulk protocol with no UVC gadget configured.
Removing the OSD while keeping it on the goggles would need a VOP writeback
plane mask or a decoder-output tap, neither exposed by this firmware. The clean
compressed H.265 does exist earlier in the chain, on the internal C5/Sparrow2
USB **interface 3 "MA Channel"**, but that bulk endpoint has a single
userspace claimer and the kernel has no `usbmon` or kprobes, so there is no
passive tap. The full tap-point audit, the options (air-unit recording,
external USB 3 analyzer) and their risk are in
[`RAW-VIDEO-TAP.md`](RAW-VIDEO-TAP.md).

## Internal recorder / encoder conflict

The goggles' recorder/background record runs the LCDC writeback into the
**vc8000e** continuously (media-server `Graph1`), even when no clip is being
saved. That encoder is not exposed as a live MDC channel:

- `zv900_app_liveview_chn` reads back as YUV/empty (0 frames), not H.264;
- the app-liveview pipe is capped at **10 Mbps**;
- the recorder profiles are 30/40 Mbps (observed files ~17 Mbps), not 60.

A second vc8000e instance alongside Graph1 crashes the UI in
`VC8000EVideoEnc::processBuffer+2844`. Goggles Stream therefore preflights the
recorder: if Graph1 is producing frames, Start refuses with a clear "turn off
recording/instant replay" message instead of taking the headset down. To use
the 60 Mbps second encoder, stop the goggles' internal recording/instant
replay (or reboot with it disabled); otherwise use the OSD stream or the
passive C5 USB tap.

## Direct-VENC whole-screen mode (experimental)

`N3_GSTREAM_MODE=lcd` (or `gstream_set_mode("lcd")`) switches to a different
device path that does not open an OMX encoder at all:

```
zv900_liveview_lcdc_chn -> n3lcdcfeed (OMX reader) -> lcdc.fifo
  -> /system/bin/e3t_venc_test (own /dev/venc core, 60 Mbps)
  -> lcdc_out.fifo -> busybox nc -l -p 5573 -> PC
```

The vendor tool takes YUV420SP at **stride 2048**, 1920x1080, 60 Mbps, and
writes Annex-B H.264. Because it uses the separate `/dev/venc*` devices, it
runs while Graph1 keeps encoding the same writeback: **no
`VC8000EVideoEnc::processBuffer` crash**, and the whole composited screen
(OSD included) is in the stream.

Known limit: with Graph1 still running, the two encoders share the video
pipeline and the direct VENC measured only **~13 fps** (Graph1 dropped to
~16-20 fps). The mode is therefore not the default yet; it needs Graph1
stopped (or a hardware tap) to reach 60 fps. Input FIFO, output FIFO, TCP and
the 60 Mbps H.264 output are proven on firmware 0900.

The feeder source is `mods/h264/lcdcfeed.c`; build it with
`sdk/build.ps1 -Src ..\mods\h264\lcdcfeed.c -Out ..\mods\h264\n3lcdcfeed.so`.
It writes only `/vendor/n3lcdcfeed.so` and `/data/local/tmp`.

## Measured

Live O4 feed, 3 s module pull:

```
pulled 12 073 820 bytes = 32.2 Mbps at ~62 fps
pulled 21 712 857 bytes = 57.9 Mbps at ~119 fps
nal: slice 261, IDR 96, SPS 96, PPS 96
```

App path (ffmpeg + HTTP), 6 s sample:

```
state=live fps=121.1 kbps=58410 frames=1320 dropped=0
mp4 rate 195200000/1628041 = 119.9 fps (wallclock)
```

The earlier static-UI stream measured 7–13 Mbps at the same 60 Mbps target, so
the bitrate follows the content up to the target.

## Latency

The first build fragmented the MP4 only at keyframes (`frag_keyframe`), so the
muxer could hold a whole GOP (~0.8 s) before the browser saw anything. The
current pipeline:

- **`-movflags +frag_every_frame`** — one `moof`/`mdat` per frame, plus
  `-flush_packets 1`.
- **8 MB ring** on the goggles and **8 MB `BOX_CAP`** on the PC.
- **`TCP_NODELAY`** on both sockets.
- **`-use_wallclock_as_timestamps 1`** + `fps=60` + NVENC on the PC, so the
  fMP4 is a clean CFR 60 stream even though the graph alternates between 60
  and ~120 buffers/s. Without NVENC it falls back to `-c copy` with wallclock
  timestamps.
- MSE keeps **0.12 s** behind the live edge and jumps when it falls more than
  **0.6 s** behind.

## Why the vendor pipe stopped at 10 Mbps

`/system/etc/app_liveview_pipe.json` (read-only) builds:

```
LCDC writeback -> OMX.dji.video_reader.mdc -> vc8000e (bitRate 10000000)
               -> OMX.dji.iv_renderer.avc.mdc_sender -> zv900_app_liveview_chn
```

`bitRate` is a literal in `/system`; this project never writes `/system`
(dm-verity mode 2, no unbrick). The new route therefore uses a second encoder.

## The tunnel

`mods/h264/encstream.c` (`n3encstream.so`) is the shipped route:

- Opens a second `vc8000e` and sets output port 1 `nBitrate=60000000`, mode 0
  (storage). The target survives Idle (read back 60000000).
- Subscribes `OMX.dji.video_reader.mdc` to `zv900_liveview_lcdc_chn` (stride
  2048) and **tunnels** the reader output into the encoder
  (`OMX_SetupTunnel(reader, out, encoder, 0)`). Manual YUV copies crash
  `VC8000EVideoEnc::processBuffer`.
- Prepends the 40-byte vendor SPS/PPS before every IDR, starts each client on an
  IDR, and serves Annex-B on TCP 5573 from an 8 MB ring.
- Runtime `OMX_IndexParamVideoBitrate` (setConfig, CBR) reaches
  `duss_hal_venc_set_ratectrl` but fails with `0x80001001`; the port definition
  is the working path (the same field the vendor `PipeBuilder` sets).
- Live O4 feed: **57.9 Mbps** (3 s pull) and **58.4 Mbps** sustained through
  the app, **0 drops**. Static UI: 7–13 Mbps at the same target.
- The graph emits ~120 buffers/s for 60 Hz content (duplicates). Frame-rate
  config (`0x06000012`) and the AVC intra period return `0x80001006`, so the PC
  normalizes to CFR 60 with NVENC (copy fallback).
- Decoder → encoder transcode proof: 26.9 MB in 3 s (~71 Mbps) before a
  `processBuffer` crash. Proof only; the reader tunnel is the stable path.

## Requirements

- Root shell (the mod is preloaded into `dji_glasses`).
- **ffmpeg** on the PC, in `PATH`, in `tools\ffmpeg.exe`, or via
  `FFMPEG=C:\path\to\ffmpeg.exe`. Without it the page explains what is missing
  and will not start a session.
- The mod source is `mods/h264/encstream.c`; build it with
  `sdk/build.ps1 -Src ..\mods\h264\encstream.c -Out ..\mods\h264\n3encstream.so`.

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| “No listener on 5573” | The mod is not in the UI or the graph failed. Press Start again (it restarts the UI), or check `grep n3encstream /proc/$(pidof dji_glasses_patched)/maps`. |
| "internal recorder/encoder is running" | The goggles' always-on recorder/background encoder owns the vc8000e. Turn off recording/instant replay in the goggles, then Start. The second 60 Mbps encoder cannot coexist with it. |
| Direct-VENC mode runs at ~13 fps | Graph1 keeps encoding the same LCDC writeback, so both encoders share the pipeline. Stop the goggles' background recorder, or use the C5 hardware tap. |
| “ffmpeg was not found” | Install ffmpeg or set `FFMPEG`. |
| Black video | The stream starts on an IDR. With no live feed the LCDC channel is black by design. |
| Video freezes, stats stop | The USB link dropped; press Stop then Start. Props are reset on stop. |
| Props left at 1 | The app crashed mid-session. Run `setprop test.applv.func.on 0; setprop test.applv.enable 0` from Root Shell, or reboot. |
| UI looks wrong after a start | **Recover stock UI** on Connection; nothing is installed in the boot chain. |

## Safety

- Read-only tap of a channel `media_server` already writes; the mod does not
  start, stop or reconfigure the pipeline.
- `/vendor` is remounted read-write only for the push, then read-only again.
- `Stop stream` always removes the marker and clears the vendor properties.
- If the screen goes black, use **Recover stock UI** or power-cycle the goggles.
- No `/system`, verity, partition, OTP or radio writes.
