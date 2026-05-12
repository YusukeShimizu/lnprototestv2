"""Conformance checks for runner adapter authors."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from lnprototestv2 import PeerSession, Runner
from lnprototestv2.codecs import bolt1

RunnerFactory = Callable[[], Runner]


@dataclass(frozen=True)
class RunnerContractResult:
    """Result summary returned by the full runner contract helper."""

    init_message: bolt1.Init
    session_names: tuple[str, str]
    sessions_cleaned: bool


def assert_runner_contract(factory: RunnerFactory) -> RunnerContractResult:
    """Run the experimental minimum conformance suite for a runner adapter."""
    init_message = assert_init_smoke(factory)
    session_names = assert_multi_session_isolation(factory)
    sessions_cleaned = assert_disconnect_cleanup(factory)
    return RunnerContractResult(
        init_message=init_message,
        session_names=session_names,
        sessions_cleaned=sessions_cleaned,
    )


def assert_init_smoke(
    factory: RunnerFactory,
    *,
    peer_name: str = "03",
    reply_message: bolt1.Init | None = None,
) -> bolt1.Init:
    """Check that one peer session can exchange a BOLT1-style init message."""
    runner = factory()
    runner.start()
    try:
        session = runner.connect(peer_name)
        received = session.recv(bolt1.Init, timeout_seconds=10)
        session.send(_reply_message(reply_message))
        return received
    finally:
        runner.stop()


def assert_multi_session_isolation(
    factory: RunnerFactory,
    *,
    first_name: str = "03",
    second_name: str = "04",
    reply_message: bolt1.Init | None = None,
) -> tuple[str, str]:
    """Check that distinct peer names produce distinct live session owners."""
    runner = factory()
    runner.start()
    try:
        first = runner.connect(first_name)
        second = runner.connect(second_name)

        _assert_distinct_sessions(
            first=first,
            second=second,
            first_name=first_name,
            second_name=second_name,
            runner=runner,
        )

        first.recv(bolt1.Init, timeout_seconds=10)
        second.recv(bolt1.Init, timeout_seconds=10)
        first.send(_reply_message(reply_message))
        second.send(_reply_message(reply_message))

        return _session_name(first), _session_name(second)
    finally:
        runner.stop()


def assert_disconnect_cleanup(
    factory: RunnerFactory,
    *,
    peer_name: str = "03",
) -> bool:
    """Check that explicit disconnect followed by runner stop leaves no sessions."""
    runner = factory()
    runner.start()
    stopped = False
    try:
        session = runner.connect(peer_name)
        session.disconnect()
        runner.stop()
        stopped = True
        if runner.sessions != {}:
            msg = "runner.stop() must clear disconnected sessions"
            raise AssertionError(msg)
        return True
    finally:
        if not stopped:
            runner.stop()


def _assert_distinct_sessions(
    *,
    first: PeerSession,
    second: PeerSession,
    first_name: str,
    second_name: str,
    runner: Runner,
) -> None:
    if first is second:
        msg = "runner.connect() must return a distinct PeerSession per peer name"
        raise AssertionError(msg)
    if runner.sessions.get(first_name) is not first:
        msg = f"runner.sessions[{first_name!r}] must own the first session"
        raise AssertionError(msg)
    if runner.sessions.get(second_name) is not second:
        msg = f"runner.sessions[{second_name!r}] must own the second session"
        raise AssertionError(msg)


def _reply_message(message: bolt1.Init | None) -> bolt1.Init:
    return message or bolt1.Init(globalfeatures=b"", features=b"")


def _session_name(session: PeerSession) -> str:
    return session.name
