from __future__ import annotations

from typing import TYPE_CHECKING

from lnprototestv2.codecs import bolt1
from tests.support import complete_init_exchange

if TYPE_CHECKING:
    from lnprototestv2 import Runner


def test_echo_init(runner: Runner) -> None:
    # BOLT #1:
    # The sending node:
    #  - MUST send `init` as the first Lightning message for any connection.
    runner.start()
    try:
        session = runner.connect("03")
        received = session.recv(bolt1.Init)
        session.send(bolt1.Init(globalfeatures=b"", features=b""))
    finally:
        runner.stop()

    assert received.message_name == "init"


def test_concurrent_init_sessions_are_isolated(runner: Runner) -> None:
    # BOLT #1:
    # The sending node:
    #  - MUST send `init` as the first Lightning message for any connection.
    runner.start()
    try:
        first = runner.connect("03")
        second = runner.connect("04")

        assert first is not second
        assert runner.sessions["03"] is first
        assert runner.sessions["04"] is second

        first_received = first.recv(bolt1.Init)
        second_received = second.recv(bolt1.Init)
        first.send(bolt1.Init(globalfeatures=b"", features=b""))
        second.send(bolt1.Init(globalfeatures=b"", features=b""))
    finally:
        runner.stop()

    assert first_received.message_name == "init"
    assert second_received.message_name == "init"


def test_echo_init_after_disconnect(runner: Runner) -> None:
    # BOLT #1:
    # The sending node:
    #  - MUST send `init` as the first Lightning message for any connection.
    runner.start()
    try:
        session = runner.connect("03")
        complete_init_exchange(session)
        session.disconnect()

        reconnect = runner.connect("03")
        received = reconnect.recv(bolt1.Init)
        reconnect.send(bolt1.Init(globalfeatures=b"", features=b""))
    finally:
        runner.stop()

    assert received.message_name == "init"


def test_init_check_received_msg(runner: Runner) -> None:
    # BOLT #1:
    # The sending node:
    #  - MUST send `init` as the first Lightning message for any connection.
    runner.start()
    try:
        session = runner.connect("03")
        complete_init_exchange(session)
        session.disconnect()

        reconnect = runner.connect("02")
        received = reconnect.recv(bolt1.Init)
    finally:
        runner.stop()

    assert received.message_name == "init"
