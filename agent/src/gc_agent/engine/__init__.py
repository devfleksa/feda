"""Sales engine: needs profile → best ticket → derived phase → plan. Pure code,
no I/O and no LLM; the orchestrator drives it with signals (ADR-0008)."""

from gc_agent.engine.catalog import Catalog
from gc_agent.engine.observation import Observation
from gc_agent.engine.phase import Phase, derive
from gc_agent.engine.plan import Move, Plan, build_plan
from gc_agent.engine.profile import Fact, NeedsProfile
from gc_agent.engine.recommend import Recommendation, recommend
from gc_agent.engine.state import LeadState, QuoteRec, best_campaign_code
from gc_agent.engine.step import StepResult, step
from gc_agent.engine.tuning import Tuning

__all__ = [
    "Catalog",
    "Fact",
    "LeadState",
    "Move",
    "NeedsProfile",
    "Observation",
    "Phase",
    "Plan",
    "QuoteRec",
    "Recommendation",
    "StepResult",
    "Tuning",
    "best_campaign_code",
    "build_plan",
    "derive",
    "recommend",
    "step",
]
