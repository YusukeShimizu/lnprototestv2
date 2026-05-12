from __future__ import annotations

import pytest

from lnprototestv2 import (
    NoMessageError,
    ProtocolError,
    Runner,
)
from lnprototestv2.codecs import bolt1
from lnprototestv2.runners.dummy import DummyChain, DummyNode, make_init_codec


def test_runner_composes_core_boundaries_without_pyln() -> None:
    chain = DummyChain()
    node = DummyNode()
    runner = Runner(node=node, chain=chain, codec=make_init_codec())

    runner.start()
    session = runner.connect("03")
    received = session.recv(bolt1.Init)
    session.send(bolt1.Init(globalfeatures=b"", features=b""))

    assert chain.started is True
    assert node.started is True
    assert received == bolt1.Init()
    assert node.sessions[0].sent == [b"init-out"]
    assert runner.capabilities().supports("option_data_loss_protect") is True
    assert runner.capabilities().supports("supports_test_extension") is True

    runner.stop()
    assert chain.started is False
    assert node.started is False
    assert node.sessions[0].closed is True


def test_multiple_peer_sessions_keep_state_isolated() -> None:
    node = DummyNode()
    runner = Runner(node=node, chain=DummyChain(), codec=make_init_codec())

    first = runner.connect("03")
    second = runner.connect("04")

    assert first is not second
    assert runner.sessions == {"03": first, "04": second}
    first.send(bolt1.Init(globalfeatures=b"", features=b""))
    second.send(bolt1.Init(globalfeatures=b"", features=b""))
    assert node.sessions[0].sent == [b"init-out"]
    assert node.sessions[1].sent == [b"init-out"]


def test_recv_checks_expected_message_name() -> None:
    runner = Runner(node=DummyNode(), chain=DummyChain(), codec=make_init_codec())
    session = runner.connect("03")

    with pytest.raises(ProtocolError, match="expected message 'WarningMessage'"):
        session.recv(bolt1.WarningMessage)


def test_expect_no_message_passes_when_queue_is_empty() -> None:
    runner = Runner(node=DummyNode(), chain=DummyChain(), codec=make_init_codec())
    session = runner.connect("03")
    session.recv(bolt1.Init)

    session.expect_no_message()


def test_expect_no_message_reports_unexpected_message() -> None:
    runner = Runner(node=DummyNode(), chain=DummyChain(), codec=make_init_codec())
    session = runner.connect("03")

    with pytest.raises(ProtocolError, match="expected no message, received 'init'"):
        session.expect_no_message()


def test_empty_in_memory_recv_raises_no_message() -> None:
    runner = Runner(node=DummyNode(), chain=DummyChain(), codec=make_init_codec())
    session = runner.connect("03")
    session.recv(bolt1.Init)

    with pytest.raises(NoMessageError, match="no queued messages"):
        session.recv(bolt1.Init)
