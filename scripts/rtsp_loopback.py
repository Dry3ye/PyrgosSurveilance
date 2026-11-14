"""Local RTSP relay for smoke tests.  Standard library only.

Serves each ``--path`` to RTSP clients over TCP-interleaved RTP (the transport the
ingestion reader requests).  The media is produced by an ffmpeg publisher that sends
RTP over UDP to ``--path=PATH:UDP_PORT:SDP_FILE``.  The SDP file is written by ffmpeg
(``-sdp_file``).

    python scripts/rtsp_loopback.py --listen 127.0.0.1:8554 \
        --path /cam1:5004:/tmp/smoke/cam1.sdp

Failure injection (for tests):
    kill -USR1 <pid>   closes every open RTSP client connection.  Clients reconnect.

This is a test tool, not a production media server.  It supports OPTIONS, DESCRIBE,
SETUP (TCP interleaved only), PLAY, and TEARDOWN.  It does not implement RTCP.
"""

from __future__ import annotations

import argparse
import queue
import signal
import socket
import struct
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Feed:
    path: str
    udp_port: int
    sdp_file: Path
    subscribers: list[queue.Queue[bytes]] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)
    packets: int = 0


class Relay:
    def __init__(self, feeds: dict[str, Feed]) -> None:
        self.feeds = feeds
        self.sessions: set[socket.socket] = set()
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.session_counter = 0

    # --- media ---------------------------------------------------------
    def start_feeds(self) -> None:
        for feed in self.feeds.values():
            threading.Thread(target=self._pump, args=(feed,), daemon=True).start()

    def _pump(self, feed: Feed) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", feed.udp_port))
        sock.settimeout(0.5)
        while not self.stop.is_set():
            try:
                packet, _ = sock.recvfrom(65535)
            except TimeoutError:
                continue
            except OSError:
                break
            frame = b"$\x00" + struct.pack(">H", len(packet)) + packet
            with feed.lock:
                feed.packets += 1
                subs = list(feed.subscribers)
            for q in subs:
                try:
                    q.put_nowait(frame)
                except queue.Full:
                    pass  # a slow client loses packets, as on a real network
        sock.close()

    # --- RTSP control --------------------------------------------------
    def serve(self, host: str, port: int) -> None:
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind((host, port))
        server.listen(16)
        server.settimeout(0.2)
        while not self.stop.is_set():
            try:
                conn, _ = server.accept()
            except TimeoutError:
                continue
            threading.Thread(target=self._client, args=(conn,), daemon=True).start()
        server.close()

    def drop_all(self) -> int:
        with self.lock:
            victims = list(self.sessions)
        for conn in victims:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        return len(victims)

    def _client(self, conn: socket.socket) -> None:
        with self.lock:
            self.sessions.add(conn)
        feed: Feed | None = None
        subscriber: queue.Queue[bytes] | None = None
        playing = False
        try:
            buffer = b""
            while not self.stop.is_set():
                head, sep, rest = buffer.partition(b"\r\n\r\n")
                if not sep:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    buffer += chunk
                    continue
                buffer = rest
                lines = head.decode("latin-1").split("\r\n")
                parts = [*lines[0].split(" "), "", ""]
                method, url = parts[0], parts[1]
                headers = {}
                for line in lines[1:]:
                    if ":" in line:
                        k, v = line.split(":", 1)
                        headers[k.strip().lower()] = v.strip()
                cseq = headers.get("cseq", "0")
                path = _path_of(url)
                base = f"rtsp://{conn.getsockname()[0]}:{conn.getsockname()[1]}"
                if method == "OPTIONS":
                    self._reply(conn, cseq, "Public: OPTIONS, DESCRIBE, SETUP, PLAY, TEARDOWN")
                elif method == "DESCRIBE":
                    feed = self._feed_for(path)
                    if feed is None:
                        self._reply(conn, cseq, status="404 Not Found")
                        continue
                    sdp = _sdp_with_control(feed.sdp_file.read_text(encoding="utf-8"))
                    body = sdp.encode()
                    self._reply(
                        conn,
                        cseq,
                        f"Content-Base: {base}{feed.path}/\r\n"
                        f"Content-Type: application/sdp\r\nContent-Length: {len(body)}",
                        body=body,
                    )
                elif method == "SETUP":
                    feed = self._feed_for(path)
                    transport = headers.get("transport", "")
                    if feed is None:
                        self._reply(conn, cseq, status="404 Not Found")
                    elif "TCP" not in transport.upper():
                        self._reply(conn, cseq, status="461 Unsupported Transport")
                    else:
                        self.session_counter += 1
                        self._reply(
                            conn,
                            cseq,
                            f"Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n"
                            f"Session: relay{self.session_counter};timeout=60",
                        )
                elif method == "PLAY":
                    if feed is None:
                        self._reply(conn, cseq, status="454 Session Not Found")
                        continue
                    subscriber = queue.Queue(maxsize=64)  # about 1 s of media: a real-time link
                    with feed.lock:
                        feed.subscribers.append(subscriber)
                    self._reply(conn, cseq, "Range: npt=0.000-")
                    playing = True
                    threading.Thread(
                        target=self._send, args=(conn, subscriber), daemon=True
                    ).start()
                elif method == "TEARDOWN":
                    self._reply(conn, cseq)
                    break
                else:
                    self._reply(conn, cseq, status="405 Method Not Allowed")
        except OSError:
            pass
        finally:
            if feed is not None and subscriber is not None and playing:
                with feed.lock:
                    if subscriber in feed.subscribers:
                        feed.subscribers.remove(subscriber)
            with self.lock:
                self.sessions.discard(conn)
            try:
                conn.close()
            except OSError:
                pass

    def _send(self, conn: socket.socket, subscriber: queue.Queue[bytes]) -> None:
        try:
            while not self.stop.is_set():
                try:
                    frame = subscriber.get(timeout=0.5)
                except queue.Empty:
                    continue
                conn.sendall(frame)
        except OSError:
            pass

    def _feed_for(self, path: str) -> Feed | None:
        return self.feeds.get(path)

    @staticmethod
    def _reply(
        conn: socket.socket,
        cseq: str,
        extra: str = "",
        status: str = "200 OK",
        body: bytes = b"",
    ) -> None:
        lines = [f"RTSP/1.0 {status}", f"CSeq: {cseq}"]
        if extra:
            lines.append(extra)
        message = ("\r\n".join(lines) + "\r\n\r\n").encode() + body
        conn.sendall(message)


def _path_of(url: str) -> str:
    """Map ``rtsp://host:port/cam1/streamid=0`` to ``/cam1``."""
    rest = url.split("://", 1)[-1]
    rest = rest.split("/", 1)[1] if "/" in rest else ""
    first = rest.split("/", 1)[0]
    return "/" + first if first else "/"


def _sdp_with_control(sdp: str) -> str:
    out: list[str] = []
    for line in sdp.splitlines():
        out.append(line)
        if line.startswith("m="):
            out.append("a=control:streamid=0")
    return "\r\n".join(out) + "\r\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--listen", default="127.0.0.1:8554")
    parser.add_argument(
        "--path",
        action="append",
        required=True,
        help="PATH:UDP_PORT:SDP_FILE, for example /cam1:5004:/tmp/smoke/cam1.sdp",
    )
    args = parser.parse_args(argv)
    feeds: dict[str, Feed] = {}
    for spec in args.path:
        path, port, sdp = spec.split(":", 2)
        feeds[path] = Feed(path=path, udp_port=int(port), sdp_file=Path(sdp))
    relay = Relay(feeds)
    relay.start_feeds()

    def on_usr1(_signum: int, _frame: object) -> None:
        dropped = relay.drop_all()
        print(f"dropped {dropped} RTSP connection(s)", flush=True)

    signal.signal(signal.SIGUSR1, on_usr1)
    host, port = args.listen.rsplit(":", 1)
    print(f"rtsp relay listening on {host}:{port} paths={sorted(feeds)}", flush=True)
    try:
        relay.serve(host, int(port))
    except KeyboardInterrupt:
        pass
    finally:
        relay.stop.set()
    return 0


if __name__ == "__main__":
    sys.exit(main())
