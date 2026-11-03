"""Load test script for ObsidianSurveilance.

Usage:

    # Start the server in one terminal:
    uvicorn app.main:app --host 0.0.0.0 --port 8000

    # Run the load test in another:
    python tests/load_test.py

The script sends concurrent POST /process requests with a blank frame and
reports throughput (req/s) and latency percentiles.
"""

from __future__ import annotations

import concurrent.futures
import statistics
import time
from typing import Any

import numpy as np
import requests

BASE_URL = "http://127.0.0.1:8000"
NUM_REQUESTS = 50
CONCURRENCY = 10
SERVER_PORT = 8000


def make_frame_bytes() -> bytes:
    """Create a small blank JPEG frame."""
    import cv2

    img = np.zeros((480, 640, 3), dtype=np.uint8)
    _, encoded = cv2.imencode(".jpg", img)
    return encoded.tobytes()


def post_frame(frame_bytes: bytes, request_id: int) -> dict[str, Any]:
    """Send a single POST /process request and return timing info."""
    start = time.perf_counter()
    try:
        resp = requests.post(
            f"{BASE_URL}/process",
            files={"file": ("frame.jpg", frame_bytes, "image/jpeg")},
            timeout=30,
        )
        elapsed = time.perf_counter() - start
        return {
            "request_id": request_id,
            "status_code": resp.status_code,
            "elapsed": elapsed,
            "ok": resp.status_code == 200,
        }
    except Exception as exc:  # capture all request errors
        elapsed = time.perf_counter() - start
        return {
            "request_id": request_id,
            "status_code": None,
            "elapsed": elapsed,
            "ok": False,
            "error": str(exc),
        }


def run_load_test() -> None:
    """Run the load test and print a summary report."""
    frame_bytes = make_frame_bytes()

    print(f"Load testing {BASE_URL}/process")
    print(f"  Requests: {NUM_REQUESTS}")
    print(f"  Concurrency: {CONCURRENCY}")
    print()

    start_all = time.perf_counter()
    results: list[dict[str, Any]] = []

    with concurrent.futures.ThreadPoolExecutor(max_workers=CONCURRENCY) as ex:
        futures = [ex.submit(post_frame, frame_bytes, i) for i in range(NUM_REQUESTS)]
        for future in concurrent.futures.as_completed(futures):
            results.append(future.result())

    total_elapsed = time.perf_counter() - start_all

    ok_results = [r for r in results if r["ok"]]
    fail_results = [r for r in results if not r["ok"]]

    if ok_results:
        latencies = sorted(r["elapsed"] for r in ok_results)
        p50 = statistics.median(latencies)
        p95 = latencies[int(len(latencies) * 0.95) - 1]
        p99 = latencies[int(len(latencies) * 0.99) - 1]
        mean_latency = statistics.mean(latencies)
    else:
        p50 = p95 = p99 = mean_latency = 0.0

    throughput = len(ok_results) / total_elapsed

    print("=" * 60)
    print("LOAD TEST RESULTS")
    print("=" * 60)
    print(f"  Total time:     {total_elapsed:.2f}s")
    print(f"  Successful:     {len(ok_results)}/{NUM_REQUESTS}")
    print(f"  Failed:         {len(fail_results)}/{NUM_REQUESTS}")
    print(f"  Throughput:     {throughput:.2f} req/s")
    print(f"  Mean latency:   {mean_latency*1000:.1f}ms")
    print(f"  p50 latency:    {p50*1000:.1f}ms")
    print(f"  p95 latency:    {p95*1000:.1f}ms")
    print(f"  p99 latency:    {p99*1000:.1f}ms")
    print("=" * 60)

    if fail_results:
        print("\nFailures:")
        for r in fail_results[:5]:
            print(f"  Request {r['request_id']}: {r.get('error', r['status_code'])}")

    # Pass/fail criteria
    assert len(fail_results) == 0, f"{len(fail_results)} requests failed"
    assert throughput >= 5.0, f"Throughput {throughput:.2f} req/s below target 5.0"
    assert p95 < 1.0, f"p95 latency {p95*1000:.1f}ms above target 1000ms"

    print("\nAll load test assertions passed.")


if __name__ == "__main__":
    run_load_test()
