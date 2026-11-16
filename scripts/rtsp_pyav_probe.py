"""PyAV live RTSP probe: records packet timing, decoded frame timing, and local receive time."""

import json
import sys
import time

import av

URL = sys.argv[1]
SECONDS = float(sys.argv[2])
OUT = sys.argv[3]

out = open(OUT, "w", encoding="utf-8")


def log(**kw):
    out.write(json.dumps(kw) + "\n")
    out.flush()


t0 = time.monotonic()
wall0 = time.time()
container = av.open(
    URL, options={"rtsp_transport": "tcp", "timeout": "5000000"}, timeout=(5.0, 5.0)
)
stream = container.streams.video[0]
log(
    event="opened",
    time_base=str(stream.time_base),
    codec=stream.codec_context.name,
    avg_rate=str(stream.average_rate),
    wall0=wall0,
)
n_pkt = n_frame = 0
try:
    for packet in container.demux(stream):
        now = time.monotonic() - t0
        if now > SECONDS:
            break
        if packet.size == 0:  # flush packet
            continue
        n_pkt += 1
        log(
            event="packet",
            t=round(now, 4),
            pts=packet.pts,
            dts=packet.dts,
            pts_s=None if packet.pts is None else round(float(packet.pts * stream.time_base), 4),
            size=packet.size,
            keyframe=packet.is_keyframe,
        )
        for frame in packet.decode():
            n_frame += 1
            log(
                event="frame",
                t=round(time.monotonic() - t0, 4),
                pts=frame.pts,
                pts_s=None if frame.pts is None else round(float(frame.pts * stream.time_base), 4),
            )
except Exception as exc:
    log(event="error", t=round(time.monotonic() - t0, 4), type=type(exc).__name__)
finally:
    log(event="end", t=round(time.monotonic() - t0, 4), packets=n_pkt, frames=n_frame)
    container.close()
    out.close()
