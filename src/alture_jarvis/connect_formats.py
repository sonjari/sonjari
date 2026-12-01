"""Edit one stdio registration without serializing its neighbors."""

import json
import re
import tomllib

from . import mcp_connect as mc


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate_key")
        result[key] = value
    return result


def _invalid(value):
    raise ValueError("invalid_json")


_DECODER = json.JSONDecoder(object_pairs_hook=_unique, parse_constant=_invalid)
# Mask trivia at its original offsets. Strings are consumed whole, including escaped quotes.
_JSON_TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|//[^\r\n]*|/\*[\s\S]*?\*/')
_TRAILING = re.compile(r'"(?:\\.|[^"\\])*"|,(?=\s*[}\]])')


class JsonConfig:
    key = "mcpServers"
    allow_comments = False
    allow_trailing = False

    def __init__(self, text):
        self.text = text
        stripped = text.removeprefix("\ufeff")
        self.empty = not stripped.strip()
        self.source = (" " if text.startswith("\ufeff") else "") + stripped
        if self.allow_comments:
            self.source = _JSON_TOKEN.sub(
                lambda m: re.sub(r"[^\r\n]", " ", m[0]) if m[0].startswith("/") else m[0], self.source)
        if self.allow_trailing:
            def trailing(match):
                if match[0] != ",":
                    return match[0]
                pos = match.start() - 1
                while pos >= 0 and self.source[pos].isspace():
                    pos -= 1
                return " " if pos >= 0 and self.source[pos] not in "{[:," else ","
            self.source = _TRAILING.sub(trailing, self.source)
        self.data = {} if self.empty else _DECODER.decode(self.source)
        if not isinstance(self.data, dict) or not isinstance(self.data.get(self.key, {}), dict):
            raise ValueError("invalid_server_map")
        self.servers = self.data.get(self.key, {})

    def comments(self):
        return [m[0] for m in _JSON_TOKEN.finditer(self.text) if m[0].startswith("/")]

    def insertion_offset(self):
        if self.empty:
            return len(self.text)
        root = self._skip(0)
        start = self._member(root, self.key)[1] if self.key in self.data else root
        return start + 1

    def _skip(self, pos):
        while pos < len(self.source) and self.source[pos] in " \t\r\n":
            pos += 1
        return pos

    def _member(self, start, wanted):
        pos = self._skip(start + 1)
        prev_comma = None
        while self.source[pos] != "}":
            key, end = _DECODER.raw_decode(self.source, pos)
            value_start = self._skip(self._skip(end) + 1)
            _, value_end = _DECODER.raw_decode(self.source, value_start)
            comma = self._skip(value_end)
            if key == wanted:
                return pos, value_start, value_end, prev_comma
            if self.source[comma] != ",":
                break
            prev_comma, pos = comma, self._skip(comma + 1)
        raise ValueError("missing_member")

    def _trim_member(self, start, wanted):
        pos, _, end, prev = self._member(start, wanted)
        # Remove a single delimiter, preserving neighboring comments and whitespace.
        comma = self._skip(end)
        if self.source[comma] == ",":
            return self.text[:pos] + self.text[end:comma] + self.text[comma + 1:]
        # A trailing comma was masked. Locate it outside comments in the original trivia.
        trivia = self.text[end:comma]
        masked = _JSON_TOKEN.sub(lambda m: " " * len(m[0]), trivia)
        if "," in masked:
            i = end + masked.index(",")
            return self.text[:pos] + self.text[end:i] + self.text[i + 1:]
        if prev is not None:
            return self.text[:prev] + self.text[prev + 1:pos] + self.text[end:]
        return self.text[:pos] + self.text[end:]

    def edit(self, entry, add, key, record):
        present = key in self.servers
        if present == add:
            return self.text
        if self.empty:
            return self.text + json.dumps({self.key: {key: entry}}, indent=2, ensure_ascii=False)
        root = self._skip(0)
        has_map = self.key in self.data
        start = self._member(root, self.key)[1] if has_map else root
        if add:
            name, value = (key, entry) if has_map else (self.key, {key: entry})
            nl = "\r\n" if "\r\n" in self.text else "\n"
            field = json.dumps(name) + ": " + json.dumps(value, indent=2, ensure_ascii=False).replace("\n", nl)
            neighbors = self.servers if has_map else self.data
            if neighbors:
                field += ","
            return self.text[:start + 1] + field + self.text[start + 1:]
        if record.get("created_map") and len(self.servers) == 1:
            # A user may have added a comment inside the once-empty managed container.
            inner = self._trim_member(start, key)
            empty_map = type(self)(inner)
            _, a, b, _ = empty_map._member(empty_map._skip(0), self.key)
            if re.fullmatch(r"\{\s*\}", inner[a:b]):
                return self._trim_member(root, self.key)
        return self._trim_member(start, key)


class GeminiConfig(JsonConfig):
    allow_comments = True


class AntigravityConfig(GeminiConfig):
    allow_trailing = True


class TomlConfig:
    key = "mcp_servers"

    def __init__(self, text):
        self.text = text
        self.body = text.removeprefix("\ufeff")
        self.data = tomllib.loads(self.body)
        self.servers = self.data.get(self.key, {})
        if not isinstance(self.servers, dict):
            raise ValueError("invalid_server_map")

    def comments(self):
        # Fail closed even for a hash inside a quoted value if an edit could
        # consume a comment. Ordinary installations use the exact generated block.
        return [line[line.index("#"):] for line in self.text.splitlines() if "#" in line]

    def insertion_offset(self):
        return len(self.text)

    def edit(self, entry, add, key, record):
        if (key in self.servers) == add:
            return self.text
        nl = "\r\n" if "\r\n" in self.text else "\n"
        if add:
            prefix = nl if self.body and not self.body.endswith("\n") else ""
            return self.text + prefix + mc.codex_block(entry).replace("\n", nl)
        # The parser verifies semantic identity below. Never strip a lookalike inside a TOML string.
        block = mc.codex_block(self.servers[key]).replace("\n", nl) if key == mc.SERVER_NAME else None
        if block and self.text.count(block) == 1:
            cut = self.text.replace(block, "", 1)
            if record.get("added_newline") and self.text.endswith(block) and cut.endswith(nl):
                cut = cut[:-len(nl)]
            if TomlConfig(cut).servers == {k: v for k, v in self.servers.items() if k != key}:
                return cut
        import tomlkit
        parsed = tomlkit.parse(self.body)
        del parsed[self.key][key]
        result = ("\ufeff" if self.text.startswith("\ufeff") else "") + parsed.as_string()
        if self.comments() != TomlConfig(result).comments():
            raise ValueError("edit_would_remove_comments")
        return result


def edit(config, entry, *, add, key, record):
    result = config.edit(entry, add, key, record)
    expected = dict(config.servers)
    if add:
        expected[key] = entry
    else:
        expected.pop(key, None)
    after = type(config)(result)
    def neighbors(data):
        return {k: v for k, v in data.items() if k != config.key}

    if (after.servers != expected or neighbors(after.data) != neighbors(config.data)
            or (not add and isinstance(config, JsonConfig) and config.comments() != after.comments())):
        raise ValueError("edit_unsupported")
    return result
