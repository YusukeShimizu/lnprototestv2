"""Python client for the Rust primitive helper."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, TextIO, cast

from lnprototestv2.core import ProtocolError

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


@dataclass(frozen=True)
class Bolt2KeysetMaterial:
    """Public key material for one side of a legacy BOLT2 channel."""

    funding_pubkey: str
    revocation_basepoint: str
    payment_basepoint: str
    delayed_payment_basepoint: str
    htlc_basepoint: str
    first_per_commitment_point: str
    second_per_commitment_point: str


@dataclass(frozen=True)
class FundingScriptMaterial:
    """Funding output scripts for a legacy 2-of-2 P2WSH channel."""

    witness_script: str
    script_pubkey: str


class RustPrimitiveClient:
    """JSONL client for signing, taproot, and key primitive helpers."""

    def __init__(self, command: Sequence[str] | None = None) -> None:
        """Create a lazy primitive helper client."""
        self._command = list(command) if command is not None else _default_command()
        self._process: subprocess.Popen[str] | None = None
        self._next_id = 1

    def derive_public_key(self, secret_key: str) -> str:
        """Derive a compressed secp256k1 public key from a secret key hex string."""
        response = self.request({"cmd": "derive_public_key", "secret_key": secret_key})
        public_key = response.get("public_key")
        if not isinstance(public_key, str):
            message = f"primitive helper returned invalid public key: {response!r}"
            raise ProtocolError(message)
        return public_key

    def derive_xonly_public_key(self, secret_key: str) -> str:
        """Derive a taproot x-only public key from a secret key hex string."""
        response = self.request(
            {"cmd": "derive_xonly_public_key", "secret_key": secret_key}
        )
        public_key = response.get("xonly_public_key")
        if not isinstance(public_key, str):
            message = f"primitive helper returned invalid x-only key: {response!r}"
            raise ProtocolError(message)
        return public_key

    def bolt2_keyset_material(
        self,
        *,
        funding_secret_key: str,
        revocation_secret_key: str,
        payment_secret_key: str,
        delayed_payment_secret_key: str,
        htlc_secret_key: str,
        shachain_seed: str,
    ) -> Bolt2KeysetMaterial:
        """Return public BOLT2 key material for deterministic test secrets."""
        response = self.request(
            {
                "cmd": "bolt2_keyset_material",
                "funding_secret_key": funding_secret_key,
                "revocation_secret_key": revocation_secret_key,
                "payment_secret_key": payment_secret_key,
                "delayed_payment_secret_key": delayed_payment_secret_key,
                "htlc_secret_key": htlc_secret_key,
                "shachain_seed": shachain_seed,
            }
        )
        return Bolt2KeysetMaterial(
            funding_pubkey=_string_response(response, "funding_pubkey"),
            revocation_basepoint=_string_response(response, "revocation_basepoint"),
            payment_basepoint=_string_response(response, "payment_basepoint"),
            delayed_payment_basepoint=_string_response(
                response,
                "delayed_payment_basepoint",
            ),
            htlc_basepoint=_string_response(response, "htlc_basepoint"),
            first_per_commitment_point=_string_response(
                response,
                "first_per_commitment_point",
            ),
            second_per_commitment_point=_string_response(
                response,
                "second_per_commitment_point",
            ),
        )

    def funding_script(
        self,
        *,
        local_funding_pubkey: str,
        remote_funding_pubkey: str,
    ) -> FundingScriptMaterial:
        """Return witness and scriptPubKey for a legacy channel funding output."""
        response = self.request(
            {
                "cmd": "funding_script",
                "local_funding_pubkey": local_funding_pubkey,
                "remote_funding_pubkey": remote_funding_pubkey,
            }
        )
        return FundingScriptMaterial(
            witness_script=_string_response(response, "witness_script"),
            script_pubkey=_string_response(response, "script_pubkey"),
        )

    def legacy_channel_id(
        self,
        *,
        funding_txid: str,
        funding_output_index: int,
    ) -> str:
        """Return the BOLT2 legacy channel_id for a funding outpoint."""
        response = self.request(
            {
                "cmd": "legacy_channel_id",
                "funding_txid": funding_txid,
                "funding_output_index": funding_output_index,
            }
        )
        return _string_response(response, "channel_id")

    def sign_digest(
        self,
        *,
        secret_key: str,
        digest: str,
    ) -> str:
        """Sign a 32-byte digest and return a compact ECDSA signature."""
        response = self.request(
            {
                "cmd": "sign_digest",
                "secret_key": secret_key,
                "digest": digest,
            }
        )
        return _string_response(response, "signature")

    def mutual_close_tx(
        self,
        *,
        funding_txid: str,
        funding_output_index: int,
        funding_satoshis: int,
        fee_satoshis: int,
        local_funding_secret_key: str,
        remote_funding_secret_key: str,
        destination_secret_key: str,
    ) -> str:
        """Build a signed one-output mutual close transaction."""
        response = self.request(
            {
                "cmd": "mutual_close_tx",
                "funding_txid": funding_txid,
                "funding_output_index": funding_output_index,
                "funding_satoshis": funding_satoshis,
                "fee_satoshis": fee_satoshis,
                "local_funding_secret_key": local_funding_secret_key,
                "remote_funding_secret_key": remote_funding_secret_key,
                "destination_secret_key": destination_secret_key,
            }
        )
        return _string_response(response, "tx")

    def funding_created_signature(
        self,
        *,
        funding_txid: str,
        funding_output_index: int,
        funding_satoshis: int,
        local_amount_msat: int,
        remote_dust_limit_satoshis: int,
        feerate_per_kw: int,
        local_funding_secret_key: str,
        local_payment_secret_key: str,
        local_funding_pubkey: str,
        remote_funding_pubkey: str,
        local_payment_basepoint: str,
        remote_payment_basepoint: str,
        remote_per_commitment_point: str,
        option_static_remotekey: bool = False,
    ) -> str:
        """Sign CLN's initial remote commitment for `funding_created`."""
        response = self.request(
            {
                "cmd": "funding_created_signature",
                "funding_txid": funding_txid,
                "funding_output_index": funding_output_index,
                "funding_satoshis": funding_satoshis,
                "local_amount_msat": local_amount_msat,
                "remote_dust_limit_satoshis": remote_dust_limit_satoshis,
                "feerate_per_kw": feerate_per_kw,
                "local_funding_secret_key": local_funding_secret_key,
                "local_payment_secret_key": local_payment_secret_key,
                "local_funding_pubkey": local_funding_pubkey,
                "remote_funding_pubkey": remote_funding_pubkey,
                "local_payment_basepoint": local_payment_basepoint,
                "remote_payment_basepoint": remote_payment_basepoint,
                "remote_per_commitment_point": remote_per_commitment_point,
                "option_static_remotekey": option_static_remotekey,
            }
        )
        return _string_response(response, "signature")

    def closing_signed_signature(
        self,
        *,
        funding_txid: str,
        funding_output_index: int,
        funding_satoshis: int,
        fee_satoshis: int,
        local_funding_secret_key: str,
        local_funding_pubkey: str,
        remote_funding_pubkey: str,
        local_shutdown_scriptpubkey: str,
    ) -> str:
        """Sign a one-output mutual close transaction for `closing_signed`."""
        response = self.request(
            {
                "cmd": "closing_signed_signature",
                "funding_txid": funding_txid,
                "funding_output_index": funding_output_index,
                "funding_satoshis": funding_satoshis,
                "fee_satoshis": fee_satoshis,
                "local_funding_secret_key": local_funding_secret_key,
                "local_funding_pubkey": local_funding_pubkey,
                "remote_funding_pubkey": remote_funding_pubkey,
                "local_shutdown_scriptpubkey": local_shutdown_scriptpubkey,
            }
        )
        return _string_response(response, "signature")

    def request(self, payload: Mapping[str, object]) -> dict[str, object]:
        """Send one JSONL request and return the result object."""
        process = self._ensure_started()
        stdin = cast("TextIO", process.stdin)
        stdout = cast("TextIO", process.stdout)
        request_id = self._next_id
        self._next_id += 1
        request = {"id": request_id, **payload}
        stdin.write(json.dumps(request, separators=(",", ":")) + "\n")
        stdin.flush()
        line = stdout.readline()
        if line == "":
            stderr = ""
            if process.stderr is not None:
                stderr = process.stderr.read()
            message = f"primitive helper exited before response; stderr:\n{stderr}"
            raise ProtocolError(message)
        decoded = json.loads(line)
        if not isinstance(decoded, dict):
            message = f"primitive helper returned non-object response: {decoded!r}"
            raise ProtocolError(message)
        if decoded.get("ok") is not True:
            raise ProtocolError(str(decoded.get("error")))
        return cast("dict[str, object]", decoded)

    def shutdown(self) -> None:
        """Ask the primitive helper to terminate."""
        process = self._process
        if process is None:
            return
        try:
            self.request({"cmd": "shutdown"})
        except (BrokenPipeError, ProtocolError):
            process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        self._process = None

    def _ensure_started(self) -> subprocess.Popen[str]:
        if self._process is None:
            self._process = subprocess.Popen(  # noqa: S603
                self._command,
                cwd=_repo_root(),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
        return self._process


def _default_command() -> list[str]:
    env_command = os.environ.get("LNPTV2_PRIMITIVE_HELPER")
    if env_command:
        return shlex.split(env_command)
    binary = _repo_root() / "target" / "debug" / "lnptv2-primitive"
    if binary.exists() and not _binary_is_stale(binary):
        return [str(binary)]
    return ["cargo", "run", "--quiet", "-p", "lnptv2-primitive", "--"]


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _binary_is_stale(binary: Path) -> bool:
    binary_mtime = binary.stat().st_mtime
    for source in _primitive_sources():
        if source.exists() and source.stat().st_mtime > binary_mtime:
            return True
    return False


def _primitive_sources() -> tuple[Path, ...]:
    root = _repo_root()
    return (
        root / "Cargo.lock",
        root / "crates" / "lnptv2-primitive" / "Cargo.toml",
        root / "crates" / "lnptv2-primitive" / "src" / "main.rs",
    )


def _string_response(response: Mapping[str, object], field: str) -> str:
    value = response.get(field)
    if not isinstance(value, str):
        message = f"primitive helper returned invalid {field}: {response!r}"
        raise ProtocolError(message)
    return value
