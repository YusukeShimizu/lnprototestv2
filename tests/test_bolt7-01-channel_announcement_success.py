from __future__ import annotations

from lnprototestv2 import NoMessageError, PeerSession, ProtocolError, Runner
from lnprototestv2.codecs import bolt1, bolt7
from lnprototestv2.testing import (
    GossipChannel,
    prepare_gossip_channel,
    spend_gossip_channel_and_wait_for_forget,
)
from tests.support import (
    complete_init_exchange,
    require_runner_support,
)

_SOURCE_PEER_NAME = "03"
_SYNC_PEER_NAME = "05"


def test_gossip_forget_channel_after_12_blocks(runner: Runner) -> None:
    require_runner_support(runner, "gossip")
    # BOLT #7:
    # - if a channel_announcement has no corresponding channel_update:
    #   - MUST NOT send the channel_announcement.
    # - once its funding output has been spent:
    #   - SHOULD forget a channel after a 12-block delay.
    runner.start()
    try:
        source = runner.connect(_SOURCE_PEER_NAME)
        complete_init_exchange(source)
        channel = prepare_gossip_channel(runner)

        source.send(bolt7.ChannelAnnouncement.from_fields(channel.announcement_fields))

        sync = _connect_initial_routing_sync_peer(runner)
        _expect_no_gossip(sync)
        sync.disconnect()

        source.send(bolt7.ChannelUpdate.from_fields(channel.update_fields))

        sync = _connect_initial_routing_sync_peer(runner)
        announcement, update = _recv_initial_gossip(sync)
        sync.disconnect()

        spend_gossip_channel_and_wait_for_forget(runner, channel)

        sync = _connect_initial_routing_sync_peer(runner)
        _expect_no_gossip(sync)
    finally:
        runner.stop()

    _assert_channel_announcement(announcement, channel)
    _assert_channel_update(update, channel)


def _connect_initial_routing_sync_peer(runner: Runner) -> PeerSession:
    session = runner.connect(_SYNC_PEER_NAME)
    complete_init_exchange(session, features=_feature_bits(3))
    return session


def _recv_initial_gossip(
    session: PeerSession,
) -> tuple[bolt7.ChannelAnnouncement, bolt7.ChannelUpdate]:
    announcement: bolt7.ChannelAnnouncement | None = None
    update: bolt7.ChannelUpdate | None = None
    seen: list[str] = []
    for _ in range(8):
        message = session.recv(timeout_seconds=10.0)
        seen.append(message.message_name)
        if isinstance(message, bolt1.Ping):
            _respond_to_ping(session, message)
            continue
        if isinstance(
            message, (bolt1.PeerStorage, bolt1.PeerStorageRetrieval, bolt1.Pong)
        ):
            continue
        if isinstance(message, bolt7.ChannelAnnouncement):
            announcement = message
        elif isinstance(message, bolt7.ChannelUpdate):
            update = message
        else:
            msg = f"expected gossip, received {message.message_name!r}; seen={seen!r}"
            raise ProtocolError(msg)
        if announcement is not None and update is not None:
            return announcement, update
    msg = f"did not receive initial gossip pair; seen={seen!r}"
    raise NoMessageError(msg)


def _expect_no_gossip(session: PeerSession) -> None:
    seen: list[str] = []
    for _ in range(8):
        try:
            message = session.recv(timeout_seconds=0.5)
        except NoMessageError:
            return
        seen.append(message.message_name)
        if isinstance(message, bolt1.Ping):
            _respond_to_ping(session, message)
            continue
        if isinstance(
            message, (bolt1.PeerStorage, bolt1.PeerStorageRetrieval, bolt1.Pong)
        ):
            continue
        if isinstance(message, (bolt7.ChannelAnnouncement, bolt7.ChannelUpdate)):
            msg = (
                f"expected no gossip, received {message.message_name!r}; seen={seen!r}"
            )
            raise ProtocolError(msg)
        msg = f"expected no gossip, received {message.message_name!r}; seen={seen!r}"
        raise ProtocolError(msg)
    msg = f"did not reach a quiet period; seen={seen!r}"
    raise ProtocolError(msg)


def _assert_channel_announcement(
    message: bolt7.ChannelAnnouncement,
    channel: GossipChannel,
) -> None:
    assert message.short_channel_id == channel.short_channel_id
    assert message.node_id_1 == channel.node_id_1
    assert message.node_id_2 == channel.node_id_2
    assert message.bitcoin_key_1 == channel.bitcoin_key_1
    assert message.bitcoin_key_2 == channel.bitcoin_key_2


def _assert_channel_update(
    message: bolt7.ChannelUpdate,
    channel: GossipChannel,
) -> None:
    assert message.short_channel_id == channel.short_channel_id
    assert message.message_flags == b"\x01"
    assert message.channel_flags == b"\x00"


def _respond_to_ping(session: PeerSession, message: bolt1.Ping) -> None:
    session.send(bolt1.Pong(ignored=bytes(message.num_pong_bytes)))


def _feature_bits(*bits: int) -> bytes:
    if not bits:
        return b""
    result = bytearray((max(bits) // 8) + 1)
    for bit in bits:
        if bit < 0:
            msg = f"feature bit must be non-negative: {bit}"
            raise ValueError(msg)
        result[len(result) - 1 - (bit // 8)] |= 1 << (bit % 8)
    return bytes(result)
