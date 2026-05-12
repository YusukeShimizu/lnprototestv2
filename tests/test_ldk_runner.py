from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from lnprototestv2.codecs import bolt1
from lnprototestv2.core import ProtocolError
from lnprototestv2.regtest import RegtestBitcoinChain
from lnprototestv2.runners.ldk import (
    LdkSampleNodeAdapter,
    LdkSamplePeerSession,
    build_ldk_close_channel_command,
    build_ldk_sample_command,
    parse_ldk_node_id,
    resolve_ldk_sample_binary,
    write_ldk_keys_seed,
)
from lnprototestv2.transport.bolt8 import Bolt8TransportClient

if TYPE_CHECKING:
    from pathlib import Path


def test_resolve_ldk_sample_binary_prefers_explicit_binary(tmp_path: Path) -> None:
    binary = _executable(tmp_path / "ldk-sample")

    resolved = resolve_ldk_sample_binary({"LNPTV2_LDK_SAMPLE_BIN": str(binary)})

    assert resolved == binary


def test_resolve_ldk_sample_binary_accepts_source_root(tmp_path: Path) -> None:
    binary = _executable(tmp_path / "target" / "debug" / "ldk-sample")

    resolved = resolve_ldk_sample_binary({"LNPTV2_LDK_SAMPLE_SRC": str(tmp_path)})

    assert resolved == binary


def test_resolve_ldk_sample_binary_accepts_legacy_ldk_src(tmp_path: Path) -> None:
    binary = _executable(tmp_path / "target" / "debug" / "ldk-sample")

    resolved = resolve_ldk_sample_binary({"LDK_SRC": str(tmp_path)})

    assert resolved == binary


def test_resolve_ldk_sample_binary_reports_missing_configuration() -> None:
    with pytest.raises(RuntimeError, match="set LNPTV2_LDK_SAMPLE_BIN"):
        resolve_ldk_sample_binary({})


def test_parse_ldk_node_id_from_startup_line() -> None:
    node_id = "02" + "ab" * 32

    parsed = parse_ldk_node_id(f"Local Node ID is {node_id.upper()}.\n")

    assert parsed == node_id


def test_write_ldk_keys_seed_uses_deterministic_zero_seed(tmp_path: Path) -> None:
    seed_path = write_ldk_keys_seed(tmp_path)

    assert seed_path == tmp_path / ".ldk" / "keys_seed"
    assert seed_path.read_bytes() == bytes(32)


def test_build_ldk_sample_command_matches_sample_runner_shape(tmp_path: Path) -> None:
    chain = RegtestBitcoinChain(bitcoind_path="/bin/echo", work_dir=tmp_path / "btc")
    ldk_sample_path = tmp_path / "ldk-sample"

    command = build_ldk_sample_command(
        ldk_sample_path=ldk_sample_path,
        chain=chain,
        storage_dir=tmp_path / "ldk",
        listen_port=9735,
    )

    assert command[:5] == [
        str(ldk_sample_path),
        f"{chain.rpc_user}:{chain.rpc_password}@127.0.0.1:{chain.rpc_port}",
        str(tmp_path / "ldk"),
        "9735",
        "regtest",
    ]
    assert command[5].count("/") == 5


def test_build_ldk_close_channel_command_matches_sample_cli() -> None:
    command = build_ldk_close_channel_command(
        channel_id=bytes.fromhex("11" * 32),
        peer_pubkey="02" + "22" * 32,
    )

    assert command == f"closechannel {'11' * 32} {'02' + '22' * 32}\n"


def test_ldk_peer_session_adds_legacy_runner_default_features() -> None:
    client = _RecordingTransportClient()
    session = LdkSamplePeerSession(
        name="03",
        codec=bolt1.GeneratedBolt1Codec(),
        client=client,
        session_id="session",
    )

    session.send(bolt1.Init(globalfeatures=b"", features=b""))

    assert _decoded_features(client) == [0x20, 0x00, 0x00, 0x00, 0x51, 0x01]


def test_ldk_peer_session_preserves_existing_init_feature_bits() -> None:
    client = _RecordingTransportClient()
    session = LdkSamplePeerSession(
        name="03",
        codec=bolt1.GeneratedBolt1Codec(),
        client=client,
        session_id="session",
    )

    session.send(bolt1.Init(globalfeatures=b"", features=bytes.fromhex("100000")))

    assert _decoded_features(client) == [0x20, 0x00, 0x00, 0x10, 0x51, 0x01]


def test_ldk_sample_node_reports_peer_storage_as_unsupported(tmp_path: Path) -> None:
    chain = RegtestBitcoinChain(bitcoind_path="/bin/echo", work_dir=tmp_path / "btc")
    node = LdkSampleNodeAdapter(
        ldk_sample_path=tmp_path / "ldk-sample",
        chain=chain,
        work_dir=tmp_path / "ldk",
        transport_client=Bolt8TransportClient(command=["false"]),
    )

    assert node.capabilities().supports("channel_harness") is True
    assert node.capabilities().supports("peer_storage") is False

    with pytest.raises(ProtocolError, match="does not support peer_storage"):
        node.prepare_peer_storage("03")

    with pytest.raises(ProtocolError, match="does not support peer_storage"):
        node.stored_peer_storage("03")


def _executable(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n", encoding="utf-8")
    path.chmod(0o755)
    return path


class _RecordingTransportClient(Bolt8TransportClient):
    def __init__(self) -> None:
        super().__init__(command=["false"])
        self.raw_payload: bytes | None = None

    def send_raw(self, session_id: str, payload: bytes) -> None:
        assert session_id == "session"
        self.raw_payload = payload


def _decoded_features(client: _RecordingTransportClient) -> list[int]:
    assert client.raw_payload is not None
    message = bolt1.GeneratedBolt1Codec().decode(client.raw_payload)
    assert isinstance(message, bolt1.Init)
    return list(message.features)
