"""Checks the server address and prepares the login headers.

- `endpoint`: cleans up a URL and rejects unsafe ones. Remote servers must use HTTPS;
  plain HTTP is allowed only for the local machine. It does no network call.
- `validate_header_names`: makes sure custom credential headers are valid, not reserved
  and not repeated.
- `transport_headers`: reads the secret values from the named environment variables and
  builds the headers to be sent to the server.
"""
import ipaddress
import os
import re
from collections.abc import Mapping
from urllib.parse import SplitResult, unquote, urlsplit, urlunsplit

from .config import BearerAuth, ConfigError, HeaderAuth, NoAuth


FIELD_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
AUTHORITY = re.compile(r"(?:\[[0-9a-fA-F:.]+\]|[A-Za-z0-9.-]+)(?::[0-9]+)?")
RESERVED = frozenset("""
host content-length transfer-encoding connection keep-alive te trailer upgrade
proxy-connection proxy-authorization proxy-authenticate expect accept accept-encoding
content-type user-agent last-event-id origin cookie set-cookie authorization
""".split())


def endpoint(value: str, *, local_only: bool = False) -> str:
    """Normalize an explicit endpoint without performing DNS or other I/O."""
    if any(ord(char) < 33 or ord(char) > 126 for char in value) or any(
        char in value for char in "\\?#"
    ):
        raise ConfigError("Invalid endpoint.")
    try:
        parsed = urlsplit(value)
        host = parsed.hostname
        port = parsed.port
    except ValueError:
        raise ConfigError("Invalid endpoint.") from None
    if (parsed.scheme not in {"http", "https"} or not host
            or not AUTHORITY.fullmatch(parsed.netloc) or port == 0
            or re.search(r"%(?![0-9a-fA-F]{2})", parsed.path)
            or any(unquote(part) in {".", ".."} for part in parsed.path.split("/"))):
        raise ConfigError("Invalid endpoint.")

    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if not all(HOST_LABEL.fullmatch(label) for label in host.split(".")) or all(
            re.fullmatch(r"(?:[0-9]+|0x[0-9a-f]+)", label) for label in host.split(".")
        ):
            raise ConfigError("Invalid endpoint host.") from None
        authority = host
        loopback = host == "localhost"
    else:
        authority = f"[{address.compressed}]" if address.version == 6 else str(address)
        loopback = address.is_loopback

    if local_only and not loopback:
        raise ConfigError("The model endpoint must be loopback.")
    if parsed.scheme == "http" and not loopback:
        raise ConfigError("Remote endpoints require HTTPS.")
    if port is not None and port != {"http": 80, "https": 443}[parsed.scheme]:
        authority += f":{port}"
    return urlunsplit(SplitResult(parsed.scheme, authority, parsed.path or "/", "", ""))


def validate_header_names(auth: HeaderAuth) -> None:
    seen = set()
    for name in auth.headers:
        folded = name.lower()
        if (not FIELD_NAME.fullmatch(name) or folded in RESERVED or folded.startswith("mcp-")
                or folded in seen):
            raise ConfigError("Invalid, reserved or duplicate credential header.")
        seen.add(folded)


def transport_headers(
    auth: NoAuth | BearerAuth | HeaderAuth,
    environment: Mapping[str, str] = os.environ,
) -> dict[str, str]:
    """Resolve only the explicit references when constructing the transport."""
    def resolve(name: str) -> str:
        value = environment.get(name, "")
        if not value.strip() or any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in value):
            raise ConfigError("Missing or invalid environment-backed credential.")
        return value

    if isinstance(auth, BearerAuth):
        return {"Authorization": f"Bearer {resolve(auth.token_env)}"}
    if isinstance(auth, HeaderAuth):
        validate_header_names(auth)
        return {name: resolve(ref.env) for name, ref in auth.headers.items()}
    return {}
