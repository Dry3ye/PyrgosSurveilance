"""Rule specification and validation.

Rules are data, not code. Each rule is a typed predicate set -- deliberately not an arbitrary
expression language -- so that it can be validated at load time, reviewed by a safety manager,
diffed in version control, and reasoned about without executing anything.

A rule that silently does nothing is worse than a rule that fails loudly, so loading is strict:
unknown keys, unknown kinds and impossible combinations raise.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .miniyaml import load_file
from .model import Compliance, Severity


class RuleConfigError(ValueError):
    pass


VALID_KINDS = {"ppe_absent", "zone_intrusion", "edge_proximity", "person_down"}
VALID_BASIS = {"standard", "site_policy", "system"}


@dataclass
class RuleSpec:
    id: str
    version: int
    kind: str
    severity: Severity
    description: str
    basis: str = "site_policy"
    zone_class: str | None = None
    attribute: str | None = None
    max_distance_m: float | None = None
    max_sigma_m: float | None = None   # refuse to assert if calibration error exceeds this
    min_still_s: float = 30.0
    persistence_s: float = 3.0
    min_frames: int = 6
    max_gap_s: float = 0.8
    cooldown_s: float = 300.0
    escalate_after_s: float | None = 300.0
    shift: str | None = None          # "day" | "night" | None
    require_upright: bool = False
    evidence_pre_s: float = 10.0
    evidence_post_s: float = 5.0
    enabled: bool = True
    notes: str = ""

    # -- validation --------------------------------------------------------------------

    def validate(self) -> None:
        if self.kind not in VALID_KINDS:
            raise RuleConfigError(f"{self.id}: unknown kind '{self.kind}'")
        if self.basis not in VALID_BASIS:
            raise RuleConfigError(f"{self.id}: unknown basis '{self.basis}'")
        if self.persistence_s <= 0:
            raise RuleConfigError(f"{self.id}: persistence_s must be > 0")
        if self.min_frames < 1:
            raise RuleConfigError(f"{self.id}: min_frames must be >= 1")
        if self.max_gap_s <= 0:
            raise RuleConfigError(f"{self.id}: max_gap_s must be > 0")
        if self.kind == "ppe_absent" and not self.attribute:
            raise RuleConfigError(f"{self.id}: ppe_absent requires 'attribute'")
        if self.kind in ("ppe_absent", "zone_intrusion") and not self.zone_class:
            raise RuleConfigError(f"{self.id}: {self.kind} requires 'zone_class'")
        if self.kind == "edge_proximity" and self.max_distance_m is None:
            raise RuleConfigError(f"{self.id}: edge_proximity requires 'max_distance_m'")
        if self.max_sigma_m is not None and self.max_distance_m is not None:
            if self.max_sigma_m >= self.max_distance_m:
                raise RuleConfigError(
                    f"{self.id}: max_sigma_m ({self.max_sigma_m}) must be smaller than "
                    f"max_distance_m ({self.max_distance_m}); the threshold would sit inside the "
                    "noise and the rule could never assert anything"
                )
        if self.zone_class == "all":
            raise RuleConfigError(
                f"{self.id}: zone_class 'all' is not allowed -- scope every rule to a zone class "
                "(a site-wide PPE rule generates complaints and gets switched off)"
            )
        if self.severity is Severity.P1 and self.kind != "person_down" and self.persistence_s > 2.0:
            raise RuleConfigError(
                f"{self.id}: P1 rules must confirm in <= 2 s; a slow P1 is not an imminent-danger "
                "rule. person_down is the documented exception -- immobility is inherently slow."
            )

    @property
    def dedupe_scope(self) -> str:
        return f"{self.id}:{self.zone_class or '-'}:{self.attribute or '-'}"


_FIELDS = {
    "id", "version", "kind", "severity", "description", "basis", "zone_class", "attribute",
    "max_distance_m", "max_sigma_m", "min_still_s", "persistence_s", "min_frames", "max_gap_s", "cooldown_s",
    "escalate_after_s", "shift", "require_upright", "evidence_pre_s", "evidence_post_s",
    "enabled", "notes",
}


def from_mapping(raw: dict[str, Any]) -> RuleSpec:
    if not isinstance(raw, dict):
        raise RuleConfigError(f"rule must be a mapping, got {type(raw).__name__}")
    unknown = set(raw) - _FIELDS
    if unknown:
        raise RuleConfigError(f"{raw.get('id', '<no id>')}: unknown keys {sorted(unknown)}")
    missing = {"id", "version", "kind", "severity", "description"} - set(raw)
    if missing:
        raise RuleConfigError(f"{raw.get('id', '<no id>')}: missing required keys {sorted(missing)}")
    payload = dict(raw)
    payload["severity"] = Severity(str(payload["severity"]).upper())
    spec = RuleSpec(**payload)
    spec.validate()
    return spec


@dataclass
class RuleSet:
    rules: list[RuleSpec] = field(default_factory=list)

    def __post_init__(self) -> None:
        seen: set[str] = set()
        for rule in self.rules:
            if rule.id in seen:
                raise RuleConfigError(f"duplicate rule id '{rule.id}'")
            seen.add(rule.id)
        self.rules.sort(key=lambda r: (r.severity.value, r.id))

    def __iter__(self):
        return iter(self.rules)

    def __len__(self) -> int:
        return len(self.rules)

    def enabled(self) -> list[RuleSpec]:
        return [r for r in self.rules if r.enabled]

    def by_id(self, rule_id: str) -> RuleSpec:
        for rule in self.rules:
            if rule.id == rule_id:
                return rule
        raise KeyError(rule_id)


def load_rules(path: str) -> RuleSet:
    data = load_file(path)
    if isinstance(data, dict):
        entries = data.get("rules", [])
    elif isinstance(data, list):
        entries = data
    else:
        raise RuleConfigError("rule file must contain a list or a mapping with a 'rules' key")
    if not isinstance(entries, list):
        raise RuleConfigError("'rules' must be a list")
    return RuleSet([from_mapping(entry) for entry in entries])


def rule_matches_shift(rule: RuleSpec, is_day: bool) -> bool:
    if rule.shift is None:
        return True
    return rule.shift == ("day" if is_day else "night")


__all__ = [
    "RuleSpec",
    "RuleSet",
    "RuleConfigError",
    "load_rules",
    "from_mapping",
    "rule_matches_shift",
    "Compliance",
]
