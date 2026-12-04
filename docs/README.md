# Documentation

| File | What |
|---|---|
| [`APP.md`](APP.md) | App pages, workflows, troubleshooting, development. |
| [`FIRMWARE.md`](FIRMWARE.md) | **Firmware support table (0900/1300/untested), admin + DJI Assistant 2 checks, RCE diagnostics.** |
| [`WEB-UI.md`](WEB-UI.md) | **New pywebview + HTML/CSS/JS app base: API, architecture, safety boundary.** |
| [`ROOT-EXPLOIT.md`](ROOT-EXPLOIT.md) | Detailed root-shell / blackbox exploit notes. |
| [`REPRODUCE.md`](REPRODUCE.md) | Reproduction steps. |
| [`ADB-ROOT.md`](ADB-ROOT.md) | ADB enable path and root breakthrough notes. |
| [`SELINUX.md`](SELINUX.md) | SELinux domain findings (static policy). |
| [`SELINUX-TOGGLE.md`](SELINUX-TOGGLE.md) | **Runtime toggle audit: `dji_services`/`su`/`shell` all denied; `/dev/mem`/`/dev/fmem`/ptrace limits; no safe permissive.** |
| [`SAFETY.md`](SAFETY.md) | Scope, recovery, legal. |
| [`EXPERIMENTAL.md`](EXPERIMENTAL.md) | **Stability table, black-screen history, what is experimental.** |
| [`LIVE-STREAM.md`](LIVE-STREAM.md) | 160×90/57 fps UI stream, Toolya/H.264 comparison. |
| [`OVERLAY-SDK.md`](OVERLAY-SDK.md) | In-goggles window compositing and the SDK. |
| [`ARCHITECTURE.md`](ARCHITECTURE.md) | Why an in-process mod SDK, not an Android app. |
| [`DEBUG-TOOLKIT.md`](DEBUG-TOOLKIT.md) | Screenshots, logs, diffs, watchdog, key injection. |
| [`SCREENSHOTS.md`](SCREENSHOTS.md) | Safe dmabuf capture details. |
| [`GFSK.md`](GFSK.md) | GFSK link-metrics provider notes. |
| [`RADIO-PROBE.md`](RADIO-PROBE.md) | **N3 radio/video probe: no readable internal IQ; display video-plane path exists.** |
| [`SPARROW2.md`](SPARROW2.md) | **Sparrow2 deep dive: console (`sdr_shell`), factory suite, DUSS routing, channel inventory, AMT — no IQ path.** |
| [`SPARROW2-EVIDENCE.md`](SPARROW2-EVIDENCE.md) | Verbatim Sparrow2 evidence: console errors, DUSS hosts, factory-flag recovery, channels, firmware, AMT strings. |
| [`UI-INTERNALS.md`](UI-INTERNALS.md) | **Stock EW UI map: ELF/EW symbols, menu entry actions, string-resource IDs, physical control codes, static-menu plan.** |
| [`UI-SDK.md`](UI-SDK.md) | **Native stock-UI SDK: menu row injection, data-source wrapping, stock actions, Settings-style panel.** |
| [`CHANGELOG.md`](CHANGELOG.md) | Version history. |
| [`RELEASE-v1.0.0.md`](RELEASE-v1.0.0.md) | Published prerelease notes + SHA256. |

Start with `APP.md` for usage and `ROOT-EXPLOIT.md` for the transport.
| [VIDEO-OUT.md](VIDEO-OUT.md) | **1080p out to the PC: the goggles already encodes H.264 at 50 fps.** |
| [PC-TO-GOGGLES.md](PC-TO-GOGGLES.md) | **1080p60 PC → goggles: vc8000d hardware tunnel, `extra_blending` config, planar fallback, H.264 vs H.265.** |
| [LIVEVIEW-SHARE.md](LIVEVIEW-SHARE.md) | **Share Liveview: property toggle, 60 fps measurement, AOA transport, why PC capture is blocked.** |
| [GSTREAM.md](GSTREAM.md) | **Goggles -> PC video out: second vc8000e tunnel, 60 Mbps target, 57.9 Mbps measured, SPS/PPS, ffmpeg/MSE page.** |
| [RAW-VIDEO-TAP.md](RAW-VIDEO-TAP.md) | **OSD-free tap map: internal C5 USB MA channel, display plane 4, usbmon/kprobes absent, options and risk.** |
| [RELEASE-v1.2.0.md](RELEASE-v1.2.0.md) | **v1.2.0 release notes: Goggles Stream + RNDIS auto-discovery.** |
| [RELEASE-v1.2.1.md](RELEASE-v1.2.1.md) | **v1.2.1 release notes: RNDIS adapter detection, APIPA recovery, full-init/multi-nc fallbacks.** |
| [RELEASE-v1.3.0.md](RELEASE-v1.3.0.md) | **v1.3.0 release notes: deterministic Find N3 (USB VID/PID → RNDIS → port 4444), no LAN fallback, honest failure stages.** |
| [RELEASE-v1.4.0.md](RELEASE-v1.4.0.md) | **v1.4.0 release notes: 1080p60 PC → goggles hardware tunnel (H.264/H.265), app page, SDK.** |
| [RELEASE-v1.4.1.md](RELEASE-v1.4.1.md) | **v1.4.1 release notes: PC display auto-switch (1920×1080 before Start, restore on Stop).** |
| [RELEASE-v1.5.0.md](RELEASE-v1.5.0.md) | **v1.5.0 release notes: 60 Mbps goggles → PC tunnel (57.9 Mbps measured).** |
| [RELEASE-v1.5.1.md](RELEASE-v1.5.1.md) | **v1.5.1 release notes: page copy fix (CFR 60 NVENC normalization).** |
| [RELEASE-v1.6.0.md](RELEASE-v1.6.0.md) | **v1.6.0 release notes: original-quality recording, bitrate selector, OSD note.** |
| [RELEASE-v1.7.0.md](RELEASE-v1.7.0.md) | **v1.7.0 release notes: first-run firmware/admin/Assistant checks, robust root start, Goggles Stream stale-lock + recorder preflight.** |
| [`../perma-root-exp/README.md`](../perma-root-exp/README.md) | **Perma-root/ADB experiment: `sys_perf` boot hook, root adbd, kill switch, recovery.** |
| [`../perma-root-exp/STATIC-ANALYSIS.md`](../perma-root-exp/STATIC-ANALYSIS.md) | **Static boot/SELinux/AVB analysis for the perma-root path.** |
| [`../perma-root-exp/BOOT-ADB.md`](../perma-root-exp/BOOT-ADB.md) | **Boot ADB gate, runtime proof, perma hook, expected output.** |
| [`../perma-root-exp/DEVICE-WIDE-ROOT.md`](../perma-root-exp/DEVICE-WIDE-ROOT.md) | **Device-wide root capabilities and the `/system` verity limit.** |
| [`../perma-root-exp/VERITY-BYPASS-EXP.md`](../perma-root-exp/VERITY-BYPASS-EXP.md) | **Why userspace root cannot disable dm-verity/AVB; `/system` stays read-only.** |
| [`../perma-root-exp/SELINUX-PERMISSIVE.md`](../perma-root-exp/SELINUX-PERMISSIVE.md) | **What permissive would/would not unlock; `setenforce` policy.** |
| [`../perma-root-exp/PLAN.md`](../perma-root-exp/PLAN.md) | **Phased benign → armed test and recovery.** |
