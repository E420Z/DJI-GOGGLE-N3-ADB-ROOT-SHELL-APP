# SELinux runtime toggle — audit and verdict

Date: 2026-12-04. Firmware **0900** (kernel `5.4.123-rt59-g9f5c230d0af7-ab29024`),
owner's device. Static policy findings are in [`SELINUX.md`](SELINUX.md); this
page records the **runtime** attempts.

**Verdict: there is no safe runtime way to set SELinux permissive on this
build.** Every reachable domain was tested. The enforcing state comes from the
boot command line and the policy, and every runtime write path is denied.

## Boot state (read-only evidence)

`/proc/cmdline` (excerpt):

```
... security=selinux androidboot.selinux=enforcing audit=1
    androidboot.verity=1 androidboot.veritymode=enforcing
    androidboot.secure_debug=0 mp_state=production ...
```

- SELinux is initialized **enforcing from the command line**, not from a
  userspace service that could be stopped or re-run.
- `mp_state=production` and `secure_debug=0` close the engineering/factory
  property gates described in [`SELINUX.md`](SELINUX.md).
- The static policy already contains
  `(neverallow dji_domain base_typeattr_72_28_0 (security (setenforce)))`, so no
  `dji_*` domain can ever be granted the permission.

## Domains tested

Each attempt was `getenforce` followed by `setenforce 0`, read-back, then
`setenforce 1` (or no-op because the first was denied).

| Entry point | Domain | `getenforce` | `setenforce` | Result |
|---|---|---|---|---|
| `dji_blackbox` / `sys_perf_monitor` root shell | `u:r:dji_services:s0` | Enforcing | `Permission denied` | denied |
| ADB root (`service.adb.root 1`) | `u:r:su:s0` | Enforcing | `Permission denied` | denied |
| ADB non-root (`service.adb.root 0` + USB rebind) | `u:r:shell:s0` (uid 2000) | Enforcing | `Permission denied` | **denied** |
| `runcon u:r:shell:s0` from `dji_services` | — | — | transition denied | `setexec`/`security` denial |
| `runcon u:r:shell:s0` from `su` | — | — | transition denied | `setexec` denial |
| `run-as com.android.shell` | — | — | `run-as: not found` | binary absent from this build |
| `selinuxfs` write (`/sys/fs/selinux/enforce`) | any | — | `Permission denied` | no domain has `security (setenforce)` |
| `/sys/fs/selinux/disable` | — | — | read returns `EINVAL` | write-only control; still policy-gated |

Notes:

- The non-root **`shell`** domain is the one AOSP userdebug normally allows to
  `setenforce`; DJI's policy does not grant it. `getenforce` works because the
  `security` class read is allowed; the write is not.
- The `shell` domain *does* hold `system_radio_prop`, so it can set
  `sys.usb.config` — which is why it can restore the stock USB composition.
  That is unrelated to SELinux state.
- Reaching `shell` requires `dji_services` to run
  `setprop service.adb.root 0` **and** rebind `sys.usb.config` in the same
  script. `adb unroot` alone kills the gadget without rebinding; a power cycle
  is the recovery.

## Kernel-memory routes

| Interface | Open/read | Write | Why |
|---|---|---|---|
| `/dev/mem` | opens; reads of System RAM return `EPERM` for **every** `comm` tested (`dji_services`, `su`, `shell`, `sys_perf_monitor`, `dji_media_server`, `init`, `adbd`, `diag`, `factory`, …) | `EPERM` | custom **`devmem limit`** in the N3 kernel; `/dev/mem` is labelled `u:object_r:device:s0` while policy expects `kmem_device`, and relabelling is denied |
| `/dev/fmem` | **read works** (used to locate the state) | `EINVAL` | read-only driver |
| `/proc/kcore` | absent | — | not built |
| `/dev/kmem` | absent | — | not built |
| ptrace / `/proc/<pid>/mem` | denied | denied | SELinux process class |

`/dev/fmem` read-only discovery (build-specific, **do not hard-code**):

```
selinux_state   phys 0x01780708
enforcing byte  phys 0x01780709   (0 = permissive, 1 = enforcing)
signature       00 01 00 01
avc/ss ptrs     0xffffffc0117776e8 / 0xffffffc011785390
```

The G3 HQ-tap tool writes this same structure through `/dev/mem` and enables a
decoder dump with `/etc/dump_vdec_stream_enable`. On N3, `/dev/mem` writes are
blocked by the kernel and `/etc` is on read-only `/system`, so that tool cannot
work here.

## How DJI can do it (and why we cannot copy it)

DJI controls the **signed boot chain and the policy**, so their methods are all
build-time or boot-time:

1. **Kernel command line / boot image** — add
   `androidboot.selinux=permissive` (or `security=selinux androidboot.selinux=permissive`).
   The kernel starts permissive before any userspace runs.
2. **Policy** — add a `setenforce` allow for a factory/engineering domain, or
   mark a domain `permissive` in `plat_sepolicy.cil` / `vendor_sepolicy.cil`.
3. **Engineering kernel** — a debug build that allows `/dev/mem` writes or
   exposes a debug interface.

All three require modifying and re-signing the boot image / policy, i.e. a
boot-chain change. This project deliberately never touches `/system`, verity,
AVB, partitions or the boot image ([`SAFETY.md`](SAFETY.md)).

The Visor/sys_perf root is **not** an exception: the injection runs in
`dji_services` and ends in `su`. It adds a shell, not kernel permissions.

## What would change the answer

| Change | Safe? | Comment |
|---|---|---|
| Future firmware with `usbmon`, an unrestricted `/dev/mem`, or a userdebug `setenforce` allow | yes | Would be testable directly. |
| Kernel exploit with an arbitrary write | **no** | Panic/brick risk; out of scope. |
| Modified boot image / cmdline / policy | **no** | Verity/AVB, no unbrick path. |

## Reproduction

The test scripts are in `app/state/`:

- `validate_selinux.py` — read-only state validation (`/dev/fmem`, addresses).
- `adb_rebind_dji.py` — reproduce non-root adbd **in the `shell` domain** from
  the `dji_services` root shell, then test `setenforce`.
- `adb_shell_toggle.py`, `adb_runcon_selinux.py`, `adb_runas_selinux.py` —
  the earlier denied routes.
- `restore_after_adb.py`, `restore_after_adb2.py` — return to stock USB.

All runs ended with the device back to **Enforcing**, stock USB
(`rndis,mass_storage,bulk,acm`), `service.adb.root=0`, app-liveview props `0`,
AOA `0`, stock UI.

## Safety

- `setenforce` was attempted with immediate read-back; it never succeeded, so
  the device stayed enforcing throughout.
- Restarting adbd non-root without a USB rebind **drops the gadget**; recovery
  is a power cycle. Do not do this while flying or with unsaved work.
- No `/system`, kernel, boot image, policy or partition writes were made.
