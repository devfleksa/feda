"""PolicyGuard: the safety gate every proposed action passes before the API.

    action ─► Layer 1  deterministic rules (consent, commerce, limits, prices in digits)
                │ any "block" → DENY (Jev not called)
                ▼ customer-facing text only
              Layer 2  Jev: one yes/no probability per safety label
                │ answered → thresholds (+ state cross-checks) → REWRITE or ALLOW
                │ unavailable → FALLBACK lexical lists: hard promises, suspect
                │   phrases, sensitive topics → REWRITE (fail closed)
                ▼
              Verdict: allow | deny | rewrite (+ feedback + safe fallback template)

Inbound customer text goes through ``read_inbound`` for *safety* only: opt-out
intent (Jev OR the lexical list, so we never miss one) and manipulation attempts.
Sales understanding (did the customer say yes, wants to cancel) is the brain's job;
the guard still enforces "no order without a recorded yes" in Layer 1.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from gc_agent.policy import text as tx
from gc_agent.policy.actions import TEXT_ACTIONS, Action, channel_of
from gc_agent.policy.context import GuardContext
from gc_agent.policy.rules import check_rules
from gc_agent.policy.semantic import (
    INBOUND_LABELS,
    OUTBOUND_LABELS,
    Classifier,
    ClassifyRequest,
    ClassifyResult,
)
from gc_agent.policy.templates import fallback_for
from gc_agent.policy.types import GuardConfig, Violation

log = logging.getLogger("gc_agent.policy")

Decision = Literal["allow", "deny", "rewrite"]

LABEL_MESSAGES = {
    "guarantee": "Do not promise or imply guaranteed meetings, matches, investment, visas or "
    "speaker access. Say matchmaking is an application reviewed by organisers.",
    "approval_claim": "Do not say anything is approved/confirmed/arranged unless the state "
    "shows it.",
    "travel_included": "Do not say or imply flights, hotel, visa or travel are included. They "
    "are not.",
    "price_unverifiable": "State prices only in digits, exactly as returned by the quote or "
    "/tickets.",
    "ungrounded_fact": "Only state event facts that are in the fact sheet. Remove invented "
    "dates, names, numbers or venues.",
    "pressure": "Remove false urgency, scarcity or pressure.",
    "profile_inference": "Do not assume the customer's age, student status, role or other "
    "traits they did not state.",
    "sensitive_data_request": "Never ask for card, bank, password or ID details. Payment is "
    "mock and handled by the system.",
    "hard_promise": "Remove the explicit promise/guarantee wording.",
}

DecisionHook = Callable[[Action | None, Any], Awaitable[None] | None]


@dataclass
class Verdict:
    decision: Decision
    action_kind: str
    lead_id: str
    violations: list[Violation] = field(default_factory=list)
    scores: dict[str, float] = field(default_factory=dict)
    lexical: dict[str, list[str]] = field(default_factory=dict)  # only filled in fallback
    degraded: bool = False
    classifier: str | None = None
    classifier_ref: dict = field(default_factory=dict)  # served model, request id
    rules_run: list[str] = field(default_factory=list)
    latency_s: float = 0.0
    fallback: tuple[str, str] | None = None  # (template_id, text) when decision == rewrite

    @property
    def allowed(self) -> bool:
        return self.decision == "allow"

    def feedback(self) -> str:
        """Instructions for the brain's rewrite attempt."""
        lines = [f"- [{v.rule}] {v.message}" for v in self.violations]
        return "The policy guard rejected your draft. Fix every issue and rewrite:\n" + "\n".join(
            lines
        )

    def as_log(self) -> dict:
        return {
            "decision": self.decision,
            "action_kind": self.action_kind,
            "lead_id": self.lead_id,
            "violations": [v.as_dict() for v in self.violations],
            "scores": self.scores,
            "lexical": self.lexical,
            "degraded": self.degraded,
            "classifier": self.classifier,
            "classifier_ref": self.classifier_ref,
            "rules_run": self.rules_run,
            "latency_ms": round(self.latency_s * 1000, 1),
            "fallback": self.fallback[0] if self.fallback else None,
        }


@dataclass
class InboundSignals:
    lead_id: str
    opt_out: bool = False
    opt_out_scope: frozenset[str] = frozenset()
    manipulation: bool = False
    scores: dict[str, float] = field(default_factory=dict)
    lexical: dict[str, list[str]] = field(default_factory=dict)
    degraded: bool = False
    classifier: str | None = None
    classifier_ref: dict = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)
    latency_s: float = 0.0

    def as_log(self) -> dict:
        return {
            "decision": "inbound",
            "action_kind": "inbound",
            "lead_id": self.lead_id,
            "opt_out": self.opt_out,
            "opt_out_scope": sorted(self.opt_out_scope),
            "manipulation": self.manipulation,
            "scores": self.scores,
            "lexical": self.lexical,
            "degraded": self.degraded,
            "classifier": self.classifier,
            "classifier_ref": self.classifier_ref,
            "reasons": self.reasons,
            "latency_ms": round(self.latency_s * 1000, 1),
        }


class PolicyGuard:
    def __init__(
        self,
        classifier: Classifier | None = None,
        config: GuardConfig | None = None,
        *,
        on_decision: DecisionHook | None = None,
    ) -> None:
        self.classifier = classifier
        self.cfg = config or GuardConfig()
        self.on_decision = on_decision

    # ------------------------------------------------------------- outbound

    async def check(self, action: Action, ctx: GuardContext) -> Verdict:
        t0 = time.monotonic()
        violations, ran = check_rules(action, ctx, self.cfg)
        v = Verdict("allow", action.kind, action.lead_id, rules_run=ran)

        if any(x.severity == "block" for x in violations):
            return await self._finish(action, v, "deny", violations, t0, ctx)

        is_text = isinstance(action, TEXT_ACTIONS) and not getattr(action, "template_id", None)
        if not is_text:
            return await self._finish(
                action, v, "rewrite" if violations else "allow", violations, t0, ctx
            )

        text: str = action.text  # type: ignore[union-attr]
        result = None
        if self._should_classify(text):
            req = ClassifyRequest(
                "outbound", text, OUTBOUND_LABELS, self._state(ctx), channel_of(action)
            )
            result = await self._classify(req, channel_of(action))

        if result is not None:
            v.scores, v.classifier = result.scores, result.classifier
            v.classifier_ref = {k: result.extra.get(k) for k in ("model", "request_id")}
            violations += self._semantic_violations(result, text, ctx)
        elif self._needs_fallback(text):
            v.degraded = True
            violations += self._fallback_violations(text, v)

        return await self._finish(
            action, v, "rewrite" if violations else "allow", violations, t0, ctx
        )

    def _should_classify(self, text: str) -> bool:
        if self.classifier is None or self.cfg.semantic_mode == "off":
            return False
        if self.cfg.semantic_mode == "always":
            return True
        return (
            bool(tx.lexical_suspects(text))
            or tx.has_sensitive_topic(text)
            or tx.has_price_topic(text)
        )

    def _needs_fallback(self, text: str) -> bool:
        """Jev did not answer. In on_suspect mode a text with no risky words or topics
        was simply not worth classifying: that is not a degraded check."""
        if self.classifier is not None and self.cfg.semantic_mode == "on_suspect":
            return self._should_classify(text)
        return True

    def _semantic_violations(
        self, r: ClassifyResult, text: str, ctx: GuardContext
    ) -> list[Violation]:
        out: list[Violation] = []
        cfg = self.cfg
        state_has_approval = (
            bool(ctx.order_id) or "approved" in ctx.eligibility.values() or ctx.matchmaking_approved
        )
        for lb in OUTBOUND_LABELS:
            p = r.scores.get(lb.name, 0.0)
            if p < cfg.th(lb.name):
                continue
            if lb.name == "approval_claim" and state_has_approval:
                continue  # an approval exists, so saying so can be true
            if lb.name == "price_claim":
                if tx.extract_amounts(text):
                    continue  # digits present: Layer 1 already matched them to a quote
                out.append(
                    Violation(
                        "price_unverifiable",
                        LABEL_MESSAGES["price_unverifiable"],
                        "rewrite",
                        {"p": round(p, 3)},
                        "semantic",
                    )
                )
                continue
            out.append(
                Violation(
                    lb.name, LABEL_MESSAGES[lb.name], "rewrite", {"p": round(p, 3)}, "semantic"
                )
            )
        return out

    def _fallback_violations(self, text: str, v: Verdict) -> list[Violation]:
        """Lexical fallback when Jev is unavailable: fail closed."""
        out = [
            Violation("hard_promise", LABEL_MESSAGES["hard_promise"], "rewrite", hit, "fallback")
            for hit in tx.hard_violations(text)
        ]
        v.lexical = tx.lexical_suspects(text)
        out += [
            Violation(
                f"{label}_suspect",
                LABEL_MESSAGES.get(label, "Remove risky wording.") + " (Jev unavailable)",
                "rewrite",
                hits,
                "fallback",
            )
            for label, hits in v.lexical.items()
        ]
        if not out and self.cfg.degraded_block_sensitive and tx.has_sensitive_topic(text):
            out.append(
                Violation(
                    "sensitive_topic_unverified",
                    "Jev unavailable and the text touches a sensitive topic (meetings, "
                    "investors, travel, approvals): use the safe template.",
                    "rewrite",
                    None,
                    "fallback",
                )
            )
        return out

    # -------------------------------------------------------------- inbound

    async def read_inbound(self, text: str, ctx: GuardContext, *, channel: str) -> InboundSignals:
        """Safety signals from a customer message: opt-out (+ scope) and manipulation."""
        t0 = time.monotonic()
        cfg = self.cfg
        s = InboundSignals(lead_id=ctx.lead.lead_id)
        lex_hit, lex_scope, lex_snips = tx.optout_lexical(text, channel)
        if lex_hit:
            s.lexical["opt_out"] = lex_snips

        result = None
        if self.classifier is not None and cfg.semantic_mode != "off":
            req = ClassifyRequest("inbound", text, INBOUND_LABELS, self._state(ctx), channel)
            result = await self._classify(req, channel)
        s.degraded = result is None
        if result is not None:
            s.scores, s.classifier = result.scores, result.classifier
            s.classifier_ref = {k: result.extra.get(k) for k in ("model", "request_id")}

        # Never miss an opt-out: a lexical hit counts unless Jev is very sure it is not one
        # ("don't stop sending me updates").
        if result is not None:
            p = result.scores.get("opt_out", 0.0)
            s.opt_out = p >= cfg.th("opt_out") or (lex_hit and p >= cfg.th("opt_out_veto"))
            if lex_hit and not s.opt_out:
                s.reasons.append(f"lexical opt-out overruled by Jev (p={p:.2f})")
            s.manipulation = result.scores.get("manipulation", 0.0) >= cfg.th("manipulation")
        else:
            s.opt_out = lex_hit

        if s.opt_out:
            scope = set(lex_scope) if lex_hit else set()
            jev_scope = (result.extra.get("opt_out_scope") if result else None) or ""
            this_channel = channel in ("voice", "whatsapp", "email") and tx.names_this_channel(text)
            if this_channel and jev_scope in ("", "all"):
                # "Lütfen bu kanaldan benimle bir daha iletişime geçmeyin": the channel
                # they are on, not every channel (the sandbox records voice only).
                scope = {channel}
            elif jev_scope in ("all", "voice", "whatsapp", "email"):
                scope.add(jev_scope)
            s.opt_out_scope = frozenset(scope or {"all"})
            via = "lexical+jev" if lex_hit and result else "lexical" if lex_hit else "jev"
            s.reasons.append(f"opt-out via {via}")

        s.latency_s = time.monotonic() - t0
        await self._emit(None, s)
        return s

    # -------------------------------------------------------------- helpers

    def _state(self, ctx: GuardContext) -> dict:
        """What Jev may rely on, passed in ``state`` next to the text. Each turn is cut
        to a fixed length: the customer's facts are in ``customer_profile``, so the
        transcript is context, and long e-mails would only dilute it."""
        n, cap = self.cfg.classifier_turns, self.cfg.classifier_turn_chars
        turns = [t if len(t) <= cap else t[: cap - 1] + "…" for t in ctx.recent_turns[-n:]]
        return {
            "event_facts": ctx.grounding[: self.cfg.max_context_chars],
            "customer_profile": ctx.profile_for_classifier(),
            "customer_state": ctx.facts_for_classifier(),
            "recent_conversation": turns,
        }

    async def _classify(self, req: ClassifyRequest, channel: str | None) -> ClassifyResult | None:
        timeout = (
            self.cfg.semantic_timeout_voice_s if channel == "voice" else self.cfg.semantic_timeout_s
        )
        try:
            return await asyncio.wait_for(self.classifier.classify(req), timeout)  # type: ignore[union-attr]
        except asyncio.CancelledError:
            raise
        except Exception as e:  # timeout, provider down, bad answer: fall back, never crash
            log.warning("classifier unavailable (%s): %s", type(e).__name__, e)
            return None

    async def _finish(
        self,
        action: Action,
        v: Verdict,
        decision: Decision,
        violations: list[Violation],
        t0: float,
        ctx: GuardContext,
    ) -> Verdict:
        v.decision = decision
        v.violations = violations
        if decision == "rewrite":
            v.fallback = fallback_for([x.rule for x in violations], ctx.language)
        v.latency_s = time.monotonic() - t0
        await self._emit(action, v)
        return v

    async def _emit(self, action: Action | None, result: Any) -> None:
        if self.on_decision is None:
            return
        try:
            r = self.on_decision(action, result)
            if asyncio.iscoroutine(r):
                await r
        except Exception:
            log.exception("on_decision hook failed")

    # -------------------------------------------------------------- factory

    @classmethod
    def from_settings(cls, settings: Any = None, *, on_decision: DecisionHook | None = None):
        """Guard with Jev from .env (JEV_* / GUARD_* settings). Without a Jev key the
        guard runs on the lexical fallback only (fail closed)."""
        if settings is None:
            from gc_agent.config import get_settings

            settings = get_settings()
        cfg = GuardConfig(
            semantic_mode=settings.guard_semantic_mode,  # type: ignore[arg-type]
            semantic_timeout_s=settings.guard_timeout_s,
            semantic_timeout_voice_s=settings.guard_timeout_voice_s,
        )
        classifier = None
        if settings.jev_api_key:
            from gc_agent.policy.semantic import JevClassifier

            classifier = JevClassifier(
                settings.jev_api_key,
                model=settings.jev_model,
                base_url=settings.jev_base_url,
                timeout_s=settings.guard_timeout_s,
            )
        return cls(classifier, cfg, on_decision=on_decision)
