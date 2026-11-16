"""Alert text.  Subject and body show what is known at send time.

Never includes evidence links (none exist yet) and never logs the recipient.  The
recipient is only the ``To`` field of the outgoing message.
"""

from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from app.models.db import Camera, Incident, Site, Zone


def _local(value: datetime | None, tz: ZoneInfo) -> str:
    if value is None:
        return "unknown"
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(tz).strftime("%Y-%m-%d %H:%M:%S %Z")


def outcome_at_send(incident: Incident, tz: ZoneInfo) -> str:
    """The outcome known when the message is built.  Later changes are not reflected."""
    if incident.ended_at is not None:
        return f"Confirmed exit at {_local(incident.ended_at, tz)}"
    if incident.interrupted_at is not None:
        reason = incident.interruption_reason or "unknown reason"
        return f"Observation interrupted at {_local(incident.interrupted_at, tz)} ({reason})"
    return "Active at time of alert"


def build_alert(
    incident: Incident,
    camera: Camera,
    zone: Zone,
    site: Site | None,
    tz_name: str,
) -> tuple[str, str]:
    """Return ``(subject, body)`` for an initial alert."""
    tz = ZoneInfo(tz_name)
    severity = (incident.severity or "unknown").upper()
    site_name = site.name if site is not None else "unassigned site"
    confirmed = _local(incident.confirmed_at, tz)
    subject = f"[{severity}] Incident {incident.id} at {site_name}, {zone.name}"
    body = "\n".join(
        [
            f"Severity: {severity}",
            f"Incident reference: {incident.id}",
            f"Site: {site_name}",
            f"Camera: {camera.name}",
            f"Zone: {zone.name}",
            f"Confirmed (local time): {confirmed}",
            f"Outcome at send time: {outcome_at_send(incident, tz)}",
            "",
            "This is an automatic alert from Pyrgos. No reply is expected.",
        ]
    )
    return subject, body
