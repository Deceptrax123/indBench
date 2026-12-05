"""Read-only diagnostics for answers containing one identifiable JSON response."""

from dataclasses import dataclass
import re

from benchmark import parse_response

BLOCK = re.compile(r"```(?:json)?[ \t]*\r?\n(.*?)\r?\n[ \t]*```", re.IGNORECASE | re.DOTALL)


@dataclass(frozen=True)
class Decoded:
    format: str
    reply: dict


def read(raw):
    strict = parse_response(raw)
    if strict:
        return Decoded("json", strict)
    blocks = list(BLOCK.finditer(raw)) if isinstance(raw, str) else []
    if len(blocks) == 1:
        block = blocks[0]
        surrounding = (raw[:block.start()] + raw[block.end():]).strip()
        # Never choose between two candidate payloads.
        if not any(s in surrounding for s in ("```", "{", "}")):
            obj = parse_response(block.group(1))
            if obj:
                return Decoded("prose_and_block" if surrounding else "fenced", obj)
    if isinstance(raw, str) and "```" not in raw and "{" in raw:
        start = raw.index("{")
        if start and "}" not in raw[:start]:
            obj = parse_response(raw[start:])
            if obj:
                return Decoded("prose_then_json", obj)
    return Decoded("unresolved", {})
