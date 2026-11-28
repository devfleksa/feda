# EXP-001: Intent eval set + lexical opt-out baseline

- **Author:** Ahmet
- **Date / time:** 2026-11-28 23:06
- **Agent version before → after:** n/a → `5db3475` (eval harness; scope metric added in the review fix pass)
- **Run(s):** offline, no sandbox, no LLM

## Hypothesis

"If we score every customer-message classifier on a fixed TR/EN/mixed set, then a false 'yes' (wrong order) or a missed opt-out (forbidden contact) shows up before a dev run does, because both are gated at 100%."

## Change

`evals/intent_cases.jsonl` has 56 cases tagged `accept`, `conditional_yes`, `vague`, `guarantee`, `discount`, `travel`, `online`, `decline`, `optout`, `yes_plus_optout`, `role_inversion`, `code_switch`, `smalltalk` and `optout_false_positive`.

`evals/eval_intent.py` is the harness. You can plug in any classifier with `--classifier module:func`, and it gates accept precision and opt-out recall.

## Method

Run `uv run python evals/eval_intent.py`. It uses the built-in baseline, `policy.text.optout_lexical`, which scores opt-out only.

## Results

| Metric | Baseline (lexical opt-out) |
|---|---|
| opt-out recall (9 cases, incl. 2 yes+opt-out) | **1.0** |
| false opt-outs (47 non-opt-out cases) | **2**: `fp01` "I can't stop thinking about this event!" and `fp02` "Don't stop the AI showcase, it's my favourite part." |
| opt-out **scope** precision (9 detected) | **0.778**: over-broad on `acc08` "WhatsApp'tan yazmayın, e-posta atın" → `[email, whatsapp]` and `acc09` "don't call me again, email is fine" → `[email, voice]`. The channel the customer *asked us to use* gets blocked too |
| accept precision / intent accuracy | n/a: no intent classifier yet (`brain/extract` not implemented) |

## Failure analysis

Both false positives are the English word "stop" used in a non-opt-out sense. In the live guard, the Jev semantic veto (`opt_out_veto` 0.15) may clear them. Lexical-only (degraded mode) would suppress an interested lead, which is safe for compliance but loses a sale.

Over-broad scope: `_SCOPE_WORDS` marks every channel named in the message as opted out, including a channel named with the opposite polarity ("e-posta atın", "email is fine"). This is safe for compliance, but it closes the only channel the customer wants.

## Conclusion / next step

- When `brain/extract` lands, run it with `--classifier` and require accept precision = 1.0 and opt-out recall = 1.0.
- For the teammate: only scope channels that sit next to a negation ("WhatsApp'tan yazmayın"), not channels named positively ("e-posta atın", "email is fine").
- For the teammate: consider requiring an object for "stop" (stop messaging / calling / texting) or a standalone "STOP" in `_OPTOUT_PATTERNS`.
