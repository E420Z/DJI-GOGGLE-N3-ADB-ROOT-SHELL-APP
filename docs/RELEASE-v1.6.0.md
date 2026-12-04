# Release notes — v1.6.0

Published: 2026-12-04
Tag: `v1.6.0`
Asset: `N3-ROOT-v1.6.0.zip`

**Tested on DJI Goggles N3 firmware 0900 only.**

## Headline

Goggles Stream gains **original-quality recording** and a **bitrate selector**,
plus an HTTP start fix. The OSD limitation is documented honestly.

## What changed

### Record original

- New **Record original** button on the Goggles Stream page.
- Saves the raw device Annex-B H.264 (no PC encode) to
  `%USERPROFILE%\Videos\N3\goggles-<timestamp>.h264`.
- Remuxes to `.mp4` with ffmpeg `-c copy` through TEMP (Windows Controlled
  Folder Access blocks ffmpeg writing directly into `Videos`).
- API: `gstream_record(on)`; `gstream_info` reports `recording`,
  `record_path`, `bitrate_mbps`.

### Bitrate control

- **Bitrate** selector on the page: 20 / 30 / 40 / 60 Mbps (default **40**).
- Applied on the next Start via `/data/local/tmp/encstream_bitrate`.
- It is a VBR target; high-detail motion can overshoot it.

### Fixes

- The HTTP endpoint no longer waits for a sync segment (which could return 503).
  Clients start from the ring and recover at the next IDR.
- The recorder's MP4 remux now succeeds.

### OSD

The stream is the LCDC **writeback**, i.e. the composited screen, so the OSD is
included. The camera is VOP plane 4 (1440×1080 YUV) and the OSD is on
gfx0/gfx1; the VOP has no exposed writeback layer mask, the lcdc reader returns
composited ARGB, `zv900_liveview_pigeon_chn` is the USB/secondary liveview (0
frames over RF), and UVC is a vendor bulk sink with no gadget configured. A
clean camera capture would need a VOP writeback mask or a decoder-output tap,
neither exposed by this firmware.

## Unchanged

- 60 Mbps target tunnel (57.9 Mbps measured with the O4 live feed), TCP 5573,
  NVENC CFR 60 on the PC, PC display auto-switch.
- No `/system`, boot, verity, partition, OTP, fuse or RF changes.
