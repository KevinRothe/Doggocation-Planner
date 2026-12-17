"""ADK conversation evaluation runner over golden demo conversations."""

from __future__ import annotations

from pathlib import Path

import pytest
from google.adk.evaluation.agent_evaluator import AgentEvaluator
from google.adk.evaluation.eval_config import EvalConfig
from google.adk.evaluation.eval_set import EvalSet

from doggocation_planner.config import get_settings

EVAL_DIR = Path(__file__).resolve().parent
EVALSET_PATH = EVAL_DIR / "doggocation.evalset.json"
EVAL_CONFIG_PATH = EVAL_DIR / "test_config.json"


def test_evalset_and_thresholds_schema_valid() -> None:
    """Offline check ensuring evalset JSON and thresholds match ADK's exact schema."""
    eval_set = EvalSet.model_validate_json(EVALSET_PATH.read_text(encoding="utf-8"))
    eval_cfg = EvalConfig.model_validate_json(EVAL_CONFIG_PATH.read_text(encoding="utf-8"))

    assert len(eval_set.eval_cases) == 6
    assert eval_cfg.criteria["tool_trajectory_avg_score"] == 0.8
    assert eval_cfg.criteria["response_match_score"] == 0.5


@pytest.mark.asyncio
async def test_agent_conversations_eval() -> None:
    """Run all 6 demo-data conversations through ADK AgentEvaluator when model credentials exist."""
    settings = get_settings()
    has_creds = bool(
        settings.google_api_key
        or (settings.google_genai_use_vertexai and settings.google_cloud_project)
    )
    if not has_creds:
        pytest.skip(
            "Skipping model-based evaluation: set GOOGLE_API_KEY (or Vertex AI config) in .env to run evals."
        )

    await AgentEvaluator.evaluate(
        agent_module="doggocation_planner.agent",
        eval_dataset_file_path_or_dir=str(EVALSET_PATH),
        num_runs=1,
    )
