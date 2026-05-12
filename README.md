# lnprototestv2

`lnprototestv2` is an experimental rewrite of `lnprototest` for testing
observable Lightning node behavior from the outside. A test behaves like an
external peer: it opens a connection to a node or a modeled node, sends
Lightning messages, observes responses, and asserts the behavior described by
the BOLT specs.

The central idea is that tests should be portable across implementations. The
core package defines a small runner boundary, and concrete components decide how
to talk to a node. Core Lightning support is one adapter, not the shape of the
whole project.

This repository is a working model, not a stable replacement for upstream
`lnprototest`. APIs, runner coverage, and generated codec details may change as
the experiment evolves.

## Design Philosophy

The repository is built around a few constraints.

- Test authors write readable Python scenarios.
- Runner components are replaceable: node lifecycle, peer sessions, chain
  control, and message codecs are separate pieces.
- The core package has no `pyln` dependency and no CLN-specific runtime
  dependency.
- BOLT message encode/decode is generated Python from pinned BOLT schemas, not
  handwritten parser code inside runners.
- Rust is used for protocol primitives and adapter-local transport code, not as
  the main test authoring language.

This lets a test describe Lightning behavior without baking in how CLN, LND,
LDK, Lampo, or a dummy model happens to implement that behavior.

## Current Scope

The current shared runner surface is intentionally small. The repository proves
the boundary with BOLT1 tests that can run against:

- `lnprototestv2.runners.dummy`, an in-memory runner for fast protocol-shape
  tests
- `lnprototestv2.runners.cln`, an opt-in Core Lightning regtest runner that
  uses `bitcoind`, `lightningd`, `lightning-cli`, the generated BOLT codec,
  and the `lnptv2-bolt8-transport` sidecar
- `lnprototestv2.runners.ldk`, an opt-in LDK sample regtest runner that uses an
  external `ldk-sample` binary, `bitcoind`, the generated BOLT codec, and the
  shared BOLT8 transport sidecar

The default pytest runner is `dummy`. The live CLN and LDK runners are explicit
because they start real processes and require local binaries.

## Quick Start

Enter the pinned development shell, build the Python environment, and run the
default checks.

```bash
direnv allow
just bootstrap
just ci
```

`just bootstrap` creates `.venv` with Python 3.12 and installs the development
dependencies. `just ci` runs formatting checks, linting, type checks, dummy
runner tests, import smoke checks, Rust tests, codec generation checks, and the
primitive helper smoke test.

To run only the default BOLT tests:

```bash
. .venv/bin/activate
pytest -q --runner=dummy
```

`--runner=dummy` is the pytest default, so the explicit flag is mostly useful
when reading logs or comparing against the live runner.

## Running Against Core Lightning

The CLN path is opt-in.

```bash
just live-cln
```

`just live-cln` checks that `bitcoind` is available, verifies that
`lightningd --version` is `v26.04`, and then runs the full pytest suite with
`--runner=cln`.

Useful overrides:

- `LNPTV2_BITCOIND`
- `LNPTV2_LIGHTNINGD`
- `LNPTV2_LIGHTNING_CLI`
- `LNPTV2_BOLT8_TRANSPORT`
- `LNPTV2_PRIMITIVE_HELPER`
- `LNPTV2_WORKDIR`
- `LNPTV2_BOLTS_DIR`

## Running Against LDK Sample

The LDK path is also opt-in and targets the external `ldk-sample` node from
`Psycho-Pirate/ldk-sample`.

```bash
just live-ldk
```

`just live-ldk` checks that `bitcoind` and an executable `ldk-sample` binary
are available, then runs the full pytest suite with `--runner=ldk`.

Useful overrides:

- `LNPTV2_LDK_SAMPLE_BIN`
- `LNPTV2_LDK_SAMPLE_SRC`
- `LDK_SRC`
- `LNPTV2_BITCOIND`
- `LNPTV2_WORKDIR`

The LDK runner covers BOLT1 `init` and `ping` / `pong` behavior plus the
optional BOLT2 close-channel harness. It shares the generated BOLT codec and
uses the external `ldk-sample` interactive `closechannel` command for
node-initiated cooperative close. It does not expose `peer_storage` or RBF
behavior, so shared tests that require unsupported capabilities skip
explicitly under that runner.

## Documentation Map

- [Architecture](docs/architecture.md) explains the external-test model and the
  component boundaries.
- [Runner Contract](docs/runner-contract.md) explains how to implement an
  out-of-tree runner and how to use the conformance helper.
- [Test Authoring](docs/test-authoring.md) explains how to turn BOLT
  requirements into Python tests.
- [Development](docs/development.md) lists setup, commands, runner defaults,
  and troubleshooting notes.
- [Codec Generation](docs/codec-generation.md) explains the pinned BOLT schema
  pipeline and generated Python codec.
- [Rust Dependencies](docs/rust-dependencies.md) explains the Rust helper
  crates and why Rust stays behind narrow boundaries.

## Non-Goals

`lnprototestv2` is not trying to make Python reimplement a Lightning node. The
core package should not grow CLN startup logic, wallet behavior, signing,
taproot, funding transaction construction, or encrypted transport logic. Those
belong behind adapter or primitive boundaries.

The current BOLT surface is also not a claim of broad protocol coverage. It is a
small proving ground for a runner contract that can later support deeper
conversation tests.

## License

MIT. See [LICENSE](LICENSE).
