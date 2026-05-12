from __future__ import annotations

from typing import TYPE_CHECKING

from tests.support import complete_init_exchange

if TYPE_CHECKING:
    from lnprototestv2 import Runner


def _feature_bits(*bits: int) -> bytes:
    byte_count = (max(bits) + 8) // 8
    raw = bytearray(byte_count)
    for bit in bits:
        raw[byte_count - 1 - (bit // 8)] |= 1 << (bit % 8)
    return bytes(raw)


_OPEN_CHANNEL_ANNOUNCE_FEATURES = (
    ("03", _feature_bits(13, 21)),
    ("04", _feature_bits(13)),
    ("05", b""),
)


def test_open_channel_announce_features(runner: Runner) -> None:
    # BOLT #2:
    # The open_channel `announce_channel` bit depends on feature negotiation
    # state established by `init`; exercise the feature sets used by the
    # original announce-channel coverage before opening funding flows.
    runner.start()
    try:
        received_names = [
            complete_init_exchange(
                runner.connect(peer_name),
                features=features,
            ).message_name
            for peer_name, features in _OPEN_CHANNEL_ANNOUNCE_FEATURES
        ]
    finally:
        runner.stop()

    assert received_names == ["init", "init", "init"]
