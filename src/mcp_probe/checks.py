"""Deterministic helpers: strict JSON parsing, canonical actions and bounded schema checks.

These helpers give the same answer every time for the same input.

- `parse_strict`: reads JSON and rejects duplicate keys, NaN/Infinity and very big numbers
  (`_number`, `_unique` and `_constant` are its small helpers).
- `canonical`: converts a value into one fixed text form, so that two equal values can be
  compared even if the key order or number format is different.
- `validate`: checks data against a JSON Schema and returns `valid`, `invalid` or
  `unsupported`. `_bounded_local` first confirms the schema is small enough and refers
  only to itself.
- `resolve_pointer`: tells whether a JSON Pointer points to something that really exists
  in the document.
"""
import json
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from jsonschema import Draft7Validator, Draft201909Validator, Draft202012Validator
from referencing import Registry

MAX_DIGITS = 17
MAX_EXPONENT = 308
MAX_SCHEMA_NODES = 5000
MAX_SCHEMA_DEPTH = 64
DIALECTS = {
    "https://json-schema.org/draft/2020-12/schema": Draft202012Validator,
    "https://json-schema.org/draft/2019-09/schema": Draft201909Validator,
    "http://json-schema.org/draft-07/schema": Draft7Validator,
}
Verdict = Literal["valid", "invalid", "unsupported"]


class StrictJsonError(ValueError):
    pass


def _number(text: str) -> int | float:
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise StrictJsonError("number") from None
    if len(value.as_tuple().digits) > MAX_DIGITS or abs(value.adjusted()) > MAX_EXPONENT:
        raise StrictJsonError("number")
    return int(text) if text.lstrip("-").isdigit() else float(text)


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise StrictJsonError("duplicate-key")
        result[key] = value
    return result


def _constant(_: str) -> None:
    raise StrictJsonError("nonfinite")


def parse_strict(text: str | bytes) -> Any:
    """Parse JSON, rejecting duplicate keys, nonfinite values and oversized numbers."""
    try:
        return json.loads(text, object_pairs_hook=_unique, parse_constant=_constant,
                          parse_float=_number, parse_int=_number)
    except StrictJsonError:
        raise
    except (ValueError, RecursionError):
        raise StrictJsonError("syntax") from None


def canonical(value: Any) -> str:
    """Canonical text for equality: sorted keys, ordered arrays, decimal numeric equality."""
    def convert(item: Any) -> Any:
        if isinstance(item, bool) or item is None or isinstance(item, str):
            return item
        if isinstance(item, int | float):
            number = Decimal(str(item))
            if not number.is_finite():
                raise StrictJsonError("nonfinite")
            return {"$number": "0" if number == 0 else format(number.normalize(), "f")}
        if isinstance(item, list):
            return [convert(entry) for entry in item]
        if isinstance(item, dict):
            return {key: convert(entry) for key, entry in item.items()}
        raise StrictJsonError("type")

    return json.dumps(convert(value), sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _bounded_local(schema: Any) -> bool:
    """Accept only schemas of bounded size whose references stay inside the document."""
    nodes = 0
    stack = [(schema, 0)]
    while stack:
        node, depth = stack.pop()
        nodes += 1
        if nodes > MAX_SCHEMA_NODES or depth > MAX_SCHEMA_DEPTH:
            return False
        if isinstance(node, dict):
            for key in ("$ref", "$dynamicRef", "$recursiveRef"):
                if key in node and not (isinstance(node[key], str) and node[key].startswith("#")):
                    return False
            stack.extend((entry, depth + 1) for entry in node.values())
        elif isinstance(node, list):
            stack.extend((entry, depth + 1) for entry in node)
    return True


def validate(instance: Any, schema: Any) -> Verdict:
    """Validate against a supported local schema; anything unverifiable is `unsupported`."""
    if not isinstance(schema, dict) or not _bounded_local(schema):
        return "unsupported"
    dialect = schema.get("$schema", "https://json-schema.org/draft/2020-12/schema")
    validator_class = DIALECTS.get(dialect.rstrip("#") if isinstance(dialect, str) else "")
    if validator_class is None:
        return "unsupported"
    try:
        validator_class.check_schema(schema)
        return "valid" if validator_class(schema, registry=Registry()).is_valid(instance) else "invalid"
    except Exception:  # noqa: BLE001 - any validator failure is inconclusive, never permission
        return "unsupported"


def resolve_pointer(document: Any, pointer: str) -> bool:
    """Report whether an RFC 6901 JSON Pointer resolves inside the document."""
    if pointer == "":
        return True
    if not pointer.startswith("/"):
        return False
    for token in pointer[1:].split("/"):
        token = token.replace("~1", "/").replace("~0", "~")
        if isinstance(document, dict) and token in document:
            document = document[token]
        elif isinstance(document, list) and token.isdigit() and int(token) < len(document):
            document = document[int(token)]
        else:
            return False
    return True
