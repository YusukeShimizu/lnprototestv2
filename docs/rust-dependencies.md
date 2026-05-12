# Rust Dependencies

`lnprototestv2` uses Rust behind narrow process boundaries. Rust handles
protocol details that should not become large Python subsystems, while Python
remains the test authoring language and runner composition layer.

The workspace currently has two crates:

- `lnptv2-primitive`
- `lnptv2-bolt8-transport`

## `lnptv2-primitive`

`lnptv2-primitive` is a JSONL helper for protocol primitives.

Current commands:

- `derive_public_key`
- `derive_xonly_public_key`
- `shutdown`

Python calls this helper through `lnprototestv2.rust_primitives`. If the debug
binary exists under `target/debug`, Python can use it directly. Otherwise it
falls back to `cargo run --quiet -p lnptv2-primitive --`.

This is the right boundary for future signing, transaction digest, taproot, and
key derivation helpers. Python should treat those operations as primitive calls
instead of duplicating consensus-sensitive or cryptographic detail.

Current dependencies:

- `hex`
- `secp256k1`
- `serde_json`

## `lnptv2-bolt8-transport`

`lnptv2-bolt8-transport` is the current BOLT8 transport helper for live runners.
It speaks a JSONL command protocol with Python and owns encrypted connections
to nodes such as CLN or LDK sample.

Current commands:

- `connect`
- `send_raw`
- `recv_raw`
- `expect_no_message`
- `close`
- `shutdown`

The helper returns raw Lightning payload bytes as hex. It does not encode or
decode BOLT messages by name. The generated Python codec owns that mapping.

Current dependencies:

- `chacha20poly1305`
- `hex`
- `hmac`
- `rand`
- `secp256k1`
- `serde`
- `serde_json`
- `sha2`
- `thiserror`

## Boundary Rules

Rust helpers may own cryptographic primitives, transaction-sensitive helpers,
and shared or adapter-local encrypted transport.

Rust helpers must not become the shared scenario engine or the main BOLT message
codec.

Python owns:

- test authoring
- runner composition
- scenario choices and step graphs
- generated BOLT message encode/decode
- assertions about observable behavior

Adapters own node-specific lifecycle and transport choices. The current BOLT8
transport crate is shared because both CLN and LDK sample use Brontide; a future
LND adapter can choose a different native boundary without changing the Python
test API. Truly runner-specific Rust should live under a runner-specific crate
such as `crates/runners/<runner>/...` or `crates/lnptv2-runner-<runner>-...`.

## Validation

Run Rust checks with:

```bash
just rust-test
just primitive-smoke
```

The full local gate also runs Rust formatting and clippy:

```bash
just fmt-check
just lint
just ci
```

The dependency policy tests also check that Rust is not quietly becoming the
BOLT message codec and that the live transport remains isolated to adapter
boundaries.
