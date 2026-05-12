"""Isolated BOLT8 live transport client.

The core codec remains generated Python. This module only carries raw BOLT8
payloads for live smoke adapters.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, TextIO, cast

from lnprototestv2.core import (
    MessageCodec,
    NoMessageError,
    PeerSession,
    ProtocolError,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


class Bolt8TransportClient:
    """JSONL client for the isolated BOLT8 transport sidecar."""

    def __init__(self, command: Sequence[str] | None = None) -> None:
        """Create a lazy transport client."""
        self._command = list(command) if command is not None else _default_command()
        self._process: subprocess.Popen[str] | None = None
        self._next_id = 1

    def connect(
        self,
        *,
        local_privkey: str,
        remote_pubkey: str,
        host: str,
        port: int,
    ) -> str:
        """Open a BOLT8 session and return the transport session id."""
        response = self.request(
            {
                "cmd": "connect",
                "local_privkey": local_privkey,
                "remote_pubkey": remote_pubkey,
                "host": host,
                "port": port,
            }
        )
        session_id = response.get("session_id")
        if not isinstance(session_id, str):
            message = f"transport sidecar returned invalid session id: {session_id!r}"
            raise ProtocolError(message)
        return session_id

    def send_raw(self, session_id: str, payload: bytes) -> None:
        """Send one already-encoded Lightning payload."""
        self.request(
            {
                "cmd": "send_raw",
                "session_id": session_id,
                "payload_hex": payload.hex(),
            }
        )

    def recv_raw(
        self,
        session_id: str,
        *,
        timeout_seconds: float | None = None,
    ) -> bytes:
        """Receive one already-encoded Lightning payload."""
        request: dict[str, object] = {"cmd": "recv_raw", "session_id": session_id}
        if timeout_seconds is not None:
            request["timeout_seconds"] = timeout_seconds
        response = self.request(request)
        payload_hex = response.get("payload_hex")
        if not isinstance(payload_hex, str):
            message = f"transport sidecar returned invalid payload: {response!r}"
            raise ProtocolError(message)
        return bytes.fromhex(payload_hex)

    def close_session(self, session_id: str) -> None:
        """Close one transport session."""
        self.request({"cmd": "close", "session_id": session_id})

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
            message = f"transport sidecar exited before response; stderr:\n{stderr}"
            raise ProtocolError(message)
        decoded = json.loads(line)
        if not isinstance(decoded, dict):
            message = f"transport sidecar returned non-object response: {decoded!r}"
            raise ProtocolError(message)
        if decoded.get("ok") is not True:
            kind = decoded.get("kind")
            error = decoded.get("error")
            text = str(error)
            if kind == "no_message":
                raise NoMessageError(text)
            raise ProtocolError(text)
        return cast("dict[str, object]", decoded)

    def shutdown(self) -> None:
        """Ask the sidecar to terminate."""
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


class Bolt8PeerSession(PeerSession):
    """PeerSession backed by raw BOLT8 transport and a Python codec."""

    def __init__(
        self,
        *,
        name: str,
        codec: MessageCodec,
        client: Bolt8TransportClient,
        session_id: str,
    ) -> None:
        """Create a BOLT8 transport-backed peer session."""
        super().__init__(name=name, codec=codec)
        self._client = client
        self._session_id = session_id
        self._closed = False

    def send_raw(self, payload: bytes) -> None:
        """Send one raw Lightning payload."""
        self._client.send_raw(self._session_id, payload)

    def recv_raw(self, *, timeout_seconds: float | None = None) -> bytes:
        """Receive one raw Lightning payload."""
        return self._client.recv_raw(
            self._session_id,
            timeout_seconds=timeout_seconds,
        )

    def close(self) -> None:
        """Close the transport session."""
        if self._closed:
            return
        self._client.close_session(self._session_id)
        self._closed = True


def _default_command() -> list[str]:
    env_command = os.environ.get("LNPTV2_BOLT8_TRANSPORT")
    if env_command:
        return shlex.split(env_command)
    binary = _repo_root() / "target" / "debug" / "lnptv2-bolt8-transport"
    if binary.exists():
        return [str(binary)]
    return ["cargo", "run", "--quiet", "-p", "lnptv2-bolt8-transport", "--"]


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]
