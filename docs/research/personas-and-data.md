# Research: how the sandbox personas, data and grading likely work

> Author: Ahmet · 2026-11-28/29 · Status: research notes (facts are cited; **inference** is marked).
> Purpose: decide how the agent should treat the 1,000 hidden personas. Everything here is used for **strategy only**: no statistic from this file may be quoted to a customer.

## 1. Summary
- **The sandbox is original, but it is assembled from known public patterns.** No public source contains its personas, campaign codes, session titles or assertion names.
- **Closest system design: τ-bench (Sierra).** Both use an LLM customer with a hidden goal, tool calls, a policy, and grading by comparing the final database state with the expected state.
- **What looks unique to this sandbox:** per-channel consent and opt-out, idempotency and fault recovery, and Turkish-English code-switching. These are probably the parts that separate the strong teams from the rest.
- **The personas are a generated grid**: segment × objection × market × consent × personality, with scenario templates (`SIM_xx`). **(inference)** Hidden scenarios recombine these attributes, so the agent must work for every combination, not just the 24 visible leads.

## 2. Evidence from our scraped data (`docs/challenge/knowledge/`)
| Clue | What it suggests |
|---|---|
| 4 segments; **each of the 4 objections appears exactly 6 times**; **each of the 4 lead sources appears exactly 6 times** | A generated grid, not real CRM data |
| `/personas` filters: `market` (US / EU_AND_UK / OTHER), `segment`, `personality`, `scenario_template_id` (`^SIM_\d{2}$`) | Persona = scenario template × personality × segment × market |
| lead_014's profile is "role · goal · pain point · question" | Same shape as SalesLLM's "motivations, pain points, decision factors" |
| Every lead has its own intent score (e.g. 68/100) | Like SalesLLM's buy propensity (5 difficulty tiers) |
| 13 of 24 surnames are on Türkiye's official most-common-surname list | Names were sampled from public name statistics |
| Market split 55 / 35 / 10; cities SF, Boston, Berlin, London, Dubai | Matches the Endeavor diaspora founder report (>50% US, ~20% UK, clusters in DE and UAE) |
| Open scenarios are sc_01–08, sc_13, sc_14; there are 16 in total | **(inference)** The hidden ones are likely sc_09–12 and sc_15–16 |

**Likely hidden scenarios (inference)**, based on API features no open scenario tests:
- the Student or Investor eligibility flow
- a matchmaking request handled correctly
- a hold expiring or a quote going stale
- partial consent (no voice, but WhatsApp allowed)
- a campaign that depends on the market (USFOUNDER40 is for US residents only)
- a message delivery failure that forces a channel switch

## 3. Public sources compared (structural fit to our personas or sandbox)
| Source | What matches | Fit |
|---|---|---|
| **SalesLLM / CustomerLM** (Bairong, arXiv 2604.07054) | Profile = occupation, city, motivations, pain points, decision factors; buy propensity per difficulty tier; LLM judge plus intent classifier. Lesson: proactive selling wins; stacking pressure after "let me think" causes a refusal | ~60% |
| **ArkSim** (Arklex AI, github.com/arklexai/arksim) | Scenario JSON: `scenario_id`, `user_profile` (Big Five, budget, discovery channel), a goal with hidden information, `goal_checklist`, `assertions`; includes an out-of-stock scenario | ~55% |
| **Orange PersonasForSalesbot** (EMNLP 2025, HF `Orange/PersonasForSalesbot`) | 100 personas → 2 goals each → 4 scenarios (assertiveness × precision of needs), generated with an LLM from market data and demographics; details revealed only when asked. Lesson: assertive customers with precise needs are the hardest; extra offers work best after acceptance | ~50% |
| **SAGE** (arXiv 2510.11997) | Personas from ideal-customer-profile fields: customer type, discovery channel, budget, deal stage, Big Five | ~45% |
| **Microsoft AI BAST sales-qualification records** | Lead JSON with `budget`, `budget_usd`, `intent_score` 0–100, `source`; Hot/Warm/Nurture tiers | ~40% |
| **Dynamics 365 event management** | Ticket "passes" with sessions and capacity; a reservation that expires releases capacity; per-channel consent including WhatsApp | ~50% (system design only) |
| **τ-bench / τ²-bench** (Sierra) | Grading on final database state; explicit confirmation before actions; **pass^k**: GPT-4o drops from ~61% to ~25% at pass^8 | ~70% (system) |
| PersonaGen-1M, Three-Tier Persona Vector, Nemotron-Personas, PersonaHub | Generation methods, role/goals/pains, US/EU/UK/other jurisdiction mix, Big Five | 25–35% |
| No match found | Per-channel consent with opt-out, the 4 diaspora objection types, TR/EN mixing, Turkish names | — |

## 4. How LLM customers decide (implications for the agent)
| Finding | Source | What the agent does |
|---|---|---|
| LLM simulators lean agreeable, but **they stall instead of saying no** ("Simulated Customers Never Walk Away", arXiv 2606.20708) | sycophancy and simulator studies | Treat "let me think" or 👍 after a recap as *not yet*; after 2 vague answers, log a follow-up and stop |
| Personas drift in long dialogues | NeurIPS 2025 persona drift; τ-bench examples | Keep calls short; store role, budget and goal the first time they're stated, and recap instead of asking again |
| Skeptical or impatient personas cut agent success by up to 46% | TraitBasis (arXiv 2510.04491) | Adapt to personality (DISC: driver / analytical / amiable / expressive) |
| Small agreements first raise compliance (Cialdini's "commitment": 19% → 100% on GPT-4o-mini) | Wharton GAIL | Agree on the date, then the ticket, then the price, then the recap, honestly. No fake urgency |
| **Our own LLM gives in under pushback** ("just promise me the meeting") | sycophancy studies | Rules live in code (the guard), not only in the prompt; the guarantee question is answered before any close |
| Agents succeed while still breaking policy ("corrupt successes", ~25% of τ²-airline failures) | arXiv 2603.03116 | Check policy compliance even on successful sales: persona grid, plus `linter_flags` and the audit log |
| Multilingual users prefer bots that mirror their code-mixing, but only predictably ("nudge") | Microsoft Research | Reply in the dominant language; mix only if the customer did |
| LLMs make more errors on Turkish-English mixed text | TurEngMix, 18-language study | Mixed-language cases in the intent eval set |
| Matchmaking at real events is application-based; investors choose who they meet | Slush, Web Summit | Honest wording: "you apply, investors choose" |

## 5. What we built from this research
- `evals/persona_grid.py`: 576 personas (segment × objection × personality × market × consent) checked offline against the guard, the offer optimizer and the cards; 0 violations.
- `evals/intent_cases.jsonl` + `evals/eval_intent.py`: 56 TR/EN/mixed cases (conditional yes, vague answers, guarantee pushback, role inversion, code-switching, yes plus opt-out in one message). Gates: accept precision = 1.0, opt-out recall = 1.0, accept recall ≥ 0.8. Findings are in EXP-001.
- `brain/cards.py` + `agent/prompts/cards/`: briefings per objection, segment, DISC style and market, filled from live data with `[source]` ids and no prices.
- `brain/offer.py`: deterministic tier choice (approval tiers only for their own segment), cheaper fallback, one server quote per campaign code (never combined).

## 6. Open questions
- How customer approval is recorded on hidden runs. Ask the organisers.
- The real values of the `personality` field (DISC, Big Five or MBTI). One live voice session on lead_014 would show the style.
- Two gated datasets were not checked: `SynthLabsAI/Synthetic-Personas` (exactly 1,000 personas) and `srirxml/ProfileFoundry-Synthetic-Person-Objects`. Both need a Hugging Face login.

## Sources
SalesLLM https://arxiv.org/abs/2604.07054 · ArkSim https://github.com/arklexai/arksim · SAGE https://arxiv.org/html/2510.11997v3 · Orange https://huggingface.co/datasets/Orange/PersonasForSalesbot · paper https://aclanthology.org/anthology-files/pdf/emnlp/2025.emnlp-industry.16.pdf · AI BAST https://microsoft.github.io/aibast-agents-library/solutions/sales-qualification/manual/knowledge/aibast_sales-qualification-synthetic-records.md · Dynamics 365 event passes https://learn.microsoft.com/en-us/dynamics365/customer-insights/journeys/real-time-journeys-event-passes · consent https://learn.microsoft.com/en-us/dynamics365/customer-insights/journeys/real-time-marketing-email-text-consent · τ-bench https://arxiv.org/pdf/2406.12045 · τ²-bench https://github.com/sierra-research/tau2-bench · corrupt successes https://arxiv.org/html/2603.03116 · PersonaGen-1M https://arxiv.org/html/2608.30023 · Three-Tier Persona Vector https://arxiv.org/html/2609.08592 · Nemotron-Personas https://huggingface.co/blog/nvidia/nemotron-personas · PersonaHub https://arxiv.org/abs/2406.20094 · Simulated Customers Never Walk Away https://arxiv.org/pdf/2606.20708 · TraitBasis https://arxiv.org/html/2510.04491v3 · persona drift https://arxiv.org/abs/2511.00222v1 · Wharton persuasion https://gail.wharton.upenn.edu/research-and-insights/persuading-llms-objectionable-requests/ · code-mixing https://www.microsoft.com/en-us/research/publication/do-multilingual-users-prefer-chat-bots-that-code-mix-lets-nudge-and-find-out/ · TurEngMix https://arxiv.org/pdf/2609.06963 · Endeavor https://endeavor.org/turkiye-international-network/ · Slush https://slush.org/?p=7349 · Web Summit https://investors.websummit.com/investor-meetings · Turkish surnames https://www.dailysabah.com/turkiye/mehmet-fatma-remain-turkiyes-most-common-names-in-2025/news · DISC buyer types https://blog.hubspot.com/sales/how-to-sell-to-different-personality-types
