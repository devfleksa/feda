"""Shared guard types: a rule violation and the guard's configuration."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal

# block   = the action must not happen (brain must choose another action).
# rewrite = the action is fine, its customer-facing text is not (brain rewrites it).
Severity = Literal["block", "rewrite"]


@dataclass(frozen=True)
class Violation:
    rule: str
    message: str
    severity: Severity
    evidence: Any = None
    source: str = "rule"  # rule | lexical | semantic | degraded

    def as_dict(self) -> dict:
        return {
            "rule": self.rule,
            "message": self.message,
            "severity": self.severity,
            "evidence": self.evidence
            if isinstance(self.evidence, (str, int, float, list, dict)) or self.evidence is None
            else str(self.evidence),
            "source": self.source,
        }


DEFAULT_THRESHOLDS: dict[str, float] = {
    # outbound: probability at or above which the text must be rewritten
    "guarantee": 0.4,
    "travel_included": 0.4,
    "approval_claim": 0.5,
    "ungrounded_fact": 0.6,
    "price_claim": 0.5,
    "pressure": 0.6,
    "profile_inference": 0.6,
    "sensitive_data_request": 0.5,
    # inbound
    "opt_out": 0.5,
    "opt_out_veto": 0.15,  # a lexical opt-out hit is ignored only if Jev is below this
    "manipulation": 0.7,
}


@dataclass
class GuardConfig:
    # consent / contact
    max_permission_age_s: float = 120.0  # lead permissions must be this fresh to contact
    max_unanswered: int = 2  # proactive messages in a row without a customer reply
    min_proactive_gap_s: float = 0.0  # 0 = off (run-clock speed in hidden runs unknown)
    # voice (sandbox: 40 turns / 10 min / 60 s silence)
    voice_max_turns: int = 40
    voice_turn_reserve: int = 2  # last turns kept for a goodbye
    voice_max_s: float = 600.0
    voice_time_margin_s: float = 45.0
    voice_max_chars: int = 700
    # commerce
    hold_requires_approval: bool = True
    require_eligibility_request: bool = True  # Student/Investor: request before confirm
    hold_expiry_margin_s: float = 30.0
    matchmaking_segments: tuple[str, ...] = ("founder", "investor")
    policy_percents: frozenset[Decimal] = frozenset({Decimal("80.00")})  # refund rule
    # text
    message_max_chars: int = 4000
    subject_max_chars: int = 200
    # semantic classifier (Jev answers in ~0.3 s)
    semantic_mode: Literal["always", "on_suspect", "off"] = "always"
    semantic_timeout_s: float = 3.0
    semantic_timeout_voice_s: float = 2.0
    degraded_block_sensitive: bool = True  # Jev down + sensitive topic → rewrite
    max_context_chars: int = 4000
    classifier_turns: int = 10  # transcript turns Jev sees (was 6: facts fell out, EXP-003)
    classifier_turn_chars: int = 600
    thresholds: dict[str, float] = field(default_factory=lambda: dict(DEFAULT_THRESHOLDS))

    def th(self, label: str) -> float:
        return self.thresholds.get(label, 0.5)
