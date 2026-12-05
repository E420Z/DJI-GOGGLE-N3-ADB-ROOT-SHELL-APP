# Sparrow2 — DJI Goggles N3 internal 5.8 GHz radio

Status: **research complete for the on-device software surface.** No exposed
IQ / ADC / raw-sample API was found. This document records exactly what was
tested, what was ruled out, and what remains (hardware / PC-fixture routes).

**Update 2026-12-04:** a separate **factory-mode / sysmode event** gate was
mapped (`§13`). It is not the same as the earlier `/data/dji/cfg/in_factory`
attempt (`§6`), which did not work. Native analog is still **not confirmed**.

Date: 2026-11-25. Owner's device. Bench-only, receive-only research.

> **Safety:** no `/system` writes, no dm-verity/partition changes, no OTP/RPMB/
> fuse/bootloader/SPI writes, no firmware decryption or key extraction. The one
> factory-mode attempt below only created a userdata flag and was fully
> reverted. No calibration, OTP, or secure-debug operation was performed.

---

## 1. Naming

| Name | What it is |
|---|---|
| **Sparrow2** | DJI's internal 5.8 GHz SDR/modem SoC (O4 / O4+ link). USB **product string `C5`**, USB ID `2ca3:1020`. |
| **ESP32-C5** | Espressif Wi-Fi/BT SoC used by the C5VRX analog-video project. Unrelated to DJI. |

The USB descriptor says `C5`, which is why earlier notes said "C5 modem". In
this repo, **Sparrow2** is the correct name for DJI's radio.

---

## 2. What Sparrow2 is

`/vendor/modem_firmware/sparrow2/` contains a full radio-SoC firmware set:

```
ap.img  cp.img  dsp.img  l1c.img  scp.img  pwr.bin  ipc.bin
bootarea.img  amt.bin  cp_nvram.bin  rf_nvram.bin  share_info.bin
variants: wa020  wa520  wa521  wa530  za530_lite  za530_pro
```

Boot sequence (from `sdrs_agent_service.configuration.bootctrl.image`) flashes
`modem-sparrow-*` partitions every boot:

```
bootarea -> scp -> share_info -> amt -> pwr -> cp_nvram -> rf_nvram
         -> ipc -> dsp -> l1c -> cp -> ap
```

So Sparrow2 has an application CPU, comms CPU, DSP, L1C PHY, and sensor CPU.
**IQ samples necessarily exist inside it.** The question is whether the AP can
request/stream them. The images are encrypted/signed; `strings` yields only
random fragments, so the command table cannot be recovered statically without
breaking vendor protection.

---

## 3. Shipped debug console: `/system/bin/sdr_shell`

This is the closest DJI analogue to the C5VRX `MODEM_DIAG` discovery — a vendor
ASCII console shipped on the device.

```sh
alias v1_sender="dji_mb_ctrl -S test -R diag"
sdr_shell() {
    host=14                      # "peer" switches to host 9
    [ "$1" = "peer" ] && { host=9; shift; }
    data=`echo "$@\r" | xxd -p`
    v1_sender -g $host -t 0 -s 0x9 -c 0x55 00640018$data
    # prints the bytes after "Resp message" as text
}
```

Protocol shape:

```
DUSS:  host 14 (or 9), cmd_set 9, cmd_id 0x55
payload prefix: 00 64 00 18
then: ASCII command + "\r"
```

`/system/etc/commands.json` lists `0x55` under the **`hdvt`** command set
(`req: yes`, `ack: null`, `flags: zero`). So the console is an HDVT (digital
video link) debug command, not a documented RF/IQ command set.

No console help/prompt text appears in the SDRUART logs, so the command
vocabulary is not discoverable without a working console session.

---

## 4. Factory test scripts

`/system/bin/` ships a full Sparrow2 test suite:

```
test_sparrow2_link.sh          USB0 / UART1 / UART4 / hw-ver / heat-chase I/O
test_sparrow2_tsync.sh         time-sync GPIO + GNSS counter (reads SDRUART)
test_sparrow2_hw_ver.sh        board id via -c 0x2c
test_reset_s2_link.sh          toggles GPIO0 to reset S2, re-checks link
test_sdrlog_e3t_uart5_link.sh  ttyS1 <-> ttyS2 921600 loopback
test_rf.sh                     S2 CP-state aging check (not a spectrum test)
pro_sparrow2_0.sh              production/fastboot flow
get_upload_sparrow2_0.sh       firmware upload flow
burn_otp_sparrow2_0.sh         OTP burn flow (never run)
```

Actual protocol examples:

```
dji_mb_ctrl -S test -R diag -g 14 -t 0 -s 0 -c 0x01                 # version/link
dji_mb_ctrl -S test -R diag -g 14 -t 0 -s 0 -c 0x2c 544D190500000000 # board id
dji_mb_ctrl -S test -R diag -g 14 -t 0 -s 9 -c 0x55 00640005 ...    # console
dji_mb_ctrl -S test -R diag -g 14 -t 0 -q 1 -s 7 -c 0xad -2 0009    # UART4
```

None of these is a spectrum/IQ test. `test_rf.sh` only checks the CP-state
counter for aging.

---

## 5. DUSS routing — why the console fails on-device

```
dji.json platform.machine_id = 2304 = 0x900   (the goggles)
```

Route keys are `<hex target_type><hex target_index>`:

- `test.mb_route_table["diag"]` is host **`1e07`** (target type 30, index 7).
- Key `"e0"` (type 14, index 0) → `vt_gnd → glass:1` = host **`0e00`**.

A normal on-device query produces:

```
Send message, from machine 0x900 host 1e07, to machine 0x2304 host 0e00,
msg_id: 00090055 ...
duss_event_send_sync_v2() error: -1002   # router: no route
```

- `-1002` = DUSS router error (confirmed in device logs: "Router error -1002").
- Passing `-m 2304`, or using `sdrs_agent_service` / `wl_manager_service` /
  `system_service`, changes it to **`-1007`** (sync send rejected).
- Even `cmdset 9 / cmd 0x43` — a ping `dji_glasses` sends successfully every
  500 ms — fails from a transient shell.

A `/proc/net/unix` socket audit shows the live DUSS hosts:

```
0x1c00 0x1c01 0x1c02 0x1c04 0x1c05 0x1c06 0x1c07
0x1d02 0x1f00 0x0e03 0x0e04 0x0e07 0x1704 0x0500 0x0
```

There is **no `@/duss/mb/0x1e07`**. `dji_amt` is `0x1c02`; `dji_sys` is
`0x1c01`. The `test:7` host is the **factory PC fixture**, not an on-device
service. `sdr_shell` is a PC-factory tool that happens to be installed in
`/system/bin`.

### Prepared on-device bypass: custom `-J` bulk route

The route table also contains a **disabled** bulk route to the real Sparrow2:

```
system_service / system / e0:
  status: 0, channel: bulk, protocol: v1,
  bulk: /bulk/s2, interface 4, ep_in 0x85, ep_out 0x05,
        vid 0x2CA3, pid 0x1020
```

`test / diag / e0` is `status: 1` but `channel: local` → `glass:1` (the factory
handler). That is why the shipped console is local-only.

`dji_mb_ctrl -J <json>` can load a custom route table. The prepared probe
`app/tools/probe_n3_bulk_console.py` adds a service `sparrow_probe` with a free
source host (`test:9` = `0x1e09`) and an **enabled** bulk `e0` route over
`/bulk/s2`, then sends the same `0x55` payload:

```
py -3.12 app/tools/probe_n3_bulk_console.py --dry-run
py -3.12 app/tools/probe_n3_bulk_console.py --live --command help
```

It sends only a read-only `help` query. No factory mode, no writes. It may fail
if interface 4 is claimed by `dji_sdrs_agent` or the router rejects the free
host; variants are
`--host-name test|system|sdrs_agent --host-index 0/1/7/8/9`.

**Result (2026-11-26):** the custom JSON loaded, `test:9` locked (no
`lock_client` error), and the message went to `machine 0x2304 host 0x0e00` —
but `duss_event_send_sync_v2()` still returned **`-1007`**. Logcat shows
`linux_bulk_write ... interface 4 ... send timeout`, i.e. the Sparrow2 bulk
write path is not open in normal mode. No console response. This closes the
on-device bulk-route idea; the remaining path is the factory fixture /
encrypted firmware.

---

## 6. Factory-mode attempt and recovery

With owner approval, the least-persistent path was tried:

1. snapshot: `us.db` md5 `386db554…`, UI stock, USB `rndis,mass_storage,bulk,acm`.
2. create `/data/dji/cfg/in_factory`.
3. restart `dji_amt` (`setprop dji.amt_service 0`, then `1`; PID 929 → 7355).
4. run `sdr_shell help`, `?`, `version`, `info`, `peer help`, plus raw `0x55`.

Result: **no factory log, no `0x1e07` host, every query still `-1007`.** The
flag alone does not register the PC test host. The real entry is the PC AMT
request (`factory_debug: get request from PC, cmd is [%s]`).

Recovery:

- removed `in_factory`;
- restarted `dji_amt` (PID 7556);
- UI stock (`stock=True, patched=False`);
- `us.db` md5 unchanged (`386db554c78e047335680dd7cdc29ee9`);
- USB back to `rndis,mass_storage,bulk,acm`.

No calibration, OTP/RPMB, secure-debug, or firmware operation was performed.

---

## 7. Sparrow2 channel inventory

From `sdrs_agent_service.configuration.sdrs_log.channel`:

| channel | transport | endpoint | purpose |
|---|---|---|---|
| `uart_log_in` | `/dev/ttyS1` 921600 | — | Sparrow2 UART log |
| `uart_log_store` | dls | — | log store |
| `modem_da_log` | bulk_single | `/bulk/s2_da`, iface 7, ep 88/08 | DA/modem log |
| `da_log_out` | socket | → `modem_da_log` | socket feed |
| `sdr_dump` | bulk_single | `/bulk/s2_sdrdump`, iface 6, ep 87/07 | crash/RAM dump (status 0) |
| `dump_store` | dump_v1 | — | dump sink |
| `ap/cp/l1c/dsp_crash_store` | dls | — | crash stores (status 0) |

Other HAL bulk devices: `/bulk/s2`, `/bulk/e3t_sys-s2_hs`,
`/bulk/s2_remotefile`, `/bulk/pc`.

**None is an IQ / ADC / FFT channel.** `sdr_dump` is a crash/RAM dump and is
disabled. The bulk pipes carry logs, DA logs, crash dumps, remote files, and
firmware flashing.

---

## 8. AMT is manufacturing/calibration/file/auth, not IQ

`dji_amt` is the AMT service (DUSS host `glass:2` = `0x1c02`). Readable command
surface:

- `sys_amt_get_serial_number` / `sys_amt_set_serial_number`
- `sys_amt_task_get_log`, `sys_amt_task_get_result`
- `sys_amt_file_recv_req_proc`, `sys_amt_file_send_proc` (file transfer with
  CRC32, including OTP file receive)
- `sys_amt_audio_factory_test` (speaker CALIB / Play / Stop)
- `sys_amt_task_check_securedebug_auth`, `sec_cmd_act_send_onetime_auth`,
  `sec_cmd_verify_onetime_msg`, nonce / onetime auth
- `start_factory`, `start_factory_oneshot`, `stop_factory`,
  `set_ssd_from_factory`, `reset_ssd_from_factory`
- `sys_amt_task_generate_auth_msg`, `dji_command_security_module_general`

There is **no** `iq`, `sample`, `adc`, `spectrum`, `rf_read`, or `dump_iq`
command. The protocol also includes OTP/file writes and secure-debug auth,
which we will not exercise.

---

## 9. Why this is not the C5VRX trick

C5VRX (Twotoz) uses an **ESP32-C5** and an undocumented **MODEM_DIAG /
BitScrambler** path to pull IQ from the ESP32-C5's own Wi-Fi/5 GHz PHY, then a
6-bit resistor DAC to make CVBS. The enabler is that the ESP32-C5 has a debug
path reachable from software.

Sparrow2 is different:

- Its AP/CP/DSP/L1C images are encrypted/signed; there is no readable command
  table or register map.
- Its text console (`sdr_shell`) is a **factory-PC** channel (`test:7` =
  `0x1e07`), not an on-device API.
- The AP-side "SDR" configuration is the **digital link**, not IQ:
  `sdr_agent_host_id 0x0e00`, `sdrs_agent_host_id 0x0e04`,
  `sdr_threshold_kbps 4000`, `SDR_ONLY` / `HYBRID_LTE_SDR` link modes, and
  `sdr_rpt_tunnel_map`. These are throughput/tunnel settings.
- The AP-side channels are UART/DA logs and a disabled crash dump.

So the C5VRX *idea* (find the vendor's undocumented debug path) was worth
testing, and we did test it (`sdr_shell`). The result is that Sparrow2's version
of that path is host-gated and its command vocabulary is encrypted. No
equivalent on-device IQ door was found.

## 10. Conclusion

- Sparrow2 definitely produces IQ internally, but the AP has **no exposed
  IQ/ADC/FFT interface** and no documented sample command.
- The shipped console is real, but it is **factory-PC-hosted**, not an
  on-device API. The factory-flag shortcut did not register the test host.
- The AMT/PC protocol is manufacturing/calibration/file/auth, not IQ, and
  touches OTP/secure-debug — out of scope.
- The C5VRX analogy does **not** map cleanly: ESP32-C5 has a ROM `MODEM_DIAG`
  path; Sparrow2's firmware is encrypted and its console is host-gated.
- **No on-goggles IQ/ADC software path was found.** The *encoded liveview* is a
  different story ; capture is not supported — see §10A.

---

## 10A. Encoded liveview capture

Not supported on N3 0900 under the project safety rules. The vendor
capture path needs a `/system` config or a flash dump; neither is
permitted. Use the E420Z display mirror or Goggles Stream for decoded
video on the PC.

## 10B. Board identifiers (hardware vs firmware)

The SoC platform is `dji,e3t`, model **"DJI e3t zv300 V3 platform"**, kernel
`5.4.123-rt59`, `splashboot=zv900`, `ro.board.platform=e3t`.

Firmware naming that *is* present:

- Radio firmware set `sparrow2` (`ap`, `cp`, `dsp`, `l1c`, `scp`, `pwr`, `amt`,
  `cp_nvram`, `rf_nvram`), flashed to GPT partitions `modem-sparrow-*`.
- `dji_sdrs_agent` strings: **`hold P1/S1 reset pin`**, **`release P1/S1 reset
  pin`**, `dji.p1.heartbeat_disable` — two radio dies controlled as P1 and S1.
- `dji_wlm` (wireless link manager) + `media_server` module `0x1c07` owning the
  liveview USB endpoint.
- `dji,wl-nrf52810-master` / `spislave_nrf52810_probe` — a **Nordic nRF52810**
  handles the wireless-mic link, not the video.

Firmware naming that is **not** present anywhere:

- `IE1000`, `ACG2430`, `NBSK39`, `P44M76`, `AC00004` — searched `/vendor`,
  `/system/etc`, the `dji_wlm` / `dji_sdrs_agent` / `dji_glasses` binaries, the
  `sparrow2` firmware images and `dmesg`. **Zero hits.**

So the chip markings on the board are DJI-internal part numbers that the
software never uses. Two identical `IE1000` packages sit next to ANT0–ANT3 and
the software drives exactly two radio dies (P1/S1), which is a good match — but
that is inference from placement plus `P1/S1`, not something the firmware
confirms. `ACG2430B` likewise cannot be identified from software; it is not
named in any config or binary.

### Safety

- Receive-only. The app never starts the link, never tunes, never transmits.
- Writes only `/data/local/tmp/s2cap`. No `/system`, no verity, no partitions.
- `-p`/`-k` were tested and rejected by the binary, so the app treats them as
  optional and time-boxes every run. `stop` kills only `test_wl_vdec`.

---

## 11. What was NOT done

- No `/system` writes, dm-verity/partition changes.
- No OTP, RPMB, fuse, bootloader, or SPI/NVRAM writes.
- No firmware decryption, signing bypass, or key extraction/use.
- No AMT OTP/file/secure-debug commands.
- No `sdr_dump` enable.
- No transmit, jamming, spoofing, or third-party interception.

---

## 12. Evidence and tools

- Master summary: `SDR findings/N3-RADIO-PROBE.md`
- Evidence: `SDR findings/device-evidence/2026-11-25_19-42-02/`
  (`factory_console_run.txt`, `console_*.txt`, `amt_*.txt`, `sdr_dump_cfg.txt`,
  `unix_sockets.txt`, …)
- Probes (portable copies in `app/tools/`):
  - `probe_n3_factory_scripts.py`, `probe_n3_factory_scripts2.py`
  - `probe_n3_sdr_console*.py`
  - `probe_n3_factory_precheck.py`, `probe_n3_factory_entry.py`,
    `probe_n3_factory_console.py`
  - `probe_n3_amt_proto.py`, `probe_n3_mb_info.py`, `probe_n3_uart_console.py`
  - `probe_n3_sparrow_diag.py`, `probe_n3_dump.py`, `probe_n3_engpc*.py`
  - `probe_n3_bulk_console.py` (custom `-J` bulk-route console probe)
  - `analyze_sdrs_cfg.py` (offline channel/route analysis)

---

## 13. 2026-12-04 — factory-mode / sysmode event gate (new)

The earlier §6 attempt was only the userdata flag `/data/dji/cfg/in_factory`
plus a `dji_amt` restart. It did **not** enter factory mode and did not unlock
`sdr_shell`. This section records a different path found later.

### What works

- Radio transport from the root shell:
  `dji_mb_ctrl -S test -R diag -o 1000000 -g 14 -t 0 -s 9 -c 0x55 00640005...`
  link test returns `00`; board id `-c 0x2c 544D190500000000` returns
  `54 4d 1a 05 ... "Sparrow"`.
- The `0x18` console payload still returns `-1002`; it is factory-gated.
- `duss_shell` is a shipped DUSS **event** sender:
  `duss_shell [cfg] msg_send target_machine=... host_id=... cmd_set=...
   cmd_id=... s r data=... count=...`
  `duss_shell dump` lists routes; `capture --list` is available.
- A `duss_shell` event to AMT (`host 0x1c02`) with `cmd_set=0x8 cmd_id=0x1`
  and data `80 0a ...` reached the AMT service (`peer_host 0x1c02`) and got a
  one-byte rejection; no factory log. The tool defaults to source host
  `0x1c01` because it cannot save its config.

### `dji_amt` factory handler (0900 binary)

- Factory handler at **`0xe150`**: expects a 20-byte event header and payload
  **`80 0a` + text command**.
- Commands include `start_factory`, `start_factory_oneshot`, `stop_factory`.
- `factory_mode_notify_subnode` at **`0xdb40`** builds
  `44 ... <cmd> ... 40 ... <seq> <len>` and sends `80 0a <command>` via
  `duss_event_send_sync`; the caller at `0xdd20` sets the notify id to
  `0x801` and payload `80 0a start_factory`.

### The sysmode scene

`/system/etc/dji.json` → `process/dji_sys/sysmode/scene_config` contains:

```
event: none, start_factory, stop_factory, normal_charger, start_charger,
       start_video, stop_video, start_play, stop_play, start_sdr, stop_sdr
scene "factory": event start_factory, action P3, lpc_client ["0x1C07","0"]
scene "sdr":     event start_sdr,     action P3, lpc_client ["0x1C07","0"]
```

This is the **sysmode factory scene**, separate from the old §6 file flag.
`start_factory` switches the media workmode via `lpc_client 0x1C07`.

### What is blocked

- `/proc/<pid>/mem` for `dji_amt` is denied, so the runtime AMT command table
  (BSS at `0x18e44`, count at `0x18c40`) cannot be read directly yet.
- The AMT command table is built at runtime by `duss_sketch_initialize` from
  `/system/etc/dji.json`; no `duss_sketch_json_root` key is exposed in the
  shipped JSON.
- `duss_shell` cannot save its config (`/data/dji` create/load fails), so it
  defaults to host `0x1c01`. Setting a PC/test source host is still open.

### Userspace `pro_state` test (2026-12-04)

Cross-check from another session:

- The unit boots `mp_state=production`; `/proc/cmdline` is read-only and set by
  the boot chain. No userspace writer was found.
- Runtime `00/44 start_factory` only creates
  `/data/dji/cfg/in_factory[_oneshot]` and `/data/sysmode_factory`; it does not
  change `mp_state`, and the oneshot marker is deleted on the next boot.
- `dji_amt` enters its ENG/FACTORY branch only if TEE `pro_state()` returns
  `0xf0/0xf1`. This unit takes the production path (state `0xfd`), so the
  249-entry command table stays shadowed and live `00/F4` returns `e0`.
- `setup_usb.sh` gates ADB on `/proc/cmdline` (`mp_state=production` + no
  `secure_debug`), not on the `/data` marker files.

Test performed:

- Built a freestanding `LD_PRELOAD` shim returning `pro_state() = 0xf0`
  (`n3prostate.so`, 2.8 KB).
- Stopped the init `dji_amt`, started a temporary `/system/bin/dji_amt` with
  the shim. It **entered the factory branch** (created
  `/data/sysmode_factory`), but the process ran in `u:r:dji_services:s0`,
  not `u:r:dji_amt:s0`; it did not bind `0x1c02`, and `00/F4` had no peer.
- `runcon u:r:dji_amt:s0` is **denied** by SELinux.
- Cleanup: removed `/data/sysmode_factory` and the factory marker(s),
  restarted stock `dji_amt`, removed the shim; stock UI, AMT and radio link
  were healthy afterwards.

Source and reproduction:

- Source: [`research/prostate_shim.c`](research/prostate_shim.c).
- Build:
  `zig cc -target aarch64-linux-gnu -shared -fPIC -nostdlib -O2 "-Wl,-soname,n3prostate.so" -o n3prostate.so research/prostate_shim.c`
- Push to `/vendor/n3prostate.so`, stop the init `dji_amt`
  (`setprop dji.amt_service 0`), then:
  `LD_PRELOAD=/vendor/n3prostate.so setsid /system/bin/dji_amt &`
- The shim creates `/data/sysmode_factory`; that is the observable factory
  branch. Query with `duss_shell` `00/F4` if the service binds.
- Restore: kill the manual pid, remove `/data/sysmode_factory` and the
  factory marker(s), `setprop dji.amt_service 1`, remove the shim.
  Do this while the root shell is still up.

Not done: a `/vendor/etc/init` service with
`seclabel u:r:dji_amt:s0` + `setenv LD_PRELOAD /vendor/n3prostate.so` would
run the shim in the correct domain, but it needs a **reboot** to load the rc
and is a boot-time vendor change. It needs explicit approval and a recovery
plan. TEE 0x84 secure-debug auth / boot-chain `mp_state` remains out of scope.

### Safety decision (2026-12-04)

The `/vendor/etc/init` wrapper was considered and **rejected**. It is a
boot-time init/policy change, not an allowed `/vendor` flat mod/theme lib, and
it conflicts with the project's safety guarantees:

- README: "nothing is installed in the boot chain"; a power cycle restores
  stock.
- `SAFETY.md`: allowed `/vendor` writes are flat mods/theme libs; the shipped
  app has no boot persistence; the perma-root experiment explicitly never uses
  `/system` or `/vendor`.
- `SAFETY.md`: kernel, boot image, cmdline and policy changes are out of scope;
  the proposed `seclabel` is a policy-adjacent boot change.

Hard-brick risk is low (no `/system`, verity, partition, boot-image or OTP
writes), but **soft-brick / service risk is real**: a bad rc or a failed
`dji_amt` can break AMT/auth/UI, and recovery is no longer a simple power
cycle while the rc is installed. Do not install it.

### Would SELinux permissive help?

**For the domain/socket blocker, yes.** With SELinux permissive, the temporary
`dji_amt` started from `dji_services` would no longer be denied the socket /
process / file accesses, so it could bind `0x1c02` and expose the 249-entry
factory table. It does **not** change the real TEE `pro_state` (the shim is
still needed) or `mp_state`; factory commands that require TEE secure-debug
auth would still fail.

But obtaining permissive requires a boot image, cmdline or policy change.
`setenforce` is denied in every reachable domain, and the safety docs list
kernel/boot/cmdline/policy changes as out of scope. There is no safe unbrick
path for a bad boot change. **Do not pursue permissive on this device.**

The userspace `pro_state` test was cleaned up: marker files removed, stock
`dji_amt` restarted, shim removed. The only remaining native-analog paths are a
TEE/boot-chain exploit (out of scope) or a hardware tap.

### Safety

- No firmware writes, no RF tuning, no OTP/secure-debug.
- Factory mode (if reached) is reversible with `stop_factory`, removing the
  flags, or a reboot. The old §6 recovery still applies.

### Next

1. Send `80 0a start_factory` to the sysmode/AMT subnode (`0x0801`/`0x0800`)
   or find the correct AMT event msg_id; verify `/data/sysmode_factory` and
   the radio SDRUART line `factory_mode=1`.
2. If factory mode comes up, retry `sdr_shell`/`0x18` and enumerate
   `local_cmd` (e.g. `0x8018 capture`) for an RX/analog/IQ command.
3. `/dev/fmem` + `/proc/<pid>/pagemap` was tested (read-only): pagemap
   entries read as zero, so the AMT table cannot be targeted by virtual
   address. `fmem` reads AP DRAM only, not Sparrow2's internal RAM; a blind
   physical scan is not targeted and was **not** attempted.
4. The guarded subnode test (`start_factory` to `0x0801`/`0x0800`/`0x0e00`)
   was prepared but **not run**: the earlier §6 factory attempt failed, and the
   correct sysmode/AMT event id is still unknown. Do not brute-force factory
   mode.

---

## 14. Other debug surfaces (2026-12-05, static)

These are software/vendor paths that may yield debug data without touching
firmware, factory mode or permissive. None is proven to produce IQ.

### 14.1 `MA Channel` is clean H.265, not IQ

C5 interface **3** (`ep 0x84` in / `0x04` out) is the clean **H.265 liveview**
pre-decode channel used by `dji_wlm`/`dji_media_server` (`wlm_cfg.json`,
`wl_manager_library` module `0x1c07`, `usbv2` interface 3). It is not an
IQ/ADC path. Claiming it from usbfs steals the endpoint and freezes liveview
([`RAW-VIDEO-TAP.md`](RAW-VIDEO-TAP.md)).

### 14.2 Vendor WLM liveview test (`006E`)

`/system/etc/wlm_cfg.json` → `test.liveview` contains the vendor test pair:

```
start:  dji_mb_ctrl -S test -R diag -g 14 -t 4 -s 0x09 -c 0x55 006E0001
        stop dji_media_server
finish: start dji_media_server
        dji_mb_ctrl -S test -R diag -g 14 -t 4 -s 0x09 -c 0x55 006E0000
```

`-g 14 -t 4` is host `0x0e04` (`dji_sdrs_agent`); payload `006E0001` is a
vendor liveview-test enable, not the `0064` console. It expects
`dji_media_server` stopped, which means a display interruption until the
finish command. **Not run.** A bounded test is possible: stop media_server,
send `006E0001`, capture the test/log channel, then `006E0000` and start
media_server; reboot is the fallback.

### 14.3 SDR agent dump/UART surface

`dji_sdrs_agent` contains `sdrs_dump_channel_*`, `dump_v0/v1`,
`dump_store`, and UART read/write helpers. The production config has:

- `uart_log_in` **status 1**, `/dev/ttyS1` 921600 (read-only log)
- `modem_da_log` **status 1** (DA log)
- `sdr_dump`, `dump_store`, `ap/cp/l1c/dsp_crash_store` **status 0**

`dji_bb_dls.json` enables the *blackbox collectors* for the crash stores, but
`dji_sdrs_agent` still reads `/system/etc/dji.json`; there is no proven
runtime switch to enable `sdr_dump` without a `/system` config change. Even
if enabled, it is a **crash/RAM dump**, not live IQ.

`uart_log_in` is active but read-only in config; the binary has
`duss_hal_uart_write`. A read-only `help`/newline probe on `ttyS1` is the
low-risk way to check for a modem console.

Result (2026-12-05): wrote `\r\n` then `help\r` to `/dev/ttyS1` at the stock
921600 8N1 settings. Both writes returned success, but the SDRUART log showed
only the normal periodic radio traffic — no prompt, echo or command response.
`dji_sdrs_agent`, the UI and the radio link stayed healthy. Conclusion:
`ttyS1` is a **log/telemetry UART**, not a debug CLI; do not keep writing to it.

### 14.4 Plaintext modem data vs encrypted code

The `SDRH` files (`amt`, `pwr`, `rf_nvram`, `cp_nvram`, `ipc`, `share_info`)
are plaintext calibration/power/load tables (low entropy), not demod code.
The code images (`ap`, `cp`, `dsp`, `l1c`, `scp`) are `IM*H` high-entropy
(encrypted/signed); no analog/IQ strings are exposed.

### 14.5 The controller chip

`test_cpld_i2c.sh` reads CPLD version registers at I2C bus 1 address `0x41`
(`0xae`-`0xb1`); `test_cpld_spi.sh` uses `pg_tool -p`. `dji_sdrs_agent` also
drives `reset_pin`, `sys_power_pin` and `fem_power_pin`. This is power/reset/
FEM control, not a signal processor or IQ source. The radio dies are the
`P1`/`S1` pair (`IE1000` packages, `ACG2430B` FEM); no JTAG/debug interface is
documented.

### 14.6 Safe next tests (when charged)

1. Read-only UART console probe: `ttyS1` 921600, send `\r\n`/`help` only,
   capture `SDRUART-*`; stop on any reset/error.
2. Bounded vendor `006E` test with media_server stopped, then finish/restart;
   no flight, reboot fallback.
3. Do **not** enable `sdr_dump`/crash stores, factory mode, OTP, firmware or
   permissive for these tests.

---

## 15. `00/89` shell: trusted-source pivot (2026-12-05, live)

The unauthenticated `00/89` DUSS shell is registered on **every** DUSS
client, not only AMT. Its `msg_send` uses the host of the client that ran the
shell as the source, so the shell is a **source-spoofing primitive**.

### 15.1 Host map (live `duss_shell dump` + `dji.json`)

| service | client | host |
|---|---|---|
| `glass_service` | `gls_sdr` | `0x1c00` |
| `system_service` | `system` | `0x1c01` |
| `amt_service` | `AMT` | `0x1c02` |
| `media_service` | `media_server` | `0x1c07` |
| `sdrs_agent_service` | `sdrs_agent` | `0x0e04` |
| `wl_manager_service` | `wl_manager` | `0x0e07` |
| `test` | `diag` | `0x1e07` |

AMT's route table has 13 targets (`00`, `20`, `60`, `1c0`, `1c1`, `1c4`,
`a0`, `a1`, `1e0`, `d4`, `d5`, `e2`, `1e7`).  `e2` decodes to `vt_gnd`
index 2 = **`0x0e02`**, not the console `0x0e00` or sdrs agent `0x0e04`.
`gls_sdr` has 64 targets including `e0`-`e4`/`e7`; `media_server` has only
`e0`.

### 15.2 Source spoof works

Send `00/89` to the `gls_sdr` host:

```
dji_mb_ctrl -S test -R diag -g 28 -t 0 -s 0 -c 0x89 \
  <hex("msg_send host_id=0x0e00 ...")>
```

The shell replies `00 00 "msg send uses host:0x1c00 start!"`, and logcat
shows `SHELL_MSG_SEND ... from machine=0x0900 host=0x1c00 ... host=0x0e00`.
The source is the trusted `gls_sdr` host.

### 15.3 `msg_send` drops the first `data=` byte

`SHELL_MSG_SEND: ... 9 0064001868656c700d` shows the parser strips the first
byte of `data=`.  Prefix `00` to compensate
(`data=000064001868656c700d` → sends `0064001868656c700d`).  The standalone
`duss_shell` has the same behaviour.

### 15.4 Console is still factory-gated

With the correct payload and a trusted source, the console frame still
fails:

```
message=0x00090055 attr=0x00001040
from machine=0x0900 host=0x1c00 to machine=0x0000 host=0x0e00
EVENT_SEND-WAIT_LIST Timeout to wait ack
SHELL_MSG_SEND: msg_send to e00 result -1002
```

At the same time the normal link messages (`0x6002f`, `0x90043`) are
answered by `0x0e00` (`utilSendEventSync ... resp_len 2`).  So this is not an
ACL/routing failure: the radio's `cmd_set 9 / cmd_id 0x55` console handler is
not enabled in production.  It is a factory/test command.

The standalone `duss_shell` default identity is `0x1c01`; it also times out on
`0x90055`.  Service/role config files for `media_server`/`gls_sdr` do not
load (`load fail, using default`); the built-in host is `0x1c01`.

### 15.5 Verdict

The `00/89` bug is a genuine unauthenticated DUSS shell and trusted-source
`msg_send` primitive, but:

- it cannot add a route to `0x0e00`/`0x0e04` (AMT has only `0x0e02`);
- even from `0x1c00`, the radio console command times out in production;
- `dji_amt`/`dji_glasses` stdout is `/dev/null`, and SELinux blocks ptrace
  from `dji_services` into those domains, so `resp_msg` is not observable
  without a service restart;
- the normal link traffic proves the radio is healthy; the console is gated.

No IQ/analog demod was exposed.  Remaining routes are still a hardware RF
tap + external SDR/demod, or an eligible Visor device/plugin.  Do not enable
factory mode, `sdr_dump`, OTP, firmware or permissive for this.

### 15.6 Test artifacts (cleaned)

- `/data/dji/duss_shell.conf`, `/data/dji/amt/mb_ctrl_resp`: absent.
- `00/89 capture` instances: removed (`has 0 instance`).
- `00/89 log --debug`: disabled.
- `dji_amt`, `dji_sys`, `dji_glasses`, `dji_media_server`,
  `dji_sdrs_agent`: running; UI and radio link normal.
