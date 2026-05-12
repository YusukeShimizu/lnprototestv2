# pyright: reportUnusedFunction=false

from __future__ import annotations

import pytest

from lnprototestv2 import Runner, StepGraph, run_scenario
from lnprototestv2.codecs import bolt1
from lnprototestv2.runners.dummy import DummyChain, DummyNode, make_init_codec


def make_runner() -> Runner:
    return Runner(node=DummyNode(), chain=DummyChain(), codec=make_init_codec())


def test_runner_choose_enumerates_variants_deterministically() -> None:
    runner = make_runner()
    visited: list[tuple[str, str]] = []

    def scenario(active_runner: Runner) -> None:
        side = active_runner.choose("side", ["opener", "accepter"])
        commitment = active_runner.choose("commitment", ["old", "current"])
        visited.append((side, commitment))

    result = run_scenario(scenario, runner)

    assert [run.path for run in result.runs] == [
        {},
        {"side": 1},
        {"commitment": 1},
        {"side": 1, "commitment": 1},
    ]
    assert visited == [
        ("opener", "old"),
        ("accepter", "old"),
        ("opener", "current"),
        ("accepter", "current"),
    ]


def test_step_graph_runs_dependencies_before_dependents() -> None:
    graph = StepGraph("bolt1-init")
    seen: list[str] = []

    @graph.step("echo", after=["connect"])
    def echo(active_runner: Runner) -> None:
        seen.append("echo")
        active_runner.sessions["03"].send(bolt1.Init(globalfeatures=b"", features=b""))

    @graph.step("connect")
    def connect(active_runner: Runner) -> None:
        seen.append("connect")
        active_runner.connect("03").recv(bolt1.Init)

    result = run_scenario(graph, make_runner())

    assert seen == ["connect", "echo"]
    assert len(result.runs) == 1


def test_step_graph_reports_cycles() -> None:
    graph = StepGraph("cycle")

    @graph.step("a", after=["b"])
    def a(_: Runner) -> None:
        return

    @graph.step("b", after=["a"])
    def b(_: Runner) -> None:
        return

    with pytest.raises(ValueError, match="cycle detected"):
        graph.ordered_steps()


def test_step_graph_reports_unknown_dependencies() -> None:
    graph = StepGraph("missing")

    @graph.step("a", after=["missing"])
    def a(_: Runner) -> None:
        return

    with pytest.raises(ValueError, match="unknown step dependency 'missing'"):
        graph.ordered_steps()
