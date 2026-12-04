# OSD-free raw video tap — what exists, what is reachable

Date: 2026-12-04. Firmware **0900** (kernel build `...-ab29024`), owner's
device, no O4 connected during the probe.

This page maps every plausible point where the liveview could be captured
**without the goggle OSD**, and says which ones are reachable from userspace.
The probe was read-only: `ls`, `cat`, `getprop`, `readlink`, `/proc` fd
inspection and `dmesg`. Nothing was claimed, reconfigured or written.

**Verdict: on this firmware there is no passive userspace tap of the clean
video.** The only shipped, stable stream is the composited LCDC writeback
(OSD included). Clean footage is available from the air unit's own recording,
or by an external USB analyzer on the internal C5 link.

## Tap points

| # | Tap point | Carries | OSD | Userspace path | Verdict |
|---|---|---|---|---|---|
| 1 | VOP **video plane 4** (1440×1080 NV12) | camera frames | no | display debug only (`/proc/display/testcmd dumpframe`) | one-shot debug, not a 60 fps stream |
| 2 | VOP **writeback plane 7** → `zv900_liveview_lcdc_chn` | composited 1920×1080 | **yes** | `OMX.dji.video_reader.mdc` | **shipped 60 Mbps route** |
| 3 | `zv900_liveview_pigeon_chn` | secondary/USB liveview | no | MDC channel | 0 frames over RF (not the camera feed) |
| 4 | decoder output (`OMX.dji.video_decoder.hevc.vc8000d`) | decoded camera | no | owned by `dji_media_server`; no second input | no tap |
| 5 | **C5 USB "MA Channel"** (iface 3, ep `0x84`) | compressed H.265, pre-decode | no | usbfs endpoint, single claimer | no **passive** tap (needs usbmon) |
| 6 | 5.8 GHz RF | encrypted OFDM | no | no IQ/ADC interface; encrypted firmware | no |

## 1. Why the display tap includes the OSD

The display controller composites before the writeback:

```
camera -> VOP video plane 4 (NV12, 1440x1080)
       -> VOP gfx0 plane 5 (1920x1080 ARGB, dji_glasses UI)
       -> VOP gfx1 plane 6 (1920x1080 ARGB, CompositorPrivT)
       -> VOP writeback plane 7 (1920x1080 rgb888-i32)
       -> zv900_liveview_lcdc_chn
       -> OMX.dji.video_reader.mdc
```

`OMX.dji.video_reader.mdc` subscribes to the **writeback**, so it receives the
blended result. Findings from the firmware/display probe:

- There is **no DRM** device and no plane-mask ioctl for the writeback.
- The only layer selection found is the panel's `bld*_uplayer_sel`, which is a
  panel/UI selector, not a writeback layer mask.
- `/proc/display/testcmd` exposes `dumpregs`, `dumpframe`, `setparam`, `print`.
  `dumpframe` is a debug frame dump, not a streaming capture node; there is no
  v4l2/DRM/dmabuf export for plane 4.
- `zv900_liveview_pigeon_chn` is the USB/secondary liveview channel, and showed
  **0 frames** with an O4 link; it is not the camera feed.
- The UVC sink is a vendor bulk protocol; the stock USB gadget has no UVC
  function (`ffs.adb`, `ffs.bulk*`, `mass_storage`, `rndis` only).

Removing the OSD without changing what the goggles show would need either a
writeback plane mask in the VOP driver or a decoder-output tap. Neither is
exposed on this build, and the VOP driver is in the kernel/`/system`.

## 2. The clean link: internal C5 USB (Sparrow2)

The O4/Sparrow2 module is an internal **USB 3 SuperSpeed (5 Gbps)** device, not
a PCIe block. It is the compressed video source, pre-decode and pre-OSD.

```
2-1  2ca3:1020  Product=C5  (DJI Sparrow2 modem, bcdDevice 4.04)
     Cfg#=1  #Ifs=11  all class ff / subclass 43 / proto 01
     If#= 3  "MA Channel"   EP 0x84 IN (bulk, 1024)  EP 0x04 OUT (bulk, 1024)
     If#= 4  "HS/SS-Data Channel"  Driver=usbfs   EP 0x85 / 0x05
     If#= 7,8,9  "HS/SS-Data Channel"  Driver=usbfs
```

- The media/MA channel is **interface 3**, bulk IN endpoint **`0x84`**, bulk
  OUT `0x04`. It carries the compressed H.265 liveview that the AP decodes.
- Interface 3 has **no kernel driver** bound (`Driver=(none)`). Interfaces
  4/7/8/9 are claimed through usbfs by vendor userspace.
- While idle, `/dev/bus/usb/002/002` is held by `dji_sdrs_agent` (1 fd) and
  `dji_sys` (3 fds), and interface 3 is unclaimed — consistent with the vendor
  media stack claiming the MA channel only while a liveview is active. The AP's
  vendor media stack is then the only reader.
- The module's `/vendor/modem_firmware/sparrow2/*` images are encrypted
  (`TBIE`/`PRAK`); the AP has no plaintext IQ or sample API. See
  [`RADIO-PROBE.md`](RADIO-PROBE.md).

The USB bus/device numbers are enumeration-dependent; do not hard-code
`002/002` beyond a single boot.

## 3. Why there is no passive userspace tap

A USB bulk endpoint delivers each transfer to **one** claimer. usbfs
(`USBDEVFS_CLAIMINTERFACE`) is an *active* claim: a second opener either fails
with `EBUSY` or detaches the media stack, which stops the liveview. The only
passive mechanism is the kernel's **usbmon** facility, and it is not present:

| Check | Result |
|---|---|
| `/sys/kernel/debug/usb/usbmon` | absent |
| `/dev/usbmon*` | absent |
| `usbmon` in `/proc/modules` or `/sys/module` | absent |
| `usbmon.ko` under `/vendor/lib/modules`, `/lib/modules` | absent (no module dir) |
| `modprobe usbmon` | fails (no `/etc/modprobe.d`, no module tree) |

Kernel tracing is also unavailable:

| Check | Result |
|---|---|
| `/sys/kernel/debug` | mounted (debugfs) |
| `/sys/kernel/debug/tracing` | absent |
| `kprobe_events` / `available_filter_functions` | absent |
| `dmesg` AVC for tracefs/debugfs | none — the files simply do not exist |

Ptrace/`/proc/<pid>/mem` of the media process is denied by SELinux, and
`/proc/kcore` / `/dev/kmem` do not exist. So there is no supported way to
*observe* the MA channel while the vendor stack reads it.

## 4. Options, with risk

| Option | Clean? | Risk | Notes |
|---|---|---|---|
| **Record on the air unit / SD card** | yes | none | The intended clean-footage path; copy after flight. |
| **Shipped Goggles Stream (writeback)** | no (OSD) | low | 60 Mbps, stable, see [`GSTREAM.md`](GSTREAM.md). |
| `/proc/display/testcmd dumpframe` on plane 4 | likely yes | low/medium | Debug one-shot; needs an active liveview; not a 60 fps stream; output path/format undocumented. Untested. |
| VOP writeback mask via display debug params | yes | medium | No documented mask; blind `setparam` experiments can black the screen (recover by power cycle). Not implemented. |
| usbfs claim of interface 3 | yes | high for the session | Steals the endpoint from the media stack → liveview freezes; still not passive; must not be done while flying. |
| **External USB 3 analyzer** inline on the C5 link | yes | invasive hardware | Electrically passive capture of the raw H.265; needs a 5 Gbps analyzer and a fixture/breakout. Only reliable clean tap found. |
| Kernel `usbmon` injection or kernel rebuild | yes | forbidden | Boot image/kernel change; out of scope. |
| RF sniff/decrypt | — | prohibited | Encrypted link, no keys, no IQ interface. |

## 5. What a future firmware would need

Any one of these would make a clean software tap possible:

- `usbmon` built in (or a loadable signed module) plus debugfs.
- A debugfs/v4l2/dmabuf export of **video plane 4** or decoder output.
- A writeback layer mask (capture plane 4 only).
- A second, documented MDC reader for the decoder output.
- A vendor bulk "media dump" channel that can be opened read-only alongside
  the live path.

Until then, the honest options are the OSD stream or the air unit's recording.

## Reproduction (read-only)

```sh
# C5 map and endpoints
sed -n '/2ca3/,/^$/p' /sys/kernel/debug/usb/devices
for i in 0 1 2 3 4 5 6 7 8 9 10; do
  d=/sys/bus/usb/devices/2-1:1.$i; [ -e "$d" ] || continue
  echo "$d $(cat $d/bInterfaceNumber) $(readlink $d/driver)"
done

# usbmon / tracing availability
ls -l /sys/kernel/debug/usb/usbmon /dev/usbmon* 2>&1
cat /proc/modules | grep -i usbmon
ls /sys/kernel/debug/tracing/kprobe_events 2>&1

# who holds the C5 usbfs node
ls -l /proc/[0-9]*/fd/* 2>/dev/null | grep 'usb/002/002'
```

The helper scripts used here are `app/state/c5_iface_probe.py`,
`c5_holder_probe.py`, `usbmon_diag.py`, `usbmon_load.py` and
`tracefs_diag.py` (read-only).

## Safety

- Never claim interface 3 while a liveview is running; it can freeze the
  goggles' video and is not a passive read.
- Do not write `/system`, the kernel, the boot image or the C5 firmware.
- `dumpframe`/`setparam` experiments can blank the display; **Recover stock
  UI** or a power cycle restores it.
- No RF transmit, jamming or decryption; see [`SAFETY.md`](SAFETY.md).
