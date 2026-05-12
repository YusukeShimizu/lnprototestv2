"""Small procedural and decorator-style scenario authoring helpers."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from lnprototestv2.core import ChoiceRecord, Runner

StepCallable = Callable[[Runner], None]


@dataclass(frozen=True)
class ScenarioRun:
    """Result of one concrete choice-path execution."""

    path: dict[str, int]
    choices: list[ChoiceRecord]


@dataclass(frozen=True)
class ScenarioResult:
    """Summary of all explored scenario paths."""

    runs: list[ScenarioRun]


@dataclass(frozen=True)
class _Step:
    name: str
    after: tuple[str, ...]
    function: StepCallable


class StepGraph:
    """Tiny lnpt-style decorator DAG for scenario steps."""

    def __init__(self, name: str) -> None:
        """Create an empty named step graph."""
        self.name = name
        self._steps: dict[str, _Step] = {}

    def step(
        self,
        name: str,
        *,
        after: Iterable[str] = (),
    ) -> Callable[[StepCallable], StepCallable]:
        """Register a named step with optional dependencies."""

        def decorator(function: StepCallable) -> StepCallable:
            if name in self._steps:
                message = f"step {name!r} is already registered"
                raise ValueError(message)
            self._steps[name] = _Step(
                name=name,
                after=tuple(after),
                function=function,
            )
            return function

        return decorator

    def ordered_steps(self) -> list[str]:
        """Return a deterministic topological step order."""
        ordered: list[str] = []
        temporary: set[str] = set()
        permanent: set[str] = set()

        def visit(name: str) -> None:
            if name in permanent:
                return
            if name in temporary:
                message = f"cycle detected at step {name!r}"
                raise ValueError(message)
            if name not in self._steps:
                message = f"unknown step dependency {name!r}"
                raise ValueError(message)
            temporary.add(name)
            for dependency in self._steps[name].after:
                visit(dependency)
            temporary.remove(name)
            permanent.add(name)
            ordered.append(name)

        for name in self._steps:
            visit(name)
        return ordered

    def __call__(self, runner: Runner) -> None:
        """Execute steps in topological order."""
        for name in self.ordered_steps():
            self._steps[name].function(runner)


def run_scenario(scenario: StepCallable | StepGraph, runner: Runner) -> ScenarioResult:
    """Explore all deterministic runner.choose paths for a scenario."""
    queue: deque[dict[str, int]] = deque([{}])
    queued: set[tuple[tuple[str, int], ...]] = {()}
    runs: list[ScenarioRun] = []

    while queue:
        path = queue.popleft()
        runner.begin_choice_run(path)
        scenario(runner)
        choices = runner.finish_choice_run()
        runs.append(ScenarioRun(path=dict(path), choices=choices))

        for choice in choices:
            for index in range(choice.option_count):
                next_path = dict(path)
                if index == 0:
                    next_path.pop(choice.name, None)
                else:
                    next_path[choice.name] = index
                key = _path_key(next_path)
                if key not in queued:
                    queued.add(key)
                    queue.append(next_path)

    return ScenarioResult(runs=runs)


def _path_key(path: dict[str, int]) -> tuple[tuple[str, int], ...]:
    return tuple(sorted((name, index) for name, index in path.items() if index != 0))
