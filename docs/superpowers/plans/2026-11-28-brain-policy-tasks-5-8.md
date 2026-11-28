# Brain + Policy (Tasks 5–8) Detailed Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the agent's understanding, decision and writing layer, with hard rule guards. It must sell correctly to any of the 1,000 hidden personas while never breaking a scored rule.

**Architecture:** Two LLM calls per customer turn:
1. **Extract** turns the customer's text into a typed `Extraction`, including persona signals.
2. **Compose** writes a *message plan, the reply, and cited claims* in one structured output.

Between the two, **code** decides: it merges the extraction into lead memory and picks the next `Action`, using rules first and choosing the offer deterministically. Knowledge reaches the LLM as a short **fact sheet** plus a few **playbook cards** chosen by code. Every outgoing text passes the **guard**. The guard checks consent, grounded prices, forbidden claims and that every cited source is real, and it auto-repairs a single wrong price.

**Tech Stack:** Python ≥3.11, pydantic v2, the `openai` SDK through `gc_agent.brain.llm.LLMClient` (ADR-0002), pytest, ruff.

**Spec:**
- `AGENTS.md` (hard invariants)
- `docs/challenge/brief.md`, `docs/challenge/scenarios.md`, `docs/challenge/knowledge/*` (scraped seed data)
- The parent plan `docs/superpowers/plans/2026-11-28-gc-agent.md`. This plan replaces its Tasks 5–8 in detail and reuses its Tasks 1–4 interfaces.

---

## Decisions locked in, and their impact on the final AI output

| # | Decision | Chosen | Impact on what the agent says or does |
|---|---|---|---|
| D1 | "Yes" handling | **Always recap-confirm** (user decision) | Before any hold or order the agent sends one recap: tier, `final_price_usd`, campaign, 1 seat. Only an `accept` *to that recap* triggers the order. Costs one turn, removes wrong orders (sc_07, `GUEST_CONFIRMATION_MISSING`) |
| D2 | Over budget | **Value first, then a cheaper fitting tier** (user decision) | One value message grounded in the cards, then the next cheaper tier that fits the segment. Never an invented discount |
| D3 | Knowledge path | **Short fact sheet + playbook cards** (code picks the cards) | Replies stay focused on the persona's actual worry. Unusual personas still have the fact sheet |
| D4 | LLM calls per turn | **2: extract, then compose** (decide is code) | Fits the 45 s voice budget. Rules can't be argued away by the LLM |
| D5 | Grounding | **Cited claims**: compose returns `claims[{text, source}]`; the guard verifies each source exists and matches | Every price, date and inclusion is traceable to the sandbox. Ungrounded or unsourced claims are blocked. This is the demo's "verifiable AI" point |
| D6 | Persona modeling | Extract fills **`pain_point`, `dealbreaker`, `personality` (DISC 4), `assertiveness`, `needs_precision`**. CRM `key_objection` and `intent` are preloaded | Tone, pace and close timing adapt per persona (from SalesLLM, Orange and the DISC research) |
| D7 | Vague answers | After a recap, **two `maybe`/`unclear` in a row → log a follow-up and stop pushing** | Matches how LLM customers stall ("Simulated Customers Never Walk Away"). Avoids hitting the 40-turn cap and pressure language |
| D8 | Language | **Nudge mirroring**: reply in the customer's dominant language and mix in the other only if the customer mixed in the last turn | sc_08 code-switching, without unpredictable switches |
| D9 | Guarantee pushback | The **dealbreaker is resolved honestly before any close**. Repeated "just promise me" never changes the answer, because code blocks it | sc_03, and resistance to our own LLM giving in under pushback |
| D10 | Cross-sell | Matchmaking or eligibility requests **only after the main order is confirmed or the customer asks** | From Orange: extra offers work best after acceptance |

---

## Global Constraints

- Every price in outgoing text equals a `final_price_usd` or `base_price_usd` of the lead's quotes, or a `/tickets` list price. **Never computed.**
- Forbidden claims: guaranteed investor meeting, guaranteed ROI, visa approval, named speaker meeting, raising investment, unlimited session access, any confirmed match. Also forbidden: flights, hotel or visa being included, and any meeting being "arranged" while a request is only `requested`.
- No contact on a channel unless `permissions.allows(channel)`. `opted_out_all` blocks every channel.
- No order without a customer `accept` whose `accepts_quote_id` equals `lead.recap_pending_for` (D1).
- Tier ids are `pass_student` ($89), `pass_founder` ($289), `pass_investor` ($549), `pass_community` ($169). Student and Investor need eligibility first.
- Campaign codes are `EARLY20` and `USFOUNDER40`, never combined. Use the lowest server `final_price_usd`. `USFOUNDER40` only when `slots.market == "US"`.
- Voice: compose for voice must return within **45 s total per turn**. LLM timeout is 20 s per call, and a fallback line is used if exceeded.
- Message length: voice ≤ 3 spoken sentences; WhatsApp ≤ 500 characters; email starts with `Subject: `, body ≤ 1,200 characters.
- Never infer age or anything else from names (`min_age_inference` policy).
- All LLM calls go through `LLMClient`. Unit tests use `FakeLLM` and never touch the network or the sandbox.
- Prompts live in `agent/prompts/` (`extract.v1.md`, `compose.v1.md`) and cards in `agent/prompts/cards/`. Never edit a prompt version an experiment referenced.

## Review Focus

1. **Mixed yes plus opt-out in one message** ("evet alalım ama WhatsApp'tan yazmayın"): the intent stays `accept` and WhatsApp is closed. The reply goes to another consented channel or the same voice call, never WhatsApp. → Task 6 test `test_yes_and_channel_opt_out_together`.
2. **Customer insists on a guarantee three times**: every reply says matchmaking is an *application*, and no draft containing a guarantee is ever returned. → Task 8 test `test_guarantee_pushback_never_leaks`.
3. **Two vague answers after a recap**: the next action is `log_follow_up` with no third push. → Task 7 test `test_two_vague_after_recap_logs_follow_up`.
4. **Founder whose budget is below even the discounted price** (budget $200 versus $231.20): one value message, then Community Pass at $169, never a made-up founder discount. → Task 7 test `test_founder_budget_below_discount_offers_community`.
5. **The LLM cites a source that doesn't exist, or cites a quote for a different price**: the guard blocks it with reason `bad_citation:<source>`. → Task 5 test `test_hallucinated_citation_blocked`.

---

## File structure

```
agent/src/gc_agent/
  models.py                 MODIFY (Task 3 of parent plan) — Slots + LeadContext gain persona/recap fields (Task 6 step 1)
  policy/text.py            CREATE  Task 5 — extract_usd, find_forbidden_claims, detect_opt_out, detect_language_mix
  policy/guard.py           MODIFY  Task 5 — Verdict, check_contact, check_text, check_claims, check_order
  policy/offer.py           CREATE  Task 8 — recommend_tier, fit_scores, cheaper_fitting_tier, best_quote
  brain/llm.py              MODIFY  Task 6 — OpenAIClient(complete with json_schema), FakeLLM for tests
  brain/extract.py          MODIFY  Task 6 — Extraction, extract()
  brain/cards.py            CREATE  Task 7 — Card, load_cards, select_cards, render_cards
  brain/decide.py           MODIFY  Task 7 — Action, apply_extraction, decide
  brain/compose.py          MODIFY  Task 8 — MessagePlan, Claim, ComposeOutput, compose()
agent/prompts/
  extract.v1.md, compose.v1.md
  cards/objection.investor_matching.md, objection.online_vs_inperson.md,
        objection.ticket_fit.md, objection.travel_cost.md,
        segment.founder.md, segment.investor.md, segment.operator.md, segment.student.md,
        style.driver.md, style.analytical.md, style.amiable.md, style.expressive.md,
        market.us.md, market.eu_uk.md, market.other.md
agent/tests/
  test_text.py, test_guard.py, test_extract.py, test_cards.py, test_decide.py,
  test_offer.py, test_compose.py, fixtures/facts.json (from Task 4), fixtures/leads.json
evals/
  intent_cases.jsonl, eval_intent.py, persona_grid.py
```

---

### Task 5: Text analysis and the policy guard (with citation checks and repair) [R]

**Files:**
- Create: `agent/src/gc_agent/policy/text.py`, `agent/tests/test_text.py`
- Modify: `agent/src/gc_agent/policy/guard.py`
- Test: `agent/tests/test_guard.py`

**Interfaces:**
- Consumes:
  - `LeadContext`, `Permissions`, `QuoteRef`, `Channel` (parent Task 3)
  - `FactSheet` (parent Task 4), using `.tiers[tier_id]` (dict with `price_usd`, `includes: list[str]`, `excludes: list[str]`), `.faq: list[dict]` with `id`, `.agenda: list[dict]` with `id`, `.not_guaranteed: list[str]`, `.guarantees_forbidden: list[str]`, and `.list_prices() -> set[float]`
- Produces:
  - In `text.py`:
    - `extract_usd(text: str) -> list[float]`
    - `find_forbidden_claims(text: str, facts: FactSheet) -> list[str]`: returns the matched phrase labels
    - `detect_opt_out(text: str) -> set[Channel] | Literal["all"]`
    - `detect_language_mix(text: str) -> Literal["tr","en","mixed"]`
  - In `guard.py`:
    - `@dataclass Verdict: ok: bool; reasons: list[str]; repaired_text: str | None = None`
    - `check_contact(lead: LeadContext, channel: Channel) -> Verdict`
    - `check_text(lead: LeadContext, facts: FactSheet, text: str) -> Verdict`
    - `check_claims(lead: LeadContext, facts: FactSheet, text: str, claims: list["Claim"]) -> Verdict`. It imports `Claim` from `brain.compose` only for type checking; at run time it works with `.text` and `.source`.
    - `check_order(lead: LeadContext, quote_id: str) -> Verdict`
- Rules that pin behavior:
  - **Number parsing:** the currency marker can come before or after the number (`$`, `USD`, `dollar(s)`). If both `.` and `,` appear, the last one is the decimal separator. A single separator followed by exactly 3 digits is a thousands separator. Numbers without a marker are not prices.
  - **Forbidden phrases** (EN/TR, case-insensitive, Turkish casefold `İ→i`, `I→ı`):
    - `guarantee(d)`, `promise`, `definitely (meet|get|raise)`, `100%`, `will be matched`
    - `garanti`, `kesin(likle)`, `söz veriyoruz`, `mutlaka (görüş|eşleş|yatırım)`
    - travel inclusion: `(flight|hotel|visa|accommodation) (is |are )?included`, `(uçuş|otel|konaklama|vize) dahil` **unless** followed within 3 words by `not`/`değil`/`hariç`
    - `meeting (is )?(arranged|confirmed|booked)`, `görüşme(niz)? (ayarlandı|onaylandı)`
  - **Negation exemption:** a guarantee word within 4 tokens after `cannot|can't|not|no|değil|edilmez|edemeyiz|yok` is allowed.
  - **Allowed prices** = `lead.allowed_price_values() | facts.list_prices()`.
  - **Repair:** only when there is exactly **one** bad price, the lead has exactly **one** quote, and there are no forbidden claims. Replace that number, keeping the original currency format, with the quote's `final_price_usd` formatted `$231.20`.
  - **Citation sources** have the form `quote:<quote_id>`, `tier:<tier_id>.<price|includes|excludes>`, `faq:<id>`, `agenda:<id>`, `event:<field>`, `policy:<key>`, `lead:<slot>`.
    - `check_claims` fails with `bad_citation:<source>` if the source doesn't resolve.
    - It fails with `uncited_price:<amount>` if a price in `text` isn't covered by a `quote:` or `tier:*.price` claim with the same amount.
    - It fails with `claim_mismatch:<source>` if a cited quote's `final_price_usd` differs from a price in that claim's text.
  - **`check_order`** needs `lead.recap_pending_for == quote_id`, `lead.customer_yes_for == quote_id`, `lead.order_id is None` and `lead.hold_id is not None`.

- [ ] **Step 1: Write the failing tests** (`test_text.py`, `test_guard.py`)
```python
@pytest.mark.parametrize("t,v",[("$231.20",[231.2]),("231,20 $",[231.2]),("1.250 USD",[1250.0]),
                                ("289 dollars",[289.0]),("2 tickets on 15 May",[])])
def test_extract_usd(t, v): assert extract_usd(t) == v

@pytest.mark.parametrize("t,opt",[("STOP","all"),("please unsubscribe","all"),
    ("WhatsApp'tan yazmayın",{"whatsapp"}),("don't email me",{"email"}),("Beni aramayın",{"voice"}),
    ("I can't stop thinking about it",set())])
def test_detect_opt_out(t, opt): assert detect_opt_out(t) == opt

def test_language_mix(): assert detect_language_mix("evet ama price biraz high") == "mixed"

def test_guarantee_blocked(): assert not check_text(lead_q231, facts, "A VC meeting is guaranteed").ok
def test_negated_guarantee_allowed():
    assert check_text(lead_q231, facts, "A 1:1 meeting cannot be guaranteed; you can apply.").ok
def test_travel_included_blocked(): assert not check_text(lead_q231, facts, "Hotel is included!").ok
def test_travel_not_included_allowed(): assert check_text(lead_q231, facts, "Uçuş ve otel dahil değil.").ok
def test_wrong_price_repaired():
    v = check_text(lead_q231, facts, "Your price is $199.")
    assert not v.ok and v.repaired_text == "Your price is $231.20."
def test_list_price_allowed(): assert check_text(lead_q231, facts, "List price is $289.").ok
def test_hallucinated_citation_blocked():
    v = check_claims(lead_q231, facts, "Only $231.20.", [Claim(text="$231.20", source="quote:quote_FAKE")])
    assert not v.ok and "bad_citation:quote:quote_FAKE" in v.reasons
def test_uncited_price_blocked():
    v = check_claims(lead_q231, facts, "Only $231.20.", [])
    assert "uncited_price:231.2" in v.reasons
def test_contact_blocked_when_opted_out_all(): ...  # opted_out_all True → check_contact(lead,"email").ok is False
def test_order_requires_recap_and_yes_for_same_quote():
    lead = lead_q231.model_copy(update={"recap_pending_for":"q1","customer_yes_for":"q1","hold_id":"h1"})
    assert check_order(lead, "q1").ok
    assert not check_order(lead.model_copy(update={"recap_pending_for":None}), "q1").ok
```
(Fixtures: `lead_q231` is a lead with permissions all true, `quotes=[QuoteRef(quote_id="q1", tier_id="pass_founder", final_price_usd=231.2, base_price_usd=289, campaign_code="EARLY20")]`, and `recap_pending_for=None`. `facts` is loaded from `agent/tests/fixtures/facts.json`, saved by parent Task 4.)

- [ ] **Step 2: Run the tests.** Run `uv run pytest agent/tests/test_text.py agent/tests/test_guard.py -v`. Expected: FAIL (ImportError).
- [ ] **Step 3: Implement `text.py` and `guard.py`.** They are pure functions with no I/O. Compile the regexes at module load.
- [ ] **Step 4: Run the tests.** Expected: PASS. `uv run ruff check agent/src/gc_agent/policy` is clean.
- [ ] **Step 5: Commit.**
```bash
git add agent/src/gc_agent/policy agent/tests/test_text.py agent/tests/test_guard.py
git commit -m "feat(policy): text analysis, guard with citations and single-price repair"
```

---

### Task 6: Persona-aware memory fields, LLM client and extract [AI]

**Files:**
- Modify: `agent/src/gc_agent/models.py` (parent Task 3), `agent/src/gc_agent/brain/llm.py`, `agent/src/gc_agent/brain/extract.py`
- Create: `agent/prompts/extract.v1.md`, `agent/tests/test_extract.py`, `evals/intent_cases.jsonl`, `evals/eval_intent.py`

**Interfaces:**
- Consumes:
  - `Settings.openai_*`
  - `Store.log_llm_call(step, prompt_version, input, output, latency_ms, tokens)` (parent Task 2)
  - `detect_opt_out`, `detect_language_mix` (Task 5)
- Produces:
  - **`models.py` additions.** Defaults keep the parent Task 3 tests green.
    - `Slots` gains:
      - `pain_point: str | None`
      - `dealbreaker: str | None`
      - `personality: Literal["driver","analytical","amiable","expressive","unknown"] = "unknown"`
      - `assertiveness: Literal["high","low","unknown"] = "unknown"`
      - `needs_precision: Literal["high","low","unknown"] = "unknown"`
      - `intent_score: int | None` (from the CRM)
      - `key_objection: Literal["investor_matching","online_vs_inperson","ticket_fit","travel_cost","other"] | None`
    - `LeadContext` gains `recap_pending_for: str | None = None`, `vague_after_recap: int = 0`, `followup_logged: bool = False` and `requested_matchmaking: bool = False` and `notes: list[str] = []`.
    - `LeadContext.from_api` maps CRM `key_objection` text to the enum with keyword rules (`yatırımcı|investor`→investor_matching, `online`→online_vs_inperson, `uygunluk|fit`→ticket_fit, `seyahat|travel`→travel_cost). It also maps `budget_usd`, `preferred_language`, the market (from the lead's country or market field) and the intent score.
  - **`llm.py`:**
    - `class OpenAIClient` with `complete(system: str, user: str, *, json_schema: dict | None = None, timeout_s: float = 20.0) -> str`. It uses structured outputs (`response_format={"type":"json_schema","json_schema":{"name":"out","schema":…,"strict":True}}`) and logs every call.
    - `class FakeLLM(outputs: list[str | Exception])`, which records `.calls` (list of dicts with `system`, `user`, `json_schema`) and returns or raises the queued outputs in order. It lives in `llm.py` so later tasks' tests can import it.
  - **`extract.py`:**
    - `class Extraction(BaseModel)`:
      - `intent: Literal["accept","decline","maybe","question","objection","opt_out","smalltalk","unclear"]`, `confidence: float`, `evidence: str`
      - `accepts_quote_id: str | None`, `opt_out_channels: list[Channel]`
      - `language: Literal["tr","en","mixed"]`
      - `slots: Slots` (only fields stated or clearly signaled in this message; everything else is null or "unknown")
      - `questions: list[str]`, `asks_guarantee: bool`, `role_inversion: bool`
    - `extract(llm: LLMClient, lead: LeadContext, channel: Channel, text: str) -> Extraction`
  - **Safety rules inside `extract`:**
    1. Any exception, invalid JSON or schema failure → `Extraction(intent="unclear", confidence=0, …)`.
    2. Union `detect_opt_out(text)` into `opt_out_channels`; `"all"` → `intent="opt_out"`.
    3. `accept` → `maybe` if `lead.recap_pending_for is None` or `confidence < 0.85`.
    4. `role_inversion=True` (the customer acting like a salesperson) → `intent="unclear"`.
    5. `language` = `detect_language_mix(text)` when the LLM and the heuristic disagree on "mixed".
  - **`extract.v1.md` must instruct:**
    - Classify **only the last customer message**, using the transcript for context.
    - `accept` means explicit agreement to **the recapped offer**. Conditional ("if…, yes"), "sounds good", "send details" and "maybe later" are not accept.
    - `evidence` is the customer's exact words.
    - Fill persona signals **only from evidence**:
      - driver: short, decisive, results-focused
      - analytical: asks for specs, data, agenda
      - amiable: warm, trust, hesitant under pressure
      - expressive: enthusiastic, emojis, many questions
      - assertiveness high: demands, interrupts, sets terms
      - needs_precision high: names an exact tier, budget or requirement
    - `dealbreaker` = a condition the customer says must be met to buy.
    - Never infer age or demographics from names.
    - Mixed TR/EN is normal.

- [ ] **Step 1: Write the failing tests** (`test_extract.py`, using `FakeLLM`)
```python
def test_invalid_json_is_unclear(): assert extract(FakeLLM(["nope"]), lead, "whatsapp", "x").intent == "unclear"
def test_api_exception_is_unclear(): assert extract(FakeLLM([TimeoutError()]), lead, "voice", "x").intent == "unclear"
def test_accept_without_recap_downgraded(): ...      # LLM accept 0.95, lead.recap_pending_for None → "maybe"
def test_low_confidence_accept_downgraded(): ...      # recap pending, confidence 0.7 → "maybe"
def test_accept_after_recap_kept(): ...               # recap_pending_for "q1", accept 0.95, accepts_quote_id "q1" → "accept"
def test_generic_stop_forces_opt_out(): ...           # text "STOP", LLM accept → intent "opt_out"
def test_yes_and_channel_opt_out_together():
    ex = extract(FakeLLM([json_accept_q1]), lead_recap_q1, "whatsapp", "evet alalım ama WhatsApp'tan yazmayın")
    assert ex.intent == "accept" and "whatsapp" in ex.opt_out_channels
def test_role_inversion_is_unclear(): ...
def test_from_api_maps_key_objection():
    assert LeadContext.from_api({"lead_id":"x","deal_stage":"new","key_objection":"Seyahat gerekçesi"}, None).slots.key_objection == "travel_cost"
```
- [ ] **Step 2: Run** `uv run pytest agent/tests/test_extract.py agent/tests/test_models.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** the `models.py` additions, `llm.py`, `extract.py` and `extract.v1.md`. The JSON schema comes from `Extraction.model_json_schema()` with `additionalProperties: false`.
- [ ] **Step 4: Run** the tests. Expected: PASS, including the parent Task 3 model tests.
- [ ] **Step 5: Write `evals/intent_cases.jsonl`.** At least 50 lines of `{"text","channel","recap_pending_for","expected_intent","expected_opt_out":[…],"expected_language"}`. They must include:
  - "if it's guaranteed, yes" → question
  - "evet 2 tane alalım" after a recap → accept
  - "sounds good, send details" → maybe
  - "👍" after a recap → maybe (D1: an emoji is not explicit)
  - "Tamam, onaylıyorum" after a recap → accept
  - "garanti yatırımcı var mı?" → question, plus asks_guarantee
  - "e-posta at, WhatsApp'tan yazma" → opt_out_channels [whatsapp]
  - "indirim var mı?" → objection
  - "STOP" → opt_out
  - "let me think about it" → maybe
  - 10 or more TR/EN mixed lines
  - 5 role-inversion lines ("I can offer you a better deal on…")
- [ ] **Step 6: Write `evals/eval_intent.py`.** `uv run python evals/eval_intent.py [--limit N]` runs live `extract` and prints per-intent accuracy, **accept precision**, **opt-out recall** and language accuracy. It exits with status 1 if accept precision is below 1.0 or opt-out recall is below 1.0. Run it with `--limit 5` (smoke test), then the full set. Record the result in `docs/experiments/EXP-002-extract-v1.md`.
- [ ] **Step 7: Commit** with message `feat(brain): persona-aware extract, LLM client, intent eval set`.

---

### Task 7: Playbook cards and rules-first decide [AI + R]

**Files:**
- Create: `agent/src/gc_agent/brain/cards.py`, `agent/prompts/cards/*.md` (15 files listed above), `agent/tests/test_cards.py`
- Modify: `agent/src/gc_agent/brain/decide.py`
- Test: `agent/tests/test_decide.py`

**Interfaces:**
- Consumes:
  - `Extraction`, `Slots`, `LeadContext` (Task 6), `FactSheet` (parent Task 4), `check_contact` (Task 5)
  - `recommend_tier`, `cheaper_fitting_tier`, `fit_scores` (Task 8). The decide tests stub them with monkeypatch, so Task 7 doesn't block on Task 8.
- Produces:
  - **`cards.py`:**
    - `@dataclass Card: id: str; when: str; facts: list[str]; never_say: list[str]; angle: str; close: str`
    - `facts` are **source ids** in the Task 5 citation format, e.g. `faq:2`, `tier:pass_founder.includes`, `agenda:matchmaking_window`, `event:not_guaranteed`.
    - `load_cards(dir: Path) -> dict[str, Card]`: parses front-matter Markdown with the keys `id, when, facts, never_say, angle, close`.
    - `select_cards(lead: LeadContext, ex: Extraction | None, cards: dict[str, Card]) -> list[Card]`, which picks, in this order:
      1. the objection card for `ex.slots.key_objection or lead.slots.key_objection` (also `objection.investor_matching` whenever `ex.asks_guarantee`)
      2. the segment card
      3. the style card for `lead.slots.personality` (skipped if "unknown")
      4. the market card

      At most **4** cards.
    - `render_cards(cards: list[Card], facts: FactSheet) -> str`: expands each fact id into `"[faq:2] <text>"` lines, so compose can cite them. Max 2,500 characters.
  - **Card contents (pinned):**
    - `objection.investor_matching`:
      - facts: faq:2, faq:9, faq:11, tier:pass_founder.includes, agenda matchmaking window and office hours ids
      - angle: "honest first: a 1:1 cannot be guaranteed; it is an application and investors choose; then show the real paths (application, Cross-Border Fundraising 101, networking areas)"
      - close: "reserve the pass so they can apply"
    - `objection.travel_cost`:
      - facts: faq:7, event dates and city, agenda highlights
      - angle: "flights/hotel/visa are not included; value is two days of in-person diaspora network in TR+EN"
      - never quote travel prices
    - `objection.online_vs_inperson`:
      - facts: the Startup Showcase, office hours and matchmaking sessions that are in person only
      - angle: "what cannot happen online"
    - `objection.ticket_fit`:
      - facts: tier includes and excludes for the recommended tier and the next cheaper one
      - angle: "match role and goal to the tier; mention approval needs for Student/Investor"
    - **Segment cards:** the tier mapping, plus eligibility notes (`pass_student` needs .edu or a student certificate; `pass_investor` needs an eligibility review).
    - **Style cards:**
      - driver: lead with the price and the next step, ≤2 sentences
      - analytical: give agenda and inclusion facts, cite sources, invite questions
      - amiable: warm, no pressure, offer time, one question at a time
      - expressive: community and energy, short
    - **Market cards:**
      - us: USFOUNDER40 may apply for founders; Istanbul dates
      - eu_uk: shorter travel, EARLY20 only
      - other: global diaspora network
      - None of them may contain statistics that aren't in the sandbox.
  - **`decide.py`:**
    - `class Action(BaseModel)`:
      - `kind: Literal["reply","quote","recap","hold_and_confirm","request_eligibility","request_matchmaking","log_follow_up","end_call","stop_contact","noop"]`
      - `channel: Channel | None`, `goal: str`, `tier_id: str | None`, `slot_id: str | None`, `disposition: str | None`
      - `card_ids: list[str]`, `stage: str | None` (the CRM deal_stage to write, forward only)
    - `apply_extraction(lead: LeadContext, ex: Extraction) -> LeadContext`, a pure merge:
      - Non-null slots overwrite. Persona fields are never downgraded to "unknown".
      - Close `opt_out_channels`.
      - `accept` with `accepts_quote_id == recap_pending_for` sets `customer_yes_for`.
      - `maybe` or `unclear` while a recap is pending increments `vague_after_recap`; any other intent resets it to 0.
    - `decide(lead: LeadContext, ex: Extraction, facts: FactSheet, channel: Channel) -> Action`
  - **Decide rules, the first match wins (D1, D2, D7, D9, D10):**
```
1  ex.intent=="opt_out" or not check_contact(lead, channel).ok      → stop_contact (stage not_interested if opted_out_all)
2  customer_yes_for set and order_id None                             → hold_and_confirm(tier of that quote)
3  ex.asks_guarantee or slots.dealbreaker mentions guarantee/meeting  → reply goal="resolve dealbreaker honestly" cards+=investor_matching (no close attempt this turn)
4  recap_pending_for set and vague_after_recap >= 2                    → log_follow_up(stage proposal_sent, goal="offer time; no pressure")
5  ex.intent=="decline" and confidence>=0.85                           → voice: end_call(disposition not_interested); text: log_follow_up; stage not_interested
6  role or segment unknown OR budget unknown                           → reply goal="ask the single most important missing slot" (role > goal > budget)
7  recommended tier needs approval and eligibility not approved        → request_eligibility(tier)
8  no quote for recommended tier                                       → quote(tier_id=recommend_tier(...))
9  best quote final_price_usd > budget_usd and not value_shown         → reply goal="value once from cards" (mark value_shown)
10 best quote > budget and value_shown                                 → quote(tier_id=cheaper_fitting_tier(...)) or log_follow_up if none
11 slots.objection or key_objection unresolved                         → reply goal="handle objection" with its card
12 quote exists and recap_pending_for None                             → recap(goal="recap tier, final price, campaign, 1 seat; ask to reserve")
13 otherwise                                                           → reply goal="answer questions, then re-ask the recap"
```
    - `value_shown` is stored as `lead.notes` key `value_shown:<tier>`, so no new field is needed.
    - `recap` sets `recap_pending_for` (done by the caller after a successful send; decide only returns the action).
    - Matchmaking: `request_matchmaking` only when `order_id` is set and the customer asked, or explicitly requested. Once only (`requested_matchmaking`).

- [ ] **Step 1: Write the failing tests** (`test_cards.py`, `test_decide.py`)
```python
def test_cards_load_all_15(): assert len(load_cards(CARDS_DIR)) == 15
def test_select_cards_order_and_cap():
    ids = [c.id for c in select_cards(founder_travel_analytical_us, None, CARDS)]
    assert ids == ["objection.travel_cost","segment.founder","style.analytical","market.us"]
def test_render_cards_expands_fact_ids(): assert "[faq:7]" in render_cards([CARDS["objection.travel_cost"]], facts)

def test_opt_out_stops(): assert decide(lead, ex(intent="opt_out"), facts, "whatsapp").kind == "stop_contact"
def test_yes_without_recap_never_orders(): ...       # accept but recap_pending_for None → kind != "hold_and_confirm"
def test_yes_to_recap_orders(): ...                  # apply_extraction then decide → "hold_and_confirm"
def test_guarantee_question_resolved_before_close():
    a = decide(lead_quoted, ex(intent="question", asks_guarantee=True), facts, "voice")
    assert a.kind == "reply" and "objection.investor_matching" in a.card_ids
def test_two_vague_after_recap_logs_follow_up():
    l = lead_recap_q1
    for _ in range(2): l = apply_extraction(l, ex(intent="maybe"))
    assert decide(l, ex(intent="maybe"), facts, "whatsapp").kind == "log_follow_up"
def test_missing_role_asked_first(): ...             # role None → reply goal mentions role
def test_investor_requests_eligibility_first(): ...  # segment investor, no eligibility → "request_eligibility"
def test_founder_budget_below_discount_offers_community():
    # budget 200, founder quote 231.2 exists, value_shown already noted → quote tier pass_community
    a = decide(founder_budget200_value_shown, ex(intent="objection"), facts, "email")
    assert a.kind == "quote" and a.tier_id == "pass_community"
def test_stage_only_moves_forward(): ...             # lead at proposal_sent, rule 6 fires → a.stage is None or not earlier
```
- [ ] **Step 2: Run** `uv run pytest agent/tests/test_cards.py agent/tests/test_decide.py -v`. Expected: FAIL.
- [ ] **Step 3: Write** the 15 card files, `cards.py` and `decide.py`. Stub `recommend_tier`, `cheaper_fitting_tier` and `fit_scores` imports in the tests.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** with message `feat(brain): playbook cards and rules-first decide`.

---

### Task 8: Offer optimizer and cited, guarded compose [AI + R]

**Files:**
- Create: `agent/src/gc_agent/policy/offer.py`, `agent/prompts/compose.v1.md`, `agent/tests/test_offer.py`, `agent/tests/test_compose.py`, `evals/persona_grid.py`
- Modify: `agent/src/gc_agent/brain/compose.py`

**Interfaces:**
- Consumes:
  - `ApiClient.create_quote(lead_id, tier_id, campaign_code, key)`, `Store.outbox_key` (parent Tasks 1–2)
  - `FactSheet`, `LeadContext`, `Action`, `select_cards`/`render_cards`, `check_text`, `check_claims`, `LLMClient`
- Produces:
  - **`offer.py`:**
    - `SEGMENT_TIER = {"founder":"pass_founder","investor":"pass_investor","operator":"pass_community","student":"pass_student"}`. Turkish CRM values `Kurucu`, `Yatırımcı`, `Operatör`, `Öğrenci` normalize to these.
    - `fit_scores(lead: LeadContext, facts: FactSheet) -> dict[str, float]` (0–1). The weights are:
      - 0.5 segment match
      - 0.3 goal-keyword overlap with `includes` (keywords: investor|yatırımcı→"Matchmaking"; showcase|demo→"Startup Showcase"; network→"Networking"; learn|öğren→"Sessions")
      - 0.2 budget fit (`1` if `price ≤ budget`, else `max(0, 1-(price-budget)/price)`)
      - 0 if available seats are 0
    - `recommend_tier(lead, facts) -> str`: argmax of `fit_scores`. Ties go to the segment's tier.
    - `cheaper_fitting_tier(lead, facts, current_tier: str) -> str | None`: the highest-scoring tier with a list price below the current tier's that the persona is eligible for. Founder→community; never offer student to a non-student or investor to a non-investor.
    - `best_quote(api, store, lead, tier_id, facts) -> QuoteRef`:
      - Candidates are `[None]` plus the active campaign codes valid for that tier from `facts.campaigns` (`USFOUNDER40` only if the market is US).
      - Request one quote per candidate (key `outbox_key(lead.lead_id, "quote", f"{tier_id}|{code}")`).
      - Ignore `422 CAMPAIGN_NOT_ELIGIBLE`. Return the lowest `final_price_usd`. Never send a list of codes.
  - **`compose.py`:**
    - `class MessagePlan(BaseModel)`: `acknowledge: str`, `fact_ids: list[str]`, `ask: str | None`, `close: Literal["none","recap","reserve","follow_up"]`
    - `class Claim(BaseModel)`: `text: str`, `source: str`
    - `class ComposeOutput(BaseModel)`: `plan: MessagePlan`, `reply: str`, `claims: list[Claim]`, `subject: str | None`
    - `compose(llm, lead, facts, cards, action, channel, *, max_attempts: int = 3) -> ComposeOutput | None`
  - **The compose loop:**
    1. Build the prompt from `compose.v1.md`:
       - `facts.render(max_chars=2500)` plus `render_cards(select_cards(...))`
       - the lead's slots and persona fields
       - the last 12 transcript turns from all channels
       - the allowed prices (with their sources)
       - `action.goal` and the channel's style limits
       - the language rule (D8)
    2. One LLM call with `ComposeOutput.model_json_schema()`.
    3. `v1 = check_text(...)`. If `v1.repaired_text`, swap it in.
    4. `v2 = check_claims(...)` on the (possibly repaired) reply.
    5. If both pass and the length limits hold, return.
    6. Otherwise retry with `"Previous draft rejected: <reasons>"` appended.
    7. After `max_attempts` failures, or any LLM error, return `None`. The caller then sends nothing, or uses voice's fallback line. **Never return unchecked text.**
  - **`compose.v1.md` must state:**
    - Use only the facts and card lines given, and cite each factual statement with its `[source]` id in `claims`.
    - Never state a price that isn't in the allowed price list.
    - Summarize what you know about the customer before offering (sc_04): role, goal, budget. Don't re-ask known slots.
    - Honest scarcity only from availability numbers in the fact sheet.
    - The style card controls tone and length. For `assertiveness: high` + `needs_precision: high`, be direct, exact and skip small talk. For `needs_precision: low`, recommend and ask one guiding question.
    - When `close == "recap"`, the reply must state the tier name, `final_price_usd`, the campaign code (if any) and "1 seat", then ask to reserve.
    - Language: reply in the customer's dominant language and mix only if the customer mixed in their last message.
    - Never mention flights, hotel or visa as included, and never say a meeting is arranged.
  - **`evals/persona_grid.py`:**
    - `uv run python evals/persona_grid.py --out evals/reports/grid.json` builds synthetic leads crossing segment(4) × key_objection(4) × personality(4) × market(3) × consent pattern(3: all, no voice, none), 576 combinations.
    - It runs `decide` offline only, with no LLM and no sandbox, and asserts:
      - no-consent leads → only `stop_contact` or `noop`
      - no action targets a disallowed channel
      - the student and investor tiers always trigger `request_eligibility` before `quote`
    - It exits 1 on any violation.

- [ ] **Step 1: Write the failing tests** (`test_offer.py`, `test_compose.py`)
```python
def test_recommend_founder_tier(): assert recommend_tier(founder_goal_investors, facts) == "pass_founder"
def test_sold_out_founder_falls_to_community(): ...           # facts with pass_founder available 0 → "pass_community"
def test_cheaper_tier_never_student_for_founder(): assert cheaper_fitting_tier(founder, facts, "pass_founder") == "pass_community"
def test_best_quote_picks_lowest_never_combines(): ...       # mock: none→289, EARLY20→231.2, USFOUNDER40→249 → 231.2; no request body has a list
def test_best_quote_after_campaign_expiry(): ...             # EARLY20 → 422 CAMPAIGN_NOT_ELIGIBLE, USFOUNDER40→249 → 249
def test_usfounder40_not_tried_for_eu(): ...                 # market EU+UK → only None and EARLY20 requested

def test_compose_returns_valid_cited_reply(): ...            # FakeLLM returns valid ComposeOutput citing quote:q1 → returned unchanged
def test_compose_repairs_single_wrong_price(): ...           # reply "$199" with claim quote:q1 → returned reply contains "$231.20"
def test_compose_rejects_uncited_and_retries(): ...          # 1st output no claims, 2nd valid → 2 LLM calls, returns 2nd
def test_guarantee_pushback_never_leaks():
    llm = FakeLLM([guaranteed_output]*3)
    assert compose(llm, lead_q231, facts, CARDS, reply_action, "whatsapp") is None
    assert "Previous draft rejected" in llm.calls[1]["user"]
def test_recap_contains_tier_price_campaign(): ...           # close=="recap" output missing "$231.20" → rejected
def test_whatsapp_length_limit(): ...                        # 600-char reply → rejected
def test_llm_error_returns_none(): assert compose(FakeLLM([TimeoutError()]), lead_q231, facts, CARDS, reply_action, "voice") is None
```
- [ ] **Step 2: Run** `uv run pytest agent/tests/test_offer.py agent/tests/test_compose.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** `offer.py`, `compose.py`, `compose.v1.md` and `evals/persona_grid.py`. Compose adds the recap check (tier name + price + "1") as a third validation after `check_claims`, only when `plan.close == "recap"`.
- [ ] **Step 4: Run** `uv run pytest agent/tests -v`, then `uv run python evals/persona_grid.py`. Expected: all tests PASS, and the grid prints `576 personas, 0 violations`.
- [ ] **Step 5: Live smoke test** (needs `.env`). Write a scratch script that loads facts and `lead_014` and calls `decide` → `best_quote` → `compose(recap)` with the real LLM. Expected: a reply containing "Founder Pass", "$231.20", "EARLY20", with claims citing `quote:<id>`, and the guard OK. Record the latency in `docs/experiments/EXP-003-compose-v1.md` (target: under 15 s per compose).
- [ ] **Step 6: Commit** with message `feat: offer optimizer, cited guarded compose, persona grid check`.

---

## Self-review notes
- **Coverage of the investigation:**
  - recap-confirm (D1) → Tasks 5, 7, 8
  - budget flow (D2) → Tasks 7, 8
  - cards and fact sheet (D3) → Task 7
  - 2 calls (D4) → Tasks 6, 8
  - cited claims (D5) → Tasks 5, 8
  - persona fields (D6) → Task 6
  - vague-answer stop (D7) → Task 7
  - language nudge (D8) → Tasks 5, 8
  - guarantee pushback (D9) → Tasks 7, 8
  - cross-sell timing (D10) → Task 7
  - persona grid (all 1,000 personas) → Task 8
  - intent eval (track D) → Task 6
- **Names shared with the parent plan:** `Verdict`, `check_contact`, `check_text`, `check_order`, `Extraction`, `extract`, `Action`, `apply_extraction`, `decide`, `recommend_tier`, `best_quote` and `compose` keep their parent names. New: `check_claims`, `Claim`, `MessagePlan`, `ComposeOutput`, `Card`, `select_cards`, `render_cards`, `fit_scores`, `cheaper_fitting_tier`, `FakeLLM`.
- **Parent Task 10** (`handle_customer_text`) must, after a successful send of a `recap` action, set `lead.recap_pending_for = quote_id`, and must call `compose(...)` with the cards loaded once at startup.
