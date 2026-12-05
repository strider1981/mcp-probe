"""Incremental sanitized JSONL trace with evidence and check identifiers.

This file keeps the running record of what happened during an investigation.

- `bound`: returns the value as it is, or a cut-short text copy if it is too big to store.
- `Trace._write`: adds a sequence number and time, scans the line for secrets and writes
  it to the file immediately.
- `Trace.denial`: notes a tool call that was refused, with its arguments. It gets no
  evidence ID. For a refused repeat it notes which earlier call it was a copy of.
- `Trace.model_observation`: notes the model's verdict and remark on one result, or why it
  gave none.
- `Trace.rejected_reply`: notes a model reply that could not be used, with the reason code
  and the field at fault. The reply text itself is never kept.
- `Trace.observation`: notes a tool call that was sent, with its result and checks, and
  gives it an evidence ID (E001, E002, ...) and check IDs (C001, ...).
- `Trace.context`: returns the latest observations that fit within the size limit for
  the model, along with the IDs of the ones left out.
"""
import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, TextIO

MAX_OBSERVATION = 8 * 1024
MAX_CONTEXT = 64 * 1024


def bound(value: Any) -> tuple[Any, bool]:
    """Return the value, or a marked text prefix when it exceeds the observation cap."""
    text = json.dumps(value, ensure_ascii=False, allow_nan=False)
    if len(text.encode()) <= MAX_OBSERVATION:
        return value, False
    return text.encode()[:MAX_OBSERVATION].decode(errors="ignore"), True


class Trace:
    """Scans every record before it is flushed; a detected secret suppresses the record."""

    def __init__(self, stream: TextIO, scan: Callable[[str], None]) -> None:
        self.stream = stream
        self.scan = scan
        self.sequence = 0
        self.evidence: dict[str, dict[str, Any]] = {}
        self.checks: dict[str, dict[str, Any]] = {}
        self.rejections: list[dict[str, Any]] = []
        self.denials: list[dict[str, Any]] = []

    def _write(self, record: dict[str, Any]) -> dict[str, Any]:
        self.sequence += 1
        record = {"sequence": self.sequence, "timestamp": datetime.now(UTC).isoformat(), **record}
        line = json.dumps(record, allow_nan=False)
        self.scan(line)
        self.stream.write(line + "\n")
        self.stream.flush()
        return record

    def denial(self, tool: str, code: str, arguments: Any = None, repeats: str | None = None) -> None:
        """Log a call that was refused and not sent. It gets no evidence ID.

        Args:
            tool: The tool the model asked for.
            code: Why the call was refused.
            arguments: The arguments the model gave, cut short if too big.
            repeats: For a refused repeat, the evidence ID of the earlier identical call.
        """
        stored, truncated = bound(arguments)
        self.denials.append(self._write({
            "type": "denial", "tool": tool, "code": code, "arguments": stored,
            "arguments_truncated": truncated, **({"repeats": repeats} if repeats else {})}))

    def model_observation(self, evidence_id: str, text: str | None, unavailable: str | None = None,
                          verdict: str | None = None) -> None:
        """Log the model's verdict and observation on one recorded result, or why there is none.

        Args:
            evidence_id: The result the observation is about.
            text: The model's observation, or None when it gave none.
            unavailable: The reason code when there is no observation.
            verdict: The model's verdict on the result: `ok`, `suspect` or `unclear`.
        """
        self._write({"type": "model_observation", "evidence_id": evidence_id, "verdict": verdict,
                     "text": text,
                     **({"unavailable": unavailable} if unavailable else {})})
        self.evidence[evidence_id]["model_observation"] = text
        self.evidence[evidence_id]["model_verdict"] = verdict
        self.evidence[evidence_id]["model_observation_unavailable"] = unavailable

    def rejected_reply(self, code: str, path: str = "", reason: str = "") -> None:
        """Log a model reply that could not be used. Only fixed codes and field names are kept.

        Args:
            code: Why the reply was rejected, for example `INVALID_STRUCTURE`.
            path: The field at fault, if known.
            reason: The kind of fault, if known, for example `string_too_long`.
        """
        self.rejections.append(self._write({"type": "rejected_reply", "code": code, "path": path,
                                            "reason": reason}))

    def observation(self, tool: str, arguments: dict[str, Any], status: str, duration_ms: float,
                    result: Any, checks: list[dict[str, Any]], purpose: str = "") -> dict[str, Any]:
        evidence_id = f"E{len(self.evidence) + 1:03}"
        stored_arguments, arguments_truncated = bound(arguments)
        stored_result, truncated = bound(result)
        numbered = [{"id": f"C{len(self.checks) + index:03}", "tool": tool,
                     "evidence_id": evidence_id, **check} for index, check in enumerate(checks, 1)]
        record = self._write({
            "type": "observation", "id": evidence_id, "tool": tool, "purpose": purpose,
            "arguments": stored_arguments,
            "arguments_truncated": arguments_truncated, "status": status,
            "duration_ms": duration_ms, "result": stored_result, "truncated": truncated,
            "checks": numbered,
        })
        self.evidence[evidence_id] = record
        self.checks.update((check["id"], check) for check in numbered)
        return record

    def context(self) -> dict[str, Any]:
        """Newest observations that fit the model-context cap, plus the IDs left out."""
        kept: list[dict[str, Any]] = []
        size = 0
        for record in reversed(self.evidence.values()):
            item = {key: record[key] for key in
                    ("id", "tool", "arguments", "status", "result", "truncated", "checks")}
            if record.get("model_observation"):
                item["model_observation"] = record["model_observation"]
                item["model_verdict"] = record["model_verdict"]
            size += len(json.dumps(item))
            if size > MAX_CONTEXT:
                break
            kept.append(item)
        kept.reverse()
        return {"observations": kept,
                "omitted_evidence_ids": list(self.evidence)[:len(self.evidence) - len(kept)]}
