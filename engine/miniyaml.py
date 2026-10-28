"""A deliberately tiny YAML subset parser (stdlib only).

Rationale: configuration -- rules, zones, camera envelopes -- must be data that a safety
manager and a reviewer can read and diff, not Python. Pulling in PyYAML is fine in principle,
but this reference implementation has no third-party dependencies so that it can be dropped
onto an edge node or a reviewer's laptop and run immediately.

Supported: nested mappings, block sequences, inline lists, comments, and scalar
strings/ints/floats/bools/null. Not supported: anchors, multi-line strings, flow mappings,
multiple documents. If the configuration needs more than this, it should probably be JSON --
and the loader accepts JSON too, since JSON is a subset of what this returns.
"""

from __future__ import annotations

import json
import re
from typing import Any


class MiniYamlError(ValueError):
    pass


_INT_RE = re.compile(r"^-?\d+$")
_FLOAT_RE = re.compile(r"^-?\d+\.\d+$")


def _scalar(token: str) -> Any:
    token = token.strip()
    if not token:
        return None
    if token.startswith("[") and token.endswith("]"):
        inner = token[1:-1].strip()
        if not inner:
            return []
        return [_scalar(part) for part in inner.split(",")]
    if (token.startswith('"') and token.endswith('"')) or (token.startswith("'") and token.endswith("'")):
        return token[1:-1]
    low = token.lower()
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    if low in ("null", "~", "none"):
        return None
    if _INT_RE.match(token):
        return int(token)
    if _FLOAT_RE.match(token):
        return float(token)
    return token


def _strip_comment(line: str) -> str:
    out = []
    in_single = in_double = False
    for ch in line:
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            break
        out.append(ch)
    return "".join(out).rstrip()


def _tokenize(text: str) -> list[tuple[int, str]]:
    rows: list[tuple[int, str]] = []
    for raw in text.splitlines():
        line = _strip_comment(raw.replace("\t", "    "))
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        rows.append((indent, line.strip()))
    return rows


def _parse_block(rows: list[tuple[int, str]], pos: int, indent: int) -> tuple[Any, int]:
    if pos >= len(rows):
        return None, pos
    if rows[pos][1].startswith("- "):
        return _parse_seq(rows, pos, indent)
    return _parse_map(rows, pos, indent)


def _parse_seq(rows: list[tuple[int, str]], pos: int, indent: int) -> tuple[list[Any], int]:
    items: list[Any] = []
    while pos < len(rows):
        row_indent, content = rows[pos]
        if row_indent < indent or not content.startswith("- "):
            break
        if row_indent > indent:
            raise MiniYamlError(f"unexpected indent at: {content!r}")
        body = content[2:].strip()
        pos += 1
        if not body:
            value, pos = _parse_block(rows, pos, indent + 2)
            items.append(value)
            continue
        if ":" in body and not body.startswith(("[", "'", '"')):
            key, _, rest = body.partition(":")
            entry: dict[str, Any] = {}
            rest = rest.strip()
            if rest:
                entry[key.strip()] = _scalar(rest)
            else:
                if pos < len(rows) and rows[pos][0] > indent:
                    value, pos = _parse_block(rows, pos, rows[pos][0])
                    entry[key.strip()] = value
                else:
                    entry[key.strip()] = None
            # consume further keys belonging to the same item
            while pos < len(rows) and rows[pos][0] > indent and not rows[pos][1].startswith("- "):
                sub_indent, sub = rows[pos]
                sub_key, _, sub_rest = sub.partition(":")
                sub_rest = sub_rest.strip()
                pos += 1
                if sub_rest:
                    entry[sub_key.strip()] = _scalar(sub_rest)
                else:
                    if pos < len(rows) and rows[pos][0] > sub_indent:
                        value, pos = _parse_block(rows, pos, rows[pos][0])
                        entry[sub_key.strip()] = value
                    else:
                        entry[sub_key.strip()] = None
            items.append(entry)
        else:
            items.append(_scalar(body))
    return items, pos


def _parse_map(rows: list[tuple[int, str]], pos: int, indent: int) -> tuple[dict[str, Any], int]:
    mapping: dict[str, Any] = {}
    while pos < len(rows):
        row_indent, content = rows[pos]
        if row_indent != indent:
            break
        if content.startswith("- "):
            break
        key, sep, rest = content.partition(":")
        if not sep:
            raise MiniYamlError(f"expected 'key: value' at: {content!r}")
        key = key.strip()
        rest = rest.strip()
        pos += 1
        if rest:
            mapping[key] = _scalar(rest)
            continue
        if pos < len(rows) and rows[pos][0] > indent:
            value, pos = _parse_block(rows, pos, rows[pos][0])
            mapping[key] = value
        else:
            mapping[key] = None
    return mapping, pos


def load(text: str) -> Any:
    rows = _tokenize(text)
    if not rows:
        return {}
    value, pos = _parse_block(rows, 0, rows[0][0])
    if pos != len(rows):
        raise MiniYamlError(f"trailing content at: {rows[pos][1]!r}")
    return value


def load_file(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        text = handle.read()
    if path.endswith(".json"):
        return json.loads(text)
    return load(text)
