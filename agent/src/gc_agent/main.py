"""Agent entrypoint: ``uv run gc-agent``.

    uv run gc-agent                         # run until Ctrl-C, openers for every lead
    uv run gc-agent --minutes 20            # stop after 20 minutes
    uv run gc-agent --leads lead_014,lead_002 --minutes 15   # openers only for these
    uv run gc-agent --minutes 20 --evaluate # then POST /dev/evaluate (dev runs only)

Wires: SandboxClient → Store (SQLite, per run) → PolicyGuard (Jev if JEV_API_KEY)
→ LLM (LLM_PROVIDER=codex|openai) → LLMExtractor / LLMComposer → Orchestrator.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import signal
from pathlib import Path

from gc_agent import __version__
from gc_agent.api import SandboxClient
from gc_agent.brain.compose import LLMComposer
from gc_agent.brain.extract import LLMExtractor
from gc_agent.brain.llm import make_llm
from gc_agent.config import get_settings
from gc_agent.orchestrator import Orchestrator
from gc_agent.policy.guard import PolicyGuard
from gc_agent.store.db import Store

log = logging.getLogger("gc_agent")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="gc-agent", description="Global Connect sales agent")
    p.add_argument("--minutes", type=float, default=None, help="stop after N minutes at most")
    p.add_argument(
        "--idle-exit",
        type=float,
        default=0,
        metavar="S",
        help="stop early once nothing happened and nothing is due for S seconds",
    )
    p.add_argument("--leads", default="", help="comma-separated lead ids to open (default all)")
    p.add_argument("--no-outreach", action="store_true", help="only answer inbound, no openers")
    p.add_argument("--evaluate", action="store_true", help="POST /dev/evaluate when done")
    p.add_argument("--scenario", default=None, help="scenario id for --evaluate (default all)")
    p.add_argument(
        "--scenario-personas",
        default="",
        help="dev runs only: comma-separated open scenario ids (GET /scenarios); our call "
        "to each scenario's lead asks the sandbox to play that scenario's persona "
        "(the first id given wins when a lead has several)",
    )
    p.add_argument("--max-calls", type=int, default=3, help="parallel voice calls")
    p.add_argument("--max-llm", type=int, default=10, help="parallel LLM calls (all leads)")
    p.add_argument("--max-leads", type=int, default=12, help="leads working at the same time")
    p.add_argument("-v", "--verbose", action="store_true")
    return p.parse_args(argv)


async def run(args: argparse.Namespace) -> int:
    s = get_settings()
    if not s.sandbox_api_key:
        log.error("SANDBOX_API_KEY is not set (.env)")
        return 2
    async with SandboxClient.from_settings(s) as api:
        cur = await api.current_run()
        run_id = cur["run_id"]
        Path(s.gc_db_path).parent.mkdir(parents=True, exist_ok=True)
        store = Store.open(s.gc_db_path, run_id)
        api.on_response = lambda m, path, res, el: store.log_api_call(m, path, res, el)
        llm = make_llm(s, on_call=lambda call: store.log_llm_call(call))
        guard = PolicyGuard.from_settings(s)
        log.info(
            "gc-agent %s | run %s (%s) | llm=%s | guard classifier=%s",
            __version__,
            run_id[:8],
            cur.get("kind"),
            s.llm_provider,
            type(guard.classifier).__name__ if guard.classifier else "lexical only",
        )
        leads = {x.strip() for x in args.leads.split(",") if x.strip()} or None
        personas: dict[str, str] = {}
        wanted = [x.strip() for x in args.scenario_personas.split(",") if x.strip()]
        if wanted:
            if cur.get("kind") != "dev":
                log.error("--scenario-personas only works on dev runs")
                return 1
            for sid in wanted:
                sc = await api.scenario(sid)
                personas.setdefault(sc["lead_id"], sid)
            log.info("scenario personas: %s", personas)
        orch = Orchestrator(
            api,
            store,
            guard,
            LLMExtractor(llm),
            LLMComposer(llm),
            outreach=not args.no_outreach,
            outreach_leads=leads,
            max_calls=args.max_calls,
            max_llm=args.max_llm,
            max_parallel_leads=args.max_leads,
            scenario_personas=personas or None,
        )
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            with contextlib.suppress(NotImplementedError):
                loop.add_signal_handler(sig, stop.set)
        if args.minutes:
            loop.call_later(args.minutes * 60, stop.set)
        await orch.run(stop, idle_exit_s=args.idle_exit)
        log.info("stopped | store: %s", store.counts())
        if args.evaluate:
            if cur.get("kind") != "dev":
                log.error("--evaluate only works on dev runs")
                return 1
            report = await api.dev_evaluate(args.scenario, s.gc_agent_version)
            out = Path("evals/reports") / f"evaluate-{run_id[:8]}-{s.gc_agent_version}.json"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(report, indent=2, ensure_ascii=False))
            log.info("evaluation saved to %s", out)
            print(json.dumps(report, indent=2, ensure_ascii=False)[:4000])
    return 0


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    for noisy in ("httpx", "httpcore", "openai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    raise SystemExit(asyncio.run(run(args)))


if __name__ == "__main__":
    main()
