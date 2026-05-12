"""Shared regtest helpers for live runner adapters."""

from __future__ import annotations

import base64
import json
import secrets
import socket
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import TYPE_CHECKING, TextIO, cast

from lnprototestv2.core import ChainBackend

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def choose_tcp_port(*, excluded: set[int] | None = None) -> int:
    """Choose an unused localhost TCP port."""
    excluded_ports = excluded or set()
    for _ in range(100):
        port = 20_000 + secrets.randbelow(40_000)
        if port in excluded_ports:
            continue
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.1)
            if sock.connect_ex(("127.0.0.1", port)) != 0:
                return port
    message = "could not choose an unused TCP port"
    raise RuntimeError(message)


def wait_until(predicate: Callable[[], bool], *, timeout_seconds: float) -> None:
    """Wait until a predicate becomes true."""
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.1)
    message = "condition did not become true before timeout"
    raise TimeoutError(message)


@dataclass(frozen=True)
class JsonRpcError(RuntimeError):
    """Raised when bitcoind JSON-RPC fails."""

    method: str
    details: str

    def __str__(self) -> str:
        """Return a compact RPC failure message."""
        return f"{self.method} failed: {self.details}"


class RegtestBitcoinChain(ChainBackend):
    """Minimal regtest bitcoind lifecycle for live smoke tests."""

    def __init__(
        self,
        *,
        bitcoind_path: str,
        work_dir: Path,
        timeout_seconds: float = 30.0,
    ) -> None:
        """Create a bitcoind lifecycle manager."""
        self.bitcoind_path = bitcoind_path
        self.work_dir = work_dir
        self.timeout_seconds = timeout_seconds
        self.rpc_user = "lnptv2"
        self.rpc_password = "lnptv2"
        self.wallet_name = "lnptv2"
        self.rpc_port = choose_tcp_port()
        self.p2p_port = choose_tcp_port(excluded={self.rpc_port})
        self._proc: subprocess.Popen[str] | None = None
        self._stdout: TextIO | None = None
        self._stderr: TextIO | None = None

    def start(self) -> None:
        """Start bitcoind and wait for RPC readiness."""
        self.work_dir.mkdir(parents=True, exist_ok=True)
        conf = self.work_dir / "bitcoin.conf"
        conf.write_text(
            "\n".join(
                [
                    "regtest=1",
                    "server=1",
                    "fallbackfee=0.0002",
                    f"rpcuser={self.rpc_user}",
                    f"rpcpassword={self.rpc_password}",
                    "",
                    "[regtest]",
                    "rpcbind=127.0.0.1",
                    "rpcallowip=127.0.0.1",
                    f"rpcport={self.rpc_port}",
                    f"port={self.p2p_port}",
                    "",
                ]
            ),
            encoding="utf-8",
        )
        self._stdout = (self.work_dir / "bitcoind.stdout").open(
            "w",
            encoding="utf-8",
        )
        self._stderr = (self.work_dir / "bitcoind.stderr").open(
            "w",
            encoding="utf-8",
        )
        self._proc = subprocess.Popen(
            [
                self.bitcoind_path,
                f"-datadir={self.work_dir}",
                "-regtest",
            ],
            stdout=self._stdout,
            stderr=self._stderr,
            text=True,
        )
        try:
            wait_until(self._rpc_ready, timeout_seconds=self.timeout_seconds)
        except TimeoutError as exc:
            message = self._startup_failure_message("bitcoind did not become ready")
            raise RuntimeError(message) from exc
        self._ensure_wallet()

    def stop(self) -> None:
        """Stop bitcoind."""
        if self._proc is None:
            return
        try:
            self.rpc("stop")
        except JsonRpcError:
            self._proc.terminate()
        try:
            self._proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self._proc.kill()
            self._proc.wait(timeout=5)
        self._proc = None
        self._close_logs()

    def restart(self) -> None:
        """Restart bitcoind."""
        self.stop()
        self.start()

    def block_height(self) -> int:
        """Return regtest block height."""
        height = self.rpc("getblockcount")
        if not isinstance(height, int):
            method = "getblockcount"
            message = f"getblockcount returned non-integer value: {height!r}"
            raise JsonRpcError(method, message)
        return height

    def mine_blocks(self, count: int) -> None:
        """Mine blocks to a fresh address."""
        address = str(self.wallet_rpc("getnewaddress"))
        self.rpc("generatetoaddress", [count, address])

    def fund_witness_script(
        self,
        *,
        witness_script: str,
        script_pubkey: str,
        amount_satoshis: int,
    ) -> tuple[str, int]:
        """Fund a native P2WSH witness script and return txid/output index."""
        decoded_script = self.rpc("decodescript", [witness_script])
        if not isinstance(decoded_script, dict):
            method = "decodescript"
            message = f"decodescript returned non-object value: {decoded_script!r}"
            raise JsonRpcError(method, message)
        segwit = decoded_script.get("segwit")
        if not isinstance(segwit, dict):
            method = "decodescript"
            message = f"decodescript returned no segwit address: {decoded_script!r}"
            raise JsonRpcError(method, message)
        address = segwit.get("address")
        if not isinstance(address, str):
            method = "decodescript"
            message = (
                f"decodescript returned invalid segwit address: {decoded_script!r}"
            )
            raise JsonRpcError(method, message)
        txid = self.wallet_rpc("sendtoaddress", [address, _btc_amount(amount_satoshis)])
        if not isinstance(txid, str):
            method = "sendtoaddress"
            message = f"sendtoaddress returned non-string txid: {txid!r}"
            raise JsonRpcError(method, message)
        transaction = self.rpc("getrawtransaction", [txid, True])
        if not isinstance(transaction, dict):
            method = "getrawtransaction"
            message = f"getrawtransaction returned non-object value: {transaction!r}"
            raise JsonRpcError(method, message)
        output_index = _find_output_index(transaction, script_pubkey)
        return txid, output_index

    def broadcast_raw_transaction(self, tx_hex: str) -> str:
        """Broadcast a raw transaction and return its display txid."""
        txid = self.rpc("sendrawtransaction", [tx_hex])
        if not isinstance(txid, str):
            method = "sendrawtransaction"
            message = f"sendrawtransaction returned non-string txid: {txid!r}"
            raise JsonRpcError(method, message)
        return txid

    def transaction_position(self, txid: str) -> tuple[int, int]:
        """Return the block height and block transaction index for a txid."""
        tip = self.block_height()
        for height in range(tip + 1):
            block_hash = self.rpc("getblockhash", [height])
            if not isinstance(block_hash, str):
                method = "getblockhash"
                message = f"getblockhash returned non-string hash: {block_hash!r}"
                raise JsonRpcError(method, message)
            block = self.rpc("getblock", [block_hash])
            if not isinstance(block, dict):
                method = "getblock"
                message = f"getblock returned non-object block: {block!r}"
                raise JsonRpcError(method, message)
            transactions = block.get("tx")
            if not isinstance(transactions, list):
                method = "getblock"
                message = f"getblock returned invalid tx list: {block!r}"
                raise JsonRpcError(method, message)
            for index, block_txid in enumerate(transactions):
                if block_txid == txid:
                    return height, index
        method = "getblock"
        message = f"transaction {txid} not found up to height {tip}"
        raise JsonRpcError(method, message)

    def rpc(self, method: str, params: list[object] | None = None) -> object:
        """Call bitcoind JSON-RPC."""
        return self._rpc(method, params, path="/")

    def wallet_rpc(self, method: str, params: list[object] | None = None) -> object:
        """Call bitcoind JSON-RPC against the test wallet."""
        return self._rpc(method, params, path=f"/wallet/{self.wallet_name}")

    def _rpc(
        self,
        method: str,
        params: list[object] | None = None,
        *,
        path: str,
    ) -> object:
        payload = json.dumps(
            {
                "jsonrpc": "1.0",
                "id": "lnptv2",
                "method": method,
                "params": params or [],
            }
        ).encode()
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.rpc_port}{path}",
            data=payload,
            method="POST",
            headers={
                "Authorization": "Basic "
                + base64.b64encode(
                    f"{self.rpc_user}:{self.rpc_password}".encode()
                ).decode(),
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as resp:
                decoded = json.loads(resp.read().decode())
        except urllib.error.URLError as exc:
            raise JsonRpcError(method, str(exc)) from exc
        if decoded.get("error") is not None:
            raise JsonRpcError(method, json.dumps(decoded["error"]))
        return cast("object", decoded["result"])

    def _ensure_wallet(self) -> None:
        loaded_wallets = self.rpc("listwallets")
        if isinstance(loaded_wallets, list) and self.wallet_name in loaded_wallets:
            return
        try:
            self.rpc("createwallet", [self.wallet_name])
        except JsonRpcError as exc:
            if "Database already exists" not in exc.details:
                raise
            self.rpc("loadwallet", [self.wallet_name])

    def _rpc_ready(self) -> bool:
        try:
            self.rpc("getblockcount")
        except JsonRpcError:
            return False
        return True

    def _startup_failure_message(self, summary: str) -> str:
        log_path = self.work_dir / "regtest" / "debug.log"
        exit_code = None if self._proc is None else self._proc.poll()
        if not log_path.exists():
            stderr_path = self.work_dir / "bitcoind.stderr"
            stderr = ""
            if stderr_path.exists():
                stderr = stderr_path.read_text(
                    encoding="utf-8",
                    errors="replace",
                )
            return f"{summary}; exit={exit_code}; no debug.log found; stderr:\n{stderr}"
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        tail = "\n".join(lines[-40:])
        return f"{summary}; exit={exit_code}; debug.log tail:\n{tail}"

    def _close_logs(self) -> None:
        for handle in (self._stdout, self._stderr):
            if handle is not None:
                handle.close()
        self._stdout = None
        self._stderr = None


def _btc_amount(amount_satoshis: int) -> str:
    return f"{amount_satoshis // 100_000_000}.{amount_satoshis % 100_000_000:08d}"


def _find_output_index(transaction: dict[str, object], script_pubkey: str) -> int:
    outputs = transaction.get("vout")
    if not isinstance(outputs, list):
        method = "getrawtransaction"
        message = f"decoded transaction has invalid outputs: {transaction!r}"
        raise JsonRpcError(method, message)
    for output in outputs:
        if not isinstance(output, dict):
            continue
        script = output.get("scriptPubKey")
        if not isinstance(script, dict):
            continue
        if script.get("hex") != script_pubkey:
            continue
        index = output.get("n")
        if not isinstance(index, int):
            method = "getrawtransaction"
            message = f"decoded transaction output has invalid index: {output!r}"
            raise JsonRpcError(method, message)
        return index
    method = "getrawtransaction"
    message = f"funding output script {script_pubkey} not found in {transaction!r}"
    raise JsonRpcError(method, message)
