from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from lnprototestv2.codecs import bolt1
from tests.support import complete_init_exchange

if TYPE_CHECKING:
    from lnprototestv2 import Runner

_PONG_RESPONSE_SIZES = [0, 1, 32, 65_531]
_NO_RESPONSE_SIZES = [65_532, 65_535]


@pytest.mark.parametrize("num_pong_bytes", _PONG_RESPONSE_SIZES)
def test_ping_gets_pong_with_requested_payload_size(
    runner: Runner,
    num_pong_bytes: int,
) -> None:
    # BOLT #1:
    # A node receiving `ping`:
    #  - MUST respond with a `pong` whose `byteslen` equals `num_pong_bytes`
    #    when `num_pong_bytes` is less than 65532.
    runner.start()
    try:
        session = runner.connect("03")
        complete_init_exchange(session)

        session.send(bolt1.Ping(num_pong_bytes=num_pong_bytes, ignored=b""))
        response = session.recv(bolt1.Pong)
    finally:
        runner.stop()

    assert len(response.ignored) == num_pong_bytes
    assert set(response.ignored) <= {0}


@pytest.mark.parametrize("num_pong_bytes", _NO_RESPONSE_SIZES)
def test_ping_at_or_above_no_response_threshold_is_ignored(
    runner: Runner,
    num_pong_bytes: int,
) -> None:
    # BOLT #1:
    # A node receiving `ping`:
    #  - MUST ignore the `ping` when `num_pong_bytes` is not less than 65532.
    runner.start()
    try:
        session = runner.connect("03")
        complete_init_exchange(session)

        session.send(bolt1.Ping(num_pong_bytes=num_pong_bytes, ignored=b""))

        session.expect_no_message()
    finally:
        runner.stop()
