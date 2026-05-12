# Architecture

`lnprototestv2` is an external Lightning behavior test harness. Tests are
authored outside the node under test. They connect as peers, send Lightning
messages, observe responses, and assert behavior from the BOLT specifications.

The architecture keeps that external point of view explicit. The core package
does not know how CLN, LND, LDK, Lampo, or a fake node starts. It only knows how
to compose small components that expose the behavior a test needs.

## External Test Model

A normal node test often reaches inside a daemon, wallet, database, or RPC
server. `lnprototestv2` takes the opposite approach. A BOLT test should describe
what an outside peer can observe:

- a connection opens
- the node sends an `init` message
- the test sends a message
- the node replies, disconnects, changes chain-visible state, or stays quiet

This model makes tests useful for multiple implementations. A dummy runner can
model the same conversation for fast feedback, while a live runner can expose a
real node through the same `PeerSession` API.

## Component Composition

The core object is `Runner(node, chain, codec)`.

`Runner` owns orchestration. It starts the chain before the node, stops the node
before the chain, opens named sessions, stores them in `runner.sessions`, and
records deterministic scenario choices.

`NodeAdapter` owns node lifecycle and peer opening. It starts, stops, restarts,
reports capabilities, and creates `PeerSession` objects.

`PeerSession` owns one post-handshake peer conversation. It has high-level
`send` and `recv` methods that use a `MessageCodec` and generated typed message
classes, plus raw transport methods for adapter implementations. Tests use
`send`, `recv`, `expect_no_message`, and `disconnect`.

`ChainBackend` owns chain lifecycle and block control. The current contract is
small: start, stop, restart, read block height, and mine blocks.

`MessageCodec` owns Lightning message encode/decode. The current mainline codec
is generated Python dataclasses for the supported BOLT message surface and is
shared by the dummy, CLN, and LDK runners.

These interfaces are deliberately small. If a feature does not fit them, the
first question should be whether the test is observing node behavior or trying
to reach into node internals.

## Default Components

The dummy runner wires an in-memory node, an in-memory chain, and the generated
BOLT codec. It is the default pytest runner and is intended for quick
protocol-shape feedback.

The CLN runner wires a regtest `bitcoind`, a local `lightningd`, `lightning-cli`
for lifecycle/RPC boundaries, the generated BOLT codec, and the shared BOLT8
transport sidecar for raw encrypted transport. It is also the current live
reference for the optional BOLT2 channel harness.

The LDK runner wires a regtest `bitcoind`, an external `ldk-sample` binary, the
generated BOLT codec, and the shared BOLT8 transport sidecar. It keeps LDK
process control behind the adapter while participating in the optional BOLT2
close-channel harness through `ldk-sample`'s interactive close command.

Runner-specific Python code lives under `lnprototestv2.runners.<name>`. Shared
transport and primitive helpers stay outside those packages, so a future LND
runner can add its own adapter without inheriting CLN or LDK lifecycle code.

All runners use the same core `Runner` shape. That is the main design proof in
the current repository.

## Codec Boundary

BOLT message definitions are pinned by `codecgen/manifest.json`. The current
pipeline extracts every `NN-*.md` BOLT source file from a pinned
`lightning/bolts` revision, normalizes extractor CSV into
`codecgen/generated_schemas/`, and generates runtime Python modules under
`src/lnprototestv2/codecs/generated/`.

The generated codec owns Lightning message encode/decode. Runners should not
grow custom parser branches. When new BOLT messages are needed, extend the
manifest-driven schema/generator path and regenerate the codec.

## Rust Boundary

Rust is used where Python should not own long-term protocol detail.

`lnptv2-primitive` is a JSONL helper for primitives such as compressed and
x-only public key derivation. This boundary is where signing, transaction
digest, taproot, and key derivation helpers should grow.

`lnptv2-bolt8-transport` is the shared BOLT8 transport sidecar used by live
runners that need Brontide. It moves raw, already-encoded Lightning payloads
over encrypted connections. It does not own BOLT message classes or scenario
state.

Rust does not replace the Python test language, and it is not the main BOLT
message codec.

## Dependency Policy

The current policy is part of the architecture, not an incidental packaging
choice.

- Core Python has no `pyln` dependency.
- CLN lifecycle uses `lightning-cli`, not `pyln-client`.
- LDK lifecycle uses an external `ldk-sample` binary, not vendored LDK code.
- Generated Python owns BOLT message encode/decode.
- Rust helpers own primitive or adapter-local transport work only.
- Live transport must stay behind an adapter and must not become the protocol
  codec.
- Node-specific libraries belong in adapter packages or optional extras, not in
  the core package.

This keeps the repository focused on externally observable Lightning behavior
and leaves implementation-specific details where they belong.
