"""Core Lightning runner adapter for the first live smoke."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO, cast

from lnprototestv2.codecs import bolt2
from lnprototestv2.codecs.composite import GeneratedLightningCodec
from lnprototestv2.core import (
    CapabilitySet,
    MessageCodec,
    NodeAdapter,
    PeerSession,
    ProtocolError,
    Runner,
)
from lnprototestv2.regtest import RegtestBitcoinChain, choose_tcp_port, wait_until
from lnprototestv2.rust_primitives import RustPrimitiveClient
from lnprototestv2.testing import OpenedChannel
from lnprototestv2.transport.bolt8 import Bolt8PeerSession, Bolt8TransportClient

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


@dataclass(frozen=True)
class _ClnOpenedChannelState:
    funding_txid: str
    funding_output_index: int
    funding_satoshis: int
    local_funding_pubkey: str
    remote_funding_pubkey: str


class ClnNodeAdapter(NodeAdapter):
    """Start CLN and open isolated transport sessions."""

    def __init__(
        self,
        *,
        lightningd_path: str,
        chain: RegtestBitcoinChain,
        work_dir: Path,
        transport_client: Bolt8TransportClient,
        lightning_cli_path: str | None = None,
        timeout_seconds: float = 30.0,
    ) -> None:
        """Create a CLN lifecycle manager."""
        self.lightningd_path = lightningd_path
        self.lightning_cli_path = lightning_cli_path or str(
            Path(lightningd_path).with_name("lightning-cli")
        )
        self.transport_client = transport_client
        self.chain = chain
        self.work_dir = work_dir
        self.timeout_seconds = timeout_seconds
        self.lightning_port = choose_tcp_port(
            excluded={self.chain.rpc_port, self.chain.p2p_port},
        )
        self._proc: subprocess.Popen[str] | None = None
        self._node_id: str | None = None
        self._stdout: TextIO | None = None
        self._stderr: TextIO | None = None
        self._close_processes: list[subprocess.Popen[str]] = []
        self._opened_channels: dict[bytes, _ClnOpenedChannelState] = {}

    def start(self) -> None:
        """Start lightningd and wait for RPC readiness."""
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self._stdout = (self.work_dir / "lightningd.stdout").open(
            "w",
            encoding="utf-8",
        )
        self._stderr = (self.work_dir / "lightningd.stderr").open(
            "w",
            encoding="utf-8",
        )
        self._proc = subprocess.Popen(
            [
                self.lightningd_path,
                f"--lightning-dir={self.work_dir}",
                "--network=regtest",
                "--developer",
                "--dev-allow-localhost",
                "--dev-bitcoind-poll=1",
                "--dev-force-privkey=0000000000000000000000000000000000000000000000000000000000000001",
                "--dev-force-bip32-seed=0000000000000000000000000000000000000000000000000000000000000001",
                "--dev-force-channel-secrets=0000000000000000000000000000000000000000000000000000000000000010/0000000000000000000000000000000000000000000000000000000000000011/0000000000000000000000000000000000000000000000000000000000000012/0000000000000000000000000000000000000000000000000000000000000013/0000000000000000000000000000000000000000000000000000000000000014/ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff",
                "--dev-no-htlc-timeout",
                f"--addr=127.0.0.1:{self.lightning_port}",
                "--bitcoin-rpcconnect=127.0.0.1",
                f"--bitcoin-rpcport={self.chain.rpc_port}",
                f"--bitcoin-rpcuser={self.chain.rpc_user}",
                f"--bitcoin-rpcpassword={self.chain.rpc_password}",
                "--log-level=debug",
                "--log-file=log",
            ],
            stdout=self._stdout,
            stderr=self._stderr,
            env=self._lightningd_env(),
            text=True,
        )
        try:
            wait_until(self._rpc_ready, timeout_seconds=self.timeout_seconds)
        except TimeoutError as exc:
            message = self._startup_failure_message("lightningd did not become ready")
            raise RuntimeError(message) from exc
        info = self._cli_json("getinfo")
        self._node_id = str(info["id"])

    def stop(self) -> None:
        """Stop lightningd."""
        self._stop_close_processes()
        if self._proc is None:
            self.transport_client.shutdown()
            return
        try:
            self._cli_json("stop")
        except (subprocess.CalledProcessError, FileNotFoundError, json.JSONDecodeError):
            self._proc.terminate()
        try:
            self._proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self._proc.kill()
            self._proc.wait(timeout=5)
        self._proc = None
        self._close_logs()
        self.transport_client.shutdown()

    def restart(self) -> None:
        """Restart lightningd."""
        self.stop()
        self.start()

    def open_session(self, name: str, codec: MessageCodec) -> PeerSession:
        """Open an isolated raw transport session to CLN."""
        if self._node_id is None:
            message = "CLN node id is not available"
            raise RuntimeError(message)
        session_id = self.transport_client.connect(
            local_privkey=name.rjust(64, "0"),
            remote_pubkey=self._node_id,
            host="127.0.0.1",
            port=self.lightning_port,
        )
        return Bolt8PeerSession(
            name=name,
            codec=codec,
            client=self.transport_client,
            session_id=session_id,
        )

    def capabilities(self) -> CapabilitySet:
        """Return a minimal capability set for the smoke runner."""
        return CapabilitySet(extensions={"channel_harness": True, "peer_storage": True})

    def prepare_peer_storage(self, peer_name: str) -> None:
        """Create a CLN peer-storage slot and reload chanbackup state."""
        self.rpc_json(
            "datastore",
            f"key={json.dumps(self._peer_storage_key(peer_name))}",
            "hex=",
            "mode=create-or-replace",
        )
        self.restart()

    def stored_peer_storage(self, peer_name: str) -> bytes | None:
        """Return CLN's stored peer-storage blob for one peer, if any."""
        response = self.rpc_json(
            "listdatastore",
            json.dumps(self._peer_storage_key(peer_name)),
        )
        entries = response.get("datastore")
        if not isinstance(entries, list):
            message = f"listdatastore returned invalid entries: {response!r}"
            raise ProtocolError(message)
        if not entries:
            return None
        entry = entries[0]
        if not isinstance(entry, dict):
            message = f"listdatastore returned invalid entry: {entry!r}"
            raise ProtocolError(message)
        value = entry.get("hex")
        if not isinstance(value, str):
            message = f"listdatastore returned missing hex value: {entry!r}"
            raise ProtocolError(message)
        return bytes.fromhex(value)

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
            accept = session.recv(bolt2.AcceptChannel, timeout_seconds=10.0)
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
                    "CLN funding_signed channel_id mismatch: "
                    f"{funding_signed.channel_id.hex()} != {channel_id}"
                )
                raise ProtocolError(message)
            self.chain.mine_blocks(max(1, minimum_depth))
            channel_ready = session.recv(bolt2.ChannelReady, timeout_seconds=30.0)
            if channel_ready.channel_id != expected_channel_id:
                message = (
                    "CLN channel_ready channel_id mismatch: "
                    f"{channel_ready.channel_id.hex()} != {channel_id}"
                )
                raise ProtocolError(message)
            self._opened_channels[expected_channel_id] = _ClnOpenedChannelState(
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

    def request_node_close(self, channel: OpenedChannel) -> None:
        """Ask CLN to initiate cooperative close for one opened channel."""
        peer_id = _peer_id_for_session_name(channel.peer_name)
        process = subprocess.Popen(
            [
                self.lightning_cli_path,
                f"--lightning-dir={self.work_dir}",
                "--network=regtest",
                "close",
                peer_id,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        self._close_processes.append(process)

    def closing_signed_signature(
        self,
        channel: OpenedChannel,
        fee_satoshis: int,
    ) -> bytes:
        """Sign the peer-side initial cooperative close fee offer."""
        state = self._opened_channels.get(channel.channel_id)
        if state is None:
            message = f"no CLN channel state for {channel.channel_id.hex()}"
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

    def rpc_json(self, command: str, *arguments: str) -> dict[str, Any]:
        """Call lightning-cli and decode its JSON response."""
        output = subprocess.check_output(
            [
                self.lightning_cli_path,
                f"--lightning-dir={self.work_dir}",
                "--network=regtest",
                command,
                *arguments,
            ],
            stderr=subprocess.DEVNULL,
            text=True,
        )
        return cast("dict[str, Any]", json.loads(output))

    def _rpc_ready(self) -> bool:
        if self._proc is not None and self._proc.poll() is not None:
            return False
        try:
            self._cli_json("getinfo")
        except (subprocess.CalledProcessError, FileNotFoundError, json.JSONDecodeError):
            return False
        return True

    def _cli_json(self, command: str) -> dict[str, Any]:
        return self.rpc_json(command)

    def _peer_storage_key(self, peer_name: str) -> list[str]:
        return [
            "chanbackup",
            "peers",
            _peer_id_for_session_name(peer_name),
        ]

    def _startup_failure_message(self, summary: str) -> str:
        exit_code = None if self._proc is None else self._proc.poll()
        stderr_path = self.work_dir / "lightningd.stderr"
        log_path = self.work_dir / "regtest" / "log"
        chunks = [f"{summary}; exit={exit_code}"]
        if stderr_path.exists():
            chunks.append(
                "stderr:\n" + stderr_path.read_text(encoding="utf-8", errors="replace")
            )
        if log_path.exists():
            lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
            chunks.append("log tail:\n" + "\n".join(lines[-40:]))
        return "\n".join(chunks)

    def _ensure_spendable_wallet_balance(self) -> None:
        minimum_height = 101
        current_height = self.chain.block_height()
        if current_height < minimum_height:
            self.chain.mine_blocks(minimum_height - current_height)

    def _stop_close_processes(self) -> None:
        for process in self._close_processes:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=2)
        self._close_processes.clear()

    def _lightningd_env(self) -> dict[str, str]:
        environment = os.environ.copy()
        bitcoind_dir = str(Path(self.chain.bitcoind_path).parent)
        current_path = environment.get("PATH")
        if current_path:
            environment["PATH"] = f"{bitcoind_dir}{os.pathsep}{current_path}"
        else:
            environment["PATH"] = bitcoind_dir
        return environment

    def _close_logs(self) -> None:
        for handle in (self._stdout, self._stderr):
            if handle is not None:
                handle.close()
        self._stdout = None
        self._stderr = None


def _peer_id_for_session_name(name: str) -> str:
    client = RustPrimitiveClient()
    try:
        return client.derive_public_key(name.rjust(64, "0"))
    finally:
        client.shutdown()


class ClnRunner(Runner):
    """Convenience Runner wired to local regtest CLN."""

    @classmethod
    def from_env(cls, *, work_dir: Path | None = None) -> ClnRunner:
        """Build a CLN runner from environment variables and PATH defaults."""
        bitcoind_path = os.environ.get("LNPTV2_BITCOIND") or shutil.which("bitcoind")
        lightningd_path = os.environ.get("LNPTV2_LIGHTNINGD") or shutil.which(
            "lightningd"
        )
        if bitcoind_path is None:
            message = "bitcoind is required; set LNPTV2_BITCOIND"
            raise RuntimeError(message)
        if lightningd_path is None:
            message = "lightningd is required; set LNPTV2_LIGHTNINGD"
            raise RuntimeError(message)
        root = work_dir or Path(
            os.environ.get("LNPTV2_WORKDIR", tempfile.mkdtemp(prefix="lnptv2-cln-"))
        )
        chain = RegtestBitcoinChain(
            bitcoind_path=bitcoind_path,
            work_dir=root / "bitcoin",
        )
        transport_client = Bolt8TransportClient()
        node = ClnNodeAdapter(
            lightningd_path=lightningd_path,
            lightning_cli_path=os.environ.get("LNPTV2_LIGHTNING_CLI"),
            chain=chain,
            work_dir=root / "lightning",
            transport_client=transport_client,
        )
        return cls(node=node, chain=chain, codec=GeneratedLightningCodec())
