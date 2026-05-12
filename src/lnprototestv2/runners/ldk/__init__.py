"""LDK sample runner adapter for live BOLT smoke tests."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from queue import Empty, Queue
from re import Pattern
from threading import Thread
from typing import TYPE_CHECKING, TextIO, cast

from lnprototestv2.codecs import bolt1, bolt2
from lnprototestv2.codecs.composite import GeneratedLightningCodec
from lnprototestv2.core import (
    BoltMessage,
    CapabilitySet,
    MessageCodec,
    NodeAdapter,
    PeerSession,
    ProtocolError,
    Runner,
)
from lnprototestv2.regtest import RegtestBitcoinChain, choose_tcp_port
from lnprototestv2.rust_primitives import RustPrimitiveClient
from lnprototestv2.testing import OpenedChannel
from lnprototestv2.transport.bolt8 import Bolt8PeerSession, Bolt8TransportClient

if TYPE_CHECKING:
    from collections.abc import Mapping

_FUNDING_SATOSHIS = 100_000
_FEERATE_PER_KW = 253
_LOCAL_DUST_LIMIT_SATOSHIS = 546
_LOCAL_CHANNEL_RESERVE_SATOSHIS = 9_998
_LOCAL_TO_SELF_DELAY = 5
_MAX_ACCEPTED_HTLCS = 483
_TEMPORARY_CHANNEL_ID = bytes(32)
_REGTEST_CHAIN_HASH = bytes.fromhex(
    "06226e46111a0b59caaf126043eb5bbf28c34f3a5e332a1fc7b2b73cf188910f"
)
_LOCAL_FUNDING_SECRET = f"{0x20:064x}"
_LOCAL_REVOCATION_SECRET = f"{0x21:064x}"
_LOCAL_PAYMENT_SECRET = f"{0x22:064x}"
_LOCAL_DELAYED_PAYMENT_SECRET = f"{0x23:064x}"
_LOCAL_HTLC_SECRET = f"{0x24:064x}"
_LOCAL_SHACHAIN_SEED = "22" * 32
_STATIC_REMOTEKEY_CHANNEL_TYPE_TLV = bytes.fromhex("01021000")
_FIXED_CHANNEL_SECRETS = (
    "0000000000000000000000000000000000000000000000000000000000000010/"
    "0000000000000000000000000000000000000000000000000000000000000011/"
    "0000000000000000000000000000000000000000000000000000000000000012/"
    "0000000000000000000000000000000000000000000000000000000000000013/"
    "0000000000000000000000000000000000000000000000000000000000000014/"
    "FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF"
)
_ZERO_KEYS_SEED = bytes(32)
_LDK_REQUIRED_INIT_FEATURE_BITS = (0, 8, 12, 14, 45)
_NODE_ID_PATTERN: Pattern[str] = re.compile(
    r"\bLocal Node ID is (?P<node_id>[0-9A-Fa-f]{66})\."
)


@dataclass(frozen=True)
class _LdkOpenedChannelState:
    funding_txid: str
    funding_output_index: int
    funding_satoshis: int
    local_funding_pubkey: str
    remote_funding_pubkey: str


def resolve_ldk_sample_binary(
    environ: Mapping[str, str] | None = None,
) -> Path:
    """Resolve the external ldk-sample binary from supported environment vars."""
    env = os.environ if environ is None else environ
    explicit_binary = env.get("LNPTV2_LDK_SAMPLE_BIN")
    if explicit_binary:
        return _require_executable(
            Path(explicit_binary).expanduser(),
            source="LNPTV2_LDK_SAMPLE_BIN",
        )

    source_root = env.get("LNPTV2_LDK_SAMPLE_SRC") or env.get("LDK_SRC")
    if source_root:
        binary = Path(source_root).expanduser() / "target" / "debug" / "ldk-sample"
        return _require_executable(
            binary,
            source="LNPTV2_LDK_SAMPLE_SRC or LDK_SRC",
        )

    message = (
        "ldk-sample is required; set LNPTV2_LDK_SAMPLE_BIN or LNPTV2_LDK_SAMPLE_SRC"
    )
    raise RuntimeError(message)


def parse_ldk_node_id(line: str) -> str | None:
    """Parse the ldk-sample startup line that reports the node id."""
    match = _NODE_ID_PATTERN.search(line)
    if match is None:
        return None
    return match.group("node_id").lower()


def write_ldk_keys_seed(storage_dir: Path) -> Path:
    """Write the deterministic ldk-sample node seed used by the live runner."""
    ldk_dir = storage_dir / ".ldk"
    ldk_dir.mkdir(parents=True, exist_ok=True)
    seed_path = ldk_dir / "keys_seed"
    seed_path.write_bytes(_ZERO_KEYS_SEED)
    return seed_path


def build_ldk_sample_command(
    *,
    ldk_sample_path: Path,
    chain: RegtestBitcoinChain,
    storage_dir: Path,
    listen_port: int,
) -> list[str]:
    """Build the ldk-sample command line used by the live runner."""
    return [
        str(ldk_sample_path),
        f"{chain.rpc_user}:{chain.rpc_password}@127.0.0.1:{chain.rpc_port}",
        str(storage_dir),
        str(listen_port),
        "regtest",
        _FIXED_CHANNEL_SECRETS,
    ]


def build_ldk_close_channel_command(
    *,
    channel_id: bytes,
    peer_pubkey: str,
) -> str:
    """Build the interactive ldk-sample command for cooperative close."""
    return f"closechannel {channel_id.hex()} {peer_pubkey}\n"


class LdkSampleNodeAdapter(NodeAdapter):
    """Start ldk-sample and open isolated transport sessions."""

    def __init__(
        self,
        *,
        ldk_sample_path: Path,
        chain: RegtestBitcoinChain,
        work_dir: Path,
        transport_client: Bolt8TransportClient,
        timeout_seconds: float = 30.0,
    ) -> None:
        """Create an ldk-sample lifecycle manager."""
        self.ldk_sample_path = ldk_sample_path
        self.chain = chain
        self.work_dir = work_dir
        self.transport_client = transport_client
        self.timeout_seconds = timeout_seconds
        self.listen_port = choose_tcp_port(
            excluded={self.chain.rpc_port, self.chain.p2p_port},
        )
        self._proc: subprocess.Popen[str] | None = None
        self._node_id: str | None = None
        self._stdout: TextIO | None = None
        self._stderr: TextIO | None = None
        self._stdout_queue: Queue[str] | None = None
        self._startup_stdout: list[str] = []
        self._opened_channels: dict[bytes, _LdkOpenedChannelState] = {}

    def start(self) -> None:
        """Start ldk-sample and wait until it reports its node id."""
        if self._proc is not None:
            return
        self.work_dir.mkdir(parents=True, exist_ok=True)
        write_ldk_keys_seed(self.work_dir)
        self._startup_stdout = []
        self._stderr = (self.work_dir / "ldk-sample.stderr").open(
            "w",
            encoding="utf-8",
        )
        self._proc = subprocess.Popen(
            build_ldk_sample_command(
                ldk_sample_path=self.ldk_sample_path,
                chain=self.chain,
                storage_dir=self.work_dir,
                listen_port=self.listen_port,
            ),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._stderr,
            text=True,
            start_new_session=True,
        )
        self._stdout = cast("TextIO", self._proc.stdout)
        self._stdout_queue = Queue()
        Thread(
            target=_enqueue_stdout,
            args=(self._stdout, self._stdout_queue),
            daemon=True,
        ).start()
        try:
            self._node_id = self._read_node_id_from_stdout()
        except Exception:
            self.stop()
            raise

    def stop(self) -> None:
        """Stop ldk-sample and the shared transport sidecar."""
        process = self._proc
        if process is None:
            self.transport_client.shutdown()
            return
        stdin = process.stdin
        try:
            if stdin is not None and not stdin.closed:
                stdin.write("exit\n")
                stdin.flush()
        except BrokenPipeError:
            process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        self._proc = None
        self._node_id = None
        self._opened_channels.clear()
        self._close_logs()
        self.transport_client.shutdown()

    def restart(self) -> None:
        """Restart ldk-sample."""
        self.stop()
        self.start()

    def open_session(self, name: str, codec: MessageCodec) -> PeerSession:
        """Open an isolated raw transport session to ldk-sample."""
        if self._node_id is None:
            message = "LDK sample node id is not available"
            raise RuntimeError(message)
        session_id = self.transport_client.connect(
            local_privkey=name.rjust(64, "0"),
            remote_pubkey=self._node_id,
            host="127.0.0.1",
            port=self.listen_port,
        )
        return LdkSamplePeerSession(
            name=name,
            codec=codec,
            client=self.transport_client,
            session_id=session_id,
        )

    def capabilities(self) -> CapabilitySet:
        """Return a minimal capability set for the smoke runner."""
        return CapabilitySet(extensions={"channel_harness": True})

    def prepare_peer_storage(self, peer_name: str) -> None:
        """Report unsupported peer storage behavior for ldk-sample."""
        del peer_name
        message = "LDK sample runner does not support peer_storage yet"
        raise ProtocolError(message)

    def stored_peer_storage(self, peer_name: str) -> bytes | None:
        """Report unsupported peer storage behavior for ldk-sample."""
        del peer_name
        message = "LDK sample runner does not support peer_storage yet"
        raise ProtocolError(message)

    def prepare_opened_channel(
        self,
        runner: Runner,
        channel: OpenedChannel,
    ) -> OpenedChannel:
        """Prepare a confirmed channel for a live BOLT2 close test."""
        session = runner.sessions.get(channel.peer_name)
        if session is None:
            message = f"no active session for peer {channel.peer_name!r}"
            raise ProtocolError(message)

        self._ensure_spendable_wallet_balance()
        primitive = RustPrimitiveClient()
        try:
            local_keys = primitive.bolt2_keyset_material(
                funding_secret_key=_LOCAL_FUNDING_SECRET,
                revocation_secret_key=_LOCAL_REVOCATION_SECRET,
                payment_secret_key=_LOCAL_PAYMENT_SECRET,
                delayed_payment_secret_key=_LOCAL_DELAYED_PAYMENT_SECRET,
                htlc_secret_key=_LOCAL_HTLC_SECRET,
                shachain_seed=_LOCAL_SHACHAIN_SEED,
            )
            session.send(
                bolt2.OpenChannel(
                    chain_hash=_REGTEST_CHAIN_HASH,
                    temporary_channel_id=_TEMPORARY_CHANNEL_ID,
                    funding_satoshis=_FUNDING_SATOSHIS,
                    push_msat=0,
                    dust_limit_satoshis=_LOCAL_DUST_LIMIT_SATOSHIS,
                    max_htlc_value_in_flight_msat=_FUNDING_SATOSHIS * 1000,
                    channel_reserve_satoshis=_LOCAL_CHANNEL_RESERVE_SATOSHIS,
                    htlc_minimum_msat=0,
                    feerate_per_kw=_FEERATE_PER_KW,
                    to_self_delay=_LOCAL_TO_SELF_DELAY,
                    max_accepted_htlcs=_MAX_ACCEPTED_HTLCS,
                    funding_pubkey=bytes.fromhex(local_keys.funding_pubkey),
                    revocation_basepoint=bytes.fromhex(local_keys.revocation_basepoint),
                    payment_basepoint=bytes.fromhex(local_keys.payment_basepoint),
                    delayed_payment_basepoint=bytes.fromhex(
                        local_keys.delayed_payment_basepoint
                    ),
                    htlc_basepoint=bytes.fromhex(local_keys.htlc_basepoint),
                    first_per_commitment_point=bytes.fromhex(
                        local_keys.first_per_commitment_point
                    ),
                    channel_flags=b"\x00",
                    tlvs=_STATIC_REMOTEKEY_CHANNEL_TYPE_TLV,
                ),
            )
            accept = self._recv_accept_channel(session)
            remote_funding_pubkey = accept.funding_pubkey.hex()
            remote_payment_basepoint = accept.payment_basepoint.hex()
            remote_first_per_commitment_point = accept.first_per_commitment_point.hex()
            remote_dust_limit = accept.dust_limit_satoshis
            minimum_depth = accept.minimum_depth
            funding_script = primitive.funding_script(
                local_funding_pubkey=local_keys.funding_pubkey,
                remote_funding_pubkey=remote_funding_pubkey,
            )
            funding_txid_display, funding_output_index = self.chain.fund_witness_script(
                witness_script=funding_script.witness_script,
                script_pubkey=funding_script.script_pubkey,
                amount_satoshis=_FUNDING_SATOSHIS,
            )
            funding_txid = bytes.fromhex(funding_txid_display)[::-1].hex()
            channel_id = primitive.legacy_channel_id(
                funding_txid=funding_txid,
                funding_output_index=funding_output_index,
            )
            signature = primitive.funding_created_signature(
                funding_txid=funding_txid,
                funding_output_index=funding_output_index,
                funding_satoshis=_FUNDING_SATOSHIS,
                local_amount_msat=_FUNDING_SATOSHIS * 1000,
                remote_dust_limit_satoshis=remote_dust_limit,
                feerate_per_kw=_FEERATE_PER_KW,
                local_funding_secret_key=_LOCAL_FUNDING_SECRET,
                local_payment_secret_key=_LOCAL_PAYMENT_SECRET,
                local_funding_pubkey=local_keys.funding_pubkey,
                remote_funding_pubkey=remote_funding_pubkey,
                local_payment_basepoint=local_keys.payment_basepoint,
                remote_payment_basepoint=remote_payment_basepoint,
                remote_per_commitment_point=remote_first_per_commitment_point,
                option_static_remotekey=True,
            )
            session.send(
                bolt2.FundingCreated(
                    temporary_channel_id=_TEMPORARY_CHANNEL_ID,
                    funding_txid=bytes.fromhex(funding_txid),
                    funding_output_index=funding_output_index,
                    signature=bytes.fromhex(signature),
                )
            )
            funding_signed = session.recv(bolt2.FundingSigned, timeout_seconds=10.0)
            expected_channel_id = bytes.fromhex(channel_id)
            if funding_signed.channel_id != expected_channel_id:
                message = (
                    "LDK funding_signed channel_id mismatch: "
                    f"{funding_signed.channel_id.hex()} != {channel_id}"
                )
                raise ProtocolError(message)
            self.chain.mine_blocks(max(1, minimum_depth))
            channel_ready = session.recv(bolt2.ChannelReady, timeout_seconds=30.0)
            if channel_ready.channel_id != expected_channel_id:
                message = (
                    "LDK channel_ready channel_id mismatch: "
                    f"{channel_ready.channel_id.hex()} != {channel_id}"
                )
                raise ProtocolError(message)
            self._opened_channels[expected_channel_id] = _LdkOpenedChannelState(
                funding_txid=funding_txid,
                funding_output_index=funding_output_index,
                funding_satoshis=_FUNDING_SATOSHIS,
                local_funding_pubkey=local_keys.funding_pubkey,
                remote_funding_pubkey=remote_funding_pubkey,
            )
            session.send(
                bolt2.ChannelReady(
                    channel_id=expected_channel_id,
                    second_per_commitment_point=bytes.fromhex(
                        local_keys.second_per_commitment_point
                    ),
                ),
            )
            return OpenedChannel(
                peer_name=channel.peer_name,
                channel_id=expected_channel_id,
                shutdown_scriptpubkey=channel.shutdown_scriptpubkey,
            )
        finally:
            primitive.shutdown()

    def _recv_accept_channel(self, session: PeerSession) -> bolt2.AcceptChannel:
        for _ in range(8):
            message = session.recv(timeout_seconds=10.0)
            if isinstance(message, bolt2.AcceptChannel):
                return message
            if isinstance(message, bolt1.Ping):
                session.send(bolt1.Pong(ignored=bytes(message.num_pong_bytes)))
                continue
            error_message = (
                f"expected message 'AcceptChannel', received {message.message_name!r}"
            )
            raise ProtocolError(error_message)
        error_message = "did not receive 'AcceptChannel'"
        raise ProtocolError(error_message)

    def request_node_close(self, channel: OpenedChannel) -> None:
        """Ask ldk-sample to initiate cooperative close for one opened channel."""
        peer_id = _peer_id_for_session_name(channel.peer_name)
        self._write_command(
            build_ldk_close_channel_command(
                channel_id=channel.channel_id,
                peer_pubkey=peer_id,
            )
        )

    def closing_signed_signature(
        self,
        channel: OpenedChannel,
        fee_satoshis: int,
    ) -> bytes:
        """Sign the peer-side initial cooperative close fee offer."""
        state = self._opened_channels.get(channel.channel_id)
        if state is None:
            message = f"no LDK channel state for {channel.channel_id.hex()}"
            raise ProtocolError(message)
        primitive = RustPrimitiveClient()
        try:
            signature = primitive.closing_signed_signature(
                funding_txid=state.funding_txid,
                funding_output_index=state.funding_output_index,
                funding_satoshis=state.funding_satoshis,
                fee_satoshis=fee_satoshis,
                local_funding_secret_key=_LOCAL_FUNDING_SECRET,
                local_funding_pubkey=state.local_funding_pubkey,
                remote_funding_pubkey=state.remote_funding_pubkey,
                local_shutdown_scriptpubkey=channel.shutdown_scriptpubkey.hex(),
            )
        finally:
            primitive.shutdown()
        return bytes.fromhex(signature)

    def _read_node_id_from_stdout(self) -> str:
        stdout_queue = self._stdout_queue
        if stdout_queue is None:
            message = "LDK sample stdout queue is not available"
            raise RuntimeError(message)
        deadline = time.monotonic() + self.timeout_seconds
        while time.monotonic() < deadline:
            try:
                line = stdout_queue.get(timeout=0.1)
            except Empty:
                if self._proc is not None and self._proc.poll() is not None:
                    message = self._startup_failure_message(
                        "ldk-sample exited before node id was reported"
                    )
                    raise RuntimeError(message) from None
                continue
            self._startup_stdout.append(line.rstrip("\n"))
            node_id = parse_ldk_node_id(line)
            if node_id is not None:
                return node_id
        message = self._startup_failure_message(
            "ldk-sample did not report a node id before timeout"
        )
        raise RuntimeError(message)

    def _ensure_spendable_wallet_balance(self) -> None:
        minimum_height = 101
        current_height = self.chain.block_height()
        if current_height < minimum_height:
            self.chain.mine_blocks(minimum_height - current_height)

    def _write_command(self, command: str) -> None:
        process = self._proc
        if process is None or process.stdin is None:
            message = "ldk-sample process is not running"
            raise RuntimeError(message)
        if process.poll() is not None:
            message = self._startup_failure_message("ldk-sample is no longer running")
            raise RuntimeError(message)
        try:
            process.stdin.write(command)
            process.stdin.flush()
        except BrokenPipeError as exc:
            message = self._startup_failure_message("ldk-sample command pipe closed")
            raise RuntimeError(message) from exc

    def _startup_failure_message(self, summary: str) -> str:
        exit_code = None if self._proc is None else self._proc.poll()
        chunks = [f"{summary}; exit={exit_code}"]
        if self._startup_stdout:
            chunks.append("stdout:\n" + "\n".join(self._startup_stdout[-40:]))
        stderr_path = self.work_dir / "ldk-sample.stderr"
        if stderr_path.exists():
            chunks.append(
                "stderr:\n" + stderr_path.read_text(encoding="utf-8", errors="replace")
            )
        log_path = self.work_dir / ".ldk" / "logs" / "logs.txt"
        if log_path.exists():
            lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
            chunks.append("ldk log tail:\n" + "\n".join(lines[-40:]))
        return "\n".join(chunks)

    def _close_logs(self) -> None:
        for handle in (self._stdout, self._stderr):
            if handle is not None:
                handle.close()
        self._stdout = None
        self._stderr = None
        self._stdout_queue = None


class LdkSampleRunner(Runner):
    """Convenience Runner wired to local regtest ldk-sample."""

    @classmethod
    def from_env(cls, *, work_dir: Path | None = None) -> LdkSampleRunner:
        """Build an LDK sample runner from environment variables."""
        bitcoind_path = os.environ.get("LNPTV2_BITCOIND") or shutil.which("bitcoind")
        if bitcoind_path is None:
            message = "bitcoind is required; set LNPTV2_BITCOIND"
            raise RuntimeError(message)
        root = work_dir or Path(
            os.environ.get("LNPTV2_WORKDIR", tempfile.mkdtemp(prefix="lnptv2-ldk-"))
        )
        chain = RegtestBitcoinChain(
            bitcoind_path=bitcoind_path,
            work_dir=root / "bitcoin",
        )
        transport_client = Bolt8TransportClient()
        node = LdkSampleNodeAdapter(
            ldk_sample_path=resolve_ldk_sample_binary(),
            chain=chain,
            work_dir=root / "ldk",
            transport_client=transport_client,
        )
        return cls(node=node, chain=chain, codec=GeneratedLightningCodec())


class LdkSamplePeerSession(Bolt8PeerSession):
    """BOLT8 session that advertises the features required by ldk-sample."""

    def send(self, message: BoltMessage) -> None:
        """Encode and send one Lightning message."""
        if isinstance(message, bolt1.Init):
            message = bolt1.Init(
                globalfeatures=message.globalfeatures,
                features=_with_ldk_required_init_features(message.features),
                tlvs=message.tlvs,
            )
        super().send(message)


def _require_executable(path: Path, *, source: str) -> Path:
    if not path.exists():
        message = f"{source} points to missing ldk-sample binary: {path}"
        raise RuntimeError(message)
    if not path.is_file():
        message = f"{source} must point to an ldk-sample binary file: {path}"
        raise RuntimeError(message)
    if not os.access(path, os.X_OK):
        message = f"{source} points to a non-executable ldk-sample binary: {path}"
        raise RuntimeError(message)
    return path


def _enqueue_stdout(stdout: TextIO, output_queue: Queue[str]) -> None:
    for line in stdout:
        output_queue.put(line)


def _peer_id_for_session_name(name: str) -> str:
    client = RustPrimitiveClient()
    try:
        return client.derive_public_key(name.rjust(64, "0"))
    finally:
        client.shutdown()


def _with_ldk_required_init_features(value: object) -> bytes:
    raw = _feature_bytes(value)
    byte_count = max(
        len(raw),
        (max(_LDK_REQUIRED_INIT_FEATURE_BITS) + 8) // 8,
    )
    merged = bytearray(byte_count)
    if raw:
        merged[-len(raw) :] = raw
    for bit_number in _LDK_REQUIRED_INIT_FEATURE_BITS:
        merged[byte_count - 1 - bit_number // 8] |= 1 << (bit_number % 8)
    return bytes(merged).lstrip(b"\x00")


def _feature_bytes(value: object) -> bytes:
    if value is None or value == "":
        return b""
    if isinstance(value, bytes):
        return value
    if isinstance(value, bytearray):
        return bytes(value)
    if isinstance(value, str):
        return bytes.fromhex(value)
    if isinstance(value, list | tuple):
        return bytes(value)
    message = f"init features cannot be encoded as bytes: {value!r}"
    raise TypeError(message)
