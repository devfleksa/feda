import importlib

MODULES = [
    "gc_agent",
    "gc_agent.config",
    "gc_agent.main",
    "gc_agent.api.client",
    "gc_agent.store.db",
    "gc_agent.orchestrator",
    "gc_agent.orchestrator.loop",
    "gc_agent.orchestrator.worker",
    "gc_agent.orchestrator.executor",
    "gc_agent.orchestrator.knowledge",
    "gc_agent.orchestrator.context",
    "gc_agent.orchestrator.ports",
    "gc_agent.orchestrator.clock",
    "gc_agent.engine",
    "gc_agent.engine.step",
    "gc_agent.brain.codex",
    "gc_agent.brain.llm",
    "gc_agent.brain.extract",
    "gc_agent.brain.compose",
    "gc_agent.policy",
    "gc_agent.policy.actions",
    "gc_agent.policy.context",
    "gc_agent.policy.guard",
    "gc_agent.policy.rules",
    "gc_agent.policy.semantic",
    "gc_agent.policy.templates",
    "gc_agent.policy.text",
    "gc_agent.policy.types",
    "gc_agent.store",
    "gc_agent.api",
]


def test_modules_import():
    for name in MODULES:
        importlib.import_module(name)


def test_settings_defaults():
    from gc_agent.config import Settings

    s = Settings(_env_file=None)
    assert s.sandbox_api_base_url.endswith("/api/v1")
