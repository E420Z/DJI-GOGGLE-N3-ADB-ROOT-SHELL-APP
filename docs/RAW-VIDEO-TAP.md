# OSD-free raw video tap — what exists, what is reachable

Date: 2026-12-04. Firmware **0900** (kernel build `...-ab29024`), owner's
device, no O4 connected during the probe.

This page maps every plausible point where the liveview could be captured
**without the goggle OSD**, and says which ones are reachable from userspace.
The probe was read-only: `ls`, `cat`, `getprop`, `readlink`, `/proc` fd
inspection and `dmesg`. Nothing was claimed, reconfigured or written.

**Verdict: on this firmware there is no passive userspace tap of the clean
video, and the custom `wlvdec` software pipeline is blocked by a vendor
component crash.** The only shipped, stable stream is the composited LCDC
writeback (OSD included). Clean footage is available from the air unit's own
recording, or by an external USB analyzer on the internal C5 link.

## Tap points

| # | Tap point | Carries | OSD | Userspace path | Verdict |
|---|---|---|---|---|---|
| 1 | VOP **video plane 4** (1440×1080 NV12) | camera frames | no | display debug only (`/proc/display/testcmd dumpframe`) | one-shot debug, not a 60 fps stream |
| 2 | VOP **writeback plane 7** → `zv900_liveview_lcdc_chn` | composited 1920×1080 | **yes** | `OMX.dji.video_reader.mdc` | **shipped 60 Mbps route** |
| 3 | `zv900_liveview_pigeon_chn` | legacy "Pigeon" RF modem channel (old goggles), **not N3 Sparrow2** | no | MDC channel | unfed on N3: 0 frames (tested) |
| 4 | decoder output (`OMX.dji.video_reader.wlvdec` inside the liveview pipe) | decoded camera | no | owned by `dji_media_server`; no second input | no tap |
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
- `zv900_liveview_pigeon_chn` is the **legacy "Pigeon" RF-modem channel**
  (old goggles), not an N3 camera path; it showed **0 frames** with the O4
  live and is unfed on N3. See section 3.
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
- The vendor pipe reads it with **`OMX.dji.video_reader.wlvdec`**
  (`/system/etc/latency_first_lvpipe.json`): `wl_port_id 0`, `usb_ep_in 132
  (0x84)`, `usb_ep_out 4`, `usb_vid 11427 (0x2ca3)`, `usb_pid 4128 (0x1020)`,
  `usb_interface 3`, `usb_recv_len 2040`, `input_fmt h265`. The media server
  claims the interface via usbfs while live.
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

## 3. The legacy pigeon channel — tested, not usable

"Naming": **Pigeon** is the RF modem in the older DJI goggles; the N3 uses
**Sparrow2** (the `C5` USB device). The N3 `latency_first_lvpipe.json` still
contains a legacy branch:

```
OMX.dji.video_splitter.yuv port 2
  -> OMX.dji.camera_2d.lazymode
  -> OMX.dji.iv_renderer.yuv.mdc_sender
  -> zv900_liveview_pigeon_chn
```

Live test with an O4 (2026-12-04):

- Plane 4: **1440×1080 yuv420sp, ~59.94 fps**.
- Reader URI accepted; output port **1920×1080, stride 2048, fmt 21**
  (YUV420SP).
- Tunnel, Idle and Executing all succeeded; the PC client connected.
- **0 frames / 0 bytes in 3 s**; plane 4 kept running, so the display was
  untouched.

The channel name is a leftover; the node is not fed on N3. Do not point the
stream at it. The actual N3 clean source is `wlvdec` on C5 interface 3, which
the media server claims exclusively.

## 4. Second `wlvdec` reader / custom pipeline — blocked (vendor crash)

The only software route to clean 1080p with the OSD intact was to take over
the C5 reader (`OMX.dji.video_reader.wlvdec`) and feed both the display and a
second encoder. The prerequisite is a second reader alongside the media
server. We tested it on the bench (O4 unplugged, 2026-12-04):

- `OMX_GetHandle` for `wlvdec` **succeeded**; URI and the 1920×1080 /
  stride 2048 / YUV420SP port definition were accepted; buffers allocated.
- On the **Idle** transition the vendor component crashed the UI process:

```
Fatal signal 11 (SIGSEGV), fault addr 0x0
Abort message: 'Can't get mb_channel, the rmlsync channel attr is not enabled'
#02 wl_prot_vdec_create+1600
#03 init_wl_ctx+436
#04 duss_wl_create_channel+348
#05 dji::WlVdecSource::init()+176
```

The component needs the vendor **`rmlsync` / `mb_channel`** context that the
media server sets up; a normal UI/mod process does not have it. Starting it
crashes the UI (recoverable by restarting the stock UI). Consequences:

- A second reader is **not possible**.
- A custom pipeline would need vendor-internal `rmlsync` state or code
  injection into the media server — out of scope and unsafe.
- **Do not run the probe.** The source is kept only as evidence:
  [`research/wlvprobe.c`](research/wlvprobe.c).

Verdict: the clean-1080p software route is blocked on this firmware. Use the
passive C5 USB tap, the air unit's recording, or the OSD stream.

### Encoder input experiments (all blocked)

Trying to feed plane 4 straight to the on-goggles encoder also failed:

| Attempt | Result |
|---|---|
| Manual YUV buffers → `vc8000e` | `SIGSEGV` in `VC8000EVideoEnc::processBuffer+2844` |
| Plane → `mdc_sender` → reader → encoder | `mdc_sender` stays at 176×144; `OMX_AllocateBuffer` fails `0x80001000`; `OMX_UseBuffer` accepts but expects a tunnel |
| Plane → `camera_2d.lazymode` → tunnel → encoder | filter stays at 1024×768; manual buffers hang/crash |
| `codec-h264e` / `codec-h265e` / V4L2 `hout*` | internal to the camera stack / no encoder M2M API |

The encoder only accepts buffers produced inside the vendor pipe — it needs
the vendor's buffer metadata, not just pixels. The USB gadget is also currently
**high-speed (USB 2)**; raw 1440×1080@60 needs ~1.1 Gbps, so even a raw PC path
requires USB 3 SuperSpeed. Clean 1080p60 therefore needs the passive C5 USB tap
(or the air unit's own recording).

## 5. Why there is no passive userspace tap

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

## 6. Options, with risk

| Option | Clean? | Risk | Notes |
|---|---|---|---|
| **Record on the air unit / SD card** | yes | none | The intended clean-footage path; copy after flight. |
| **Shipped Goggles Stream (writeback)** | no (OSD) | low | 60 Mbps, stable, see [`GSTREAM.md`](GSTREAM.md). |
| `/proc/display/testcmd dumpframe` on plane 4 | likely yes | low/medium | Tested: `path` writes one frame, `dir` writes `num` files; ~6 fps, not a 60 fps stream. |
| VOP writeback mask via display debug params | yes | medium | Not exposed: `print` is unimplemented and `setparam` has no writeback source/layer control. Register poking is guesswork. |
| Custom `wlvdec` pipeline / second reader | yes | **blocked** | Crashes `WlVdecSource::init` (`Can't get mb_channel, the rmlsync channel attr is not enabled`). Do not attempt. |
| usbfs claim of interface 3 | yes | high for the session | Steals the endpoint from the media stack → liveview freezes; still not passive; must not be done while flying. |
| **External USB 3 analyzer** inline on the C5 link | yes | invasive hardware | Electrically passive capture of the raw H.265; needs a 5 Gbps analyzer and a fixture/breakout. Only reliable clean tap found. |
| Kernel `usbmon` injection or kernel rebuild | yes | forbidden | Boot image/kernel change; out of scope. |
| RF sniff/decrypt | — | prohibited | Encrypted link, no keys, no IQ interface. |

## 7. What a future firmware would need

Any one of these would make a clean software tap possible:

- `usbmon` built in (or a loadable signed module) plus debugfs.
- A debugfs/v4l2/dmabuf export of **video plane 4** or decoder output.
- A writeback layer mask (capture plane 4 only).
- A second, documented MDC reader for the decoder output.
- A vendor bulk "media dump" channel that can be opened read-only alongside
  the live path.

Until then, the honest options are the OSD stream, the air unit's recording,
or the passive C5 USB tap.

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
