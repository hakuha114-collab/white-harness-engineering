"""Change Codex model settings without serializing unrelated TOML content."""

from __future__ import annotations

import codecs
import json
import re

# Match whole strings and comments before interpreting punctuation. A multiline
# string can end with up to two extra quote characters before its delimiter.
_TOKENS = re.compile(
    r'"""(?:\\[\s\S]|[^"\\]|"(?!""))*"{3,5}'
    r"|'''[\s\S]*?'{3,5}"
    r'|"(?:\\.|[^"\\])*"'
    r"|'[^']*'|#[^\n]*|[\[\]{}=\n]"
)


def _statements(text):
    """Yield statement start, assignment sign, content end and next line."""
    start = depth = 0
    equals = comment = None
    for match in _TOKENS.finditer(text + "\n"):
        char = match[0][0]
        if char in "[{":
            depth += 1
        elif char in "]}":
            depth -= 1
        elif not depth:
            if char == "=":
                equals = match.start()
            elif char == "#":
                comment = match.start()
            elif char == "\n":
                end = comment if comment is not None else match.start()
                if text[start:end].strip():
                    yield start, equals, end, match.end()
                start = match.end()
                equals = comment = None


def _path(key, loads):
    # Let tomllib decode dotted keys, escapes and quoted names containing dots.
    node = loads(key + " = 0")
    path = []
    while isinstance(node, dict):
        name, node = next(iter(node.items()))
        path.append(name)
    return tuple(path)


def _targets(config, role, managed_only=False):
    yield ("model",)
    if role:
        return
    yield ("review_model",)
    yield ("agents", "default_subagent_model")
    if managed_only:
        return
    for group in ("profiles", "agents"):
        for name, settings in config.get(group, {}).items():
            if not isinstance(settings, dict):
                continue
            for key in ("model", "review_model"):
                if key in settings:
                    yield group, name, key
            if group == "profiles" and "default_subagent_model" in settings.get("agents", {}):
                yield group, name, "agents", "default_subagent_model"


def _edit(text, model, changes, missing, loads):
    newline = "\r\n" if "\r\n" in text else "\n"
    quoted = json.dumps(model, ensure_ascii=False)
    edits = []
    section = ()
    agent_start = None
    dotted_agents = False
    for start, equals, end, following in _statements(text):
        if equals is None:
            header = text[start:end].strip()
            width = 2 if header.startswith("[[") else 1
            section = _path(header[width:-width], loads)
            if section == ("agents",):
                agent_start = following
            continue
        path = section + _path(text[start:equals], loads)
        if not section and path[0] == "agents":
            dotted_agents = True
        if path in changes:
            value = text[equals + 1:end]
            left = end - len(value.lstrip())
            right = equals + 1 + len(value.rstrip())
            replacement = quoted
            if text[left:left + 3] == '"""':
                replacement = '""' + quoted + '""'
            elif text[left] == "'" and "'" not in model and model.isprintable():
                delimiter = "'" * (3 if text.startswith("'" * 3, left) else 1)
                replacement = delimiter + model + delimiter
            edits.append((left, right, replacement))
            changes.remove(path)

    top = [f"{key} = {quoted}" for key in missing.get((), [])]
    if ("agents",) in missing:
        line = f"default_subagent_model = {quoted}"
        if agent_start is not None:
            if agent_start > len(text):
                edits.append((len(text), len(text), newline + line))
            else:
                edits.append((agent_start, agent_start, line + newline))
        elif dotted_agents:
            top.append("agents." + line)
        else:
            prefix = "" if not text or text.endswith("\n") else newline
            edits.append((len(text), len(text), prefix + "[agents]" + newline + line + newline))

    for left, right, replacement in sorted(edits, reverse=True):
        text = text[:left] + replacement + text[right:]
    if top:
        text = newline.join(top) + newline + text
    return text


def rewrite_models(data: bytes, model: str, *, role: bool = False, managed_only: bool = False,
                   effort: str | None = None) -> bytes:
    """Return a verified UTF-8 edit. Reject unsafe edits without exposing input."""
    try:
        import tomllib
    except ImportError:
        raise ValueError("Codex migration requires Python 3.11 or newer") from None

    try:
        bom = codecs.BOM_UTF8 if data.startswith(codecs.BOM_UTF8) else b""
        text = data[len(bom):].decode("utf-8")
        expected = tomllib.loads(text)
        if not isinstance(model, str) or not model.strip():
            raise ValueError
        missing = {}
        changes = set()
        for path in list(_targets(expected, role, managed_only)):
            parent = expected
            for key in path[:-1]:
                parent = parent.setdefault(key, {})
            key = path[-1]
            if key not in parent:
                missing.setdefault(path[:-1], []).append(key)
            elif not isinstance(parent[key], str):
                raise ValueError
            elif parent[key] != model:
                changes.add(path)
            parent[key] = model

        text = _edit(text, model, changes, missing, tomllib.loads)
        if changes or tomllib.loads(text) != expected:
            raise ValueError
        if effort is not None and not role:
            key = "model_reasoning_effort"
            if not isinstance(effort, str) or not effort:
                raise ValueError
            if key not in expected:
                newline = "\r\n" if "\r\n" in text else "\n"
                text = f"{key} = {json.dumps(effort)}{newline}" + text
            elif expected[key] != effort:
                if not isinstance(expected[key], str):
                    raise ValueError
                targets = {(key,)}
                text = _edit(text, effort, targets, {}, tomllib.loads)
                if targets:
                    raise ValueError
            expected[key] = effort
            if tomllib.loads(text) != expected:
                raise ValueError
        return bom + text.encode("utf-8")
    except (ValueError, TypeError, AttributeError, RecursionError, OverflowError):
        raise ValueError("Invalid or unsupported Codex TOML configuration") from None
