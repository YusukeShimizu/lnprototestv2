#!/usr/bin/env bash

set shell := ["bash", "-euo", "pipefail", "-c"]

cln_version := "v26.04"

default:
    @just --list

bootstrap:
    rm -rf .venv
    uv venv --python "${UV_PYTHON:-3.12}" .venv
    uv pip install --python .venv/bin/python --upgrade pip
    uv pip install --python .venv/bin/python -e '.[dev,cln]'
    cargo --version

fmt:
    . .venv/bin/activate && ruff format .
    cargo fmt

fmt-check:
    . .venv/bin/activate && ruff format --check .
    cargo fmt --check

lint:
    . .venv/bin/activate && ruff check .
    cargo clippy --all-targets -- -D warnings

typecheck:
    . .venv/bin/activate && mypy --strict src tests
    . .venv/bin/activate && basedpyright

unit:
    . .venv/bin/activate && pytest -q --runner=dummy

smoke:
    . .venv/bin/activate && python -c "import lnprototestv2; import lnprototestv2.transport.bolt8; import lnprototestv2.rust_primitives; import lnprototestv2.runners.cln; import lnprototestv2.runners.dummy; import lnprototestv2.runners.ldk"

rust-test:
    cargo test

bolt-schema-generate:
    . .venv/bin/activate && python -m codecgen schemas

bolt-schema-generate-check:
    . .venv/bin/activate && python -m codecgen schemas --check

codec-generate:
    . .venv/bin/activate && python -m codecgen codecs

codec-generate-check:
    . .venv/bin/activate && python -m codecgen check

primitive-smoke:
    printf '%s\n%s\n' \
      '{"id":1,"cmd":"derive_public_key","secret_key":"0000000000000000000000000000000000000000000000000000000000000001"}' \
      '{"id":2,"cmd":"shutdown"}' | \
      cargo run --quiet -p lnptv2-primitive | \
      jq -e 'select(.id == 1 and .ok == true and .public_key == "0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798")' >/dev/null

check-bitcoind:
    bitcoind_bin="${LNPTV2_BITCOIND:-$(command -v bitcoind)}"; \
      test -n "$bitcoind_bin" || (echo "bitcoind is required" >&2; exit 1)

check-cln-version:
    cln_bin="${LNPTV2_LIGHTNINGD:-$(command -v lightningd)}"; \
      test -n "$cln_bin" || (echo "lightningd is required" >&2; exit 1); \
      actual="$("$cln_bin" --version)"; \
      test "$actual" = "{{cln_version}}" || \
        (echo "expected CLN {{cln_version}}, got $actual" >&2; exit 1)

check-ldk-sample:
    ldk_bin="${LNPTV2_LDK_SAMPLE_BIN:-}"; \
      if [[ -z "$ldk_bin" ]]; then \
        ldk_src="${LNPTV2_LDK_SAMPLE_SRC:-${LDK_SRC:-}}"; \
        test -n "$ldk_src" || (echo "ldk-sample is required; set LNPTV2_LDK_SAMPLE_BIN or LNPTV2_LDK_SAMPLE_SRC" >&2; exit 1); \
        ldk_bin="$ldk_src/target/debug/ldk-sample"; \
      fi; \
      test -x "$ldk_bin" || (echo "ldk-sample binary is not executable: $ldk_bin" >&2; exit 1)

live-cln: check-bitcoind check-cln-version
    . .venv/bin/activate && \
      LNPTV2_BITCOIND="${LNPTV2_BITCOIND:-$(command -v bitcoind)}" \
      LNPTV2_LIGHTNINGD="${LNPTV2_LIGHTNINGD:-$(command -v lightningd)}" \
      pytest -q --runner=cln

live-ldk: check-bitcoind check-ldk-sample
    . .venv/bin/activate && \
      LNPTV2_BITCOIND="${LNPTV2_BITCOIND:-$(command -v bitcoind)}" \
      pytest -q --runner=ldk

ci: fmt-check lint typecheck unit smoke rust-test codec-generate-check primitive-smoke
