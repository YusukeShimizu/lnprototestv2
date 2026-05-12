from __future__ import annotations

from collections.abc import Callable, Iterator
from importlib import import_module
from pathlib import Path
from typing import Final, Protocol, cast

import pytest

from lnprototestv2 import Runner

RunnerFactory = Callable[[Path], Runner]
_RUNNER_NAMES: Final[tuple[str, ...]] = ("dummy", "cln", "ldk")


class _EnvRunnerFactory(Protocol):
    def from_env(self, *, work_dir: Path | None = None) -> Runner: ...


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--runner",
        action="store",
        default=None,
        help="runner adapter to use for BOLT tests: dummy, cln, or ldk",
    )
    parser.addoption(
        "--runners",
        action="store",
        default=None,
        help="comma-separated runner adapters to use for BOLT tests",
    )


def pytest_configure(config: pytest.Config) -> None:
    _runner_names(config)


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    if "runner" not in metafunc.fixturenames:
        return
    if cast("str | None", metafunc.config.getoption("runners")) is None:
        return
    runner_names = _runner_names(metafunc.config)
    metafunc.parametrize("runner", runner_names, indirect=True, ids=runner_names)


@pytest.fixture
def runner(
    request: pytest.FixtureRequest,
    pytestconfig: pytest.Config,
    tmp_path: Path,
) -> Iterator[Runner]:
    requested_runner = getattr(request, "param", None)
    if requested_runner is None:
        runner_name = _runner_names(pytestconfig)[0]
    elif isinstance(requested_runner, str):
        runner_name = requested_runner
    else:
        message = f"runner fixture parameter must be a string: {requested_runner!r}"
        raise TypeError(message)
    factory = _runner_factory(runner_name)
    active_runner = factory(tmp_path)
    try:
        yield active_runner
    finally:
        active_runner.stop()


def _runner_names(config: pytest.Config) -> tuple[str, ...]:
    runner = cast("str | None", config.getoption("runner"))
    runners = cast("str | None", config.getoption("runners"))
    if runner is not None and runners is not None:
        message = "use either --runner or --runners, not both"
        raise pytest.UsageError(message)
    names: tuple[str, ...]
    if runners is None:
        names = (runner or "dummy",)
    else:
        names = tuple(name.strip() for name in runners.split(",") if name.strip())
        if not names:
            message = "--runners must list at least one runner"
            raise pytest.UsageError(message)
    for name in names:
        _runner_factory(name)
    return names


def _runner_factory(name: str) -> RunnerFactory:
    if name == "dummy":
        return _make_dummy_runner
    if name == "cln":
        return _make_cln_runner
    if name == "ldk":
        return _make_ldk_runner
    expected = ", ".join(_RUNNER_NAMES)
    message = f"unknown runner value {name!r}; expected one of: {expected}"
    raise pytest.UsageError(message)


def _make_dummy_runner(_: Path) -> Runner:
    runner_factory = cast(
        "Callable[[], Runner]",
        _runner_symbol("dummy", "DummyRunner"),
    )
    return runner_factory()


def _make_cln_runner(work_dir: Path) -> Runner:
    runner_factory = cast("_EnvRunnerFactory", _runner_symbol("cln", "ClnRunner"))
    return runner_factory.from_env(work_dir=work_dir)


def _make_ldk_runner(work_dir: Path) -> Runner:
    runner_factory = cast(
        "_EnvRunnerFactory",
        _runner_symbol("ldk", "LdkSampleRunner"),
    )
    return runner_factory.from_env(work_dir=work_dir)


def _runner_symbol(package: str, name: str) -> object:
    module = import_module(f"lnprototestv2.runners.{package}")
    return getattr(module, name)
