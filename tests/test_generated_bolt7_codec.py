from __future__ import annotations

import subprocess
import sys

from lnprototestv2.codecs import bolt7
from lnprototestv2.codecs.composite import GeneratedLightningCodec

_CHAIN_HASH = bytes.fromhex(
    "06226e46111a0b59caaf126043eb5bbf28c34f3a5e332a1fc7b2b73cf188910f"
)
_SHORT_CHANNEL_ID = bytes.fromhex("0000670000010000")
_NODE_ID_1 = bytes.fromhex(
    "02c6047f9441ed7d6d3045406e95c07cd85c778e4b8cef3ca7abac09b95c709ee5"
)
_NODE_ID_2 = bytes.fromhex(
    "02f9308a019258c31049344f85f89d5229b531c845836f99b08601f113bce036f9"
)
_BITCOIN_KEY_1 = bytes.fromhex(
    "03a0434d9e47f3c86235477c7b1ae6ae5d3442d49b1943c2b752a68e2a47e247c7"
)
_BITCOIN_KEY_2 = bytes.fromhex(
    "03d30199d74fb5a22d47b6e054e2f378cedacffcb89904a61d75d0dbd407143e65"
)


def test_generated_codec_round_trips_bolt7_channel_announcement() -> None:
    codec = bolt7.GeneratedBolt7Codec()

    message = bolt7.ChannelAnnouncement(
        node_signature_1=bytes.fromhex("11" * 64),
        node_signature_2=bytes.fromhex("22" * 64),
        bitcoin_signature_1=bytes.fromhex("33" * 64),
        bitcoin_signature_2=bytes.fromhex("44" * 64),
        features=b"",
        chain_hash=_CHAIN_HASH,
        short_channel_id=_SHORT_CHANNEL_ID,
        node_id_1=_NODE_ID_1,
        node_id_2=_NODE_ID_2,
        bitcoin_key_1=_BITCOIN_KEY_1,
        bitcoin_key_2=_BITCOIN_KEY_2,
    )
    payload = codec.encode(message)
    decoded = codec.decode(payload)

    assert payload.startswith(bytes.fromhex("0100") + bytes.fromhex("11" * 64))
    assert decoded == message


def test_generated_codec_round_trips_bolt7_channel_update() -> None:
    codec = bolt7.GeneratedBolt7Codec()

    message = _channel_update_message()
    payload = codec.encode(message)
    decoded = codec.decode(payload)

    assert payload.startswith(bytes.fromhex("0102") + bytes.fromhex("55" * 64))
    assert decoded == message


def test_composite_codec_decodes_structured_channel_update() -> None:
    codec = GeneratedLightningCodec()

    payload = bolt7.GeneratedBolt7Codec().encode(_channel_update_message())
    decoded = codec.decode(payload)

    assert isinstance(decoded, bolt7.ChannelUpdate)
    assert decoded.short_channel_id == _SHORT_CHANNEL_ID


def test_generated_bolt7_codec_file_is_up_to_date() -> None:
    subprocess.run(
        [sys.executable, "-m", "codecgen", "codecs", "--check"],
        check=True,
    )


def _channel_update_message() -> bolt7.ChannelUpdate:
    return bolt7.ChannelUpdate(
        signature=bytes.fromhex("55" * 64),
        chain_hash=_CHAIN_HASH,
        short_channel_id=_SHORT_CHANNEL_ID,
        timestamp=1_700_000_000,
        message_flags=b"\x01",
        channel_flags=b"\x00",
        cltv_expiry_delta=144,
        htlc_minimum_msat=0,
        fee_base_msat=1000,
        fee_proportional_millionths=10,
        htlc_maximum_msat=2_000_000,
    )
