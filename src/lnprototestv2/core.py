"""Pyln-free core runner boundary for lnprototestv2."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Protocol, TypeVar, overload

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


class ProtocolError(RuntimeError):
    """Raised when a protocol expectation is violated."""


class NoMessageError(ProtocolError):
    """Raised when no message is available before a receive timeout."""


class CapabilityLevel(Enum):
    """Normalized feature support state."""

    ABSENT = "absent"
    SUPPORTED = "supported"
    REQUIRED = "required"


@dataclass(frozen=True)
class CapabilitySet:
    """Implementation capabilities without CLN-specific legacy values."""

    protocol: Mapping[str, CapabilityLevel] = field(default_factory=dict)
    extensions: Mapping[str, bool] = field(default_factory=dict)

    def protocol_level(self, name: str) -> CapabilityLevel:
        """Return the normalized protocol feature support level."""
        return self.protocol.get(name, CapabilityLevel.ABSENT)

    def extension_enabled(self, name: str) -> bool:
        """Return whether an implementation-local extension is enabled."""
        return self.extensions.get(name, False)

    def supports(self, name: str) -> bool:
        """Return whether a protocol feature or extension is supported."""
        return self.protocol_level(
            name
        ) is not CapabilityLevel.ABSENT or self.extension_enabled(name)


class BoltMessage(Protocol):
    """A typed Lightning message independent of any concrete BOLT module."""

    @property
    def message_name(self) -> str:
        """Return the canonical Lightning message name."""
        ...

    @property
    def message_type(self) -> int:
        """Return the numeric Lightning message type."""
        ...

    def encode_body(self) -> bytes:
        """Encode this message body without the type prefix."""
        ...


class MessageCodec(Protocol):
    """Encode and decode Lightning messages."""

    def encode(self, message: BoltMessage) -> bytes:
        """Encode a typed Lightning message."""
        ...

    def decode(self, payload: bytes) -> BoltMessage:
        """Decode a raw Lightning message into a typed message."""
        ...


MessageT = TypeVar("MessageT", bound=BoltMessage)


class PeerSession:
    """A single post-handshake Lightning peer conversation."""

    def __init__(self, *, name: str, codec: MessageCodec) -> None:
        """Create a peer session using the supplied message codec."""
        self.name = name
        self._codec = codec
        self.received: list[BoltMessage] = []

    def send(self, message: BoltMessage) -> None:
        """Encode and send a typed Lightning message."""
        self.send_raw(self._codec.encode(message))

    @overload
    def recv(
        self,
        expected_type: type[MessageT],
        *,
        timeout_seconds: float | None = None,
    ) -> MessageT: ...

    @overload
    def recv(
        self,
        expected_type: None = None,
        *,
        timeout_seconds: float | None = None,
    ) -> BoltMessage: ...

    def recv(
        self,
        expected_type: type[MessageT] | None = None,
        *,
        timeout_seconds: float | None = None,
    ) -> MessageT | BoltMessage:
        """Receive and decode a Lightning message, optionally checking its type."""
        message = self._codec.decode(self.recv_raw(timeout_seconds=timeout_seconds))
        if expected_type is not None and not isinstance(message, expected_type):
            error_message = (
                f"expected message {expected_type.__name__!r}, "
                f"received {message.message_name!r}"
            )
            raise ProtocolError(error_message)
        self.received.append(message)
        return message

    def expect_no_message(self, *, timeout_seconds: float = 0.1) -> None:
        """Assert that no Lightning message is received before the timeout."""
        try:
            payload = self.recv_raw(timeout_seconds=timeout_seconds)
        except NoMessageError:
            return
        message = self._codec.decode(payload)
        self.received.append(message)
        error_message = f"expected no message, received {message.message_name!r}"
        raise ProtocolError(error_message)

    def disconnect(self) -> None:
        """Close the peer session."""
        self.close()

    def send_raw(self, payload: bytes) -> None:
        """Send one raw Lightning message frame."""
        raise NotImplementedError

    def recv_raw(self, *, timeout_seconds: float | None = None) -> bytes:
        """Receive one raw Lightning message frame."""
        raise NotImplementedError

    def close(self) -> None:
        """Close the underlying connection."""
        raise NotImplementedError


class NodeAdapter(Protocol):
    """Node lifecycle and session opening boundary."""

    def start(self) -> None:
        """Start the node."""
        ...

    def stop(self) -> None:
        """Stop the node."""
        ...

    def restart(self) -> None:
        """Restart the node."""
        ...

    def open_session(self, name: str, codec: MessageCodec) -> PeerSession:
        """Open a new peer session."""
        ...

    def capabilities(self) -> CapabilitySet:
        """Return node capabilities."""
        ...

    def prepare_peer_storage(self, peer_name: str) -> None:
        """Prepare node-local state needed to store peer data for one peer."""
        ...

    def stored_peer_storage(self, peer_name: str) -> bytes | None:
        """Return peer storage currently stored for one peer, if any."""
        ...


class ChainBackend(Protocol):
    """Blockchain lifecycle and observation boundary."""

    def start(self) -> None:
        """Start the chain backend."""
        ...

    def stop(self) -> None:
        """Stop the chain backend."""
        ...

    def restart(self) -> None:
        """Restart the chain backend."""
        ...

    def block_height(self) -> int:
        """Return the current chain height."""
        ...

    def mine_blocks(self, count: int) -> None:
        """Mine blocks on the test chain."""
        ...


ChoiceT = TypeVar("ChoiceT")


@dataclass(frozen=True)
class ChoiceRecord:
    """One choice made during a scenario run."""

    name: str
    index: int
    option_count: int


class Runner:
    """Small runner composed from node, chain, and codec boundaries."""

    def __init__(
        self,
        *,
        node: NodeAdapter,
        chain: ChainBackend,
        codec: MessageCodec,
    ) -> None:
        """Compose a runner from its node, chain, and codec boundaries."""
        self.node = node
        self.chain = chain
        self.codec = codec
        self.sessions: dict[str, PeerSession] = {}
        self.choice_history: list[ChoiceRecord] = []
        self._choice_path: Mapping[str, int] = {}
        self._choice_records: list[ChoiceRecord] = []

    def start(self) -> None:
        """Start chain and node in dependency order."""
        self.chain.start()
        self.node.start()

    def stop(self) -> None:
        """Stop node and chain in reverse dependency order."""
        for session in list(self.sessions.values()):
            session.close()
        self.sessions.clear()
        self.node.stop()
        self.chain.stop()

    def restart(self) -> None:
        """Restart chain and node and clear sessions."""
        for session in list(self.sessions.values()):
            session.close()
        self.sessions.clear()
        self.chain.restart()
        self.node.restart()

    def connect(self, name: str) -> PeerSession:
        """Open or replace a named peer session."""
        session = self.node.open_session(name, self.codec)
        self.sessions[name] = session
        return session

    def capabilities(self) -> CapabilitySet:
        """Return node capabilities."""
        return self.node.capabilities()

    def prepare_peer_storage(self, peer_name: str) -> None:
        """Prepare runner-local state needed to store peer data for one peer."""
        for session in list(self.sessions.values()):
            session.close()
        self.sessions.clear()
        self.node.prepare_peer_storage(peer_name)
        self.sessions.clear()

    def stored_peer_storage(self, peer_name: str) -> bytes | None:
        """Return peer storage currently stored for one peer, if any."""
        return self.node.stored_peer_storage(peer_name)

    def choose(self, name: str, variants: Sequence[ChoiceT]) -> ChoiceT:
        """Choose a scenario variant and record the coverage point."""
        if not variants:
            message = f"choice {name!r} has no variants"
            raise ValueError(message)
        index = self._choice_path.get(name, 0)
        if index >= len(variants):
            message = (
                f"choice {name!r} requested index {index}, "
                f"but only {len(variants)} variants exist"
            )
            raise ValueError(message)
        record = ChoiceRecord(name=name, index=index, option_count=len(variants))
        self._choice_records.append(record)
        self.choice_history.append(record)
        return variants[index]

    def begin_choice_run(self, path: Mapping[str, int]) -> None:
        """Start recording choices for one concrete scenario path."""
        self._choice_path = dict(path)
        self._choice_records = []

    def finish_choice_run(self) -> list[ChoiceRecord]:
        """Finish recording choices for one scenario path."""
        records = self._choice_records
        self._choice_path = {}
        self._choice_records = []
        return records


class InMemoryPeerSession(PeerSession):
    """Test-oriented peer session backed by in-memory byte queues."""

    def __init__(
        self,
        *,
        name: str,
        codec: MessageCodec,
        incoming: Sequence[bytes] = (),
    ) -> None:
        """Create an in-memory peer session with queued incoming messages."""
        super().__init__(name=name, codec=codec)
        self.incoming = list(incoming)
        self.sent: list[bytes] = []
        self.closed = False

    def send_raw(self, payload: bytes) -> None:
        """Append a raw message to the sent queue."""
        self.sent.append(payload)

    def recv_raw(self, *, timeout_seconds: float | None = None) -> bytes:
        """Pop a raw message from the incoming queue."""
        del timeout_seconds
        if not self.incoming:
            message = f"session {self.name!r} has no queued messages"
            raise NoMessageError(message)
        return self.incoming.pop(0)

    def close(self) -> None:
        """Mark the session as closed."""
        self.closed = True


@dataclass
class StaticMessageCodec:
    """Simple deterministic codec used by core unit tests."""

    decode_table: Mapping[bytes, BoltMessage]
    encode_table: Mapping[BoltMessage, bytes]

    def encode(self, message: BoltMessage) -> bytes:
        """Encode by table lookup."""
        if message not in self.encode_table:
            error_message = f"no test encoding for {message!r}"
            raise ProtocolError(error_message)
        return self.encode_table[message]

    def decode(self, payload: bytes) -> BoltMessage:
        """Decode by table lookup."""
        if payload not in self.decode_table:
            message = f"no test decoding for {payload!r}"
            raise ProtocolError(message)
        return self.decode_table[payload]
