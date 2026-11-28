# Prompts

Versioned prompt files used by `gc_agent.brain`. One file per prompt, named `<step>.v<N>.md`
(e.g. `extract.v1.md`, `compose.v1.md`). Never edit a version that an experiment referenced:
copy it to `v<N+1>` and record the change in `docs/experiments/`.
