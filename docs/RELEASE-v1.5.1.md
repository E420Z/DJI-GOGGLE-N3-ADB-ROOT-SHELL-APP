# Release notes — v1.5.1

Published: 2026-12-04
Tag: `v1.5.1`
Asset: `N3-ROOT-v1.5.1.zip`

**Tested on DJI Goggles N3 firmware 0900 only.**

## Headline

Page copy fix for the 60 Mbps Goggles Stream route. Behaviour is unchanged from
v1.5.0.

## What changed

- The Goggles Stream page and the missing-ffmpeg help text no longer claim
  "no re-encode". They now state that the PC normalizes to a clean **60 fps**
  with NVENC (copy fallback) and serves fMP4.
- The 60 Mbps route itself is unchanged: `n3encstream` tunnels the LCDC reader
  into a second `vc8000e` at a 60 Mbps target, TCP **5573**, SPS/PPS before
  every IDR, keyframe-aligned HTTP start.

## Measured (v1.5.0 route, DJI O4 live feed)

| | |
|---|---|
| Resolution | 1920×1080 |
| Bitrate | **57.9 Mbps** (3 s pull), **58.4 Mbps** sustained through the app |
| Drops | 0 |
| PC output | CFR **60 fps** fMP4 (NVENC; copy fallback) |

## Unchanged

- PC → Goggles 1080p60 hardware tunnel and PC display auto-switch.
- No `/system`, boot, verity, partition, OTP, fuse or RF changes.
