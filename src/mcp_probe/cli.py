"""Command line entry point for `mcp-probe`.

- `preflight`: combines the config file with the command line options and checks
  everything before any network call is made.
- `show_progress`: prints one cleaned-up progress line to stderr.
- `discover`: lists the tools on a server without calling any of them.
- `run`: investigates the allowed tools with the help of a local model and writes a report.
- `demo`: runs the bundled sample scenario, which needs no outside server.
- `report`: reads a saved run and prints its status.

Each command exits with a code as explained in the README.
"""
import asyncio
import json
import time
from pathlib import Path

import typer
from pydantic import ValidationError

from .auth import endpoint, transport_headers
from .config import ConfigError, Configuration, read_config
from .demo import FixtureModelError, collect_route_observations, is_local_model_name, route_finding
from .report import ReportError, create_fixture_run, inspect_run, open_fixture_trace, write_fixture_run

app = typer.Typer(add_completion=False)


def preflight(config: Path | None, server: str | None, *, auth: str | None = None,
              token_env: str | None = None, header_env: list[str] | None = None,
              allow_tool: list[str] | None = None, objective: str | None = None,
              model: str | None = None, provider: str | None = None,
              **overrides) -> Configuration:
    try:
        if config is None and server is None:
            raise ConfigError("Supply --config or --server.")
        data = read_config(config).model_dump() if config else {"server": {}, "llm": {}}
        target = endpoint(server if server is not None else data["server"]["url"])
        changed = config is not None and target != endpoint(data["server"]["url"])
        if changed and (auth is None or (objective is not None and not allow_tool)):
            raise ConfigError("Endpoint override requires fresh explicit authorization.")

        data["server"]["url"] = target
        if auth is not None or token_env is not None or header_env:
            if auth is None:
                raise ConfigError("Credential options require an explicit auth mode.")
            block = {"type": auth}
            if token_env is not None:
                block["token_env"] = token_env
            if header_env:
                headers = {}
                for item in header_env:
                    name, delimiter, env = item.partition("=")
                    if not delimiter or name.lower() in headers:
                        raise ConfigError("Invalid or duplicate credential header.")
                    headers[name.lower()] = {"env": env}
                block["headers"] = headers
            data["server"]["auth"] = block
        if allow_tool:
            data["allow_tool"] = allow_tool
        if model is not None:
            data["llm"]["model"] = model
        if provider is not None:
            data["llm"]["provider"] = provider
        data.update({name: value for name, value in overrides.items() if value is not None})
        settings = Configuration.model_validate(data)
        if settings.run_timeout <= 1:
            raise ConfigError("The run timeout must leave time for finalization.")
        if objective is not None:
            if not objective.strip() or not settings.allow_tool or any(
                not tool.strip() for tool in settings.allow_tool
            ):
                raise ConfigError("An objective and a tool allowlist are required.")
            if settings.llm.provider != "ollama" or not (settings.llm.model or "").strip():
                raise ConfigError("Live runs require an Ollama model.")
            settings.llm.base_url = endpoint(settings.llm.base_url, local_only=True)
        transport_headers(settings.server.auth)
        return settings
    except ValidationError:
        typer.echo("Cannot validate configuration.", err=True)
        raise typer.Exit(2) from None
    except ConfigError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2)


def show_progress(line: str) -> None:
    """Print one progress line with control characters removed."""
    typer.echo("".join(char if char.isprintable() else " " for char in line)[:300], err=True)


@app.command()
def discover(server: str | None = None, config: Path | None = None,
             auth: str | None = None, token_env: str | None = None,
             header_env: list[str] | None = None, discovery_timeout: int | None = None):
    """Discover tools at a configured MCP endpoint."""
    settings = preflight(config, server, auth=auth, token_env=token_env, header_env=header_env,
                         discovery_timeout=discovery_timeout)
    from .mcp_client import DiscoveryError, discover_tools, quiet_transport_logging

    quiet_transport_logging()
    try:
        result = asyncio.run(discover_tools(settings))
    except (ConfigError, DiscoveryError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from None
    typer.echo(result)


@app.command()
def run(objective: str = typer.Option(...), server: str | None = None,
        config: Path | None = None, allow_tool: list[str] | None = None,
        auth: str | None = None, token_env: str | None = None,
        header_env: list[str] | None = None, provider: str | None = None,
        model: str | None = None, max_calls: int | None = None, max_steps: int | None = None,
        timeout: int | None = None, run_timeout: int | None = None, output: str | None = None,
        discovery_timeout: int | None = None, llm_timeout: int | None = None):
    """Investigate explicitly authorized tools."""
    settings = preflight(config, server, allow_tool=allow_tool, objective=objective, auth=auth,
                         token_env=token_env, header_env=header_env, provider=provider, model=model,
                         max_calls=max_calls, max_steps=max_steps, timeout=timeout,
                         run_timeout=run_timeout, output=output,
                         discovery_timeout=discovery_timeout, llm_timeout=llm_timeout)
    from .agent import PreInvestigationError, execute
    from .mcp_client import quiet_transport_logging

    quiet_transport_logging()
    try:
        exit_code, directory = execute(settings, objective, progress=show_progress)
    except (ConfigError, PreInvestigationError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from None
    except ReportError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(3) from None
    typer.echo(str(directory))
    raise typer.Exit(exit_code)


@app.command()
def demo(scenario: str = typer.Option(...), clean: bool = False,
         provider: str = "scripted", model: str | None = None, output: Path = Path("reports")):
    """Run a bundled local scenario."""
    if (scenario != "route-units" or provider not in {"scripted", "ollama"}
            or (provider == "ollama") != bool(model)
            or (model is not None and not is_local_model_name(model))):
        typer.echo("Use route-units with the scripted provider or supply an Ollama model.", err=True)
        raise typer.Exit(2)
    observations = []
    stop_reason = "COMPLETED"
    protocol_version = None
    started = time.monotonic()
    try:
        directory = create_fixture_run(output)
        with open_fixture_trace(directory) as trace:
            def record(observation: dict) -> None:
                trace.write(json.dumps(observation, allow_nan=False) + "\n")
                trace.flush()

            try:
                protocol_version = asyncio.run(collect_route_observations(clean, model, observations, record))
            except KeyboardInterrupt:
                stop_reason = "INTERRUPTED"
            except Exception as exc:
                while isinstance(exc, BaseExceptionGroup) and len(exc.exceptions) == 1:
                    exc = exc.exceptions[0]
                stop_reason = str(exc) if isinstance(exc, FixtureModelError) else "FIXTURE_RUN_FAILED"
        if stop_reason != "COMPLETED":
            typer.echo(stop_reason, err=True)
        exit_code = write_fixture_run(directory, observations, route_finding(observations),
                                      model=model, stop_reason=stop_reason,
                                      protocol_version=protocol_version, clean=clean,
                                      elapsed_ms=round((time.monotonic() - started) * 1000))
    except ReportError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(3) from None
    typer.echo(str(directory))
    raise typer.Exit(exit_code)


@app.command()
def report(run: Path = typer.Option(...)):
    """Inspect a saved run offline."""
    try:
        status, count, exit_code = inspect_run(run)
    except ReportError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(3) from None
    typer.echo(f"Run status: {status}\nConfirmed failures: {count}")
    raise typer.Exit(exit_code)


if __name__ == "__main__":
    app()
