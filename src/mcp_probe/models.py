"""Typed model responses. Unknown fields are ignored so error paths name only known fields.

This file defines the shape of the replies we accept from the AI model.

- `Plan`, `PlannedCall`: the model's strategy and the full list of tool calls it wants run.
- `Observation`: the model's verdict and short remark on the result of one call.
- `Summary`: the short closing note asked from the model when a run ends.
- `PLAN_SCHEMA`, `OBSERVATION_SCHEMA`, `SUMMARY_SCHEMA`: the JSON schemas sent to the model
  so that it replies in the proper format.
"""
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Text = Annotated[str, Field(min_length=1, max_length=2000)]
CONFIRMED = "CONFIRMED_CONTRACT_FAILURE"
MAX_PLANNED_CALLS = 50
Verdict = Literal["ok", "suspect", "unclear"]


class ModelOutput(BaseModel):
    """Base for everything the model sends back. Extra fields are simply ignored."""
    model_config = ConfigDict(extra="ignore")


class PlannedCall(ModelOutput):
    """One tool call the model wants run: the `tool` name, its `arguments` and a short `purpose`."""
    tool: Annotated[str, Field(min_length=1, max_length=128)]
    arguments: dict[str, Any] = Field(default_factory=dict)
    purpose: Annotated[str, Field(max_length=500)] = ""


class Plan(ModelOutput):
    """The model's plan: an overall `strategy` and the `calls` to run, in order (at least one)."""
    strategy: Text
    calls: list[PlannedCall] = Field(min_length=1, max_length=MAX_PLANNED_CALLS)


class Observation(ModelOutput):
    """The model's remark on the result of one call.

    `verdict` says whether the result looks right (`ok`), looks wrong (`suspect`) or cannot
    be judged (`unclear`). `observation` gives the reason in a few lines.
    """
    verdict: Verdict
    observation: Text


class Summary(ModelOutput):
    """The model's closing note for the operator: one short `summary` text."""
    summary: Text


PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "strategy": {"type": "string"},
        "calls": {"type": "array", "items": {
            "type": "object",
            "properties": {"tool": {"type": "string"}, "arguments": {"type": "object"},
                           "purpose": {"type": "string"}},
            "required": ["tool", "arguments", "purpose"],
        }},
    },
    "required": ["strategy", "calls"],
}
OBSERVATION_SCHEMA = {
    "type": "object",
    "properties": {"verdict": {"type": "string", "enum": ["ok", "suspect", "unclear"]},
                   "observation": {"type": "string"}},
    "required": ["verdict", "observation"],
}
SUMMARY_SCHEMA = {
    "type": "object",
    "properties": {"summary": {"type": "string"}},
    "required": ["summary"],
}
