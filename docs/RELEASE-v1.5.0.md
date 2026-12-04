# Release notes — v1.5.0

Published: 2026-12-04
Tag: `v1.5.0`
Asset: `N3-ROOT-v1.5.0.zip`

**Tested on DJI Goggles N3 firmware 0900 only.**

## Headline

**Goggles → PC now streams at up to 60 Mbps** (measured **57.9 Mbps**) by
replacing the vendor 10 Mbps app-liveview pipe with a second `vc8000e` fed from
the LCDC writeback.

## What changed

### Goggles Stream rebuilt

- The LCDC reader (`zv900_liveview_lcdc_chn`) is **tunnelled** into a second
  `vc8000e` with `OMX_SetupTunnel`; manual YUV copies crash the vendor encoder.
- New mod `mods/h264/encstream.c` (`n3encstream.so`): 60 Mbps port-definition
  target, storage mode, Annex-B on **TCP 5573**, SPS/PPS before every IDR, IDR
  start per client, 8 MB ring, `/data/local/tmp/encstream.stat`.
- The vendor `test.applv` properties still create the LCDC channel; the old
  encoder/sender path is no longer used.
- App `app/gstream.py`: deploys/arms `n3encstream`, connects to 5573, ffmpeg
  **NVENC CFR 60 normalization** with wallclock input timestamps (copy
  fallback if NVENC is absent), keyframe-aligned HTTP start, 8 MB `BOX_CAP`,
  device-stat fps.
- Page copy, API, `docs/GSTREAM.md`, README and the SDK updated. New
  `sdk/examples/tunnel_stream/` + `n3_tunnel_stream.h`.

### Measured (DJI O4 live feed)

| | |
|---|---|
| Resolution | 1920×1080 |
| Bitrate | **57.9 Mbps** (3 s pull), **58.4 Mbps** sustained in the app |
| Drops | 0 |
| Static UI | 7–13 Mbps at the same target |
| Frame buffers | ~120/s for 60 Hz content (duplicates) |

The transcode proof (`enctranscode.c`) produced 26.9 MB in 3 s (~71 Mbps)
before a `processBuffer` crash; it is a research probe, not shipped.

### Notes

- The encoder emits no SPS/PPS in-band; the mod prepends the real 40-byte
  `vc8000e` header before every IDR.
- Runtime `OMX_IndexParamVideoBitrate` (`0x06000004`, SetConfig, CBR) reaches
  `duss_hal_venc_set_ratectrl` but returns `0x80001001`; the port definition is
  the working path.
- Frame-rate config and the AVC intra period return `0x80001006`, so the PC
  normalizes to CFR 60 with NVENC instead of a fixed `-framerate`.
- While streaming, the goggles show the app-liveview feed. With no camera
  source that is a black screen; **Stop** / **Recover stock UI** restores it.

### Unchanged

- PC → Goggles 1080p60 hardware tunnel (H.264/H.265) and PC display
  auto-switch (v1.4.1).
- No `/system`, boot, verity, partition, OTP, fuse or RF changes.
