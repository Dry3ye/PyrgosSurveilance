"""Email provider interface.

Email is the v1 channel.  Real SMTP or API providers are added behind this interface
at deployment time.  Tests use ``FakeEmailProvider``.

Outcome rules the worker relies on:

* ``SendResult(accepted)``: the provider accepted the message.  That is not inbox
  delivery.  Delivery and bounce arrive later as provider events.
* ``TransientSendError``: the send definitely did not happen.  Retry later.
* ``AmbiguousSendError``: the outcome is unknown, for example the connection dropped
  after the message was handed over.  The worker reconciles before any resend.
* ``PermanentSendError``: the provider refused the message.  Do not retry.

Every send carries a stable idempotency key (the job id).  A provider that supports
reconciliation can report whether a message with that key was already accepted.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from enum import Enum
from typing import Protocol


class SendOutcome(str, Enum):
    ACCEPTED = "accepted"
    TRANSIENT = "transient"
    PERMANENT = "permanent"


@dataclass(frozen=True)
class Attachment:
    filename: str
    content_type: str
    data: bytes


@dataclass(frozen=True)
class OutgoingEmail:
    idempotency_key: str
    to: str
    subject: str
    body: str
    attachments: tuple[Attachment, ...] = ()


@dataclass(frozen=True)
class SendResult:
    outcome: SendOutcome
    provider_message_id: str | None = None
    error_code: str | None = None


class TransientSendError(Exception):
    """The send did not happen.  Safe to retry."""

    code = "provider_unavailable"

    def __init__(self) -> None:
        super().__init__("transient provider failure")


class PermanentSendError(Exception):
    """The provider refused the message.  Do not retry."""

    code = "provider_rejected"

    def __init__(self) -> None:
        super().__init__("provider rejected the message")


class AmbiguousSendError(Exception):
    """The send may have happened.  Reconcile before resending."""

    code = "ambiguous_outcome"

    def __init__(self) -> None:
        super().__init__("send outcome unknown")


class EmailProvider(Protocol):
    supports_reconcile: bool

    def send(self, email: OutgoingEmail) -> SendResult:
        """Send one message.  Raises one of the errors above, or returns a SendResult."""

    def find_accepted(self, idempotency_key: str) -> SendResult | None:
        """Return the accepted result for this key, or None.  Only if supports_reconcile."""

    def record_event(self, provider_message_id: str, kind: str) -> None:
        """Provider callback hook.  Not used by the worker."""


@dataclass
class FakeEmailProvider:
    """In-memory provider for tests and the local demonstration.

    ``script`` is consumed one entry per send call.  Entries are ``"accept"``,
    ``"transient"``, ``"permanent"``, ``"accept_then_drop"`` (accepts, then raises an
    ambiguous error as if the connection dropped), ``"drop_before_accept"`` (raises an
    ambiguous error without accepting), or ``"block"`` (waits on ``release`` and then
    accepts, to simulate a slow provider).  When the script is empty, sends are accepted.
    """

    script: list[str] = field(default_factory=list)
    supports_reconcile: bool = True
    release: threading.Event = field(default_factory=threading.Event)
    entered: threading.Event = field(
        default_factory=threading.Event
    )  # set when a blocked send starts
    messages: list[OutgoingEmail] = field(default_factory=list)  # accepted messages
    attempts: list[OutgoingEmail] = field(default_factory=list)  # every send call
    _accepted: dict[str, SendResult] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def _accept(self, email: OutgoingEmail) -> SendResult:
        with self._lock:
            # A duplicate key is accepted once.  This mirrors a provider that honours
            # idempotency keys.  Without that, the same message would be counted twice.
            if email.idempotency_key in self._accepted:
                return self._accepted[email.idempotency_key]
            message_id = f"fake-{len(self.messages) + 1}"
            result = SendResult(SendOutcome.ACCEPTED, provider_message_id=message_id)
            self.messages.append(email)
            self._accepted[email.idempotency_key] = result
            return result

    def send(self, email: OutgoingEmail) -> SendResult:
        with self._lock:
            self.attempts.append(email)
            step = self.script.pop(0) if self.script else "accept"
        if step == "transient":
            raise TransientSendError()
        if step == "permanent":
            raise PermanentSendError()
        if step == "drop_before_accept":
            raise AmbiguousSendError()
        if step == "block":
            self.entered.set()
            self.release.wait()
            return self._accept(email)
        result = self._accept(email)
        if step == "accept_then_drop":
            raise AmbiguousSendError()
        return result

    def find_accepted(self, idempotency_key: str) -> SendResult | None:
        with self._lock:
            return self._accepted.get(idempotency_key)

    def record_event(self, provider_message_id: str, kind: str) -> None:
        return None
