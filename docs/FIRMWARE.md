# Firmware support and first-run checks

## Support table

| Firmware | `dji.prop.external_version` | Status |
|---|---|---|
| **0900** | `01.00.09.00` | **Supported** — tested by this project. |
| **1300** | `01.00.13.00` | **Experimental** — one reported success after Administrator + closing DJI Assistant 2; reproduction pending. |
| other | any other value | **Untested** — the root payload, USB composition, menu/vtable addresses and vendor OMX paths are build-specific. |

The app reads `dji.prop.external_version` after the root shell is up and shows
the status on **Connection → Environment check**. Before root it says
“start root to read”.

## Before **Start root**

1. **Close DJI Assistant 2 completely** — window, tray icon and its background
   service. It can hold USB interface 4 (`cannot claim iface 4`), which blocks
   every root attempt regardless of firmware.
2. **Run N3 ROOT as Administrator.** The fallback that adds
   `192.168.60.1` to the RNDIS adapter and finds the shell at `192.168.60.2`
   needs elevation (`New-NetIPAddress`). Without it the app only sees the
   APIPA/169.254 addresses.
3. Connect the USB-C data cable and wait for the RNDIS adapter.

The app now shows these checks on **Connection → Environment check** and pops
a first-run warning if the firmware is not 0900, the app is not elevated, or
DJI Assistant 2 is running.

## If Start root still fails

- Open **Connection** and check the environment rows.
- Check the **WEB** log for the new diagnostic lines:

```
RCE diag (minimal init): write_rc=... frames=...
RCE diag (minimal init): ack=c0 body=...
RCE diag (full init): ...
```

- `ack=c0` alone does **not** prove the shell started; the diag lines show what
  the device actually returned. See [`ADB-ROOT.md`](ADB-ROOT.md) and
  [`ROOT-EXPLOIT.md`](ROOT-EXPLOIT.md).
- On firmware 1300, `ack=c0 body=d6` was observed in some runs. That response
  is not documented for 0900 and is **not resolved** by this project. A
  contributor report in PR #4 records one later success and leaves the
  `d6`/payload question open; treat 1300 as experimental.

## What is not claimed

- 0900 is the only build this project has tested end-to-end.
- 1300 support is not guaranteed. The reported success is one run, and the
  `d6` response is still unexplained.
- Other builds are untested; the app warns rather than pretending they work.
