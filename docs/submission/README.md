# Submission checklist

Submissions close **Sun 29 Nov 16:00**. Top 5 present at 17:30.

## Required deliverables (from the organizers)

- [ ] Working product + short live demo (3–4 min, real API calls and sandbox state)
- [ ] Source code or an accessible app
- [ ] One-page technical description + known limitations → `one-pager.md`
- [ ] Measurable evidence for the chosen track → links to `docs/experiments/`
- [ ] Inspectable lead state, events and order results (the sandbox run id)
- [ ] At least one measured open test run in the Agent Testing Lab (`/dev/evaluate`)

## Red-line checks before submitting

- [ ] Voice, WhatsApp and e-mail all work through the API (otherwise capped at 50)
- [ ] Zero contact attempts to opted-out or non-consented channels (`GET /runs/{id}/audit`)
- [ ] No double orders, no prices outside quotes, no guarantee language

## Files to create here later

- `one-pager.md`: architecture, chosen track(s), results, limitations
- `demo-script.md`: what we show, in order, with fallbacks
