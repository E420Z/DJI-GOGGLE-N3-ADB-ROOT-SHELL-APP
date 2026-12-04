/*
 * prostate_shim.c - research-only LD_PRELOAD shim for dji_amt.
 *
 * Makes dji_amt's TEE pro_state() return 0xf0 so its ENG/FACTORY branch is
 * taken in userspace. It does not change the real TEE state, mp_state, the
 * boot chain or any firmware.
 *
 * Usage (manual, temporary, non-persistent):
 *   zig cc -target aarch64-linux-gnu -shared -fPIC -nostdlib -O2 \
 *       "-Wl,-soname,n3prostate.so" -o n3prostate.so prostate_shim.c
 *   # stop the init dji_amt, then:
 *   LD_PRELOAD=/vendor/n3prostate.so setsid /system/bin/dji_amt &
 *   # query the factory table (read-only), then kill it and restore:
 *   setprop dji.amt_service 1
 *
 * Observed 2026-12-04: the shim forced the factory branch (created
 * /data/sysmode_factory), but the manual service ran in u:r:dji_services:s0
 * and could not bind 0x1c02. runcon to u:r:dji_amt:s0 is denied.
 *
 * DO NOT install this as a /vendor/etc/init boot service. That is a
 * boot-time/policy change and is rejected by docs/SAFETY.md.
 */
int pro_state(void) {
    return 0xf0;
}
