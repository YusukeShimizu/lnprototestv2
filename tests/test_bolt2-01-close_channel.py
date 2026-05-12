from __future__ import annotations

from typing import TYPE_CHECKING

from lnprototestv2 import NoMessageError, ProtocolError
from lnprototestv2.codecs import bolt1, bolt2
from lnprototestv2.testing import (
    INVALID_SHUTDOWN_SCRIPT,
    OpenedChannel,
    closing_signed_signature,
    open_confirmed_channel,
    request_node_close,
)
from tests.support import (
    complete_init_exchange,
    recv_until_message,
    require_runner_support,
)

if TYPE_CHECKING:
    from lnprototestv2 import BoltMessage, PeerSession, Runner

_PEER_NAME = "03"
_INITIAL_CLOSING_FEE_SATOSHIS = 139


def test_close_channel_shutdown_normal_case_receiver_side(runner: Runner) -> None:
    # BOLT #2:
    # A node receiving `shutdown`:
    #  - MUST NOT send an `update_add_htlc` after a `shutdown`.
    #  - SHOULD reply with its own `shutdown`.
    runner.start()
    try:
        session = runner.connect(_PEER_NAME)
        complete_init_exchange(session)
        channel = open_confirmed_channel(runner, _PEER_NAME)

        session.send(
            bolt2.Shutdown(
                channel_id=channel.channel_id,
                scriptpubkey=channel.shutdown_scriptpubkey,
            )
        )
        shutdown = recv_until_message(session, bolt2.Shutdown)
        _send_initial_closing_signed(session, runner, channel)
        closing_signed = recv_until_message(session, bolt2.ClosingSigned)
    finally:
        runner.stop()

    assert shutdown.channel_id == channel.channel_id
    assert closing_signed.channel_id == channel.channel_id


def test_close_channel_shutdown_normal_case_sender_side(runner: Runner) -> None:
    # BOLT #2:
    # A node sending `shutdown`:
    #  - MUST NOT send an `update_add_htlc` after a `shutdown`.
    #  - continues close negotiation after the peer replies with `shutdown`.
    runner.start()
    try:
        session = runner.connect(_PEER_NAME)
        complete_init_exchange(session)
        channel = open_confirmed_channel(runner, _PEER_NAME)

        request_node_close(runner, channel)
        shutdown = recv_until_message(session, bolt2.Shutdown)
        session.send(
            bolt2.Shutdown(
                channel_id=channel.channel_id,
                scriptpubkey=channel.shutdown_scriptpubkey,
            )
        )
        _send_initial_closing_signed(session, runner, channel)
        closing_signed = recv_until_message(session, bolt2.ClosingSigned)
    finally:
        runner.stop()

    assert shutdown.channel_id == channel.channel_id
    assert closing_signed.channel_id == channel.channel_id


def test_close_channel_wrong_scriptpubkey_is_rejected(runner: Runner) -> None:
    # BOLT #2:
    # A node receiving `shutdown`:
    #  - MUST fail the connection if `scriptpubkey` is not one of the allowed
    #    standard forms.
    require_runner_support(runner, "strict_shutdown_script_reject")
    runner.start()
    try:
        session = runner.connect(_PEER_NAME)
        complete_init_exchange(session)
        channel = open_confirmed_channel(runner, _PEER_NAME)

        session.send(
            bolt2.Shutdown(
                channel_id=channel.channel_id,
                scriptpubkey=INVALID_SHUTDOWN_SCRIPT,
            )
        )
        failure = _recv_failure_or_disconnect(session)
        _expect_no_normal_close_messages(session)
    finally:
        runner.stop()

    if failure is not None:
        assert isinstance(failure, bolt1.WarningMessage | bolt1.Error)
        assert failure.channel_id == channel.channel_id


def _recv_failure_or_disconnect(session: PeerSession) -> BoltMessage | None:
    for _ in range(8):
        try:
            failure = session.recv(timeout_seconds=5.0)
        except (NoMessageError, ProtocolError):
            return None
        if failure.message_name == "channel_update":
            continue
        assert failure.message_name not in {
            "shutdown",
            "closing_signed",
            "update_add_htlc",
        }
        return failure
    return None


def _expect_no_normal_close_messages(session: PeerSession) -> None:
    for _ in range(8):
        try:
            message = session.recv(timeout_seconds=0.5)
        except (NoMessageError, ProtocolError):
            return
        if message.message_name == "peer_storage":
            continue
        if message.message_name == "channel_update":
            continue
        assert message.message_name not in {
            "shutdown",
            "closing_signed",
            "update_add_htlc",
        }


def _send_initial_closing_signed(
    session: PeerSession,
    runner: Runner,
    channel: OpenedChannel,
) -> None:
    signature = closing_signed_signature(
        runner,
        channel,
        fee_satoshis=_INITIAL_CLOSING_FEE_SATOSHIS,
    )
    session.send(
        bolt2.ClosingSigned(
            channel_id=channel.channel_id,
            fee_satoshis=_INITIAL_CLOSING_FEE_SATOSHIS,
            signature=signature,
        )
    )
