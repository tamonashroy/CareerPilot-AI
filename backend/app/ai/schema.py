"""JSON schema and token-size helpers shared by the providers."""

import json
from typing import Any

from app.ai.provider import Message

# Deliberately pessimistic (English is nearer 4), so the estimate errs towards fitting.
CHARS_PER_TOKEN = 3.3


# Labels cost tokens, and constrained output doesn't support these limits everywhere. Pydantic
# checks them on the reply anyway.
_DROPPED = {"title", "default", "minLength", "maxLength", "minItems"}


def strict_schema(node: Any, *, keep_limits: bool = False) -> Any:
    """Adapts a Pydantic JSON schema to constrained output: every property is required (optional
    ones are nullable already) and no others are allowed. `keep_limits` is for providers that
    can hold the model to patterns and list lengths as it writes."""
    if isinstance(node, list):
        return [strict_schema(item, keep_limits=keep_limits) for item in node]
    if not isinstance(node, dict):
        return node
    dropped = _DROPPED if keep_limits else _DROPPED | {"pattern", "maxItems"}
    result: dict[str, Any] = {}
    for key, value in node.items():
        if key in ("properties", "$defs"):
            # The keys here are names, not schema keywords: a property may be called "title".
            result[key] = {
                name: strict_schema(child, keep_limits=keep_limits) for name, child in value.items()
            }
        elif key not in dropped:
            result[key] = strict_schema(value, keep_limits=keep_limits)
    if "properties" in result:
        result["required"] = list(result["properties"])
        result["additionalProperties"] = False
    return result


def estimate_tokens(
    system: str, messages: list[Message], schema: dict[str, Any] | None = None
) -> int:
    chars = len(system) + sum(len(m.content) for m in messages)
    if schema is not None:
        chars += len(json.dumps(schema, separators=(",", ":")))
    return int(chars / CHARS_PER_TOKEN) + 100
