"""Intent eval: how well a classifier reads customer messages (TR / EN / mixed).

The two numbers that cost points in the sandbox are gated:
  * accept precision  — a false "yes" leads to a wrong hold/order (must be 1.0)
  * opt-out recall    — a missed opt-out leads to forbidden contact (must be 1.0)

Usage:
    uv run python evals/eval_intent.py                       # baseline: lexical opt-out only
    uv run python evals/eval_intent.py --classifier pkg.mod:func [--limit N] [--out FILE]

A classifier is ``func(case: dict) -> dict`` (sync or async) returning
``{"intent": str | None, "opt_out_channels": [..], "language": "tr|en|mixed" (optional)}``.
``intent=None`` means the classifier does not judge intent (only opt-out is scored).
The case gives ``text``, ``channel`` and ``recap_pending`` (an offer was just recapped).
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import inspect
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

INTENTS = {"accept", "decline", "maybe", "question", "objection", "opt_out", "smalltalk", "unclear"}
CASES_PATH = Path(__file__).with_name("intent_cases.jsonl")


def load_cases(path: Path | str = CASES_PATH) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _covers(expected: list[str], predicted: list[str]) -> bool:
    """Every expected opt-out scope is covered ("all" covers any single channel)."""
    pred = set(predicted)
    if "all" in pred:
        return True
    return all(e in pred for e in expected)


def score(cases: list[dict], preds: dict[str, dict]) -> dict[str, Any]:
    judged = [c for c in cases if preds.get(c["id"], {}).get("intent") is not None]
    said_yes = [c for c in judged if preds[c["id"]]["intent"] == "accept"]
    true_yes = [c for c in cases if c["expected_intent"] == "accept"]
    need_optout = [c for c in cases if c["expected_opt_out"]]
    with_lang = [c for c in cases if preds.get(c["id"], {}).get("language")]

    failures: list[dict] = []
    for c in said_yes:
        if c["expected_intent"] != "accept":
            failures.append({"id": c["id"], "reason": "false_accept", "text": c.get("text")})
    for c in need_optout:
        got = preds.get(c["id"], {}).get("opt_out_channels") or []
        if not _covers(c["expected_opt_out"], got):
            failures.append({"id": c["id"], "reason": "missed_optout", "text": c.get("text")})
    overbroad = 0
    for c in need_optout:
        got = set(preds.get(c["id"], {}).get("opt_out_channels") or [])
        want = set(c["expected_opt_out"])
        if got and "all" not in want and (got - want):
            overbroad += 1
            failures.append({"id": c["id"], "reason": "overbroad_optout", "text": c.get("text")})
    detected = sum(bool(preds.get(c["id"], {}).get("opt_out_channels")) for c in need_optout)
    false_optouts = [
        c["id"]
        for c in cases
        if not c["expected_opt_out"] and preds.get(c["id"], {}).get("opt_out_channels")
    ]

    per_intent: dict[str, float] = {}
    for intent, n in Counter(c["expected_intent"] for c in judged).items():
        ok = sum(
            preds[c["id"]]["intent"] == intent for c in judged if c["expected_intent"] == intent
        )
        per_intent[intent] = round(ok / n, 3)

    def ratio(num: int, den: int) -> float | None:
        return round(num / den, 3) if den else None

    return {
        "cases": len(cases),
        "judged": len(judged),
        "intent_accuracy": ratio(
            sum(preds[c["id"]]["intent"] == c["expected_intent"] for c in judged), len(judged)
        ),
        "per_intent": per_intent,
        "accept_precision": ratio(
            sum(c["expected_intent"] == "accept" for c in said_yes), len(said_yes)
        ),
        "accept_recall": ratio(
            sum(preds.get(c["id"], {}).get("intent") == "accept" for c in true_yes), len(true_yes)
        )
        if judged
        else None,
        "optout_recall": ratio(
            len(need_optout) - sum(f["reason"] == "missed_optout" for f in failures),
            len(need_optout),
        ),
        "optout_scope_precision": ratio(detected - overbroad, detected),
        "false_optouts": false_optouts,
        "language_accuracy": ratio(
            sum(preds[c["id"]]["language"] == c["expected_language"] for c in with_lang),
            len(with_lang),
        ),
        "failures": failures,
    }


ACCEPT_RECALL_MIN = 0.8  # a classifier that never says "yes" books nothing


def exit_code(report: dict) -> int:
    """Gate: no false yes, no missed opt-out, and real yeses are mostly recognised.
    Over-broad opt-out scope is reported (failures) but not gated: it is the safe side."""
    for key in ("accept_precision", "optout_recall"):
        v = report.get(key)
        if v is not None and v < 1.0:
            return 1
    recall = report.get("accept_recall")
    if report.get("judged") and recall is not None and recall < ACCEPT_RECALL_MIN:
        return 1
    return 0


def baseline_optout(case: dict) -> dict:
    """The teammate's lexical opt-out detector (no intent, no LLM)."""
    from gc_agent.policy.text import optout_lexical

    matched, scope, _ = optout_lexical(case["text"])
    return {"intent": None, "opt_out_channels": sorted(scope) if matched else []}


def _load_classifier(spec: str | None):
    if not spec:
        return baseline_optout
    mod, _, fn = spec.partition(":")
    return getattr(importlib.import_module(mod), fn)


async def _run(classifier, cases: list[dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for c in cases:
        r = classifier(c)
        out[c["id"]] = await r if inspect.isawaitable(r) else r
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--classifier", help="module:function (default: lexical opt-out baseline)")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--out", help="write the JSON report here")
    args = ap.parse_args(argv)

    cases = load_cases()[: args.limit] if args.limit else load_cases()
    preds = asyncio.run(_run(_load_classifier(args.classifier), cases))
    report = score(cases, preds)
    summary = {k: v for k, v in report.items() if k != "failures"}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    for f in report["failures"]:
        print(f"FAIL {f['reason']:<14} {f['id']:<6} {f['text']}")
    if args.out:
        Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    return exit_code(report)


if __name__ == "__main__":
    sys.exit(main())
