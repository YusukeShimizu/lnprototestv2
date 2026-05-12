from __future__ import annotations

from typing import TYPE_CHECKING

from lnprototestv2.codecs import bolt1
from tests.support import (
    complete_peer_storage_init_exchange,
    expect_no_message_except,
    recv_until_message,
    require_runner_support,
    wait_for_stored_peer_storage,
)

if TYPE_CHECKING:
    from lnprototestv2 import Runner

_PEER_NAME = "03"
_OTHER_PEER_NAME = "04"


def test_peer_storage_retrieval_is_sent_after_reconnect_init_exchange(
    runner: Runner,
) -> None:
    require_runner_support(runner, "peer_storage")
    blob = b"backup-v1"
    runner.start()
    try:
        runner.prepare_peer_storage(_PEER_NAME)
        session = runner.connect(_PEER_NAME)
        complete_peer_storage_init_exchange(session)
        session.send(bolt1.PeerStorage(blob=blob))
        wait_for_stored_peer_storage(runner, _PEER_NAME, blob)
        session.disconnect()

        reconnect = runner.connect(_PEER_NAME)
        complete_peer_storage_init_exchange(reconnect)
        retrieval = recv_until_message(reconnect, bolt1.PeerStorageRetrieval)
    finally:
        runner.stop()

    assert retrieval.blob == blob


def test_peer_storage_replaces_previous_blob(runner: Runner) -> None:
    require_runner_support(runner, "peer_storage")
    old_blob = b"old-blob"
    new_blob = b"new-blob"
    runner.start()
    try:
        runner.prepare_peer_storage(_PEER_NAME)
        session = runner.connect(_PEER_NAME)
        complete_peer_storage_init_exchange(session)
        session.send(bolt1.PeerStorage(blob=old_blob))
        wait_for_stored_peer_storage(runner, _PEER_NAME, old_blob)
        session.send(bolt1.PeerStorage(blob=new_blob))
        wait_for_stored_peer_storage(runner, _PEER_NAME, new_blob)
        session.disconnect()

        reconnect = runner.connect(_PEER_NAME)
        complete_peer_storage_init_exchange(reconnect)
        retrieval = recv_until_message(reconnect, bolt1.PeerStorageRetrieval)
    finally:
        runner.stop()

    assert retrieval.blob == new_blob


def test_peer_storage_is_isolated_by_peer_name(runner: Runner) -> None:
    require_runner_support(runner, "peer_storage")
    blob = b"only-for-03"
    runner.start()
    try:
        runner.prepare_peer_storage(_PEER_NAME)
        storing_peer = runner.connect(_PEER_NAME)
        complete_peer_storage_init_exchange(storing_peer)
        storing_peer.send(bolt1.PeerStorage(blob=blob))
        wait_for_stored_peer_storage(runner, _PEER_NAME, blob)
        storing_peer.disconnect()

        other_peer = runner.connect(_OTHER_PEER_NAME)
        complete_peer_storage_init_exchange(other_peer)
        expect_no_message_except(other_peer)
    finally:
        runner.stop()
