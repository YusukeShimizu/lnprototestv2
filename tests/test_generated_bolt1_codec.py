from __future__ import annotations

import subprocess
import sys

import pytest

from lnprototestv2.codecs import bolt1
from lnprototestv2.core import ProtocolError


def test_generated_codec_round_trips_bolt1_init() -> None:
    codec = bolt1.GeneratedBolt1Codec()

    payload = codec.encode(bolt1.Init(globalfeatures=b"", features=b""))
    decoded = codec.decode(payload)

    assert payload.hex() == "001000000000"
    assert decoded == bolt1.Init()


def test_generated_codec_encodes_bolt1_control_messages() -> None:
    codec = bolt1.GeneratedBolt1Codec()

    ping = codec.encode(bolt1.Ping(num_pong_bytes=4, ignored=b"\x00\x00"))
    pong = codec.encode(bolt1.Pong(ignored=b"\x00\x00\x00\x00"))

    assert ping.hex() == "0012000400020000"
    assert pong.hex() == "0013000400000000"


@pytest.mark.parametrize(
    ("message_class", "message_type"),
    [
        (bolt1.PeerStorage, "0007"),
        (bolt1.PeerStorageRetrieval, "0009"),
    ],
)
def test_generated_codec_round_trips_peer_storage_messages(
    message_class: type[bolt1.PeerStorage | bolt1.PeerStorageRetrieval],
    message_type: str,
) -> None:
    codec = bolt1.GeneratedBolt1Codec()

    payload = codec.encode(message_class(blob=b"abc"))
    decoded = codec.decode(payload)

    assert payload.hex() == f"{message_type}0003616263"
    assert decoded == message_class(blob=b"abc")


@pytest.mark.parametrize(
    "message_class",
    [bolt1.PeerStorage, bolt1.PeerStorageRetrieval],
)
def test_generated_codec_accepts_max_peer_storage_blob(
    message_class: type[bolt1.PeerStorage | bolt1.PeerStorageRetrieval],
) -> None:
    codec = bolt1.GeneratedBolt1Codec()

    payload = codec.encode(message_class(blob=bytes(65_531)))

    assert len(payload) == 65_535


@pytest.mark.parametrize(
    "message_class",
    [bolt1.PeerStorage, bolt1.PeerStorageRetrieval],
)
def test_generated_codec_rejects_oversized_peer_storage_blob(
    message_class: type[bolt1.PeerStorage | bolt1.PeerStorageRetrieval],
) -> None:
    codec = bolt1.GeneratedBolt1Codec()

    with pytest.raises(ValueError, match="exceeds maximum Lightning message payload"):
        codec.encode(message_class(blob=bytes(65_532)))


def test_generated_codec_rejects_invalid_lengths() -> None:
    codec = bolt1.GeneratedBolt1Codec()

    with pytest.raises(ProtocolError, match="length exceeds payload"):
        codec.decode(bytes.fromhex("00130004"))


@pytest.mark.parametrize("message_type", ["0007", "0009"])
def test_generated_codec_rejects_truncated_peer_storage_blob(
    message_type: str,
) -> None:
    codec = bolt1.GeneratedBolt1Codec()

    with pytest.raises(ProtocolError, match="length exceeds payload"):
        codec.decode(bytes.fromhex(f"{message_type}0004abcd"))


def test_generated_codec_rejects_oversized_decoded_payload() -> None:
    codec = bolt1.GeneratedBolt1Codec()

    with pytest.raises(
        ProtocolError, match="exceeds maximum Lightning message payload"
    ):
        codec.decode(bytes.fromhex("0013") + bytes(65_534))


def test_generated_codec_accepts_init_tlv_suffix() -> None:
    codec = bolt1.GeneratedBolt1Codec()

    decoded = codec.decode(bytes.fromhex("00100000000001020304"))

    assert decoded == bolt1.Init(tlvs=bytes.fromhex("01020304"))


def test_generated_codec_round_trips_init_tlv_suffix() -> None:
    codec = bolt1.GeneratedBolt1Codec()

    payload = codec.encode(
        bolt1.Init(
            globalfeatures=b"",
            features=b"",
            tlvs=bytes.fromhex("01020304"),
        )
    )
    decoded = codec.decode(payload)

    assert payload.hex() == "00100000000001020304"
    assert decoded == bolt1.Init(tlvs=bytes.fromhex("01020304"))


def test_generated_codec_file_is_up_to_date() -> None:
    subprocess.run(
        [sys.executable, "-m", "codecgen", "codecs", "--check"],
        check=True,
    )
