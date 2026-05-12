from __future__ import annotations

import subprocess
import sys

from lnprototestv2.codecs import bolt2, bolt7
from lnprototestv2.codecs.composite import GeneratedLightningCodec


def test_generated_codec_round_trips_bolt2_shutdown() -> None:
    codec = bolt2.GeneratedBolt2Codec()

    payload = codec.encode(
        bolt2.Shutdown(
            channel_id=bytes.fromhex("11" * 32),
            scriptpubkey=bytes.fromhex("0014") + bytes.fromhex("22" * 20),
        )
    )
    decoded = codec.decode(payload)

    assert payload.hex() == "0026" + ("11" * 32) + "0016" + "0014" + ("22" * 20)
    assert decoded == bolt2.Shutdown(
        channel_id=bytes.fromhex("11" * 32),
        scriptpubkey=bytes.fromhex("0014") + bytes.fromhex("22" * 20),
    )


def test_generated_codec_round_trips_bolt2_closing_signed() -> None:
    codec = bolt2.GeneratedBolt2Codec()

    payload = codec.encode(
        bolt2.ClosingSigned(
            channel_id=bytes.fromhex("11" * 32),
            fee_satoshis=253,
            signature=bytes.fromhex("55" * 64),
        )
    )
    decoded = codec.decode(payload)

    assert payload.startswith(bytes.fromhex("0027" + ("11" * 32)))
    assert decoded == bolt2.ClosingSigned(
        channel_id=bytes.fromhex("11" * 32),
        fee_satoshis=253,
        signature=bytes.fromhex("55" * 64),
    )


def test_generated_bolt2_codec_file_is_up_to_date() -> None:
    subprocess.run(
        [sys.executable, "-m", "codecgen", "codecs", "--check"],
        check=True,
    )


def test_composite_codec_decodes_generated_channel_update() -> None:
    codec = GeneratedLightningCodec()

    payload = codec.encode(
        bolt7.ChannelUpdate(
            signature=bytes.fromhex("11" * 64),
            chain_hash=bytes.fromhex("22" * 32),
            short_channel_id=bytes.fromhex("33" * 8),
            timestamp=42,
            message_flags=b"\x00",
            channel_flags=b"\x01",
            cltv_expiry_delta=18,
            htlc_minimum_msat=1000,
            fee_base_msat=1,
            fee_proportional_millionths=10,
            htlc_maximum_msat=1_000_000,
        )
    )
    decoded = codec.decode(payload)

    assert isinstance(decoded, bolt7.ChannelUpdate)
    assert decoded.timestamp == 42
    assert decoded.channel_flags == b"\x01"
