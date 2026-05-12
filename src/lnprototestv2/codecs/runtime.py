"""Thin runtime helpers shared by generated Lightning codecs."""

from __future__ import annotations

from typing import TYPE_CHECKING

from lnprototestv2.core import ProtocolError

if TYPE_CHECKING:
    from collections.abc import Mapping

_U16_SIZE = 2
_MAX_U16 = 65_535
_MAX_LIGHTNING_MESSAGE_PAYLOAD = _MAX_U16
_UINT_LIMITS = {
    1: 2**8 - 1,
    2: _MAX_U16,
    4: 2**32 - 1,
    8: 2**64 - 1,
}
_BIGSIZE_U8_MARKER = 0xFD
_BIGSIZE_U16_MARKER = 0xFE
_BIGSIZE_U32_MARKER = 0xFF


def encode_u16(value: int, *, field_name: str) -> bytes:
    """Encode one unsigned 16-bit integer."""
    return encode_uint(value, byte_count=_U16_SIZE, field_name=field_name)


def decode_u16(payload: bytes, offset: int, *, field_name: str) -> tuple[int, int]:
    """Decode one unsigned 16-bit integer from a payload offset."""
    return decode_uint(
        payload,
        offset,
        byte_count=_U16_SIZE,
        field_name=field_name,
    )


def encode_message_payload(message_type: int, body: bytes) -> bytes:
    """Encode a complete Lightning message payload with its type prefix."""
    payload = encode_u16(message_type, field_name="message_type") + body
    if len(payload) > _MAX_LIGHTNING_MESSAGE_PAYLOAD:
        message = (
            "message exceeds maximum Lightning message payload length "
            f"{_MAX_LIGHTNING_MESSAGE_PAYLOAD}: {len(payload)}"
        )
        raise ValueError(message)
    return payload


def reject_oversized_payload(payload: bytes) -> None:
    """Reject Lightning message payloads that exceed the protocol maximum."""
    if len(payload) > _MAX_LIGHTNING_MESSAGE_PAYLOAD:
        message = (
            "message exceeds maximum Lightning message payload length "
            f"{_MAX_LIGHTNING_MESSAGE_PAYLOAD}: {len(payload)}"
        )
        raise ProtocolError(message)


def encode_uint(value: int, *, byte_count: int, field_name: str) -> bytes:
    """Encode one unsigned big-endian integer."""
    _check_int(value, field_name=field_name)
    max_value = _UINT_LIMITS[byte_count]
    if value < 0 or value > max_value:
        message = f"{field_name!r} must fit in u{byte_count * 8}: {value}"
        raise ValueError(message)
    return value.to_bytes(byte_count, byteorder="big")


def decode_uint(
    payload: bytes,
    offset: int,
    *,
    byte_count: int,
    field_name: str,
) -> tuple[int, int]:
    """Decode one unsigned big-endian integer from a payload offset."""
    end = offset + byte_count
    if len(payload) < end:
        message = f"{field_name!r} is truncated"
        raise ProtocolError(message)
    return int.from_bytes(payload[offset:end], byteorder="big"), end


def encode_sint(value: int, *, byte_count: int, field_name: str) -> bytes:
    """Encode one signed big-endian integer."""
    _check_int(value, field_name=field_name)
    min_value = -(2 ** ((byte_count * 8) - 1))
    max_value = (2 ** ((byte_count * 8) - 1)) - 1
    if value < min_value or value > max_value:
        message = f"{field_name!r} must fit in s{byte_count * 8}: {value}"
        raise ValueError(message)
    return value.to_bytes(byte_count, byteorder="big", signed=True)


def decode_sint(
    payload: bytes,
    offset: int,
    *,
    byte_count: int,
    field_name: str,
) -> tuple[int, int]:
    """Decode one signed big-endian integer from a payload offset."""
    end = offset + byte_count
    if len(payload) < end:
        message = f"{field_name!r} is truncated"
        raise ProtocolError(message)
    return int.from_bytes(payload[offset:end], byteorder="big", signed=True), end


def encode_bigsize(value: int, *, field_name: str) -> bytes:
    """Encode one BOLT bigsize integer."""
    _check_int(value, field_name=field_name)
    if value < 0 or value > _UINT_LIMITS[8]:
        message = f"{field_name!r} must fit in bigsize: {value}"
        raise ValueError(message)
    if value < _BIGSIZE_U8_MARKER:
        return encode_uint(value, byte_count=1, field_name=field_name)
    if value <= _UINT_LIMITS[2]:
        return bytes([_BIGSIZE_U8_MARKER]) + encode_uint(
            value,
            byte_count=2,
            field_name=field_name,
        )
    if value <= _UINT_LIMITS[4]:
        return bytes([_BIGSIZE_U16_MARKER]) + encode_uint(
            value,
            byte_count=4,
            field_name=field_name,
        )
    return bytes([_BIGSIZE_U32_MARKER]) + encode_uint(
        value,
        byte_count=8,
        field_name=field_name,
    )


def decode_bigsize(
    payload: bytes,
    offset: int,
    *,
    field_name: str,
) -> tuple[int, int]:
    """Decode one BOLT bigsize integer."""
    first, offset = decode_uint(payload, offset, byte_count=1, field_name=field_name)
    if first < _BIGSIZE_U8_MARKER:
        return first, offset
    if first == _BIGSIZE_U8_MARKER:
        value, offset = decode_uint(
            payload,
            offset,
            byte_count=2,
            field_name=field_name,
        )
        _reject_non_minimal_bigsize(
            value,
            minimum=_BIGSIZE_U8_MARKER,
            field_name=field_name,
        )
        return value, offset
    if first == _BIGSIZE_U16_MARKER:
        value, offset = decode_uint(
            payload,
            offset,
            byte_count=4,
            field_name=field_name,
        )
        _reject_non_minimal_bigsize(
            value,
            minimum=_UINT_LIMITS[2] + 1,
            field_name=field_name,
        )
        return value, offset
    value, offset = decode_uint(
        payload,
        offset,
        byte_count=8,
        field_name=field_name,
    )
    _reject_non_minimal_bigsize(
        value,
        minimum=_UINT_LIMITS[4] + 1,
        field_name=field_name,
    )
    return value, offset


def encode_bytes(value: object, *, length: int, field_name: str) -> bytes:
    """Encode a fixed-length byte field."""
    raw = bytes_field(value, field_name=field_name)
    if len(raw) != length:
        message = f"{field_name!r} must be {length} bytes, got {len(raw)}"
        raise ValueError(message)
    return raw


def decode_bytes(
    payload: bytes,
    offset: int,
    *,
    length: int,
    field_name: str,
) -> tuple[bytes, int]:
    """Decode a fixed-length byte field from a payload offset."""
    end = offset + length
    if len(payload) < end:
        message = f"{field_name!r} is truncated"
        raise ProtocolError(message)
    return payload[offset:end], end


def encode_fixed_bytes_vector(
    value: object,
    *,
    count: int,
    item_length: int,
    field_name: str,
) -> bytes:
    """Encode a fixed-size item vector as opaque bytes."""
    _check_int(count, field_name=f"{field_name}.count")
    raw = bytes_field(value, field_name=field_name)
    expected_length = count * item_length
    if len(raw) != expected_length:
        message = (
            f"{field_name!r} must be {expected_length} bytes for {count} "
            f"{item_length}-byte items, got {len(raw)}"
        )
        raise ValueError(message)
    return raw


def decode_fixed_bytes_vector(
    payload: bytes,
    offset: int,
    *,
    count: int,
    item_length: int,
    field_name: str,
) -> tuple[bytes, int]:
    """Decode a fixed-size item vector as opaque bytes."""
    _check_int(count, field_name=f"{field_name}.count")
    if count < 0:
        message = f"{field_name!r} count must be non-negative: {count}"
        raise ProtocolError(message)
    return decode_bytes(
        payload,
        offset,
        length=count * item_length,
        field_name=field_name,
    )


def encode_opaque_bytes(value: object, *, field_name: str) -> bytes:
    """Encode an unsupported structured field as opaque bytes."""
    return bytes_field(value, field_name=field_name)


def decode_opaque_bytes(
    payload: bytes,
    offset: int,
    *,
    field_name: str,
) -> tuple[bytes, int]:
    """Decode an unsupported structured field by consuming remaining bytes."""
    del field_name
    return payload[offset:], len(payload)


def encode_varbytes(value: object, *, field_name: str) -> bytes:
    """Encode a BOLT length-prefixed byte vector."""
    raw = bytes_field(value, field_name=field_name)
    return encode_u16(len(raw), field_name=field_name) + raw


def decode_varbytes(
    payload: bytes, offset: int, *, field_name: str
) -> tuple[bytes, int]:
    """Decode a BOLT length-prefixed byte vector from a payload offset."""
    length, offset = decode_u16(payload, offset, field_name=f"{field_name}.length")
    end = offset + length
    if len(payload) < end:
        message = f"{field_name!r} length exceeds payload"
        raise ProtocolError(message)
    return payload[offset:end], end


def encode_tlv_stream(value: object, *, field_name: str) -> bytes:
    """Encode an opaque trailing TLV stream."""
    return bytes_field(value, field_name=field_name)


def decode_tlv_stream(
    payload: bytes, offset: int, *, field_name: str
) -> tuple[bytes, int]:
    """Decode an opaque trailing TLV stream by consuming the remaining bytes."""
    del field_name
    return payload[offset:], len(payload)


def bytes_field(value: object, *, field_name: str) -> bytes:
    """Normalize Python authoring values into bytes."""
    if value is None or value == "":
        return b""
    if isinstance(value, bytes):
        return value
    if isinstance(value, bytearray):
        return bytes(value)
    if isinstance(value, str):
        try:
            return bytes.fromhex(value)
        except ValueError as exc:
            message = f"{field_name!r} string value must be hex"
            raise ValueError(message) from exc
    if isinstance(value, list | tuple):
        try:
            return bytes(value)
        except ValueError as exc:
            message = f"{field_name!r} sequence must contain byte values"
            raise ValueError(message) from exc
    message = f"{field_name!r} cannot be encoded as bytes: {value!r}"
    raise TypeError(message)


def required_field(fields: Mapping[str, object], name: str) -> object:
    """Return a required generated-codec field."""
    if name not in fields:
        message = f"missing required field {name!r}"
        raise TypeError(message)
    return fields[name]


def reject_trailing(payload: bytes, offset: int, *, message_name: str) -> None:
    """Reject unexpected bytes after generated message decoding."""
    if offset != len(payload):
        message = f"{message_name!r} has trailing bytes"
        raise ProtocolError(message)


def _check_int(value: object, *, field_name: str) -> None:
    if not isinstance(value, int) or isinstance(value, bool):
        message = f"{field_name!r} must be an integer"
        raise TypeError(message)


def _reject_non_minimal_bigsize(
    value: int,
    *,
    minimum: int,
    field_name: str,
) -> None:
    if value < minimum:
        message = f"{field_name!r} bigsize value is not minimally encoded"
        raise ProtocolError(message)
