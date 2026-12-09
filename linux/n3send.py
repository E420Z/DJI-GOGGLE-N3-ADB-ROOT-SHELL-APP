#!/usr/bin/env python3
"""n3send.py - Linux PC -> DJI Goggles N3 video sender (Solution A).

Linux port of the Windows-only `app/h264send.py`. The wire protocol, encoder
parameters and TCP settings are IDENTICAL to the Windows sender; the only
change is the capture source:

    Windows : dxcam (DXGI desktop duplication)
    Linux   : mss (X11)  -- or any frame source you plug into grab()

Wire format (unchanged): over one TCP connection to the goggles, each
access unit is sent as  <uint32-LE length><Annex-B AU>.  Default port 5572
(the h264live mod's listen port; 5570 is the legacy JPEG/pcstream port).

Encoder: h264_nvenc (NVIDIA, e.g. GTX 1050M) with ultra-low-latency options,
falling back to libx264 zerolatency if no NVENC is available.

Usage:
  python3 n3send.py                       # 1080p60, 30 Mbps, NVENC
  python3 n3send.py --host 192.168.60.2 --port 5572
  python3 n3send.py --encoder libx264    # software fallback
  python3 n3send.py --width 1280 --height 720 --fps 30 --bitrate 8000000

Prerequisites:
  pip install av mss numpy
  (NVENC needs the NVIDIA driver + ffmpeg built with h264_nvenc.)
"""
import argparse
import socket
import struct
import sys
import time


def parse_args():
    p = argparse.ArgumentParser(
        description='Linux PC -> DJI Goggles N3 video sender (Solution A).')
    p.add_argument('--host', default='192.168.60.2', help='goggles IP (default 192.168.60.2)')
    p.add_argument('--port', type=int, default=5572, help='goggles video port (default 5572 = h264live)')
    p.add_argument('--width', type=int, default=1920)
    p.add_argument('--height', type=int, default=1080)
    p.add_argument('--fps', type=int, default=60)
    p.add_argument('--bitrate', type=int, default=30_000_000)
    p.add_argument('--encoder', default='h264_nvenc',
                   help='h264_nvenc (default) or libx264')
    p.add_argument('--monitor', type=int, default=1, help='mss monitor index (default 1)')
    return p.parse_args()


def connect(host, port, timeout=4.0):
    s = socket.create_connection((host, port), timeout=timeout)
    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1 << 18)
    return s


def _build_codec(av, encoder, args):
    """Create + configure + open one H.264 encoder context."""
    codec = av.CodecContext.create(encoder, 'w')
    codec.width = args.width
    codec.height = args.height
    codec.pix_fmt = 'yuv420p'
    codec.bit_rate = args.bitrate
    # The reference sender sets `framerate` (not time_base) and leaves GOP to
    # the "g" option. Fall back to a correct 1/fps time_base if this PyAV
    # build has no settable `framerate`.
    try:
        codec.framerate = args.fps
    except Exception:
        # av.Fraction was removed in newer PyAV; use the stdlib Fraction.
        from fractions import Fraction
        codec.time_base = Fraction(1, args.fps)

    if encoder == 'h264_nvenc':
        codec.options = {
            'preset': 'p1', 'tune': 'ull', 'bf': '0', 'g': str(args.fps),
            'rc': 'cbr', 'delay': '0', 'zerolatency': '1', 'aud': '1',
            'repeat_headers': '1', 'spatial_aq': '1', 'temporal_aq': '1',
            'aq-strength': '8', 'rc-lookahead': '0',
        }
    else:  # libx264 software fallback
        codec.options = {
            'preset': 'ultrafast', 'tune': 'zerolatency',
            'g': str(args.fps), 'bf': '0',
        }
    codec.open()
    return codec


def make_encoder(args, log):
    """Create an H.264 encoder context matching the Windows sender's options.

    The requested encoder (default h264_nvenc) is tried first for lowest
    latency.  If it is not available -- no NVIDIA GPU/driver, or ffmpeg built
    without NVENC -- we automatically fall back to libx264 so the sender always
    starts instead of dying with an encoder error the user has to work around.
    """
    import av

    candidates = [args.encoder]
    if args.encoder == 'h264_nvenc':
        candidates.append('libx264')

    last_err = None
    for encoder in candidates:
        try:
            codec = _build_codec(av, encoder, args)
        except Exception as e:
            last_err = e
            log('[!] encoder %s unavailable: %s' % (encoder, e))
            continue
        log('[*] encoder %s %dx%d@%dfps %d bps' % (encoder, args.width,
                                                    args.height, args.fps,
                                                    args.bitrate))
        return codec
    raise SystemExit('No usable H.264 encoder (tried: %s).  Last error: %s'
                     % (', '.join(candidates), last_err))


class Capture:
    """Screen capture. Uses mss on X11; swap grab() for another source."""

    def __init__(self, args, log):
        try:
            import mss
        except ImportError:
            raise SystemExit('mss not installed.  Run:  pip install mss')
        # mss.MSS is the current factory; mss.mss() is deprecated but still
        # present in older releases, so fall back for compatibility.
        self.sct = mss.MSS() if hasattr(mss, 'MSS') else mss.mss()
        self.mon = self.sct.monitors[args.monitor]
        self.log = log
        self.log('[*] capturing monitor %d: %dx%d' %
                 (args.monitor, self.mon['width'], self.mon['height']))

    def grab(self):
        """Return a (width, height, 'bgra', bytes) tuple of the current screen."""
        shot = self.sct.grab(self.mon)
        # ScreenShot.bgra is the raw BGRx buffer as bytes (w*h*4).  There is no
        # .bytes attribute; .raw is the same buffer as a mutable bytearray.
        return shot.width, shot.height, 'bgra', shot.bgra


def main():
    args = parse_args()

    def log(msg):
        print(msg, flush=True)

    try:
        import av  # noqa: F401
    except ImportError:
        sys.exit('PyAV not installed.  Run:  pip install av')

    log('[*] connecting to %s:%d ...' % (args.host, args.port))
    try:
        sock = connect(args.host, args.port)
    except OSError as e:
        # ConnectionRefusedError / TimeoutError / network-unreachable are all
        # OSError subclasses. Give the user something diagnosable instead of a
        # raw traceback so a wrong IP or an unarmed receiver is obvious.
        sys.exit('[-] could not reach the goggles at %s:%d (%s).\n'
                 '    - Is the receiver armed on the goggles? (n3live.py listens on %d)\n'
                 '    - Is %s the goggles IP, and is it on the same network?' %
                 (args.host, args.port, e, args.port, args.host))
    log('[+] connected.')

    cap = Capture(args, log)
    codec = make_encoder(args, log)

    import numpy as np

    frames = 0
    nbytes = 0
    t_start = time.time()
    frame_dt = 1.0 / args.fps

    try:
        while True:
            t0 = time.time()

            w, h, fmt, buf = cap.grab()
            arr = np.frombuffer(buf, dtype=np.uint8).reshape(h, w, 4)
            frame = av.VideoFrame.from_ndarray(arr, format=fmt)
            # Scale to target resolution and convert to yuv420p for the encoder.
            frame = frame.reformat(width=args.width, height=args.height,
                                   format='yuv420p')

            for packet in codec.encode(frame):
                # PyAV Packet exposes its bytes via the buffer protocol; there
                # is no .bytes() method (removed/never present in current PyAV).
                data = bytes(packet)
                if not data:
                    continue
                sock.sendall(struct.pack('<I', len(data)) + data)
                frames += 1
                nbytes += len(data)

            # Pace to the target frame rate.
            elapsed = time.time() - t0
            if elapsed < frame_dt:
                time.sleep(frame_dt - elapsed)

            if frames and frames % 60 == 0:
                dt = time.time() - t_start
                log('[*] %d frames  %.1f fps  %.1f kbps' %
                    (frames, frames / dt, nbytes * 8 / dt / 1000))
    except KeyboardInterrupt:
        log('[*] stopping ...')
    except (BrokenPipeError, ConnectionResetError, OSError) as e:
        log('[-] connection lost: %s' % e)
    finally:
        try:
            for packet in codec.encode(None):  # flush
                data = bytes(packet)
                if data:
                    sock.sendall(struct.pack('<I', len(data)) + data)
        except Exception:
            pass
        sock.close()
        log('[+] done. %d frames sent.' % frames)


if __name__ == '__main__':
    main()
    
