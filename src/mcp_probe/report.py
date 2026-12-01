import json
import os
from importlib.metadata import version
from pathlib import Path
from uuid import uuid4


class ReportError(ValueError):
    pass


def create_fixture_run(output: Path) -> Path:
    report_dir = output.absolute() / f"route-units-{uuid4().hex}"
    try:
        for path in report_dir.parents:
            if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
                raise ReportError("Report output cannot traverse symlinks or junctions.")
        output.mkdir(mode=0o700, parents=True, exist_ok=True)
        report_dir.mkdir(mode=0o700)
    except OSError:
        raise ReportError("Cannot create fixture report directory.") from None
    return report_dir


def open_fixture_trace(report_dir: Path):
    try:
        descriptor = os.open(report_dir / "evidence.jsonl", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        return os.fdopen(descriptor, "w", encoding="utf-8", newline="\n")
    except OSError:
        raise ReportError("Cannot open fixture evidence trace.") from None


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

    def write(name: str, content: str) -> None:
        temporary = report_dir / f".{name}.tmp"
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
        temporary.replace(report_dir / name)

    try:
        write("report.md", "\n".join(markdown) + "\n")
        write("run.json", json.dumps(run, indent=2) + "\n")
        write("report.json", json.dumps(report, indent=2) + "\n")
    except OSError:
        raise ReportError("Cannot write fixture report.") from None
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
