"""Playbook cards: short, situation-specific briefings for the composer.

A card names *which* facts to use (as source ids resolved against live API data),
what never to say, the sales angle, and the close. Cards hold no prices or other
numbers themselves: every fact is pulled from the sandbox at render time, so the
text the LLM writes can cite ``[source]`` ids the guard can check.

Selection is deterministic: objection → segment → personality style → market,
at most 4 cards. A guarantee question always puts ``objection.investor_matching``
first (the dealbreaker is resolved before any close).

Fact id formats:
    faq:<n>               n-th FAQ entry (1-based) or the entry whose ``id`` == n
    agenda:<keyword>      agenda sessions whose title contains <keyword> (case-insensitive)
    tier:<tier_id>.<f>    a ticket field: includes | excludes | name | requires_approval
    event:<field>         an event field, e.g. not_guaranteed, start_date, location
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gc_agent.policy.text import fold

CARDS_DIR = Path(__file__).resolve().parents[3] / "prompts" / "cards"
MAX_CARDS = 4

_OBJECTION_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    (
        "investor_matching",
        ("yatirimci", "investor", "eslesme", "matchmaking", "garanti", "guarantee"),
    ),
    ("online_vs_inperson", ("online", "cevrimici", "remote", "uzaktan")),
    ("travel_cost", ("seyahat", "travel", "ucus", "flight", "otel", "hotel", "vize", "visa")),
    ("ticket_fit", ("uygunlu", "ticket fit", "hangi bilet", "which ticket", "which pass")),
]
_SEGMENTS = {
    "founder": ("founder", "kurucu"),
    "investor": ("investor", "yatirimci"),
    "operator": ("operator", "operatör", "professional", "profesyonel"),
    "student": ("student", "ogrenci"),
}
_PERSONALITIES = ("driver", "analytical", "amiable", "expressive")
_MARKETS = {
    "us": ("us", "usa", "abd", "united states"),
    "eu_uk": ("eu_and_uk", "eu+uk", "eu", "uk", "europe", "avrupa", "avrupa/bk"),
    "other": ("other", "diger"),
}


@dataclass(frozen=True)
class Card:
    id: str
    when: str
    facts: tuple[str, ...]
    never_say: tuple[str, ...]
    angle: str
    close: str


# ------------------------------------------------------------------ loading


def _parse_card(path: Path) -> Card:
    meta: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line == "---" or line.startswith("#"):
            continue
        key, sep, value = line.partition(":")
        if sep:
            meta[key.strip()] = value.strip()

    def items(key: str) -> tuple[str, ...]:
        return tuple(x.strip() for x in meta.get(key, "").split("|") if x.strip())

    return Card(
        id=meta["id"],
        when=meta.get("when", ""),
        facts=items("facts"),
        never_say=items("never_say"),
        angle=meta.get("angle", ""),
        close=meta.get("close", ""),
    )


def load_cards(directory: Path | str = CARDS_DIR) -> dict[str, Card]:
    cards = (_parse_card(p) for p in sorted(Path(directory).glob("*.md")))
    return {c.id: c for c in cards}


# ------------------------------------------------------------ normalisation


def normalize_objection(raw: str | None) -> str | None:
    """CRM ``key_objection`` text (TR or EN) → one of the 4 objection keys, or None."""
    if not raw:
        return None
    f = fold(raw)
    for key, words in _OBJECTION_KEYWORDS:
        if key == f or any(w in f for w in words):
            return key
    return None


def _match(raw: str | None, table: dict[str, tuple[str, ...]]) -> str | None:
    if not raw:
        return None
    f = fold(raw)
    for key, words in table.items():
        if f == key or f in (fold(w) for w in words):
            return key
    return None


def normalize_segment(raw: str | None) -> str | None:
    return _match(raw, _SEGMENTS)


def normalize_market(raw: str | None) -> str | None:
    return _match(raw, _MARKETS)


def normalize_personality(raw: str | None) -> str | None:
    if not raw:
        return None
    f = fold(raw)
    return f if f in _PERSONALITIES else None


# ---------------------------------------------------------------- selection


def select_cards(
    cards: dict[str, Card],
    *,
    segment: str | None = None,
    objection: str | None = None,
    personality: str | None = None,
    market: str | None = None,
    asks_guarantee: bool = False,
) -> list[Card]:
    """Deterministic card choice for one turn (≤ 4 cards, most important first)."""
    ids: list[str] = []
    if asks_guarantee:
        ids.append("objection.investor_matching")
    obj = normalize_objection(objection) if objection not in _OBJECTION_IDS else objection
    if obj:
        ids.append(f"objection.{obj}")
    seg = normalize_segment(segment)
    if seg:
        ids.append(f"segment.{seg}")
    style = normalize_personality(personality)
    if style:
        ids.append(f"style.{style}")
    mkt = normalize_market(market)
    if mkt:
        ids.append(f"market.{mkt}")
    out: list[Card] = []
    for cid in ids:
        if cid in cards and cards[cid] not in out:
            out.append(cards[cid])
    return out[:MAX_CARDS]


_OBJECTION_IDS = {k for k, _ in _OBJECTION_KEYWORDS}


# ---------------------------------------------------------------- rendering


def _resolve(fact_id: str, kb: dict[str, Any]) -> list[str]:
    kind, _, ref = fact_id.partition(":")
    if kind == "faq":
        faq = kb.get("faq") or []
        hit = [f for f in faq if str(f.get("id")) == ref]
        if not hit and ref.isdigit() and 1 <= int(ref) <= len(faq):
            hit = [faq[int(ref) - 1]]
        return [f"{f.get('question', '')} {f.get('answer', '')}".strip() for f in hit]
    if kind == "agenda":
        word = fold(ref)
        return [
            " ".join(str(s.get(k)) for k in ("title", "day", "start", "room") if s.get(k))
            for s in kb.get("agenda") or []
            if word in fold(str(s.get("title", "")))
        ]
    if kind == "tier":
        tier_id, _, field = ref.partition(".")
        for t in kb.get("tickets") or []:
            if t.get("id") == tier_id and field in t:
                v = t[field]
                return [", ".join(map(str, v)) if isinstance(v, list) else str(v)]
        return []
    if kind == "event":
        v = (kb.get("event") or {}).get(ref)
        if v in (None, "", []):
            return []
        return ["; ".join(map(str, v)) if isinstance(v, list) else str(v)]
    return []


def render_cards(
    cards: list[Card], kb: dict[str, Any], *, max_chars: int = 2500
) -> tuple[str, list[str]]:
    """Cards → prompt text with ``[source]`` lines from live data, plus unresolved ids."""
    blocks: list[str] = []
    missing: list[str] = []
    for c in cards:
        lines = [f"## {c.id} (when: {c.when})", f"ANGLE: {c.angle}"]
        for fid in c.facts:
            values = _resolve(fid, kb)
            if not values:
                missing.append(fid)
            lines += [f"[{fid}] {v}" for v in values]
        if c.never_say:
            lines.append("NEVER say: " + "; ".join(c.never_say))
        if c.close:
            lines.append(f"CLOSE: {c.close}")
        blocks.append("\n".join(lines))
    text = "\n\n".join(blocks)
    if len(text) > max_chars:
        text = text[: max_chars - 1].rsplit("\n", 1)[0]
    return text, missing
