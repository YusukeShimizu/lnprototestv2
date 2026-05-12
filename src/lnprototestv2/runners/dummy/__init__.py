"""In-memory runner adapter for protocol-shape tests."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from lnprototestv2.codecs import bolt1, bolt2, bolt7
from lnprototestv2.codecs.bolt1 import GeneratedBolt1Codec
from lnprototestv2.codecs.composite import GeneratedLightningCodec
from lnprototestv2.core import (
    CapabilityLevel,
    CapabilitySet,
    ChainBackend,
    InMemoryPeerSession,
    MessageCodec,
    NodeAdapter,
    PeerSession,
    ProtocolError,
    Runner,
    StaticMessageCodec,
)

if TYPE_CHECKING:
    from collections.abc import MutableMapping

    from lnprototestv2.testing import OpenedChannel

_PING_NO_RESPONSE_THRESHOLD = 65_532
_DUMMY_CLOSING_FEE_SATOSHIS = 253
_DUMMY_CLOSING_SIGNATURE = bytes.fromhex("55" * 64)
_INITIAL_ROUTING_SYNC_FEATURE_BIT = 3


def make_init_codec() -> StaticMessageCodec:
    """Create the deterministic BOLT1 init codec used by DummyRunner."""
    return StaticMessageCodec(
        decode_table={b"init-in": bolt1.Init(features=b"")},
        encode_table={
            bolt1.Init(globalfeatures=b"", features=b""): b"init-out",
        },
    )


def make_bolt1_codec() -> GeneratedBolt1Codec:
    """Create the generated pyln-free BOLT1 codec used by DummyRunner."""
    return GeneratedBolt1Codec()


def make_lightning_codec() -> GeneratedLightningCodec:
    """Create the generated pyln-free composite codec used by runners."""
    return GeneratedLightningCodec()


@dataclass
class _DummyGossipRecord:
    announcement: bytes | None = None
    update: bytes | None = None
    forgotten: bool = False


@dataclass
class DummyChain(ChainBackend):
    """In-memory chain backend for fast runner tests."""

    started: bool = False
    height: int = 0

    def start(self) -> None:
        """Mark the chain backend as started."""
        self.started = True

    def stop(self) -> None:
        """Mark the chain backend as stopped."""
        self.started = False

    def restart(self) -> None:
        """Restart the chain backend and reset height."""
        self.started = True
        self.height = 0

    def block_height(self) -> int:
        """Return the in-memory block height."""
        return self.height

    def mine_blocks(self, count: int) -> None:
        """Advance the in-memory block height."""
        self.height += count


class DummyBolt1PeerSession(InMemoryPeerSession):
    """In-memory peer session that auto-responds to modeled messages."""

    def __init__(  # noqa: PLR0913
        self,
        *,
        name: str,
        codec: MessageCodec,
        peer_storage: MutableMapping[str, bytes],
        channels: MutableMapping[bytes, OpenedChannel],
        gossip_channels: MutableMapping[bytes, _DummyGossipRecord],
        incoming: list[bytes],
    ) -> None:
        """Create a dummy peer session with shared peer and channel state."""
        super().__init__(name=name, codec=codec, incoming=incoming)
        self._peer_storage = peer_storage
        self._channels = channels
        self._gossip_channels = gossip_channels

    def send_raw(self, payload: bytes) -> None:
        """Append the sent message and enqueue modeled protocol responses."""
        super().send_raw(payload)
        try:
            message = self._codec.decode(payload)
        except ProtocolError:
            return
        if isinstance(message, bolt1.Init):
            self._enqueue_peer_storage_retrieval()
            self._enqueue_initial_routing_sync(message.features)
        elif isinstance(message, bolt1.PeerStorage):
            self._peer_storage[self.name] = message.blob
        elif isinstance(message, bolt7.ChannelAnnouncement):
            self._store_channel_announcement(payload, message.short_channel_id)
        elif isinstance(message, bolt7.ChannelUpdate):
            self._store_channel_update(payload, message.short_channel_id)
        elif isinstance(message, bolt2.Shutdown):
            self._respond_to_shutdown(message)
        elif isinstance(message, bolt1.Ping) and (
            message.num_pong_bytes < _PING_NO_RESPONSE_THRESHOLD
        ):
            self.incoming.append(
                self._codec.encode(bolt1.Pong(ignored=bytes(message.num_pong_bytes)))
            )

    def _enqueue_peer_storage_retrieval(self) -> None:
        blob = self._peer_storage.get(self.name)
        if blob is None:
            return
        self.incoming.append(self._codec.encode(bolt1.PeerStorageRetrieval(blob=blob)))

    def _enqueue_initial_routing_sync(self, features: bytes) -> None:
        if not _feature_bit_is_set(
            features,
            _INITIAL_ROUTING_SYNC_FEATURE_BIT,
        ):
            return
        for record in self._gossip_channels.values():
            if record.forgotten:
                continue
            if record.announcement is None or record.update is None:
                continue
            self.incoming.append(record.announcement)
            self.incoming.append(record.update)

    def _store_channel_announcement(
        self,
        payload: bytes,
        short_channel_id: bytes,
    ) -> None:
        record = self._gossip_channels.setdefault(
            short_channel_id,
            _DummyGossipRecord(),
        )
        record.announcement = payload
        record.forgotten = False

    def _store_channel_update(self, payload: bytes, short_channel_id: bytes) -> None:
        record = self._gossip_channels.setdefault(
            short_channel_id,
            _DummyGossipRecord(),
        )
        record.update = payload
        record.forgotten = False

    def enqueue_node_close(self, channel: OpenedChannel) -> None:
        """Enqueue node-initiated shutdown and first fee offer."""
        self._enqueue_shutdown(channel)
        self._enqueue_closing_signed(channel)

    def _respond_to_shutdown(self, message: bolt2.Shutdown) -> None:
        channel = self._channels.get(message.channel_id)
        if channel is None:
            self._enqueue_warning(message.channel_id, b"unknown channel")
            return
        if message.scriptpubkey != channel.shutdown_scriptpubkey:
            self._enqueue_warning(channel.channel_id, b"invalid shutdown scriptpubkey")
            return
        self._enqueue_shutdown(channel)
        self._enqueue_closing_signed(channel)

    def _enqueue_shutdown(self, channel: OpenedChannel) -> None:
        self.incoming.append(
            self._codec.encode(
                bolt2.Shutdown(
                    channel_id=channel.channel_id,
                    scriptpubkey=channel.shutdown_scriptpubkey,
                )
            )
        )

    def _enqueue_closing_signed(self, channel: OpenedChannel) -> None:
        self.incoming.append(
            self._codec.encode(
                bolt2.ClosingSigned(
                    channel_id=channel.channel_id,
                    fee_satoshis=_DUMMY_CLOSING_FEE_SATOSHIS,
                    signature=_DUMMY_CLOSING_SIGNATURE,
                )
            )
        )

    def _enqueue_warning(self, channel_id: bytes, data: bytes) -> None:
        self.incoming.append(
            self._codec.encode(bolt1.WarningMessage(channel_id=channel_id, data=data))
        )


class DummyNode(NodeAdapter):
    """In-memory node adapter that emits one init message per session."""

    def __init__(self, incoming: bytes = b"init-in") -> None:
        """Create a node with one queued message per opened session."""
        self.started = False
        self.sessions: list[InMemoryPeerSession] = []
        self.incoming = incoming
        self.peer_storage: dict[str, bytes] = {}
        self.channels: dict[bytes, OpenedChannel] = {}
        self.gossip_channels: dict[bytes, _DummyGossipRecord] = {}

    def start(self) -> None:
        """Mark the node as started."""
        self.started = True

    def stop(self) -> None:
        """Mark the node as stopped."""
        self.started = False

    def restart(self) -> None:
        """Restart the node."""
        self.started = True

    def open_session(self, name: str, codec: MessageCodec) -> PeerSession:
        """Open an isolated in-memory peer session."""
        session = DummyBolt1PeerSession(
            name=name,
            codec=codec,
            peer_storage=self.peer_storage,
            channels=self.channels,
            gossip_channels=self.gossip_channels,
            incoming=[self.incoming],
        )
        self.sessions.append(session)
        return session

    def capabilities(self) -> CapabilitySet:
        """Return deterministic capabilities for core tests."""
        return CapabilitySet(
            protocol={"option_data_loss_protect": CapabilityLevel.REQUIRED},
            extensions={
                "channel_harness": True,
                "gossip": True,
                "peer_storage": True,
                "strict_shutdown_script_reject": True,
                "supports_test_extension": True,
            },
        )

    def prepare_peer_storage(self, peer_name: str) -> None:
        """Prepare storage for one peer."""
        del peer_name

    def stored_peer_storage(self, peer_name: str) -> bytes | None:
        """Return the blob currently stored for one peer, if any."""
        return self.peer_storage.get(peer_name)

    def prepare_opened_channel(
        self,
        runner: Runner,
        channel: OpenedChannel,
    ) -> OpenedChannel:
        """Register an already-confirmed channel for dummy BOLT2 tests."""
        del runner
        self.channels[channel.channel_id] = channel
        return channel

    def request_node_close(self, channel: OpenedChannel) -> None:
        """Model a node-initiated cooperative close."""
        self.channels[channel.channel_id] = channel
        session = self._session_for_peer(channel.peer_name)
        if session is None:
            message = f"no active session for peer {channel.peer_name!r}"
            raise ProtocolError(message)
        session.enqueue_node_close(channel)

    def closing_signed_signature(
        self,
        channel: OpenedChannel,
        fee_satoshis: int,
    ) -> bytes:
        """Return a deterministic dummy closing signature."""
        del channel, fee_satoshis
        return _DUMMY_CLOSING_SIGNATURE

    def forget_gossip_channel(self, short_channel_id: bytes) -> None:
        """Mark a gossip channel forgotten after its funding output is spent."""
        record = self.gossip_channels.setdefault(
            short_channel_id,
            _DummyGossipRecord(),
        )
        record.forgotten = True

    def _session_for_peer(self, peer_name: str) -> DummyBolt1PeerSession | None:
        for session in reversed(self.sessions):
            if isinstance(session, DummyBolt1PeerSession) and session.name == peer_name:
                return session
        return None


class DummyRunner(Runner):
    """Convenience runner wired to in-memory node, chain, and codec pieces."""

    def __init__(self) -> None:
        """Create the default in-memory runner."""
        self.dummy_chain = DummyChain()
        codec = make_lightning_codec()
        self.dummy_node = DummyNode(incoming=codec.encode(bolt1.Init()))
        super().__init__(
            node=self.dummy_node,
            chain=self.dummy_chain,
            codec=codec,
        )


def _feature_bit_is_set(features: bytes, bit: int) -> bool:
    byte_index = len(features) - 1 - (bit // 8)
    if byte_index < 0:
        return False
    return bool(features[byte_index] & (1 << (bit % 8)))
