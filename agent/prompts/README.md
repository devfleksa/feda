# Prompts

Versioned prompt files used by `gc_agent.brain`. One file per prompt, named `<step>.v<N>.md`
(e.g. `extract.v3.md`, `compose.v2.md`; the version in use is `PROMPT_VERSION` in
`brain/extract.py` and `brain/compose.py`). Never edit a version that an experiment referenced:
copy it to `v<N+1>` and record the change in `docs/experiments/`.
