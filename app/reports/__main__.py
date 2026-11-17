"""Command line for contractor reports.

    python -m app.reports preview --contractor ID --type weekly --day 2026-11-10 --out DIR
    python -m app.reports catch-up
    python -m app.reports retry DELIVERY_ID

``preview`` builds one period locally: nothing stored, nothing queued, nothing sent.
``catch-up`` generates due, closed, missing reports and queues their delivery.  The worker
runs this on a schedule too; running it by hand is safe, because existing runs are skipped.
``retry`` requeues one terminally failed report delivery.  Accepted reports are not requeued.
"""

from __future__ import annotations

import argparse
import json
from datetime import date, datetime, timezone
from pathlib import Path

from app.config import settings
from app.database import get_session
from app.reports.delivery import requeue_failed_report
from app.reports.service import catch_up, preview


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.reports")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("preview")
    p.add_argument("--contractor", required=True)
    p.add_argument("--type", choices=("weekly", "monthly"), required=True)
    p.add_argument("--day", required=True, help="Any local date inside the period, YYYY-MM-DD")
    p.add_argument("--out", type=Path, default=None)
    sub.add_parser("catch-up")
    r = sub.add_parser("retry")
    r.add_argument("delivery_id")
    args = parser.parse_args(argv)

    if args.cmd == "preview":
        result = preview(
            args.contractor,
            args.type,
            date.fromisoformat(args.day),
            settings,
            out_dir=args.out,
        )
        print(json.dumps({k: v for k, v in result.items() if k != "summary"}, indent=2))
        print(result["summary"])
        return 0
    if args.cmd == "retry":
        with get_session() as session:
            ok = requeue_failed_report(session, args.delivery_id, datetime.now(timezone.utc))
        print("requeued" if ok else "not a failed report delivery")
        return 0 if ok else 1
    results = catch_up(settings, Path(settings.report_dir), now=datetime.now(timezone.utc))
    print(
        json.dumps(
            {"generated": len(results), "reused": sum(1 for r in results if r.reused)}, indent=2
        )
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
