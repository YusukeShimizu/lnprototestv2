# Codec Generation

`lnprototestv2` keeps BOLT message encode/decode in generated Python. Runners
share that codec through `GeneratedLightningCodec`, so adapter packages do not
grow their own protocol parsers.

The generation pipeline is intentionally isolated under `codecgen/`. Runtime
code imports only generated modules and small handwritten wire helpers; it does
not import the generator.

## Pipeline

`codecgen/manifest.json` is the source of truth. It pins the
`lightning/bolts` revision, lists every `NN-*.md` BOLT source file, assigns each
file to a namespace, and names the generated schema and Python module paths.

The pipeline has four stages.

1. `codecgen/extract_bolt_formats.py` materializes the pinned BOLTs revision and
   runs upstream `tools/extract-formats.py` for each source file.
2. `codecgen/normalize_bolt_schema.py` converts extractor CSV into normalized
   JSON under `codecgen/generated_schemas/`.
3. `codecgen/generate_bolt_codec.py` renders Python modules under
   `src/lnprototestv2/codecs/generated/`.
4. `codecgen/pipeline.py` renders
   `src/lnprototestv2/codecs/generated/registry.py`, which maps message names
   and type numbers to the generated codecs used by `GeneratedLightningCodec`.

The pinned revision is currently:

```text
a3772650d8ebc06acf457fcadf97968ebfc4dfff
```

## Namespaces

The manifest separates generated artifacts by namespace.

- `lightning_message` contains peer messages that can be sent or received over a
  Lightning transport. BOLT1, BOLT2, and BOLT7 currently populate
  `GeneratedLightningCodec`.
- `onion_failure` contains BOLT4 onion failure codes. They are generated from
  the same schema path, but they are not normal peer messages and are excluded
  from `GeneratedLightningCodec`.
- `no_messages` records BOLT files that currently produce no message rows. They
  still get normalized schema files so drift checks prove the whole pinned BOLT
  set was considered.

BOLT4 symbolic codes such as `NODE|2`, `PERM|NODE|3`, and `BADONION|PERM|4`
are normalized to their numeric wire values before Python code is generated.

## Runtime Boundary

Generated modules live in `src/lnprototestv2/codecs/generated/`. The old
`lnprototestv2.codecs.bolt1` and `lnprototestv2.codecs.bolt2` modules are kept
as compatibility re-exports, but new generated output belongs under
`codecs/generated/`. Generated message dataclasses are the public authoring
objects for tests; codec `encode` receives those typed instances directly and
`decode` returns the matching typed message.

The handwritten runtime helpers in `src/lnprototestv2/codecs/runtime.py` are
small wire primitives: integers, bigsize, fixed bytes, length-prefixed bytes,
counted fixed-size vectors, opaque bytes, and trailing TLV streams. They should
not contain message-specific policy.

Some BOLT fields are intentionally represented as opaque bytes for now. This
lets the generated codec cover the full peer-message surface while avoiding a
large first pass at fully structured witness, nested vector, and TLV semantics.
To deepen one of those fields later, update the normalizer to produce a more
specific wire shape, update the generator/runtime helper if needed, regenerate,
and add focused round-trip tests.

## Commands

Regenerate the normalized schemas:

```bash
just bolt-schema-generate
```

Regenerate the Python codec modules and registry:

```bash
just codec-generate
```

Check that both schemas and generated Python are current:

```bash
just codec-generate-check
```

Use `LNPTV2_BOLTS_DIR` to point the extractor at a local `lightning/bolts`
checkout:

```bash
LNPTV2_BOLTS_DIR=/path/to/bolts just bolt-schema-generate
```

## Adding Or Refining Messages

When a BOLT message changes, make the change through the manifest-driven
pipeline.

1. Update `codecgen/manifest.json` if a source file, namespace, schema path, or
   generated module path changes.
2. Extend `codecgen/normalize_bolt_schema.py` only if the extractor emits a new
   wire shape or symbolic value.
3. Extend `codecgen/generate_bolt_codec.py` and
   `src/lnprototestv2/codecs/runtime.py` only when generated Python needs a new
   runtime primitive.
4. Regenerate schemas and codecs.
5. Add codec tests and runner tests that use the public `MessageCodec` API.

Do not add ad hoc parsers to `DummyRunner`, `ClnRunner`, `LdkRunner`, or future
adapters. That makes a message available in only one runner and breaks the
shared runner contract.

## Relationship To Rust

Rust does not own the main BOLT message codec in this repository. The Rust
transport sidecar sends and receives already-encoded payloads. The Python codec
owns the mapping between generated typed messages and Lightning payload bytes.
