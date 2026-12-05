"""Incremental sanitized JSONL trace with evidence and check identifiers.

This file keeps the running record of what happened during an investigation.

- `bound`: returns the value as it is, or a cut-short text copy if it is too big to store.
- `Trace._write`: adds a sequence number and time, scans the line for secrets and writes
  it to the file immediately.
- `Trace.denial`: notes a tool call that was refused. It gets no evidence ID.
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

    def _write(self, record: dict[str, Any]) -> dict[str, Any]:
        self.sequence += 1
        record = {"sequence": self.sequence, "timestamp": datetime.now(UTC).isoformat(), **record}
        line = json.dumps(record, allow_nan=False)
        self.scan(line)
        self.stream.write(line + "\n")
        self.stream.flush()
        return record

    def denial(self, tool: str, code: str) -> None:
        """Log a policy denial. Denials carry no evidence ID and cannot support a finding."""
        self._write({"type": "denial", "tool": tool, "code": code})

    def observation(self, tool: str, arguments: dict[str, Any], status: str, duration_ms: float,
                    result: Any, checks: list[dict[str, Any]]) -> dict[str, Any]:
        evidence_id = f"E{len(self.evidence) + 1:03}"
        stored_arguments, arguments_truncated = bound(arguments)
        stored_result, truncated = bound(result)
        numbered = [{"id": f"C{len(self.checks) + index:03}", "tool": tool,
                     "evidence_id": evidence_id, **check} for index, check in enumerate(checks, 1)]
        record = self._write({
            "type": "observation", "id": evidence_id, "tool": tool, "arguments": stored_arguments,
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
            size += len(json.dumps(item))
            if size > MAX_CONTEXT:
                break
            kept.append(item)
        kept.reverse()
        return {"observations": kept,
                "omitted_evidence_ids": list(self.evidence)[:len(self.evidence) - len(kept)]}
