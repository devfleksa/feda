"""Pre-approved fallback texts. They carry no prices, dates or promises, so they skip
the text checks; consent and contact rules still apply. A template is only used
verbatim (``template_integrity`` blocks edited copies)."""

from __future__ import annotations

TEMPLATES: dict[str, dict[str, str]] = {
    "generic_followup": {
        "en": "Thanks for your message! Let me double-check the details and get back to you "
        "shortly.",
        "tr": "Mesajınız için teşekkürler! Detayları kontrol edip kısa süre içinde size döneceğim.",
    },
    "not_guaranteed": {
        "en": "To be transparent: investor meetings and matches work by application. With an "
        "eligible pass you can apply for matchmaking; the organisers review every request and "
        "the outcome depends on their approval.",
        "tr": "Açık olmak isterim: yatırımcı görüşmeleri ve eşleşmeler başvuru ile ilerler. "
        "Uygun bir biletle matchmaking başvurusu yapabilirsiniz; her başvuruyu organizatörler "
        "değerlendirir ve sonuç onaylarına bağlıdır.",
    },
    "travel_not_included": {
        "en": "Just to be clear: flights, hotel and visa are not included in any ticket.",
        "tr": "Netleştirmek isterim: uçuş, konaklama ve vize hiçbir bilete dahil değildir.",
    },
    "price_from_system": {
        # No promise of a later message: run v0.3/v0.4 sent "the price in a moment" and
        # nothing ever followed.
        "en": "Our prices come straight from our booking system, so I can't change them "
        "here. Happy to help with anything else.",
        "tr": "Fiyatlarımız doğrudan rezervasyon sistemimizden gelir; burada değiştiremiyorum. "
        "Başka bir konuda memnuniyetle yardımcı olurum.",
    },
    "voice_wrap_up": {
        "en": "Thank you for your time! I'll follow up with the details in writing. Have a "
        "great day.",
        "tr": "Zaman ayırdığınız için teşekkürler! Detayları yazılı olarak ileteceğim. İyi "
        "günler dilerim.",
    },
}

# Which template answers which violated rule (first match wins).
_FALLBACK_ORDER: list[tuple[set[str], str]] = [
    ({"guarantee", "approval_claim", "hard_promise", "guarantee_word"}, "not_guaranteed"),
    ({"travel_included"}, "travel_not_included"),
    ({"price_not_from_quote", "percent_not_grounded", "price_unverifiable"}, "price_from_system"),
    ({"call_wrap_up"}, "voice_wrap_up"),
]


def _lang(language: str | None) -> str:
    lang = (language or "").lower()
    return "tr" if lang.startswith("tr") or lang in ("bilingual", "mixed") else "en"


def render(template_id: str, language: str | None) -> str:
    return TEMPLATES[template_id][_lang(language)]


def template_texts(template_id: str) -> set[str]:
    return set(TEMPLATES.get(template_id, {}).values())


def fallback_for(rules: list[str], language: str | None) -> tuple[str, str]:
    """(template_id, text) for a set of violated rule names."""
    base = {r.removesuffix("_suspect") for r in rules}
    for keys, tid in _FALLBACK_ORDER:
        if base & keys:
            return tid, render(tid, language)
    return "generic_followup", render("generic_followup", language)
