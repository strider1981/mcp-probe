"""Command line entry point for `mcp-probe`.

- `preflight`: combines the config file with the command line options and checks
  everything before any network call is made.
- `show_progress`: prints one cleaned-up progress line to stderr.
- `discover`: lists the tools on a server without calling any of them.
- `run`: gets a list of tool calls from a local model, runs them one by one and writes a report.
- `demo`: runs the bundled sample scenario, which needs no outside server.
- `report`: reads a saved run and prints its status.

Each command exits with a code as explained in the README.
"""
import asyncio
import json
import re
import time
from pathlib import Path

import typer
from pydantic import ValidationError

from .auth import endpoint, transport_headers
from .config import ENV_NAME, ConfigError, Configuration, read_config
from .demo import FixtureModelError, collect_route_observations, is_local_model_name, route_finding
from .report import ReportError, create_fixture_run, inspect_run, open_fixture_trace, write_fixture_run

app = typer.Typer(add_completion=False)


def preflight(config: Path | None, server: str | None, *, auth: str | None = None,
              token_env: str | None = None, header_env: list[str] | None = None,
              allow_tool: list[str] | None = None, objective: str | None = None,
              model: str | None = None, provider: str | None = None,
              **overrides) -> Configuration:
    """Build the final settings and check them before any network call.

    Starts from the config file (if given) and applies the command line options on top.
    If anything is wrong, prints a short message and exits with code 2.

    Args:
        config: Path of the YAML config file, if any.
        server: Server URL. It overrides the one in the config file.
        auth: Login type: `none`, `bearer` or `headers`. When given, it replaces the
            whole auth block of the config file.
        token_env: Environment variable holding the bearer token.
        header_env: Items of the form `Header-Name=ENV_VAR` for custom login headers.
        allow_tool: Tools the model is permitted to call.
        objective: What to investigate. It is given only by the `run` command, and then
            an allowlist and a local Ollama model become compulsory.
        model: Model name. It overrides the config file.
        provider: Model provider. It overrides the config file.
        **overrides: Other settings such as limits and timeouts. `None` values are ignored.

    Returns:
        The checked `Configuration`.

    Raises:
        typer.Exit: With code 2 when the settings are not valid.
    """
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
                require_env_name("--token-env", "ENV_VAR_NAME", token_env)
                block["token_env"] = token_env
            if header_env:
                headers = {}
                for item in header_env:
                    name, delimiter, env = item.partition("=")
                    if not delimiter or name.lower() in headers:
                        raise ConfigError("Invalid or duplicate credential header.")
                    require_env_name("--header-env", "HEADER=ENV_VAR_NAME", env)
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


def require_env_name(option: str, usage: str, name: str) -> None:
    """Reject a credential option whose value is not an environment variable name.

    People often paste the secret itself here. The message explains the mistake and
    never repeats the value, as it may be a real secret.

    Args:
        option: The option name, for the message (for example `--token-env`).
        usage: The expected form, for the message (for example `ENV_VAR_NAME`).
        name: The value to check.

    Raises:
        ConfigError: When the value is not a valid environment variable name.
    """
    if not re.fullmatch(ENV_NAME, name):
        raise ConfigError(
            f"{option} expects {usage}: give the name of an environment variable that holds "
            "the secret, not the secret itself. Example: export MCP_PROBE_KEY=<secret>, then "
            f"pass {usage.replace('ENV_VAR_NAME', 'MCP_PROBE_KEY')}.")


def show_progress(line: str) -> None:
    """Print one progress line to stderr.

    Control characters are replaced with spaces and the line is cut at 300 characters,
    so that text coming from the server or the model cannot disturb the terminal.

    Args:
        line: The text to print.
    """
    typer.echo("".join(char if char.isprintable() else " " for char in line)[:300], err=True)


@app.command()
def discover(server: str | None = None, config: Path | None = None,
             auth: str | None = None, token_env: str | None = None,
             header_env: list[str] | None = None, discovery_timeout: int | None = None):
    """Discover tools at a configured MCP endpoint.
    \f
    Connects to the server, reads the full tool list and prints it as JSON. No tool is
    called. Exits with code 2 if the settings, the connection or the discovery fails.

    Args:
        server: Server URL.
        config: Path of the YAML config file.
        auth: Login type: `none`, `bearer` or `headers`.
        token_env: Environment variable holding the bearer token.
        header_env: Items of the form `Header-Name=ENV_VAR`.
        discovery_timeout: Time limit for discovery, in seconds.
    """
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
    """Investigate explicitly authorized tools.
    \f
    Discovers the tools and asks a local Ollama model for the full list of calls to
    make. Runs those calls one by one, records each result and the model's observation
    on it, and carries on if a call fails. Progress goes to stderr and the report
    folder path is printed to stdout at the end.

    Exit codes: 0 completed with no confirmed failure, 1 completed with a confirmed
    failure, 2 failed before the model was involved, 3 stopped early or the report
    could not be written.

    Args:
        objective: What to investigate, in plain words.
        server: Server URL.
        config: Path of the YAML config file.
        allow_tool: Tools the model is permitted to call. Can be repeated.
        auth: Login type: `none`, `bearer` or `headers`.
        token_env: Environment variable holding the bearer token.
        header_env: Items of the form `Header-Name=ENV_VAR`.
        provider: Model provider. Only `ollama` is accepted for live runs.
        model: Ollama model name.
        max_calls: Maximum number of tool calls.
        max_steps: Maximum number of model requests.
        timeout: Time limit for one tool call, in seconds.
        run_timeout: Time limit for the whole run, in seconds.
        output: Report folder. An earlier run in it is overwritten; a folder with
            other content and no earlier run is refused.
        discovery_timeout: Time limit for discovery, in seconds.
        llm_timeout: Time limit for one model request, in seconds.
    """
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
    """Run a bundled local scenario.
    \f
    Runs the sample `route-units` server inside this process, records each result as
    it comes, and writes the report into a new folder whose path is printed.

    Exit codes: 0 no failure found, 1 the sample fault was confirmed, 2 wrong options,
    3 the run was incomplete or the report could not be written.

    Args:
        scenario: Scenario name. Only `route-units` is available.
        clean: Use the correct version of the sample server in place of the faulty one.
        provider: `scripted` (no model required) or `ollama`.
        model: Local Ollama model name. Required only with the `ollama` provider.
        output: Parent folder under which the run folder is created.
    """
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
                """Write one observation to the evidence file immediately."""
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
    """Inspect a saved run offline.
    \f
    Re-checks the saved files without any network call, prints the run status and the
    number of confirmed failures, and exits with the code saved in that run. Exits
    with code 3 if the files cannot be read or do not agree with each other.

    Args:
        run: Path of the saved `run.json`.
    """
    try:
        status, count, exit_code = inspect_run(run)
    except ReportError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(3) from None
    typer.echo(f"Run status: {status}\nConfirmed failures: {count}")
    raise typer.Exit(exit_code)


if __name__ == "__main__":
    app()
