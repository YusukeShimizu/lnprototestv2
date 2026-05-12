# Runner Contract

The runner contract is the boundary that lets `lnprototestv2` test Lightning
behavior without making Core Lightning a core dependency. A runner is a
composition of node lifecycle, chain control, peer sessions, and message
encoding.

Out-of-tree runners should map their native implementation into this small
contract instead of reimplementing node internals in Python.

## Contract Pieces

A runner factory returns:

```python
Runner(node=my_node, chain=my_chain, codec=my_codec)
```

`NodeAdapter` starts and stops the implementation and opens peer sessions.

```python
class NodeAdapter(Protocol):
    def start(self) -> None: ...
    def stop(self) -> None: ...
    def restart(self) -> None: ...
    def open_session(self, name: str, codec: MessageCodec) -> PeerSession: ...
    def capabilities(self) -> CapabilitySet: ...
```

`PeerSession` represents one post-handshake peer conversation. Tests normally
use `send`, `recv`, `expect_no_message`, and `disconnect` with generated typed
message classes. Adapter authors implement `send_raw`, `recv_raw`, and `close`.

`ChainBackend` starts and stops the chain backend and exposes simple block
control.

`MessageCodec` turns generated typed Lightning messages into raw payloads and
decodes raw payloads back into typed message instances.

## What Belongs Outside Core

Core should not import `lightningd`, `lnd`, `ldk`, `pyln-client`,
`pyln-testing`, `pyln-proto`, or node-specific libraries. Those dependencies
belong behind an adapter.

For example:

- CLN can use `lightningd` and `lightning-cli` for process and RPC lifecycle.
- LND can use an LND sidecar or native RPC helper.
- LDK can expose an in-process API, FFI boundary, Unix socket, or helper
  process.
- Lampo or another node can follow the same shape.

The adapter maps the native system into `NodeAdapter`, `PeerSession`, and
`ChainBackend`. The test still sees the same runner API.

## Dummy, CLN, And LDK Runners

`lnprototestv2.runners.dummy` is the default runner. It uses an in-memory node,
an in-memory chain, and the generated BOLT codec. It is useful for fast tests
that check protocol shape and authoring behavior.

`lnprototestv2.runners.cln` is the current live reference adapter. It starts a
regtest `bitcoind`, starts `lightningd`, reads node information through
`lightning-cli`, connects through `lnptv2-bolt8-transport`, and uses the generated
BOLT codec for message encode/decode. It is also the current live reference
adapter for the optional BOLT2 channel harness used by close-channel tests.

`lnprototestv2.runners.ldk` is the current LDK sample adapter. It starts a
regtest `bitcoind`, starts an external `ldk-sample` binary, reads the node id
from startup output, connects through the shared BOLT8 transport sidecar, and
uses the generated BOLT codec for message encode/decode. It also implements the
optional BOLT2 close-channel harness by driving inbound channel setup over the
peer session and using the `ldk-sample` interactive `closechannel` command for
node-initiated close.

All adapters satisfy the same core contract. The live adapters demonstrate that
the Python layer can compose native pieces without pulling node-specific
dependencies into core.

## Runner Selection

pytest selects a runner with `--runner`. The default is `dummy`.

```bash
pytest -q --runner=dummy tests/test_bolt1-01-init.py
pytest -q --runner=cln
pytest -q --runner=ldk
```

Unsupported runner names fail as pytest usage errors. Shared BOLT tests should
not hide unsupported behavior behind fixture-level `skip` or `xfail`, and
should not be duplicated into runner-specific copies. The same test case should
run against each selected runner that advertises the required capability.

Adapter or model-specific tests can still exist, but they are not shared BOLT
coverage. If a scenario cannot complete with a selected runner, narrow the
observable requirement, add the missing runner support, or guard the case with
an explicit capability check before treating it as shared BOLT coverage.

## Conformance Helper

Adapter packages can import `lnprototestv2.testing.runner_contract` while the
contract is experimental.

```python
from lnprototestv2 import Runner
from lnprototestv2.testing.runner_contract import assert_runner_contract


def make_runner() -> Runner:
    return Runner(node=my_node, chain=my_chain, codec=my_codec)


def test_my_runner_contract() -> None:
    assert_runner_contract(make_runner)
```

The helper checks three things:

- an `init` smoke exchange can open, receive `init`, and send `init`
- two peer names such as `"03"` and `"04"` produce distinct session owners
- `disconnect` followed by `runner.stop()` cleans up `Runner.sessions`

These checks prove the boundary. They do not prove full protocol support.

## Negative Message Assertions

Tests should use `session.expect_no_message(timeout_seconds=...)` when silence is
the observable behavior. They should not match adapter-specific timeout strings.

Adapters report the quiet path with `NoMessageError`. If a message arrives,
`PeerSession.expect_no_message` decodes it and raises `ProtocolError` with the
unexpected message name.

## Non-Goals

The runner contract does not require funding, RBF, HTLC, invoice,
channel-reestablish, gossip, or wallet helpers yet. Those can be added after the
small BOLT1 contract remains stable across more than one runner.

The contract also does not require Rust, CLN, or any specific transport. A
runner may be in-memory, process-backed, RPC-backed, sidecar-backed, or
in-process as long as it exposes the same external behavior.
