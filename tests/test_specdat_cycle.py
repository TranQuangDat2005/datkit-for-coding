import json
from pathlib import Path
import pytest
from specify_cli.workflows import STEP_REGISTRY, specdat
from specify_cli.workflows.base import RunStatus, StepResult, StepStatus
from specify_cli.workflows.engine import WorkflowEngine, WorkflowDefinition

FLOW = Path(__file__).resolve().parents[1] / "workflows/specdat/workflow.yml"


def test_order(tmp_path):
    e = WorkflowEngine(tmp_path)
    flow = WorkflowDefinition.from_yaml(FLOW)
    assert not e.validate(flow)
    flow.steps.pop(1)
    with pytest.raises(ValueError):
        e.execute(flow, {"spec": "x"})


@pytest.mark.parametrize("mode", ["repair", "reserve", "interrupt", "tamper", "limit"])
def test_cycle(tmp_path, monkeypatch, mode):
    e = WorkflowEngine(tmp_path)
    calls, checks = [], []
    runner = tmp_path / ".specify/specdat_runner.py"
    runner.parent.mkdir()
    runner.write_text("import sys\nassert sys.argv[1].isdigit()")
    def execute(config, context):
        key = config["id"]
        calls.append(key)
        assert "backend-only" in str(config)
        if key == "tasks":
            plan = tmp_path / ".specify/workflows/runs" / context.run_id / "tests.json"
            plan.write_text(json.dumps(list(map(str, range(10)))))
        if key == "implement" and mode == "tamper":
            runner.write_text("pass")
        return StepResult(output={"choice": "approve"})
    def check(root, case):
        if mode == "interrupt" and len(checks) == 5 and not interrupted:
            interrupted.append(True)
            raise KeyboardInterrupt
        checks.append(case)
        return {"passed": mode != "limit" and not (mode == "reserve" and len(checks) == 9)
                and not (mode == "repair" and len(checks) <= 4)}
    interrupted = []
    for kind in ("command", "gate"):
        monkeypatch.setattr(STEP_REGISTRY[kind], "execute", execute)
    monkeypatch.setattr(specdat, "run_case", check)
    state = e.execute(WorkflowDefinition.from_yaml(FLOW), {"spec":"x", "scope":"backend-only"})
    assert calls[:6] == list(specdat.ORDER)
    if mode == "interrupt":
        assert state.status == RunStatus.PAUSED
        with pytest.raises(ValueError):
            e.resume(state.run_id, {"scope":"full"})
        state = e.resume(state.run_id)
        assert len(checks) == len(set(checks)) == 10 and len(calls) == 6
    if mode == "repair":
        assert checks[:8] == checks[8:16] and len(checks) == 18 and len(set(checks)) == 10
    if mode in ("reserve", "tamper", "limit"):
        assert state.status == RunStatus.FAILED
        assert len(checks) == {"reserve":10, "tamper":0, "limit":32}[mode]
    else:
        assert state.status == RunStatus.COMPLETED, state.error


def test_real_runner(tmp_path):
    runner = tmp_path / ".specify/specdat_runner.py"
    runner.parent.mkdir()
    runner.write_text("import sys\nsys.exit(int(sys.argv[1]))")
    assert specdat.run_case(tmp_path, "0")["passed"]
    assert not specdat.run_case(tmp_path, "1")["passed"]


def test_scope_violation(tmp_path, monkeypatch):
    def execute(config, context):
        (tmp_path / "frontend").mkdir()
        (tmp_path / "frontend/page").write_text("outside scope")
        return StepResult()
    monkeypatch.setattr(STEP_REGISTRY["command"], "execute", execute)
    state = WorkflowEngine(tmp_path).execute(WorkflowDefinition.from_yaml(FLOW),
                                            {"spec":"x", "scope":"backend-only"})
    assert state.status == RunStatus.FAILED and "frontend/page" in state.error


def test_real_pytest(tmp_path):
    (tmp_path / "test_demo.py").write_text("def test_ok(): pass\ndef test_bad(): assert False\n")
    assert specdat.run_case(tmp_path, "test_demo.py::test_ok")["passed"]
    assert not specdat.run_case(tmp_path, "test_demo.py::test_bad")["passed"]
