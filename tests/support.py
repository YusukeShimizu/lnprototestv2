from __future__ import annotations

import time
from typing import TYPE_CHECKING

import pytest

from lnprototestv2 import (
    BoltMessage,
    NoMessageError,
    PeerSession,
    ProtocolError,
    Runner,
)
from lnprototestv2.codecs import bolt1, bolt7

if TYPE_CHECKING:
    from collections.abc import Sequence

OPTION_PROVIDE_STORAGE_FEATURES = bytes.fromhex("080000000000")


def complete_init_exchange(
    session: PeerSession,
    *,
    features: bytes = b"",
) -> bolt1.Init:
    received = session.recv(bolt1.Init)
    session.send(bolt1.Init(globalfeatures=b"", features=features))
    return received


def complete_peer_storage_init_exchange(session: PeerSession) -> bolt1.Init:
    return complete_init_exchange(
        session,
        features=OPTION_PROVIDE_STORAGE_FEATURES,
    )


def require_runner_support(runner: Runner, capability: str) -> None:
    if not runner.capabilities().supports(capability):
        pytest.skip(f"{type(runner.node).__name__} does not support {capability}")


def message_bytes_field(message: BoltMessage, name: str) -> bytes:
    value = getattr(message, name)
    if not isinstance(value, bytes):
        msg = f"{name!r} must decode to bytes"
        raise TypeError(msg)
    return value


def recv_until_message[MessageT: BoltMessage](
    session: PeerSession,
    expected_type: type[MessageT],
    *,
    ignored_types: Sequence[type[object]] = (bolt1.PeerStorage, bolt7.ChannelUpdate),
    max_messages: int = 8,
    timeout_seconds: float = 10.0,
) -> MessageT:
    ignored = tuple(ignored_types)
    seen: list[str] = []
    for _ in range(max_messages):
        message = session.recv(timeout_seconds=timeout_seconds)
        seen.append(message.message_name)
        if isinstance(message, expected_type):
            return message
        if not isinstance(message, ignored):
            msg = (
                f"expected {expected_type.__name__!r}, "
                f"received {message.message_name!r}; seen={seen!r}"
            )
            raise ProtocolError(msg)
    msg = f"did not receive {expected_type.__name__!r}; seen={seen!r}"
    raise NoMessageError(msg)


def expect_no_message_except(
    session: PeerSession,
    *,
    ignored_types: Sequence[type[object]] = (bolt1.PeerStorage, bolt7.ChannelUpdate),
    max_messages: int = 8,
    timeout_seconds: float = 0.5,
) -> None:
    ignored = tuple(ignored_types)
    seen: list[str] = []
    for _ in range(max_messages):
        try:
            message = session.recv(timeout_seconds=timeout_seconds)
        except NoMessageError:
            return
        seen.append(message.message_name)
        if not isinstance(message, ignored):
            msg = (
                f"expected no message, received {message.message_name!r}; seen={seen!r}"
            )
            raise ProtocolError(msg)
    msg = f"did not reach a quiet period; seen={seen!r}"
    raise ProtocolError(msg)


def wait_for_stored_peer_storage(
    runner: Runner,
    peer_name: str,
    expected_blob: bytes,
    *,
    timeout_seconds: float = 10.0,
) -> None:
    deadline = time.monotonic() + timeout_seconds
    actual_blob = runner.stored_peer_storage(peer_name)
    while time.monotonic() < deadline:
        if actual_blob == expected_blob:
            return
        time.sleep(0.1)
        actual_blob = runner.stored_peer_storage(peer_name)
    assert actual_blob == expected_blob
