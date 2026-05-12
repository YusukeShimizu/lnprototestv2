"""Normalize upstream BOLT format CSV into the codec schema."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

SCHEMA_VERSION: Final = 1
DEFAULT_BOLT: Final = "01-messaging"
DEFAULT_SOURCE_FILE: Final = "01-messaging.md"
SOURCE_REPO: Final = "https://github.com/lightning/bolts.git"
SOURCE_REVISION: Final = "a3772650d8ebc06acf457fcadf97968ebfc4dfff"

_INTEGER_WIRES: Final = frozenset({"u8", "u16", "u32", "u64", "s64"})
_FAILURE_CODE_FLAGS: Final = {
    "BADONION": 0x8000,
    "PERM": 0x4000,
    "NODE": 0x2000,
    "UPDATE": 0x1000,
}
_FIXED_BYTES_LENGTHS: Final = {
    "byte": 1,
    "chain_hash": 32,
    "channel_id": 32,
    "point": 33,
    "sha256": 32,
    "short_channel_id": 8,
    "signature": 64,
}


@dataclass(frozen=True)
class CsvField:
    """One normalized view of a CSV field row."""

    name: str
    type_name: str
    count: str


def main() -> None:
    """Normalize BOLT CSV read from a file or stdin."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--bolt", default=DEFAULT_BOLT)
    parser.add_argument("--source-repo", default=SOURCE_REPO)
    parser.add_argument("--source-revision", default=SOURCE_REVISION)
    parser.add_argument("--source-file", default=DEFAULT_SOURCE_FILE)
    parser.add_argument("--include-message", action="append", default=[])
    args = parser.parse_args()

    csv_text = (
        args.input.read_text(encoding="utf-8")
        if args.input is not None
        else sys.stdin.read()
    )
    schema = normalize_csv(
        csv_text,
        bolt=args.bolt,
        source_repo=args.source_repo,
        source_revision=args.source_revision,
        source_file=args.source_file,
        include_messages=tuple(args.include_message),
    )
    output = json.dumps(schema, indent=2) + "\n"
    if args.output is None:
        sys.stdout.write(output)
        return
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(output, encoding="utf-8")


def normalize_csv(  # noqa: C901, PLR0912, PLR0913
    csv_text: str,
    *,
    bolt: str,
    source_repo: str,
    source_revision: str,
    source_file: str,
    include_messages: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Normalize extractor CSV into the repo-pinned codec schema."""
    message_order: list[str] = []
    message_types: dict[str, int] = {}
    message_fields: dict[str, list[CsvField]] = defaultdict(list)
    tlv_order: list[str] = []
    tlv_type_order: dict[str, list[str]] = defaultdict(list)
    tlv_types: dict[tuple[str, str], int] = {}
    tlv_fields: dict[tuple[str, str], list[CsvField]] = defaultdict(list)

    for row in csv.reader(csv_text.splitlines()):
        if not row:
            continue
        kind = row[0]
        if kind == "msgtype":
            name = row[1]
            if _should_include_message(name, include_messages):
                message_order.append(name)
                message_types[name] = _int_value(row[2], label=f"{name} type")
        elif kind == "msgdata":
            name = row[1]
            if _should_include_message(name, include_messages):
                message_fields[name].append(_field_from_row(row, offset=2))
        elif kind == "tlvtype":
            stream_name = row[1]
            type_name = row[2]
            if stream_name not in tlv_order:
                tlv_order.append(stream_name)
            tlv_type_order[stream_name].append(type_name)
            tlv_types[(stream_name, type_name)] = _int_value(
                row[3],
                label=f"{stream_name}.{type_name} type",
            )
        elif kind == "tlvdata":
            stream_name = row[1]
            type_name = row[2]
            tlv_fields[(stream_name, type_name)].append(_field_from_row(row, offset=3))

    messages = []
    referenced_tlv_streams: set[str] = set()
    for name in message_order:
        fields = _normalize_fields(message_fields[name])
        implicit_tlv_stream = f"{name}_tlvs"
        if implicit_tlv_stream in tlv_order and not any(
            field["wire"] == "tlv_stream" for field in fields
        ):
            fields.append(_tlv_stream_field(stream_name=implicit_tlv_stream))
        for field in fields:
            if field["wire"] == "tlv_stream":
                referenced_tlv_streams.add(str(field["stream"]))
        messages.append(
            {
                "name": name,
                "type": message_types[name],
                "fields": fields,
            }
        )

    tlv_streams = [
        _normalize_tlv_stream(
            stream_name=stream_name,
            type_names=tlv_type_order[stream_name],
            tlv_types=tlv_types,
            tlv_fields=tlv_fields,
        )
        for stream_name in tlv_order
        if stream_name in referenced_tlv_streams
    ]

    return {
        "schema_version": SCHEMA_VERSION,
        "bolt": bolt,
        "source_repo": source_repo,
        "source_revision": source_revision,
        "source_file": source_file,
        "messages": messages,
        "tlv_streams": tlv_streams,
    }


def _should_include_message(name: str, include_messages: tuple[str, ...]) -> bool:
    return not include_messages or name in include_messages


def _field_from_row(row: list[str], *, offset: int) -> CsvField:
    count = row[offset + 2] if len(row) > offset + 2 else ""
    return CsvField(
        name=row[offset],
        type_name=row[offset + 1],
        count=count,
    )


def _normalize_fields(fields: list[CsvField]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    index = 0
    while index < len(fields):
        field = fields[index]
        next_field = fields[index + 1] if index + 1 < len(fields) else None
        if (
            field.type_name == "u16"
            and field.count == ""
            and next_field is not None
            and next_field.type_name == "byte"
            and next_field.count == field.name
        ):
            normalized.append(
                {
                    "name": next_field.name,
                    "wire": "bytevec",
                    "length": field.name,
                    "default": "",
                }
            )
            index += 2
            continue
        normalized.append(_normalize_field(field))
        index += 1
    return normalized


def _normalize_field(field: CsvField) -> dict[str, Any]:  # noqa: PLR0911
    if field.type_name in _INTEGER_WIRES and field.count == "":
        return {"name": field.name, "wire": field.type_name}
    if field.type_name == "bigsize" and field.count == "":
        return {"name": field.name, "wire": "bigsize"}
    if field.type_name == "byte" and field.count.isdecimal():
        return {"name": field.name, "wire": "bytes", "length": int(field.count)}
    if field.type_name == "byte" and field.count == "":
        return {"name": field.name, "wire": "bytes", "length": 1}
    if field.type_name in _FIXED_BYTES_LENGTHS and field.count == "":
        return {
            "name": field.name,
            "wire": "bytes",
            "source_type": field.type_name,
            "length": _FIXED_BYTES_LENGTHS[field.type_name],
        }
    if field.type_name in _FIXED_BYTES_LENGTHS and field.count != "":
        return {
            "name": field.name,
            "wire": "fixed_vector",
            "source_type": field.type_name,
            "count": field.count,
            "item_length": _FIXED_BYTES_LENGTHS[field.type_name],
        }
    if field.type_name.endswith("_tlvs") and field.count == "":
        return _tlv_stream_field(stream_name=field.type_name, name=field.name)
    return {
        "name": field.name,
        "wire": "opaque_bytes",
        "source_type": field.type_name,
        "count": field.count,
        "consume": "remaining",
    }


def _tlv_stream_field(*, stream_name: str, name: str = "tlvs") -> dict[str, Any]:
    return {
        "name": name,
        "wire": "tlv_stream",
        "stream": stream_name,
        "optional": True,
        "default": "",
    }


def _normalize_tlv_stream(
    *,
    stream_name: str,
    type_names: list[str],
    tlv_types: dict[tuple[str, str], int],
    tlv_fields: dict[tuple[str, str], list[CsvField]],
) -> dict[str, Any]:
    return {
        "name": stream_name,
        "types": [
            {
                "name": type_name,
                "type": tlv_types[(stream_name, type_name)],
                "fields": [
                    _normalize_tlv_field(field)
                    for field in tlv_fields[(stream_name, type_name)]
                ],
            }
            for type_name in type_names
        ],
    }


def _normalize_tlv_field(field: CsvField) -> dict[str, Any]:
    normalized = _normalize_field(field)
    if normalized["wire"] == "fixed_vector" and field.count != "":
        return {
            "name": field.name,
            "wire": "vector",
            "item_type": field.type_name,
            "count": field.count,
        }
    if normalized["wire"] != "opaque_bytes" or field.count == "":
        return normalized
    return {
        "name": field.name,
        "wire": "vector",
        "item_type": field.type_name,
        "count": field.count,
    }


def _int_value(value: str, *, label: str) -> int:
    try:
        return int(value)
    except ValueError as exc:
        try:
            return _failure_code_value(value)
        except ValueError:
            message = f"{label} must be numeric for this codec pipeline: {value!r}"
            raise ValueError(message) from exc


def _failure_code_value(value: str) -> int:
    result = 0
    for part in value.split("|"):
        if part.isdecimal():
            result |= int(part)
        elif part in _FAILURE_CODE_FLAGS:
            result |= _FAILURE_CODE_FLAGS[part]
        else:
            message = f"unknown symbolic failure-code part: {part!r}"
            raise ValueError(message)
    return result


if __name__ == "__main__":
    main()
