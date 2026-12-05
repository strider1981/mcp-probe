"""Typed model responses. Unknown fields are ignored so error paths name only known fields.

This file defines the shape of the replies we accept from the AI model.

- `Plan`, `Basis`, `Finding`, `Action`: the allowed fields and their size limits.
- `Action.keep_relevant_fields`: small models fill every field, so this keeps only the
  fields that the chosen action actually uses.
- `Action.require_action_fields`: makes sure `call_tool` has a tool name and
  `record_finding` has a finding.
- `PLAN_SCHEMA`, `ACTION_SCHEMA`: the JSON schemas sent to the model so that it replies
  in the proper format.
"""
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Text = Annotated[str, Field(min_length=1, max_length=2000)]
Reference = Annotated[str, Field(pattern=r"^[A-Z][0-9]{3,6}$")]
Classification = Literal[
    "CONFIRMED_CONTRACT_FAILURE", "SUSPECTED_ANOMALY", "DOCUMENTATION_GAP",
    "EXPECTED_BEHAVIOR", "INCONCLUSIVE",
]
CONFIRMED = "CONFIRMED_CONTRACT_FAILURE"


class ModelOutput(BaseModel):
    """Base for everything the model sends back. Extra fields are simply ignored."""
    model_config = ConfigDict(extra="ignore")


class Plan(ModelOutput):
    """The model's plan before it starts: an overall `strategy` and up to 12 short `steps`."""
    strategy: Text
    steps: list[Annotated[str, Field(max_length=500)]] = Field(default_factory=list, max_length=12)


class Basis(ModelOutput):
    """The reason why the model expected a different result.

    - `source_type`: what kind of source it is relying on (a schema, the tool description, etc.).
    - `source_id`: the tool name.
    - `pointer`: the exact place inside that tool's schema.
    - `check_ids`: the checks that support the claim.
    """
    source_type: Literal["input_schema", "output_schema", "tool_description", "fixture_rule",
                         "observed_comparison"]
    source_id: Annotated[str, Field(min_length=1, max_length=200)]
    pointer: Annotated[str, Field(max_length=500)] = ""
    check_ids: list[Reference] = Field(default_factory=list, max_length=32)


class Finding(ModelOutput):
    """One issue or remark the model wants to report.

    - `title`, `classification`, `severity`: what it is and how serious it is.
    - `expected`, `observed`: what should have happened and what actually happened.
    - `evidence_ids`: the observations that support it.
    - `expected_basis`: why the model expected otherwise (see `Basis`).
    - `hypothesis`, `recommendation`: the model's guess at the cause and its suggested fix.

    This is only a proposal. The controller decides the final classification.
    """
    title: Annotated[str, Field(min_length=1, max_length=200)]
    classification: Classification
    severity: Literal["high", "medium", "low", "informational"] = "informational"
    expected: Text
    observed: Text
    evidence_ids: list[Reference] = Field(default_factory=list, max_length=32)
    expected_basis: Basis | None = None
    hypothesis: Annotated[str, Field(max_length=2000)] | None = None
    recommendation: Annotated[str, Field(max_length=2000)] | None = None


class Action(ModelOutput):
    """The one next step chosen by the model.

    - `action`: `call_tool`, `record_finding` or `finish`.
    - `tool`, `arguments`, `purpose`, `related_evidence`: used only for `call_tool`.
    - `finding`: used only for `record_finding`.
    """
    action: Literal["call_tool", "record_finding", "finish"]
    tool: Annotated[str, Field(min_length=1, max_length=128)] | None = None
    arguments: dict[str, Any] = Field(default_factory=dict)
    purpose: Annotated[str, Field(max_length=500)] = ""
    related_evidence: list[Reference] = Field(default_factory=list, max_length=32)
    finding: Finding | None = None

    @model_validator(mode="before")
    @classmethod
    def keep_relevant_fields(cls, data: Any) -> Any:
        """Local models fill every schema field; keep only those the chosen action uses."""
        if not isinstance(data, dict):
            return data
        used = {"call_tool": {"tool", "arguments", "purpose", "related_evidence"},
                "record_finding": {"finding"}}.get(data.get("action"), set())
        return {key: value for key, value in data.items()
                if key == "action" or (key in used and value is not None)}

    @model_validator(mode="after")
    def require_action_fields(self) -> "Action":
        if self.action == "call_tool" and self.tool is None:
            raise ValueError("tool")
        if self.action == "record_finding" and self.finding is None:
            raise ValueError("finding")
        return self


PLAN_SCHEMA = {
    "type": "object",
    "properties": {"strategy": {"type": "string"},
                   "steps": {"type": "array", "items": {"type": "string"}}},
    "required": ["strategy", "steps"],
}
ACTION_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["call_tool", "record_finding", "finish"]},
        "tool": {"type": "string"},
        "arguments": {"type": "object"},
        "purpose": {"type": "string"},
        "related_evidence": {"type": "array", "items": {"type": "string"}},
        "finding": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "classification": {"type": "string", "enum": list(Classification.__args__)},
                "severity": {"type": "string", "enum": ["high", "medium", "low", "informational"]},
                "expected": {"type": "string"},
                "observed": {"type": "string"},
                "evidence_ids": {"type": "array", "items": {"type": "string"}},
                "expected_basis": {
                    "type": "object",
                    "properties": {
                        "source_type": {"type": "string"}, "source_id": {"type": "string"},
                        "pointer": {"type": "string"},
                        "check_ids": {"type": "array", "items": {"type": "string"}},
                    },
                },
                "hypothesis": {"type": "string"},
                "recommendation": {"type": "string"},
            },
            "required": ["title", "classification", "expected", "observed", "evidence_ids"],
        },
    },
    "required": ["action"],
}
