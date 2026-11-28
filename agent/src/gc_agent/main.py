"""Agent entrypoint: ``uv run gc-agent``."""

from gc_agent import __version__
from gc_agent.config import get_settings


def main() -> None:
    settings = get_settings()
    print(f"gc-agent {__version__} (agent_version={settings.gc_agent_version})")
    print(f"sandbox: {settings.sandbox_api_base_url}  key set: {bool(settings.sandbox_api_key)}")
    # TODO: build ApiClient, Store, Brain, PolicyGuard; run the orchestrator loop.


if __name__ == "__main__":
    main()
