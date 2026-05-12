"""Optional channel lifecycle helpers for BOLT2-style tests."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from lnprototestv2.core import Runner

VALID_SHUTDOWN_SCRIPT = bytes.fromhex("0014") + bytes.fromhex("21" * 20)
INVALID_SHUTDOWN_SCRIPT = bytes.fromhex("51")


@dataclass(frozen=True)
class OpenedChannel:
    """Minimal channel facts shared by BOLT2 close tests."""

    peer_name: str
    channel_id: bytes
    shutdown_scriptpubkey: bytes = VALID_SHUTDOWN_SCRIPT


@runtime_checkable
class ChannelHarnessNode(Protocol):
    """Node-side optional capability used by channel lifecycle helpers."""

    def prepare_opened_channel(
        self,
        runner: Runner,
        channel: OpenedChannel,
    ) -> OpenedChannel:
        """Prepare a confirmed channel for a peer session."""
        ...

    def request_node_close(self, channel: OpenedChannel) -> None:
        """Ask the node under test to initiate a cooperative close."""
        ...

    def closing_signed_signature(
        self,
        channel: OpenedChannel,
        fee_satoshis: int,
    ) -> bytes:
        """Sign a peer-side closing fee offer."""
        ...


def open_confirmed_channel(runner: Runner, peer_name: str) -> OpenedChannel:
    """Prepare a confirmed channel and return the observable channel facts."""
    channel = OpenedChannel(
        peer_name=peer_name,
        channel_id=_channel_id_for_peer(peer_name),
    )
    return _channel_harness_node(runner).prepare_opened_channel(runner, channel)


def request_node_close(runner: Runner, opened_channel: OpenedChannel) -> None:
    """Ask the node under test to initiate close for an opened channel."""
    _channel_harness_node(runner).request_node_close(opened_channel)


def closing_signed_signature(
    runner: Runner,
    opened_channel: OpenedChannel,
    *,
    fee_satoshis: int,
) -> bytes:
    """Return the peer-side signature for a closing fee offer."""
    return _channel_harness_node(runner).closing_signed_signature(
        opened_channel,
        fee_satoshis,
    )


def _channel_harness_node(runner: Runner) -> ChannelHarnessNode:
    node = runner.node
    if not isinstance(node, ChannelHarnessNode):
        message = f"{type(node).__name__} does not implement channel harness support"
        raise NotImplementedError(message)
    return node


def _channel_id_for_peer(peer_name: str) -> bytes:
    seed = peer_name.encode("ascii")
    return (seed + bytes(32))[:32]
