"""Creates the run folder, writes the report files and re-checks saved runs.

- `plan_run_dir`, `create_run_dir`, `create_fixture_run`: choose and create the
  folder for the run. `_reject_links` refuses paths that pass through symlinks.
- `open_trace`: opens `evidence.jsonl` for writing (`open_fixture_trace` is the same).
- `_write_artifacts`: writes each file to a temporary name first and then renames it.
- `write_fixture_run`: writes the report files for the demo.
- `write_run`: writes `run.json`, `report.json` and `report.md` for a live run and
  returns the exit code. `_markdown` builds the readable report, `_code_block` shows
  each call's arguments and result, and `_escape` makes
  untrusted text harmless.
- `call_rows`: the rows of the Calls table, shared by `report.md` and the terminal.
  `calls_table` lays them out as plain aligned text for the terminal.
- `check_finding`: builds the finding for a failed output-schema check. Findings come
  only from these checks, never from the model.
- `inspect_run`: reads a saved run, confirms that the files agree with each other and
  returns the status, confirmed count and exit code. `_parse_object`, `_read_bounded`
  and `_validate_fixture_trace` are its helpers.
"""
import html
import json
import os
import re
import time
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any
from uuid import uuid4

from .config import Configuration
from .models import CONFIRMED


MAX_REPORT_VALUE = 2000
ARTIFACTS = ("run.json", "evidence.jsonl", "report.json", "report.md")


class ReportError(ValueError):
    pass


def _reject_links(report_dir: Path) -> None:
    for path in (report_dir, *report_dir.parents):
        if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
            raise ReportError("Report output cannot traverse symlinks or junctions.")


def _check_reusable(report_dir: Path) -> None:
    """Allow an existing output only when it is empty or holds an earlier run.

    This keeps a wrong `--output` from overwriting files in an unrelated folder.
    """
    if not report_dir.is_dir():
        raise ReportError("Report output exists and is not a directory.")
    names = {entry.name for entry in report_dir.iterdir()}
    if names and not names & {"run.json", "evidence.jsonl"}:
        raise ReportError("Report output exists and is not an earlier run directory.")


def plan_run_dir(output: str | None) -> Path:
    """Choose the run directory without touching it: `--output`, or a unique one in reports/.

    An existing `--output` is accepted only when it is empty or holds an earlier run.
    """
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    report_dir = (Path(output) if output else Path("reports") / f"run-{stamp}-{uuid4().hex[:8]}").absolute()
    _reject_links(report_dir)
    try:
        if report_dir.exists():
            _check_reusable(report_dir)
    except OSError:
        raise ReportError("Cannot read report directory.") from None
    return report_dir


def create_run_dir(report_dir: Path) -> None:
    """Create the run directory, or clear the earlier run's files from an existing one.

    All old artifacts are removed up front, so the folder never mixes two runs.
    Other files in the folder are left as they are.
    """
    try:
        _reject_links(report_dir)
        report_dir.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if report_dir.exists():
            _check_reusable(report_dir)
            for name in ARTIFACTS:
                (report_dir / name).unlink(missing_ok=True)
                (report_dir / f".{name}.tmp").unlink(missing_ok=True)
        else:
            report_dir.mkdir(mode=0o700)
    except OSError:
        raise ReportError("Cannot create report directory.") from None


def create_fixture_run(output: Path) -> Path:
    report_dir = output.absolute() / f"route-units-{uuid4().hex}"
    create_run_dir(report_dir)
    return report_dir


def open_trace(report_dir: Path):
    try:
        descriptor = os.open(report_dir / "evidence.jsonl", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        return os.fdopen(descriptor, "w", encoding="utf-8", newline="\n")
    except OSError:
        raise ReportError("Cannot open evidence trace.") from None


open_fixture_trace = open_trace


def _write_artifacts(report_dir: Path, artifacts: dict[str, str]) -> None:
    """Write each artifact to an owner-only temporary file, then rename it into place."""
    try:
        for name, content in artifacts.items():
            temporary = report_dir / f".{name}.tmp"
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(content)
            temporary.replace(report_dir / name)
    except OSError:
        raise ReportError("Cannot write report.") from None


def write_fixture_run(report_dir: Path, observations: list[dict], finding: dict | None, *,
                      model: str | None = None, stop_reason: str = "COMPLETED",
                      protocol_version: str | None = None, clean: bool = False,
                      elapsed_ms: int | None = None) -> int:
    """Write the bundled synthetic fixture artifacts to a fresh output directory."""
    count = int(finding is not None)
    counters = {"completed_observations": len(observations)}
    status = "completed" if stop_reason == "COMPLETED" else "incomplete"
    exit_code = count if status == "completed" else 3
    summary = {"stop_reason": stop_reason, "counters": counters}
    run = {**summary, "status": status, "provider": "ollama" if model else "scripted",
           "model": model, "scenario": "route-units", "sdk_version": version("mcp"),
           "protocol_version": protocol_version, "clean_control": clean, "elapsed_ms": elapsed_ms}
    report = {
        **summary, "schema_version": 1, "run_status": status, "exit_code": exit_code,
        "confirmed_failure_count": count, "findings": [finding] if finding else [],
    }
    markdown = ["# Routing units fixture", "", f"Status: {status}", f"Confirmed failures: {count}", ""]
    if finding:
        for field in ("title", "expected", "observed", "hypothesis"):
            markdown.extend((finding[field], ""))
        markdown.extend(("Evidence: " + ", ".join(finding["evidence_ids"]), ""))
        markdown.extend((finding["reproduction"]["instructions"], ""))
    markdown.append("A run with zero findings does not certify server correctness.")

    _write_artifacts(report_dir, {
        "report.md": "\n".join(markdown) + "\n",
        "run.json": json.dumps(run, indent=2) + "\n",
        "report.json": json.dumps(report, indent=2) + "\n",
    })
    return exit_code


def _parse_object(data: bytes) -> dict:
    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ReportError("Duplicate JSON key in saved run.")
            result[key] = value
        return result

    def reject_constant(_):
        raise ReportError("Invalid JSON value in saved run.")

    value = json.loads(data, object_pairs_hook=unique_object, parse_constant=reject_constant)
    if not isinstance(value, dict):
        raise ReportError("Invalid saved run metadata.")
    return value


def _read_bounded(path: Path, limit: int) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ReportError("Saved run data exceeds the inspection limit.")
    return data


def _validate_fixture_trace(run_path: Path, findings: list, count: int, counters: dict) -> None:
    from .demo import route_finding

    try:
        data = _read_bounded(run_path.with_name("evidence.jsonl"), 64 * 1024)
        observations = [_parse_object(line) for line in data.splitlines()]
        if not len(observations) <= 4 or any(
            item.get("id") != f"E{index:03}" or item.get("sequence") != index
            for index, item in enumerate(observations, 1)
        ):
            raise ReportError("Invalid observation sequence.")
        actual = route_finding(observations)
        if (
            counters.get("completed_observations") != len(observations)
            or count != int(actual is not None)
            or findings != ([actual] if actual else [])
        ):
            raise ReportError("Fixture evidence and findings disagree.")
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        raise ReportError("Cannot verify fixture evidence and findings.") from None


def inspect_run(run_path: Path) -> tuple[str, int, int]:
    """Check the final JSON pair and return only the validated run summary."""
    try:
        limit = 8 * 1024 * 1024
        run = _parse_object(_read_bounded(run_path, limit))
        report = _parse_object(_read_bounded(run_path.with_name("report.json"), limit))
    except (OSError, ValueError, RecursionError):
        raise ReportError("Cannot read or validate saved run metadata.") from None

    status = report.get("run_status")
    findings = report.get("findings")
    count = report.get("confirmed_failure_count")
    exit_code = report.get("exit_code")
    stop_reason = report.get("stop_reason")
    counters = report.get("counters")
    if (
        not report.get("schema_version")
        or not isinstance(stop_reason, str) or not stop_reason
        or not isinstance(counters, dict)
        or any(type(value) is not int or value < 0 for value in counters.values())
        or not isinstance(findings, list)
        or any(not isinstance(finding, dict) for finding in findings)
        or type(count) is not int
        or type(exit_code) is not int
    ):
        raise ReportError("Invalid saved report summary.")
    confirmed = sum(
        finding.get("classification") == "CONFIRMED_CONTRACT_FAILURE"
        for finding in findings
    )
    allowed_exits = {"completed": (int(confirmed > 0),), "incomplete": (3,), "error": (2, 3)}
    if (
        count != confirmed
        or not isinstance(status, str) or exit_code not in allowed_exits.get(status, ())
        or run.get("status") != status
        or run.get("stop_reason") != stop_reason
        or run.get("counters") != counters
    ):
        raise ReportError("Saved run and report summaries are inconsistent.")
    if run.get("scenario") == "route-units":
        _validate_fixture_trace(run_path, findings, count, counters)
    return status, confirmed, exit_code


def check_finding(finding_id: str, record: dict[str, Any], check: dict[str, Any]) -> dict[str, Any]:
    """Build the finding for one failed output-schema check.

    Findings come only from the controller's own checks, never from the model, so every
    finding is a confirmed contract failure.

    Args:
        finding_id: The ID to give the finding, for example `F001`.
        record: The recorded result on which the check failed.
        check: The failed check.

    Returns:
        The finding as it is stored in `report.json`.
    """
    observed = {"STRUCTURED_CONTENT_MISSING": "The result has no structured content.",
                "SCHEMA_VIOLATION": "The structured result does not match the schema."}[check["detail"]]
    return {
        "id": finding_id,
        "classification": CONFIRMED,
        "title": f"{record['tool']}: result breaks the tool's declared output schema",
        "expected": "A successful call returns structured content that matches the tool's outputSchema.",
        "observed": observed,
        "evidence_ids": [record["id"]],
        "check_ids": [check["id"]],
    }


def _escape(value: Any) -> str:
    """Render untrusted text as inert single-line Markdown."""
    text = re.sub(r"[\x00-\x1f\x7f-\x9f]+", " ", str(value))
    return re.sub(r"([\\`*_{}\[\]()#+\-!|~:])", r"\\\1", html.escape(text, quote=False))


def _code_block(value: Any) -> list[str]:
    """Render untrusted data as JSON inside a code fence that the data cannot close.

    The JSON is ASCII with control characters escaped, and the fence is made longer
    than any run of backticks in it. Long values are cut; evidence.jsonl has the rest.
    """
    text = json.dumps(value, indent=2)
    if len(text) > MAX_REPORT_VALUE:
        text = text[:MAX_REPORT_VALUE] + "\n... (cut here; see evidence.jsonl)"
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return [fence + "json", text, fence, ""]


CALL_COLUMNS = ("ID", "Tool", "Status", "Duration (ms)", "Truncated", "Checks", "Model's verdict")


def call_rows(evidence: dict[str, dict]) -> list[tuple[str, ...]]:
    """One row per sent call, in the order of `CALL_COLUMNS`. The tool name is not escaped."""
    return [(record["id"], record["tool"], record["status"], str(record["duration_ms"]),
             "yes" if record["truncated"] else "no",
             ", ".join(f"{check['id']} {check['detail']}" for check in record["checks"]) or "none",
             record.get("model_verdict") or "none")
            for record in evidence.values()]


def calls_table(evidence: dict[str, dict]) -> list[str]:
    """The Calls table as aligned plain-text lines for the terminal; empty when no call was sent."""
    rows = call_rows(evidence)
    if not rows:
        return []
    table = [CALL_COLUMNS, *(tuple(re.sub(r"[\x00-\x1f\x7f-\x9f]+", " ", cell) for cell in row)
                             for row in rows)]
    widths = [max(len(row[index]) for row in table) for index in range(len(CALL_COLUMNS))]
    lines = ["  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)).rstrip()
             for row in table]
    return [lines[0], "  ".join("-" * width for width in widths), *lines[1:]]


def _markdown(run: dict[str, Any], report: dict[str, Any], evidence: dict[str, dict]) -> str:
    lines = [
        "# MCP Probe report", "",
        f"- Objective: {_escape(run['objective'])}",
        f"- Server: {_escape(run['config']['server']['url'])}",
        f"- Model: {_escape(run['config']['llm']['model'])} ({_escape(run['config']['llm']['provider'])})",
        f"- Status: {report['run_status']} ({report['stop_reason']})",
        f"- Confirmed failures: {report['confirmed_failure_count']}",
        "- Results the model found suspect: " + (", ".join(report["suspect_results"]) or "none")
        + " (the model's opinion, not confirmed)",
        "- Counters: " + ", ".join(f"{name} {value}" for name, value in report["counters"].items()),
        "", "## Model summary", "",
        "_Written by the model when the run ended. It is the model's opinion, not a verified result._", "",
        _escape(report["model_summary"]) if report["model_summary"] else "The model did not give a summary.",
        "", "## Plan", "",
    ]
    plan = run["plan"]
    lines.extend([_escape(plan["strategy"]), ""] if plan else ["The model did not give a usable plan.", ""])
    lines.extend(f"{index}. {_escape(planned['tool'])}: {_escape(planned['purpose']) or 'no purpose given'}"
                 for index, planned in enumerate(plan["calls"] if plan else [], 1))
    lines.extend(("", "## Findings", "",
                  "_Raised by MCP Probe's own checks, not by the model._", ""))
    for finding in report["findings"]:
        lines.extend((
            f"### {finding['id']} {_escape(finding['title'])}", "",
            f"- Classification: {finding['classification']}",
            f"- Expected: {finding['expected']}",
            f"- Observed: {finding['observed']}",
            f"- Evidence: {', '.join(finding['evidence_ids'])} (check {', '.join(finding['check_ids'])})", "",
        ))
    if not report["findings"]:
        lines.extend(("No result broke its tool's declared output schema.", ""))
    lines.extend(("## Calls", "", "| " + " | ".join(CALL_COLUMNS) + " |", "|---|---|---|---:|---|---|---|"))
    lines.extend("| " + " | ".join((row[0], _escape(row[1]), *row[2:])) + " |" for row in call_rows(evidence))
    for record in evidence.values():
        lines.extend(("", f"### {record['id']} {_escape(record['tool'])}: {record['status']}", "",
                      f"Purpose: {_escape(record['purpose']) or 'none given'}", "", "Arguments:", ""))
        lines.extend(_code_block(record["arguments"]))
        lines.extend(("Result:", ""))
        lines.extend(_code_block(record["result"]))
        note = record.get("model_observation")
        missing = record.get("model_observation_unavailable") or "the run stopped first"
        verdict = f" (verdict: {record['model_verdict']})" if note else ""
        lines.extend((f"Model's observation{verdict}:", "",
                      _escape(note) if note else f"None ({missing}).", ""))
    if report["refused_calls"]:
        lines.extend(("", "## Refused calls", "", "Planned calls that MCP Probe did not send.", ""))
        for item in report["refused_calls"]:
            repeat = f", same as {item['repeats']}" if item.get("repeats") else ""
            lines.extend((f"### {_escape(item['tool'])}: {item['code']}{repeat}", "", "Arguments:", ""))
            lines.extend(_code_block(item["arguments"]))
    if report["rejected_replies"]:
        lines.extend(("", "## Rejected model replies", "",
                      "Replies from the model that could not be used. The reply text is not kept.", "",
                      "| Sequence | Code | Field | Reason |", "|---:|---|---|---|"))
        lines.extend(f"| {item['sequence']} | {item['code']} | {_escape(item['path']) or 'none'} | "
                     f"{_escape(item['reason']) or 'none'} |" for item in report["rejected_replies"])
    lines.extend(("", "## Limitations", ""))
    lines.extend(f"- {limitation}" for limitation in report["limitations"])
    return "\n".join(lines) + "\n"


def write_run(report_dir: Path, settings: Configuration, state: Any, trace: Any, guard: Any) -> int:
    """Write run.json, report.json and report.md for a live run and return its exit code."""
    stop_reason = state.stop_reason or "INTERNAL_ERROR"
    status = {"COMPLETED": "completed", "INTERNAL_ERROR": "error"}.get(stop_reason, "incomplete")
    confirmed = sum(finding["classification"] == CONFIRMED for finding in state.findings)
    exit_code = int(confirmed > 0) if status == "completed" else 3
    auth = settings.server.auth
    limitations = [
        "A run with zero findings does not certify server correctness.",
        "The model summary and the model's verdicts and observations are the model's own reading "
        "and are not checked. Only the findings are confirmed by MCP Probe, and only they affect "
        "the exit code.",
        "Evidence is bounded and sanitized; truncated results are marked.",
    ]
    if status != "completed":
        limitations.append(f"The investigation stopped early ({stop_reason}); coverage is partial.")
    if stop_reason == "MODEL_OUTPUT_INVALID":
        limitations.append("The model twice gave a plan that could not be used, so no tool was called. "
                           "The rejected replies section shows what was wrong with each.")
    if stop_reason == "MAX_CALLS":
        limitations.append("The plan had more calls than --max-calls allows; the remaining calls were not run.")
    if (stop_reason in {"RUN_TIMEOUT", "INTERRUPTED", "TRANSPORT_FAILURE"}
            or any(record["status"] == "outcome_unknown" for record in trace.evidence.values())):
        limitations.append("A call that was sent but has no recorded result has an unknown remote outcome.")
    summary = {"stop_reason": stop_reason, "counters": state.counters}
    run = {
        **summary, "schema_version": 1, "status": status, "objective": state.objective,
        "started_at": state.started_at, "elapsed_ms": round((time.monotonic() - state.started) * 1000),
        "config": {
            "server": {"url": settings.server.url, "auth": {
                "type": auth.type, "headers": sorted(getattr(auth, "headers", {})),
            }},
            "llm": {"provider": settings.llm.provider, "model": settings.llm.model},
            "allow_tool": settings.allow_tool,
            "limits": {name: getattr(settings, name) for name in (
                "max_calls", "max_steps", "timeout", "run_timeout", "discovery_timeout", "llm_timeout")},
        },
        "sdk_version": version("mcp"), "protocol_version": state.protocol_version,
        "plan": state.plan, "catalog": state.catalog,
    }
    report = {
        **summary, "schema_version": 1, "run_status": status, "exit_code": exit_code,
        "confirmed_failure_count": confirmed, "model_summary": state.summary, "findings": state.findings,
        "suspect_results": [record["id"] for record in trace.evidence.values()
                            if record.get("model_verdict") == "suspect"],
        "calls": [{"id": record["id"], "tool": record["tool"], "status": record["status"],
                   "model_verdict": record.get("model_verdict"),
                   "model_observation": record.get("model_observation")}
                  for record in trace.evidence.values()],
        "checks": list(trace.checks.values()), "refused_calls": trace.denials,
        "rejected_replies": trace.rejections,
        "limitations": limitations,
    }
    artifacts = {
        "report.md": _markdown(run, report, trace.evidence),
        "run.json": json.dumps(run, indent=2) + "\n",
        "report.json": json.dumps(report, indent=2) + "\n",
    }
    for content in artifacts.values():
        guard.scan(content.encode())
    _write_artifacts(report_dir, artifacts)
    return exit_code
