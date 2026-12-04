/*
 * DO NOT DEPLOY / DO NOT RUN.
 *
 * Research evidence only. Instantiating OMX.dji.video_reader.wlvdec outside
 * the media server crashes the UI process:
 *   SIGSEGV in wl_prot_vdec_create / WlVdecSource::init
 *   "Can't get mb_channel, the rmlsync channel attr is not enabled"
 * The vendor component needs media-server rmlsync context we do not have.
 * The .so is intentionally not shipped. See docs/RAW-VIDEO-TAP.md.
 *
 * wlvprobe - 2-second feasibility probe for a second wlvdec reader.
 *
 * Tries to instantiate OMX.dji.video_reader.wlvdec with the vendor C5 URL
 * while the normal liveview is running, counts output frames, then stops.
 * No encoder, no TCP, no display changes. Writes only /data/local/tmp.
 *
 * Marker: /data/local/tmp/wlvprobe_on
 * Stats:  /data/local/tmp/wlvprobe.stat, .done
 */
#define NTLOG_PREFIX "wlv"
#include "natartos_common.h"

#include <OMX_Types.h>
#include <OMX_Core.h>
#include <OMX_Component.h>
#include <OMX_Video.h>
#include <OMX_IVCommon.h>
#include <OMX_Index.h>

typedef void *(*dlsym_fn)(void *handle, const char *name);
typedef void *(*dlopen_fn)(const char *path, int mode);
typedef int (*pthread_create_fn)(unsigned long *, const void *,
                                 void *(*)(void *), void *);

#define RTLD_NOW 2
#define ARM_PATH   "/data/local/tmp/wlvprobe_on"
#define STAT_PATH  "/data/local/tmp/wlvprobe.stat"
#define DONE_PATH  "/data/local/tmp/wlvprobe.done"

#define __NR_unlinkat 35
static inline long sys_unlink(const char *p) {
    register long x0 __asm__("x0") = AT_FDCWD;
    register long x1 __asm__("x1") = (long)p;
    register long x2 __asm__("x2") = 0;
    register long x8 __asm__("x8") = __NR_unlinkat;
    __asm__ volatile("svc 0" : "+r"(x0) : "r"(x1), "r"(x2), "r"(x8) : "memory");
    return x0;
}

/* Exact vendor URL from /system/etc/latency_first_lvpipe.json. */
#define WLV_URL "{\"wl_port_id\":0,\"usb_ep_in\":132,\"usb_ep_out\":4," \
                "\"usb_vid\":11427,\"usb_pid\":4128,\"usb_interface\":3," \
                "\"usb_recv_len\":2040,\"input_fmt\":\"h265\"," \
                "\"vdec_disp_async_mode\":false}"

static OMX_HANDLETYPE g_h;
static OMX_BUFFERHEADERTYPE *g_bufs[8];
static int g_nbuf;
static OMX_U32 g_port;
static volatile int g_stop;
static volatile int g_idle_done;
static volatile int g_exec_done;
static volatile int g_frames;
static volatile int g_bytes;
static volatile int g_err;
static int g_pd_w, g_pd_h, g_pd_stride, g_pd_fmt, g_pd_size;

static OMX_ERRORTYPE (*g_free_handle)(OMX_HANDLETYPE);
static dlsym_fn g_dlsym;
static pthread_create_fn g_pcreate;

static OMX_ERRORTYPE on_event(OMX_HANDLETYPE h, OMX_PTR a, OMX_EVENTTYPE e,
                              OMX_U32 d1, OMX_U32 d2, OMX_PTR ed) {
    (void)h; (void)a; (void)d2; (void)ed;
    if (e == OMX_EventCmdComplete && d1 == OMX_CommandStateSet) {
        (void)d2;
    }
    if (e == OMX_EventCmdComplete && d1 == OMX_CommandStateSet &&
        d2 == OMX_StateIdle) g_idle_done = 1;
    if (e == OMX_EventCmdComplete && d1 == OMX_CommandStateSet &&
        d2 == OMX_StateExecuting) g_exec_done = 1;
    if (e == OMX_EventError) { g_err = (int)d1; NTLOG_INT("event error=", (int)d1); }
    return OMX_ErrorNone;
}

static OMX_ERRORTYPE on_empty(OMX_HANDLETYPE h, OMX_PTR a,
                              OMX_BUFFERHEADERTYPE *b) {
    (void)h; (void)a; (void)b;
    return OMX_ErrorNone;
}

static OMX_ERRORTYPE on_fill(OMX_HANDLETYPE h, OMX_PTR a,
                             OMX_BUFFERHEADERTYPE *b) {
    (void)a;
    if (b->nFilledLen) {
        g_frames++;
        g_bytes += (int)b->nFilledLen;
    }
    if (!g_stop) OMX_FillThisBuffer(h, b);
    return OMX_ErrorNone;
}

static OMX_CALLBACKTYPE g_cbs = { on_event, on_empty, on_fill };

static void ver(void *p, unsigned n) {
    OMX_U32 *u = (OMX_U32 *)p;
    u[0] = n;
    OMX_VERSIONTYPE *v = (OMX_VERSIONTYPE *)(u + 1);
    v->s.nVersionMajor = 1; v->s.nVersionMinor = 0;
    v->s.nRevision = 0; v->s.nStep = 0;
}

static char *app_str(char *p, const char *s) {
    while (*s) *p++ = *s++;
    return p;
}

static char *app_int(char *p, int v) {
    char d[12];
    int i = 0;
    if (v < 0) { *p++ = '-'; v = -v; }
    if (!v) d[i++] = '0';
    while (v > 0) { d[i++] = (char)('0' + (v % 10)); v /= 10; }
    while (i > 0) *p++ = d[--i];
    return p;
}

static void put_stat(const char *tag) {
    char b[256];
    char *p = b;
    p = app_str(p, "tag="); p = app_str(p, tag);
    p = app_str(p, " frames="); p = app_int(p, g_frames);
    p = app_str(p, " bytes="); p = app_int(p, g_bytes);
    p = app_str(p, " err="); p = app_int(p, g_err);
    p = app_str(p, " idle="); p = app_int(p, g_idle_done);
    p = app_str(p, " exec="); p = app_int(p, g_exec_done);
    p = app_str(p, " w="); p = app_int(p, g_pd_w);
    p = app_str(p, " h="); p = app_int(p, g_pd_h);
    p = app_str(p, " stride="); p = app_int(p, g_pd_stride);
    p = app_str(p, " fmt="); p = app_int(p, g_pd_fmt);
    p = app_str(p, " size="); p = app_int(p, g_pd_size);
    *p++ = '\n';
    int fd = (int)sys_openat(AT_FDCWD, STAT_PATH,
                             O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (fd >= 0) { sys_write_raw(fd, b, p - b); sys_close(fd); }
}

static int wait_flag(volatile int *f, int ms) {
    for (int i = 0; i < ms / 10 && !*f && !g_err; i++) sys_nanosleep_ms(10);
    return *f;
}

static int probe_start(void) {
    dlopen_fn pdlopen = (dlopen_fn)g_dlsym(RTLD_DEFAULT, "dlopen");
    dlsym_fn pdlsym = (dlsym_fn)g_dlsym(RTLD_DEFAULT, "dlsym");
    if (!pdlopen || !pdlsym) { g_err = -1; NTLOG("no dlopen"); return 0; }
    void *core = pdlopen("libOmxCore.so", RTLD_NOW);
    if (!core) { g_err = -2; NTLOG("no core"); return 0; }
    OMX_ERRORTYPE (*init)(void) =
        (OMX_ERRORTYPE (*)(void))pdlsym(core, "OMX_Init");
    OMX_ERRORTYPE (*get)(OMX_HANDLETYPE *, OMX_STRING, OMX_PTR,
                         OMX_CALLBACKTYPE *) =
        (OMX_ERRORTYPE (*)(OMX_HANDLETYPE *, OMX_STRING, OMX_PTR,
                           OMX_CALLBACKTYPE *))pdlsym(core, "OMX_GetHandle");
    g_free_handle = (OMX_ERRORTYPE (*)(OMX_HANDLETYPE))
        pdlsym(core, "OMX_FreeHandle");
    if (!init || !get || !g_free_handle) {
        g_err = -3; NTLOG("no core entry"); return 0;
    }
    init();

    OMX_ERRORTYPE e = get(&g_h, "OMX.dji.video_reader.wlvdec", 0, &g_cbs);
    NTLOG_INT("handle=", (int)e);
    if (e != OMX_ErrorNone || !g_h) { g_err = (int)e; g_h = 0; return 0; }

    static unsigned char uri_buf[512];
    for (unsigned i = 0; i < sizeof(uri_buf); i++) uri_buf[i] = 0;
    OMX_PARAM_CONTENTURITYPE *uri = (OMX_PARAM_CONTENTURITYPE *)uri_buf;
    const char *json = WLV_URL;
    int jl = 0; while (json[jl]) jl++;
    uri->nSize = sizeof(OMX_PARAM_CONTENTURITYPE) + jl;
    uri->nVersion.s.nVersionMajor = 1;
    for (int i = 0; i <= jl; i++) uri->contentURI[i] = (OMX_U8)json[i];
    NTLOG_INT("uri=", (int)OMX_SetParameter(g_h, OMX_IndexParamContentURI, uri));

    OMX_PARAM_PORTDEFINITIONTYPE pd;
    int found = 0;
    for (OMX_U32 p = 0; p < 4; p++) {
        for (unsigned i = 0; i < sizeof(pd); i++) ((unsigned char *)&pd)[i] = 0;
        ver(&pd, sizeof(pd)); pd.nPortIndex = p;
        if (OMX_GetParameter(g_h, OMX_IndexParamPortDefinition, &pd) !=
            OMX_ErrorNone) continue;
        if (pd.eDir == OMX_DirOutput) { g_port = p; found = 1; break; }
    }
    if (!found) { g_err = -4; NTLOG("no output port"); return 0; }

    for (unsigned i = 0; i < sizeof(pd); i++) ((unsigned char *)&pd)[i] = 0;
    ver(&pd, sizeof(pd)); pd.nPortIndex = g_port;
    OMX_GetParameter(g_h, OMX_IndexParamPortDefinition, &pd);
    g_pd_w = (int)pd.format.video.nFrameWidth;
    g_pd_h = (int)pd.format.video.nFrameHeight;
    g_pd_stride = (int)pd.format.video.nStride;
    g_pd_fmt = (int)pd.format.video.eColorFormat;
    g_pd_size = (int)pd.nBufferSize;
    NTLOG_INT("w=", g_pd_w); NTLOG_INT("h=", g_pd_h);
    NTLOG_INT("stride=", g_pd_stride); NTLOG_INT("fmt=", g_pd_fmt);
    NTLOG_INT("size=", g_pd_size);
    NTLOG_INT("min=", (int)pd.nBufferCountMin);
    NTLOG_INT("actual=", (int)pd.nBufferCountActual);

    if (!pd.format.video.nFrameWidth) pd.format.video.nFrameWidth = 1920;
    if (!pd.format.video.nFrameHeight) pd.format.video.nFrameHeight = 1080;
    if (!pd.format.video.nStride) pd.format.video.nStride = 2048;
    if (!pd.format.video.nSliceHeight)
        pd.format.video.nSliceHeight = pd.format.video.nFrameHeight;
    if (!pd.format.video.eColorFormat)
        pd.format.video.eColorFormat = OMX_COLOR_FormatYUV420SemiPlanar;
    /* Never go below the component's minimum; the vendor pipe uses 7. */
    if (pd.nBufferCountMin < 7) pd.nBufferCountMin = 7;
    pd.nBufferCountActual = pd.nBufferCountMin;
    if (pd.nBufferCountActual > 8) pd.nBufferCountActual = 8;
    NTLOG_INT("set=", (int)OMX_SetParameter(g_h, OMX_IndexParamPortDefinition, &pd));

    for (unsigned i = 0; i < sizeof(pd); i++) ((unsigned char *)&pd)[i] = 0;
    ver(&pd, sizeof(pd)); pd.nPortIndex = g_port;
    OMX_GetParameter(g_h, OMX_IndexParamPortDefinition, &pd);
    g_pd_size = (int)pd.nBufferSize;
    if (!g_pd_size)
        g_pd_size = (int)pd.format.video.nStride *
                    (int)pd.format.video.nSliceHeight * 3 / 2;

    g_nbuf = 0;
    int want = (int)pd.nBufferCountActual;
    if (want > 8) want = 8;
    for (int i = 0; i < want; i++) {
        OMX_BUFFERHEADERTYPE *bh = 0;
        if (OMX_AllocateBuffer(g_h, &bh, g_port, 0, g_pd_size) !=
            OMX_ErrorNone) break;
        g_bufs[g_nbuf++] = bh;
    }
    NTLOG_INT("bufs=", g_nbuf);
    if (!g_nbuf) { g_err = -5; return 0; }

    g_idle_done = 0; g_exec_done = 0;
    OMX_SendCommand(g_h, OMX_CommandStateSet, OMX_StateIdle, 0);
    wait_flag(&g_idle_done, 2000);
    NTLOG_INT("idle=", g_idle_done);
    if (!g_idle_done) { g_err = g_err ? g_err : -6; return 0; }

    OMX_SendCommand(g_h, OMX_CommandStateSet, OMX_StateExecuting, 0);
    wait_flag(&g_exec_done, 2000);
    NTLOG_INT("exec=", g_exec_done);
    if (!g_exec_done) { g_err = g_err ? g_err : -7; return 0; }

    for (int i = 0; i < g_nbuf; i++) OMX_FillThisBuffer(g_h, g_bufs[i]);
    sys_nanosleep_ms(2500);
    return 1;
}

static void probe_stop(void) {
    g_stop = 1;
    if (!g_h) return;
    OMX_SendCommand(g_h, OMX_CommandStateSet, OMX_StateIdle, 0);
    sys_nanosleep_ms(300);
    for (int i = 0; i < g_nbuf; i++) {
        if (g_bufs[i]) OMX_FreeBuffer(g_h, g_port, g_bufs[i]);
        g_bufs[i] = 0;
    }
    g_nbuf = 0;
    if (g_free_handle) g_free_handle(g_h);
    g_h = 0;
    NTLOG("stopped");
}

static void touch(const char *path) {
    int fd = (int)sys_openat(AT_FDCWD, path,
                             O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (fd >= 0) sys_close(fd);
}

static void *worker(void *arg) {
    (void)arg;
    for (;;) {
        if (sys_faccessat(AT_FDCWD, ARM_PATH, 0) == 0) {
            NTLOG("armed");
            sys_unlink(DONE_PATH);
            g_frames = g_bytes = g_err = 0;
            g_stop = 0;
            int ok = probe_start();
            put_stat(ok ? "ok" : "fail");
            probe_stop();
            touch(DONE_PATH);
            sys_unlink(ARM_PATH);
            NTLOG("done");
        }
        sys_nanosleep_ms(200);
    }
    return 0;
}

int natartos_mod_init(void *(*loader_dlsym)(void *, const char *)) {
    g_dlsym = (dlsym_fn)loader_dlsym;
    g_pcreate = (pthread_create_fn)g_dlsym(RTLD_DEFAULT, "pthread_create");
    if (!g_pcreate) return 1;
    unsigned long tid;
    if (g_pcreate(&tid, 0, (void *(*)(void *))worker, 0)) return 1;
    return 0;
}
