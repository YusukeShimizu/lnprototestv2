"""Composite Lightning message codec over the generated registry."""

from __future__ import annotations

from lnprototestv2.codecs.generated.registry import (
    LIGHTNING_CODECS_BY_NAME,
    LIGHTNING_CODECS_BY_TYPE,
)
from lnprototestv2.core import BoltMessage, ProtocolError

_MESSAGE_TYPE_SIZE = 2


class GeneratedLightningCodec:
    """MessageCodec facade over generated Lightning message codecs."""

    def __init__(self) -> None:
        """Create a composite codec using generated registry mappings."""
        self._codecs_by_name = LIGHTNING_CODECS_BY_NAME
        self._codecs_by_type = LIGHTNING_CODECS_BY_TYPE

    def encode(self, message: BoltMessage) -> bytes:
        """Encode a typed Lightning message."""
        if message.message_name in self._codecs_by_name:
            return self._codecs_by_name[message.message_name].encode(message)
        error_message = f"unknown Lightning message type {message.message_name!r}"
        raise ValueError(error_message)

    def decode(self, payload: bytes) -> BoltMessage:
        """Decode one raw Lightning message into a typed message."""
        if len(payload) < _MESSAGE_TYPE_SIZE:
            message = "message_type is truncated"
            raise ProtocolError(message)
        message_type = int.from_bytes(payload[:2], byteorder="big")
        if message_type in self._codecs_by_type:
            return self._codecs_by_type[message_type].decode(payload)
        message = f"unknown Lightning message type {message_type}"
        raise ProtocolError(message)
