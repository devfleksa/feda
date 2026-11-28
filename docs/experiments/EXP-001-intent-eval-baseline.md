# EXP-001: Intent eval set + lexical opt-out baseline

- **Author:** Ahmet
- **Date / time:** 2026-11-28 23:06
- **Agent version before → after:** n/a → `6d4f946` (eval harness only)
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
| accept precision / intent accuracy | n/a: no intent classifier yet (`brain/extract` not implemented) |

## Failure analysis

Both false positives are the English word "stop" used in a non-opt-out sense. In the live guard, the Jev semantic veto (`opt_out_veto` 0.15) may clear them. Lexical-only (degraded mode) would suppress an interested lead, which is safe for compliance but loses a sale.

## Conclusion / next step

- When `brain/extract` lands, run it with `--classifier` and require accept precision = 1.0 and opt-out recall = 1.0.
- For the teammate: consider requiring an object for "stop" (stop messaging / calling / texting) or a standalone "STOP" in `_OPTOUT_PATTERNS`.
