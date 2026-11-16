# PyAV live RTSP spike (gap a), run 1

Scope: one publisher stop on a local RTSP path. Not a camera test. Not a full dwell or clearance test.

Setup
- Publisher: ffmpeg (imageio-ffmpeg build), testsrc2 640x360 at 10 fps, H.264, RTP to UDP 5004.
- Relay: `scripts/rtsp_loopback.py` (test tool, not a media server), path /cam1, RTSP over TCP.
- Client: `scripts/rtsp_pyav_probe.py` with PyAV 18.1.0, `rtsp_transport=tcp`.
- Timeline (probe clock): connect 0 s; publisher stopped at about 13.6 s; packets stop at 14.83 s; stale packet at 19.84 s; read error (ExitError) at 24.86 s; publisher restarted after the probe ended.

Measured
- Connect backlog: packets pts 0.1 to 2.6 s all arrived within about 20 ms at 3.64 s. Output was buffered and delivered as a burst.
- Post-stop stale packet: pts 14.8 s, keyframe, arrived 5.0 s after the previous packet. Its pts continued the source timeline, so pts alone shows no gap.
- Steady arrival lag (receive time minus source pts) was constant at about -2.0 s, then jumped to +2.9 s on the stale packet.
- Loss surfaced as a read error 5 s after the last real packet. The read error was not raised at the stop itself.

Conclusion
- Source pts is a sequence, not a freshness proof. It cannot tell a stale packet from a live one.
- An arrival-lag check (receive time minus source time, compared with a steady baseline) catches both the connect burst and the post-stop stale packet in this run.
- Not yet verified: whether the stale packet is a relay artifact or what a real encoder/decoder does after power loss. The relay is a test tool.
- Real RTSP sending stays disabled.
