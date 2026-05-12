from __future__ import annotations

import pytest

from lnprototestv2 import MessageCodec, PeerSession, Runner
from lnprototestv2.codecs import bolt1
from lnprototestv2.core import InMemoryPeerSession
from lnprototestv2.runners.dummy import DummyChain, DummyNode, make_init_codec
from lnprototestv2.testing.runner_contract import (
    assert_disconnect_cleanup,
    assert_init_smoke,
    assert_multi_session_isolation,
    assert_runner_contract,
)


def make_runner() -> Runner:
    return Runner(node=DummyNode(), chain=DummyChain(), codec=make_init_codec())


def test_runner_contract_accepts_fake_runner() -> None:
    result = assert_runner_contract(make_runner)

    assert result.init_message == bolt1.Init()
    assert result.session_names == ("03", "04")
    assert result.sessions_cleaned is True


def test_runner_contract_init_smoke_can_be_used_individually() -> None:
    message = assert_init_smoke(make_runner)

    assert message == bolt1.Init()


def test_runner_contract_disconnect_cleanup_closes_session() -> None:
    node = DummyNode()

    def factory() -> Runner:
        return Runner(node=node, chain=DummyChain(), codec=make_init_codec())

    assert assert_disconnect_cleanup(factory) is True
    assert node.sessions[0].closed is True


def test_runner_contract_rejects_reused_session_owner() -> None:
    class ReusingNode(DummyNode):
        def __init__(self) -> None:
            super().__init__()
            self.reused: InMemoryPeerSession | None = None

        def open_session(self, name: str, codec: MessageCodec) -> PeerSession:
            if self.reused is None:
                self.reused = InMemoryPeerSession(
                    name=name,
                    codec=codec,
                    incoming=[b"init-in", b"init-in"],
                )
            return self.reused

    def factory() -> Runner:
        return Runner(node=ReusingNode(), chain=DummyChain(), codec=make_init_codec())

    with pytest.raises(AssertionError):
        assert_multi_session_isolation(factory)
