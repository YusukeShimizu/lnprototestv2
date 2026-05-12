# Test Authoring

`lnprototestv2` tests describe observable Lightning conversations. The test
author should start from a BOLT requirement, identify what an external peer can
observe, and write that behavior against the `runner` fixture.

The goal is not to mirror a node's internal control flow. The goal is to say
what a peer sees.

## File Layout

BOLT behavior tests should be named so the target is visible from the path.

- `tests/test_bolt1-01-init.py` covers BOLT #1 `init` behavior.
- `tests/test_bolt1-02-control.py` covers BOLT #1 control messages such as
  `ping` and `pong`.
- Future BOLT2 tests should use names such as
  `tests/test_bolt2-20-open-channel.py`.

Core helper tests can keep implementation-oriented names such as
`tests/test_core.py`, `tests/test_authoring.py`, and
`tests/test_runner_contract.py`.

## From Requirement To Test

Do not copy a spec paragraph directly into code. First reduce it into a small
test shape.

- `actor`: which side must behave?
- `trigger`: what message or event starts the requirement?
- `observable behavior`: what message, disconnect, silence, or chain effect can
  the test observe?
- `runner fit`: can `PeerSession` express it, or does it need chain control or a
  node-specific helper?
- `test shape`: is it straight-line, a variant matrix, a step graph, or a live
  smoke test?

Prefer a straight-line peer conversation first.

```python
from lnprototestv2.codecs import bolt1


def test_echo_init(runner: Runner) -> None:
    # BOLT #1:
    # The sending node:
    #  - MUST send `init` as the first Lightning message for any connection.
    runner.start()
    try:
        session = runner.connect("03")
        received = session.recv(bolt1.Init)
        session.send(bolt1.Init(globalfeatures=b"", features=b""))
    finally:
        runner.stop()

    assert received == bolt1.Init()
```

The requirement comment stays close to the assertion or interaction it
justifies.

## Test Granularity

Keep tests common and grouped by meaningful observable behavior. Prefer shared
helpers, parametrization, or `runner.choose(...)` when multiple values exercise
the same requirement.

Do not split tests merely because the selected runner, helper implementation,
or setup details differ. A new test function should represent a distinct BOLT
requirement, externally visible outcome, or failure mode that is easier to
understand on its own.

## Peer Names

`runner.connect("03")` opens a named peer session. The string is not an `init`
payload, a feature bit, or a BOLT-level value.

The current CLN adapter uses that name as a deterministic local identity seed by
left-padding it into a 32-byte private key hex string. The dummy runner uses the
same name to isolate in-memory sessions. This makes examples reproducible and
lets tests assert that `"03"` and `"04"` are distinct peers.

Use stable names when the scenario needs reconnects, peer storage, or session
isolation.

## Sending And Receiving

Tests normally use generated message dataclasses.

```python
session.send(bolt1.Ping(num_pong_bytes=32, ignored=b""))
response = session.recv(bolt1.Pong)
```

`send` calls the runner's `MessageCodec.encode` with a typed generated message.
`recv` calls `MessageCodec.decode` and optionally checks the expected message
class.

When the BOLT requirement says that the node must not respond, use
`expect_no_message`.

```python
session.send(bolt1.Ping(num_pong_bytes=65_532, ignored=b""))
session.expect_no_message()
```

Do not assert on adapter-specific timeout text. Silence is part of the shared
`PeerSession` API.

## Runner Fixture Rule

BOLT tests should receive the `runner` fixture and should not import concrete
runner classes.

```python
from lnprototestv2.codecs import bolt1


def test_some_bolt_behavior(runner: Runner) -> None:
    runner.start()
    try:
        session = runner.connect("03")
        ...
    finally:
        runner.stop()
```

The selected pytest runner controls which implementation is under test.

```bash
pytest -q --runner=dummy tests/test_bolt1-01-init.py
pytest -q --runner=cln
pytest -q --runner=ldk
```

The pytest default is `--runner=dummy`.

## Shared Runner Coverage Rule

Shared BOLT tests are expected to work against every selected runner that
advertises the required capability. Write one case against the shared `runner`
fixture, then run the same case through the relevant live runner target.

Do not create parallel dummy-specific, CLN-specific, or LDK-specific cases for
the same BOLT requirement. If a scenario cannot run on a selected runner yet,
first narrow the scenario to the observable behavior the selected runners can
express, or add the missing adapter/model support. If the requirement is
explicitly optional for a runner, guard it with a runner capability so the full
live suite can still be collected and run.

## Variants With `runner.choose`

Use `runner.choose(...)` when one scenario should enumerate a small set of
meaningful protocol variants.

```python
def scenario(runner: Runner) -> None:
    side = runner.choose("side", ["opener", "accepter"])
    commitment = runner.choose("commitment", ["old", "current"])
    session = runner.connect("03")
    session.recv(bolt1.Init)
    session.send(bolt1.Init(globalfeatures=b"", features=b""))
```

`run_scenario(...)` explores deterministic choice paths. Choice names become
coverage points, so name them after the protocol decision being varied.

## Ordered Steps With `StepGraph`

Use `StepGraph` when multiple steps share setup and the order should be named.

```python
graph = StepGraph("bolt1-init")


@graph.step("connect")
def connect(runner: Runner) -> None:
    runner.connect("03").recv(bolt1.Init)


@graph.step("echo", after=["connect"])
def echo(runner: Runner) -> None:
    runner.sessions["03"].send(bolt1.Init(globalfeatures=b"", features=b""))
```

`StepGraph` is intentionally small. It gives a deterministic topological order.
It is not a full path executor. Use it only when named steps make the test more
readable than a straight-line function.

## What To Avoid

Do not import `DummyRunner` or `ClnRunner` from shared BOLT tests.

Do not duplicate a shared BOLT case into separate dummy and CLN files.

Do not add parser branches to a runner because a message is missing. Extend the
schema/generator path and regenerate the codec.

Do not hide unsupported runner behavior in the fixture. A shared BOLT test must
run through the same case on both the dummy and live CLN runners.

Do not start with dual funding, RBF, or channel reestablish unless the required
message codec and runner behavior can complete the whole observable
conversation. A small complete test is more valuable than a broad dummy-only
fragment.
