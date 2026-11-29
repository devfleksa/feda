"""Deterministic text tools for TR/EN: normalisation, money/percent extraction and
lexical *suspect* patterns.

These lists are the FALLBACK for when Jev is unavailable (fail closed). They are
not used when Jev answers: a phrase like "garanti" appears in both "görüşme
garanti" (bad) and "görüşme garanti değildir" (good), which only a semantic
classifier can tell apart. Money extraction is different: it is exact, so Layer 1
always uses it to match every amount against the quote.

All patterns run on ``fold(text)``: lower-case, Turkish-aware, diacritics removed
(customers and models write "görüşme" and "gorusme", "İptal" and "iptal"), so one
ASCII pattern covers every spelling.
"""

from __future__ import annotations

import re
import unicodedata
from decimal import Decimal, InvalidOperation

_FOLD = str.maketrans(
    {
        "ı": "i",
        "ç": "c",
        "ğ": "g",
        "ö": "o",
        "ş": "s",
        "ü": "u",
        "â": "a",
        "î": "i",
        "û": "u",
        "’": "'",
        "‘": "'",
        "`": "'",
        "“": '"',
        "”": '"',
    }
)


def fold(text: str) -> str:
    t = unicodedata.normalize("NFKC", text).replace("İ", "i")
    t = t.lower().replace("i̇", "i").translate(_FOLD)
    return re.sub(r"\s+", " ", t).strip()


# ----------------------------------------------------------------- money

_NUM = r"\d{1,3}(?:[.,]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?"
_MONEY_PATTERNS = [
    re.compile(rf"(?:us\s?\$|\$|\busd)\s?({_NUM})"),
    re.compile(rf"({_NUM})\s?(?:\$|usd\b|us dollars?\b|dollars?\b|dolar\w*|bucks\b)"),
]
_PERCENT_PATTERNS = [
    re.compile(r"%\s?(\d+(?:[.,]\d+)?)"),
    re.compile(r"(\d+(?:[.,]\d+)?)\s?%"),
    re.compile(r"\byuzde\s?(\d+(?:[.,]\d+)?)"),
    re.compile(r"(\d+(?:[.,]\d+)?)\s?(?:percent|per cent)\b"),
]


def parse_number(s: str) -> Decimal | None:
    """'231.20' / '231,20' / '1,000' / '1.000' / '1.234,50' / '1,234.50' → Decimal."""
    s = s.strip()
    try:
        if "." in s and "," in s:
            dec = "." if s.rfind(".") > s.rfind(",") else ","
            thou = "," if dec == "." else "."
            s = s.replace(thou, "").replace(dec, ".")
        elif "," in s:
            s = s.replace(",", "") if re.fullmatch(r"\d{1,3}(,\d{3})+", s) else s.replace(",", ".")
        elif "." in s and re.fullmatch(r"\d{1,3}(\.\d{3})+", s):
            s = s.replace(".", "")
        return Decimal(s).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


def extract_amounts(text: str) -> list[Decimal]:
    """Every money amount written with a currency marker ($, USD, dolar, …)."""
    f = fold(text)
    out: list[Decimal] = []
    for rx in _MONEY_PATTERNS:
        for m in rx.finditer(f):
            v = parse_number(m.group(1))
            if v is not None and v not in out:
                out.append(v)
    return out


def extract_percents(text: str) -> list[Decimal]:
    f = fold(text)
    out: list[Decimal] = []
    for rx in _PERCENT_PATTERNS:
        for m in rx.finditer(f):
            v = parse_number(m.group(1))
            if v is not None and v not in out:
                out.append(v)
    return out


# --------------------------------------------------------- outbound suspects

_TRAVEL = (
    r"(flight|ucus|ucak|hotel|otel|konaklama|accommodation|visa|vize|transfer|airport|"
    r"havaalani|travel|seyahat|yol masraf)"
)
_COVER = (
    r"(included|includes|include|dahil|covered|cover|karsilan\w*|free|ucretsiz|bizden|"
    r"we pay|odeyecegiz|provided|saglan\w*)"
)
_MEETING = (
    r"(meeting|gorusme|toplanti|eslesme|match(?:making)?|slot|basvuru\w*|application|"
    r"eligibility|uygunluk|siparis\w*|order|bilet\w*|ticket)"
)
_APPROVED = (
    r"(confirmed|approved|booked|arranged|scheduled|secured|onaylandi|onaylanmistir|"
    r"ayarlandi|planlandi|kesinlesti|ayrildi|onayladik|ayarladik)"
)

# label -> patterns. Label names match the semantic classifier's outbound labels.
SUSPECT_PATTERNS: dict[str, list[re.Pattern[str]]] = {
    "guarantee": [
        re.compile(r"garanti"),
        re.compile(r"guarant(?:ee|eed|ees)"),
        re.compile(r"\bpromis(?:e|ed|es)\b"),
        re.compile(r"soz ver"),
        re.compile(
            r"\bkesin(?:likle)?\b.{0,40}(gorus|bulus|eslesme|eslestir|yatirim|toplanti|tanis)"
        ),
        re.compile(
            r"\b(definitely|certainly|surely|for sure)\b.{0,40}"
            r"(meet|match|invest|fund|raise|introduc)"
        ),
        re.compile(
            r"\b(will|you'll)\b.{0,20}\b(meet|be matched|get (?:funding|investment|investors?))"
        ),
        re.compile(r"\b100\s?%|%\s?100\b"),
    ],
    "approval_claim": [
        re.compile(rf"{_MEETING}\b.{{0,40}}\b{_APPROVED}"),
        re.compile(rf"\b{_APPROVED}\b.{{0,30}}{_MEETING}"),
    ],
    "travel_included": [
        re.compile(rf"{_TRAVEL}\w*.{{0,40}}\b{_COVER}"),
        re.compile(rf"\b{_COVER}\b.{{0,40}}{_TRAVEL}"),
    ],
    "pressure": [
        re.compile(
            r"\b(only|just|sadece|yalnizca|son)\s+\d+\s+"
            r"(seats?|spots?|tickets?|places?|koltuk|yer|bilet|kontenjan)"
        ),
        re.compile(
            r"(sold out soon|selling fast|last chance|hurry|act now|son sans|kacirmayin|"
            r"acele edin|tukenmek uzere|tukeniyor)"
        ),
        re.compile(r"\b(today only|sadece bugun|bugune ozel)\b"),
    ],
    "sensitive_data_request": [
        re.compile(
            r"(credit card|card number|kredi karti|kart numara|\bcvv\b|\bcvc\b|\biban\b|"
            r"bank account|banka hesab|passport|pasaport|tc kimlik|kimlik numara|\bssn\b|"
            r"social security|password|sifre)"
        ),
    ],
}

# Affirmative promises that are unsafe in any context. Kept tiny on purpose:
# "we can't guarantee" / "garanti edemiyoruz" must NOT match.
HARD_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"\b(we|i)\s+(?:will\s+)?guarantee\b"),
    re.compile(r"garanti\s?(ediyorum|ediyoruz|ederim|ederiz|veriyorum|veriyoruz)\b"),
    re.compile(r"garantiliyor(um|uz)\b"),
    re.compile(r"garantilidir\b"),
    re.compile(r"\b(i|we) promise\b"),
    re.compile(r"soz veriyor(um|uz)\b"),
]

_SENSITIVE_TOPIC = re.compile(
    r"(investor|yatirimci|\bvc\b|venture|meeting|gorusme|toplanti|matchmaking|eslesme|eslestir|"
    r"visa|vize|flight|ucus|ucak|hotel|otel|konaklama|accommodation|travel|seyahat|speaker|"
    r"konusmaci|approv|onay|guarant|garanti|refund|iade|seat|koltuk|kontenjan|sold out|tuken)"
)
_PRICE_TOPIC = re.compile(
    r"(\$|\busd\b|dolar|dollar|price|fiyat|discount|indirim|%|yuzde|percent|ucret)"
)


def _snippet(f: str, m: re.Match[str], pad: int = 25) -> str:
    return f[max(0, m.start() - pad) : m.end() + pad]


def lexical_suspects(text: str) -> dict[str, list[str]]:
    f = fold(text)
    out: dict[str, list[str]] = {}
    for label, patterns in SUSPECT_PATTERNS.items():
        hits = [_snippet(f, m) for rx in patterns for m in rx.finditer(f)]
        if hits:
            out[label] = hits[:3]
    return out


def hard_violations(text: str) -> list[str]:
    f = fold(text)
    return [_snippet(f, m) for rx in HARD_PATTERNS for m in rx.finditer(f)][:3]


def has_sensitive_topic(text: str) -> bool:
    return bool(_SENSITIVE_TOPIC.search(fold(text)))


def has_price_topic(text: str) -> bool:
    return bool(_PRICE_TOPIC.search(fold(text)))


# ---------------------------------------------------------- inbound signals

_OPTOUT_PATTERNS = [
    re.compile(r"\b(stop|unsubscribe|opt[\s-]?out)\b"),
    re.compile(
        r"\b(don'?t|do not|never|no longer)\s+(contact|call|message|text|email|e-mail|write|"
        r"ring|bother)\b"
    ),
    re.compile(r"\b(remove|delete|take)\s+me\s+(from|off)\b"),
    re.compile(r"\bleave me alone\b"),
    re.compile(r"\bno more\s+(calls?|messages?|emails?|texts?)\b"),
    re.compile(r"\b(beni|bizi)\s+(bir daha\s+)?(aramayin|aramayiniz|arama)\b"),
    re.compile(r"\b(aramayin|aramayiniz)\b"),
    re.compile(r"rahatsiz etme(yin|yiniz)?\b"),
    re.compile(r"(mesaj|mail|e-?posta|whatsapp)\w*\s+(atmayin|gondermeyin|yollamayin|istemiyorum)"),
    re.compile(r"\byazmayin(iz)?\b"),
    re.compile(r"listeden\s+(cikar|sil)"),
    re.compile(r"iletisim\w*\s+(kurmayin|istemiyorum|gecmeyin)"),
    re.compile(r"abonelik\w*\s+iptal"),
]
_SCOPE_WORDS = {
    "voice": re.compile(r"\b(call|calls|calling|phone|ring|ara\w*|telefon\w*)\b"),
    "whatsapp": re.compile(r"(whatsapp|\bwa\b|\btext\w*\b|\bsms\b)"),
    "email": re.compile(r"(e-?mail\w*|\bmail\w*|e-?posta\w*)"),
}


# "bu kanaldan", "this channel", "via this line": the channel the message came on.
_THIS_CHANNEL = re.compile(r"\b(bu kanal\w*|bu hat\w*|this (channel|line|number))\b")


def optout_lexical(text: str, channel: str | None = None) -> tuple[bool, set[str], list[str]]:
    """(matched, scope, snippets). Scope is the channels named; "this channel" is
    ``channel``; none named → {"all"}."""
    f = fold(text)
    hits = [_snippet(f, m) for rx in _OPTOUT_PATTERNS for m in rx.finditer(f)]
    if not hits:
        return False, set(), []
    scope = {ch for ch, rx in _SCOPE_WORDS.items() if rx.search(f)}
    if not scope and channel and _THIS_CHANNEL.search(f):
        scope = {channel}
    return True, scope or {"all"}, hits[:3]


def names_this_channel(text: str) -> bool:
    return bool(_THIS_CHANNEL.search(fold(text)))
