"""Live RTSP ingestion (Phase 2B-2C).

Per camera: one reader thread, one latest-frame slot, one processing thread,
one tracking session, and one zone session.  Blocking decode and inference run
off the API event loop.  See docs/RTSP.md.
"""
