# Development

This repository is designed to be developed inside the Nix shell described by
`flake.nix`. The shell pins Python 3.12 tooling, Rust tooling, `bitcoind`, and
Core Lightning `26.04`.

## Setup

```bash
direnv allow
just bootstrap
```

`just bootstrap` rebuilds `.venv`, installs the project with the `dev` and `cln`
extras, and checks that Cargo is available.

The Python package itself has no runtime dependencies. The development
dependencies live in `pyproject.toml`, and the Rust crates are managed by the
workspace `Cargo.toml`.

## Common Commands

```bash
just fmt-check
just lint
just typecheck
just unit
just smoke
just rust-test
just codec-generate-check
just primitive-smoke
just ci
```

`just ci` runs the normal local gate:

- `ruff format --check .`
- `cargo fmt --check`
- `ruff check .`
- `cargo clippy --all-targets -- -D warnings`
- `mypy --strict src tests`
- `basedpyright`
- `pytest -q --runner=dummy`
- import smoke checks
- `cargo test`
- BOLT schema and codec generation checks
- primitive helper smoke test

## Runner Defaults

pytest adds a `--runner` option in `tests/conftest.py`.

```bash
pytest -q
pytest -q --runner=dummy
pytest -q --runner=cln
pytest -q --runner=ldk
```

The default is `dummy`. Unsupported values fail as pytest usage errors.

The dummy runner is fast and in-memory. It is the right default for authoring,
unit feedback, and CI-like checks.

The CLN runner is opt-in. It starts real regtest processes and requires
`bitcoind`, `lightningd`, `lightning-cli`, and the shared BOLT8 transport helper.

When adding shared BOLT behavior, run the same test case with every runner that
implements the required capability. Do not add separate dummy, CLN, or LDK
cases for the same requirement. If the behavior cannot run on a runner yet,
guard the case with an explicit runner capability until the missing
adapter/model support exists.

The LDK runner is opt-in. It starts real regtest processes and requires
`bitcoind`, an external `ldk-sample` binary, and the shared BOLT8 transport
helper.

## CLN Live Smoke

Run:

```bash
just live-cln
```

The command checks that `bitcoind` is available and that `lightningd --version`
matches `v26.04`. It then runs:

```bash
pytest -q --runner=cln
```

The live runner creates a regtest `bitcoind`, starts `lightningd`, reads the
node id through `lightning-cli`, and opens encrypted peer sessions through
`lnptv2-bolt8-transport`.

Use these environment variables to override paths or work directories:

- `LNPTV2_BITCOIND`
- `LNPTV2_LIGHTNINGD`
- `LNPTV2_LIGHTNING_CLI`
- `LNPTV2_BOLT8_TRANSPORT`
- `LNPTV2_WORKDIR`

## LDK Live Smoke

Build `Psycho-Pirate/ldk-sample` outside this repository, then point this
checkout at the binary or source tree:

```bash
export LNPTV2_LDK_SAMPLE_SRC=/path/to/ldk-sample
just live-ldk
```

The command checks that `bitcoind` is available and that
`target/debug/ldk-sample` is executable. It then runs:

```bash
pytest -q --runner=ldk
```

Use these environment variables to override paths or work directories:

- `LNPTV2_LDK_SAMPLE_BIN`
- `LNPTV2_LDK_SAMPLE_SRC`
- `LDK_SRC`
- `LNPTV2_BITCOIND`
- `LNPTV2_WORKDIR`

The LDK live suite covers BOLT1 parity and the BOLT2 close-channel harness.
The runner shares the generated BOLT codec, but `peer_storage`, funding, and
RBF remain later runner work. Shared tests that require unsupported
capabilities skip explicitly under that runner.

## Codec And Primitive Helpers

Regenerate pinned BOLT schemas and generated codecs only when the protocol
surface intentionally changes.

```bash
just bolt-schema-generate
just codec-generate
```

Check that generated artifacts are current:

```bash
just codec-generate-check
```

Smoke-check the Rust primitive helper:

```bash
just primitive-smoke
```

## Troubleshooting

If `pytest` is missing, run `just bootstrap` and activate `.venv`.

If `just live-cln` fails before pytest starts, check that the Nix shell is
active and that `lightningd --version` prints `v26.04`.

If a CLN startup error is hard to read, inspect the temporary work directory.
The CLN and Bitcoin adapters write process output and debug logs under their
runner work directories.

If `codec-generate-check` fails, do not edit the generated codec by hand. Fix
the schema or generator, regenerate the file, and commit both the source and the
generated output.

If a test needs a concrete runner class, reconsider whether it is a shared BOLT
test or an adapter-specific test. Shared behavior should go through the
`runner` fixture.
