"""Text format of TDDP request and response bodies.

A read (code 2) sends block ids joined by ``#`` (``32|2,0,0#33|2,1,0``) and the
device answers with sections::

    00000                 <- optional status line (assumed: 0 = success)
    id 33|2,1,0           <- section header
    bEnable 1             <- "<field> <value>" lines
    cSsid MyWifi
    ...

A write (code 1) sends one section back, CRLF-terminated, as the web interface
does. Field order and untouched lines are kept verbatim.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
import re
from urllib.parse import unquote

from .errors import UnexpectedResponse
from .redact import is_secret_field

BLOCK_ID_RE = re.compile(r"^\d+\|\d+,\d+,\d+$")
_STATUS_RE = re.compile(r"^\d+$")


def validate_block_id(block_id: str) -> str:
    """Return ``block_id`` if it looks like ``33|2,1,0``, else raise ValueError."""
    if not BLOCK_ID_RE.match(block_id):
        raise ValueError(f"invalid block id: {block_id!r}")
    return block_id


def read_body(block_ids: list[str] | tuple[str, ...]) -> str:
    """Body of a code 2 request reading several blocks at once."""
    return "#".join(validate_block_id(b) for b in block_ids)


def _split_line(line: str) -> tuple[str, str]:
    key, _, value = line.partition(" ")
    return key, value.strip()


_INDEXED_RE = re.compile(r"^(\d+)(?: (.*))?$")


@dataclass(slots=True)
class Block:
    """One ``id ...`` section, keeping raw lines so it can be written back."""

    header: str | None
    lines: list[str] = field(default_factory=list)

    @property
    def block_id(self) -> str | None:
        """Block id from the header (``id 33|2,1,0`` -> ``33|2,1,0``)."""
        if self.header is None:
            return None
        return self.header.partition(" ")[2].strip() or None

    def items(self) -> Iterator[tuple[str, str]]:
        """Yield (field, value) pairs in order, duplicates included."""
        for line in self.lines:
            if line.strip():
                yield _split_line(line)

    def fields(self, *, include_secrets: bool = False) -> dict[str, str]:
        """Fields as a dict (first occurrence wins). Secrets are dropped by default.

        Values are URL-decoded, as the web interface shows them
        (``1.0.10%20Build`` -> ``1.0.10 Build``). Writes use the raw lines.
        """
        out: dict[str, str] = {}
        for key, value in self.items():
            if key in out or (not include_secrets and is_secret_field(key)):
                continue
            out[key] = unquote(value)
        return out

    def count(self, name: str) -> int:
        """Number of lines carrying field ``name``."""
        return sum(1 for key, _ in self.items() if key == name)

    def with_changes(self, changes: Mapping[str, str]) -> Block:
        """Copy of the block with some field values replaced.

        Every changed field must appear exactly once: the client never adds a
        field and never guesses which of several lines to change.
        """
        for name, value in changes.items():
            if self.count(name) != 1:
                raise UnexpectedResponse(
                    f"field {name!r} appears {self.count(name)} times in block {self.block_id}"
                )
            if "\r" in value or "\n" in value or "#" in value:
                raise ValueError(f"invalid value for field {name!r}")
        new_lines = []
        for line in self.lines:
            key, _ = _split_line(line)
            if line.strip() and key in changes:
                new_lines.append(f"{key} {changes[key]}")
            else:
                new_lines.append(line)
        return Block(self.header, new_lines)

    def records(self, *, include_secrets: bool = False) -> list[dict[str, str]]:
        """Split a list-like section into records.

        Two layouts are understood:

        * indexed, as the TL-WPA web interface lists are sent: every line is
          ``<field> <index> <value>`` (``mac 0 AA-BB-...``, ``mac 1 ...``);
        * plain: a new record starts when a field repeats.
        """
        items = list(self.items())
        indexed = [_INDEXED_RE.match(value) for _, value in items]
        if items and all(indexed):
            by_index: dict[int, dict[str, str]] = {}
            for (key, _), m in zip(items, indexed, strict=True):
                assert m is not None
                by_index.setdefault(int(m.group(1)), {}).setdefault(key, unquote(m.group(2) or ""))
            records = [by_index[i] for i in sorted(by_index)]
        else:
            records = []
            current: dict[str, str] = {}
            for key, value in items:
                if key in current:
                    records.append(current)
                    current = {}
                current[key] = unquote(value)
            if current:
                records.append(current)
        if include_secrets:
            return records
        return [{k: v for k, v in r.items() if not is_secret_field(k)} for r in records]

    def serialize(self) -> str:
        """Body of a code 1 write: CRLF line endings, trailing CRLF."""
        if self.header is None:
            raise ValueError("cannot write a section without header")
        lines = [self.header, *(line for line in self.lines if line.strip())]
        return "\r\n".join(lines) + "\r\n"


@dataclass(slots=True)
class TddpResponse:
    """Parsed body of a TDDP answer."""

    status: str | None
    sections: list[Block]

    @property
    def ok(self) -> bool:
        """True unless the status line is present and not zero."""
        return self.status is None or int(self.status) == 0

    def block(self, block_id: str) -> Block | None:
        """Section whose header is ``id <block_id>``, if any."""
        for section in self.sections:
            if section.block_id == block_id:
                return section
        return None

    def records(self) -> list[dict[str, str]]:
        """Records of all sections (secrets dropped). One section = one or more records."""
        out: list[dict[str, str]] = []
        for section in self.sections:
            out.extend(section.records())
        return out


def parse_response(body: str) -> TddpResponse:
    """Parse a TDDP answer body into a status and sections."""
    lines = body.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    status: str | None = None
    sections: list[Block] = []
    current: Block | None = None
    for raw in lines:
        line = raw.rstrip()
        if not line:
            continue
        if status is None and current is None and not sections and _STATUS_RE.match(line):
            status = line
            continue
        if line.startswith("id ") or line == "id":
            current = Block(line)
            sections.append(current)
            continue
        if current is None:
            current = Block(None)
            sections.append(current)
        current.lines.append(line)
    return TddpResponse(status, sections)
