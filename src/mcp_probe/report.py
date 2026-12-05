"""Creates the run folder, writes the report files and re-checks saved runs.

- `plan_run_dir`, `create_run_dir`, `create_fixture_run`: choose and create a fresh
  folder for the run. `_reject_links` refuses paths that pass through symlinks.
- `open_trace`: opens `evidence.jsonl` for writing (`open_fixture_trace` is the same).
- `_write_artifacts`: writes each file to a temporary name first and then renames it.
- `write_fixture_run`: writes the report files for the demo.
- `write_run`: writes `run.json`, `report.json` and `report.md` for a live run and
  returns the exit code. `_markdown` builds the readable report and `_escape` makes
  untrusted text harmless.
- `resolve_finding`: decides the final classification of a finding. It stays confirmed
  only if a failed output-schema check supports it; otherwise it is downgraded.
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

from .checks import resolve_pointer
from .config import Configuration
from .models import CONFIRMED, Finding


class ReportError(ValueError):
    pass


def _reject_links(report_dir: Path) -> None:
    for path in (report_dir, *report_dir.parents):
        if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
            raise ReportError("Report output cannot traverse symlinks or junctions.")


def plan_run_dir(output: str | None) -> Path:
    """Choose a fresh run directory without creating it: `--output`, or a unique one in reports/."""
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    report_dir = (Path(output) if output else Path("reports") / f"run-{stamp}-{uuid4().hex[:8]}").absolute()
    _reject_links(report_dir)
    if report_dir.exists():
        raise ReportError("Report output already exists; choose a new directory.")
    return report_dir


def create_run_dir(report_dir: Path) -> None:
    try:
        _reject_links(report_dir)
        report_dir.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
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


def resolve_finding(finding_id: str, proposal: Finding, evidence: dict[str, dict],
                    checks: dict[str, dict], catalog: dict[str, dict]) -> dict[str, Any]:
    """Turn a model proposal into a finding whose classification the controller assigns.

    Only a failed deterministic output-schema check on cited evidence confirms a failure.
    A basis that does not resolve against the catalog snapshot is omitted.
    """
    evidence_ids = list(dict.fromkeys(proposal.evidence_ids))
    cited = [evidence[evidence_id] for evidence_id in evidence_ids]
    basis = proposal.expected_basis
    confirmed = False
    if basis is not None:
        tool = catalog.get(basis.source_id, {})
        field = {"input_schema": "inputSchema", "output_schema": "outputSchema",
                 "tool_description": "description", "observed_comparison": "name"}.get(basis.source_type)
        pointer = basis.pointer if field in {"inputSchema", "outputSchema"} else ""
        cited_checks = [checks[check_id] for check_id in basis.check_ids]
        if (field in tool and resolve_pointer(tool[field], pointer) and all(
                check["tool"] == basis.source_id and check["evidence_id"] in evidence_ids
                for check in cited_checks)):
            confirmed = (basis.source_type == "output_schema" and bool(cited_checks)
                         and all(check["passed"] is False for check in cited_checks))
        else:
            basis = None
    classification = proposal.classification
    downgrade_reason = None
    if classification == CONFIRMED and not confirmed:
        classification = "SUSPECTED_ANOMALY" if cited else "INCONCLUSIVE"
        downgrade_reason = "NO_FAILING_DETERMINISTIC_CHECK"
    replayable = bool(cited) and not any(item["arguments_truncated"] for item in cited)
    return {
        "id": finding_id,
        "classification": classification,
        "proposed_classification": proposal.classification,
        "downgrade_reason": downgrade_reason,
        "severity": proposal.severity,
        "title": proposal.title,
        "expected": proposal.expected,
        "expected_basis": basis.model_dump() if basis else None,
        "observed": proposal.observed,
        "evidence_ids": evidence_ids,
        "hypothesis": proposal.hypothesis,
        "verification_limited": not confirmed and any(item["truncated"] for item in cited),
        "reproduction": {
            "status": "REPLAYABLE" if replayable else "INCOMPLETE",
            "evidence_ids": evidence_ids,
            "instructions": ("Replay the recorded calls in evidence.jsonl with authorized credentials."
                             if replayable else
                             "The recorded evidence or arguments are incomplete; an exact replay is not possible."),
        },
        "recommendation": proposal.recommendation,
    }


def _escape(value: Any) -> str:
    """Render untrusted text as inert single-line Markdown."""
    text = re.sub(r"[\x00-\x1f\x7f-\x9f]+", " ", str(value))
    return re.sub(r"([\\`*_{}\[\]()#+\-!|~:])", r"\\\1", html.escape(text, quote=False))


def _markdown(run: dict[str, Any], report: dict[str, Any], evidence: dict[str, dict]) -> str:
    lines = [
        "# MCP Probe report", "",
        f"- Objective: {_escape(run['objective'])}",
        f"- Server: {_escape(run['config']['server']['url'])}",
        f"- Model: {_escape(run['config']['llm']['model'])} ({_escape(run['config']['llm']['provider'])})",
        f"- Status: {report['run_status']} ({report['stop_reason']})",
        f"- Confirmed failures: {report['confirmed_failure_count']}",
        "- Counters: " + ", ".join(f"{name} {value}" for name, value in report["counters"].items()),
        "", "## Plan", "",
    ]
    plan = run["plan"]
    lines.extend([_escape(plan["strategy"]), ""] if plan else ["No plan was produced.", ""])
    lines.extend(f"{index}. {_escape(step)}" for index, step in enumerate(plan["steps"] if plan else [], 1))
    lines.extend(("", "## Findings", ""))
    for finding in report["findings"]:
        reproduction = finding["reproduction"]
        lines.extend((
            f"### {finding['id']} {_escape(finding['title'])}", "",
            f"- Classification: {finding['classification']}"
            + (f" (proposed {finding['proposed_classification']}, downgraded: {finding['downgrade_reason']})"
               if finding["downgrade_reason"] else ""),
            f"- Severity: {finding['severity']}",
            f"- Expected: {_escape(finding['expected'])}",
            f"- Observed: {_escape(finding['observed'])}",
            f"- Evidence: {', '.join(finding['evidence_ids']) or 'none'}",
            f"- Hypothesis: {_escape(finding['hypothesis'] or 'none')}",
            f"- Reproduction: {reproduction['status']}. {reproduction['instructions']}",
            f"- Verification limited: {'yes' if finding['verification_limited'] else 'no'}",
            f"- Recommendation: {_escape(finding['recommendation'] or 'none')}", "",
        ))
    if not report["findings"]:
        lines.extend(("No findings were recorded.", ""))
    lines.extend(("## Evidence", "", "| ID | Tool | Status | Duration (ms) | Truncated | Checks |",
                  "|---|---|---|---:|---|---|"))
    for record in evidence.values():
        outcomes = ", ".join(f"{check['id']} {check['detail']}" for check in record["checks"]) or "none"
        lines.append(f"| {record['id']} | {_escape(record['tool'])} | {record['status']} | "
                     f"{record['duration_ms']} | {'yes' if record['truncated'] else 'no'} | {outcomes} |")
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
        "Findings other than confirmed contract failures are advisory model interpretations.",
        "Evidence is bounded and sanitized; truncated results are marked.",
    ]
    if status != "completed":
        limitations.append(f"The investigation stopped early ({stop_reason}); coverage is partial.")
    if stop_reason in {"TOOL_TIMEOUT", "RUN_TIMEOUT", "INTERRUPTED", "TRANSPORT_FAILURE"}:
        limitations.append("A dispatched call without a recorded result has an unknown remote outcome.")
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
        "confirmed_failure_count": confirmed, "findings": state.findings,
        "checks": list(trace.checks.values()), "limitations": limitations,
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
