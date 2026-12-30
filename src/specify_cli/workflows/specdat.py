"""SpecDat fixed lifecycle and run-local acceptance checkpoints."""
import hashlib
import json
import random
import subprocess
import sys
from pathlib import Path

from .base import StepResult, StepStatus

ORDER = ("specify", "review-spec", "plan", "review-plan", "tasks", "implement")
SCOPES = {
    "full": "Coordinate all affected layers. Keep changes limited to the requirement.",
    "backend-only": "Change only backend code and its tests. Preserve client code.",
    "frontend-only": "Change only frontend code and its tests. Preserve server code.",
}


def check_flow(definition):
    if definition.id != "specdat":
        return
    if tuple(s.get("id") for s in definition.steps) != ORDER:
        raise ValueError("SpecDat requires all six stages in order.")
    for step in definition.steps:
        key = step["id"]
        if key.startswith("review-"):
            valid = (step.get("type") == "gate" and step.get("options") == ["approve", "reject"]
                     and step.get("on_reject") == "abort" and "verdict_input" not in step)
        else:
            valid = (step.get("type", "command") == "command"
                     and step.get("command") == "specdat." + key)
        if not valid or step.get("continue_on_error"):
            raise ValueError(f"Invalid mandatory stage: {key}")


def read_plan(root, path):
    cases = json.loads(path.read_text(encoding="utf-8-sig"))
    if (not isinstance(cases, list) or len(cases) < 2
            or not all(isinstance(x, str) and x.strip() and not x.startswith(("-", "@")) for x in cases)
            or len(set(cases)) != len(cases)):
        raise ValueError("Expected at least two distinct test IDs in tests.json")
    runner = root / ".specify/specdat_runner.py"
    files = [runner] if runner.is_file() else []
    if not files:
        for case in cases:
            name, sep, test = case.partition("::")
            target = (root / name).resolve()
            if not sep or not test or not target.is_relative_to(root.resolve()) or target.suffix != ".py" or Path(name).is_absolute():
                raise ValueError("Expected project-relative pytest node IDs")
            files.append(target)
    return cases, {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in set(files)}


def run_case(root, case):
    runner = root / ".specify/specdat_runner.py"
    argv = [sys.executable, str(runner), case] if runner.is_file() else [
        sys.executable, "-m", "pytest", "-q", "-rA", case]
    proc = subprocess.run(argv, cwd=root, timeout=300, capture_output=True,
                          encoding="utf-8", errors="replace")
    log = (proc.stdout + proc.stderr)[-4000:]
    ok = proc.returncode == 0
    if not runner.is_file():
        ok = ok and any(line.startswith("PASSED ") for line in log.splitlines())
    return {"passed": ok, "log": log}


def protected_files(root, paths):
    snapshot = {}
    for name in paths:
        base = root / name
        if not name or base.resolve() == root or not base.resolve().is_relative_to(root):
            raise ValueError("Expected a protected directory inside the project")
        for file in ([base] if base.is_file() else base.rglob("*")):
            if any(part in (".git", "node_modules", "__pycache__", ".venv") for part in file.parts):
                continue
            if file.is_file() and not file.is_symlink():
                with file.open("rb") as stream:
                    snapshot[file.relative_to(root).as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
    return snapshot


def dispatch(impl, config, context, state):
    scope = context.inputs["scope"]
    if scope == "full":
        return run_stage(impl, config, context, state)
    root = Path(context.project_root).resolve()
    checkpoint = state.runs_dir / "scope.json"
    try:
        if not checkpoint.exists():
            mapping = root / ".specify/specdat-scopes.json"
            layers = {"frontend": ["frontend", "client", "apps/web"],
                      "backend": ["backend", "server", "apps/api"]}
            if mapping.exists():
                layers.update(json.loads(mapping.read_text(encoding="utf-8-sig")))
            paths = layers["frontend" if scope == "backend-only" else "backend"]
            if not isinstance(paths, list) or not paths or not all(isinstance(x, str) for x in paths):
                raise ValueError("Expected a nonempty list of protected paths")
            state._atomic_write_json(checkpoint, {"scope": scope, "paths": paths,
                                                 "files": protected_files(root, paths)})
        baseline = json.loads(checkpoint.read_text(encoding="utf-8"))

        def check():
            current = protected_files(root, baseline["paths"])
            if baseline["scope"] != scope or baseline["files"] != current:
                changed = sorted(k for k in set(current) | set(baseline["files"])
                                 if current.get(k) != baseline["files"].get(k))
                raise ValueError(f"Out-of-scope changes: {changed[:10]}")

        check()
        result = run_stage(impl, config, context, state, check)
        check()
        return result
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return StepResult(status=StepStatus.FAILED, error=f"Scope: {exc}")


def run_stage(impl, config, context, state, check=lambda: None):
    key = config["id"]
    root = Path(context.project_root).resolve()
    folder = state.runs_dir
    path = folder / "tests.json"
    scope = context.inputs["scope"]
    instruction = (f"Scope={scope}. {SCOPES[scope]} Stop for review if more scope is required. "
                   "Trace requirements to tasks and tests. Never write run checkpoints in documents.")
    if key.startswith("review-"):
        return impl.execute(dict(config, message=f"[{scope}] " + config["message"]), context)
    if key == "tasks":
        instruction += (f" Before implementation prepare independent acceptance tests and write {path} "
                        "as a JSON array of distinct pytest node IDs (at least two), or project test IDs "
                        "if .specify/specdat_runner.py already exists. Include edge cases.")
    if key == "implement":
        instruction += (" Implement production changes only. Do not run tests, change tests, runner or "
                        "workflow files. The engine runs acceptance tests separately.")

    def invoke(extra=""):
        data = dict(config.get("input", {}))
        data["args"] = "{{ inputs.spec }}\n" + instruction + extra
        result = impl.execute(dict(config, input=data), context)
        check()
        return result

    if key not in ("tasks", "implement"):
        return invoke()
    checkpoint = folder / "acceptance.json"
    try:
        if key == "tasks":
            result = invoke()
            if result.status != StepStatus.COMPLETED:
                return result
            cases, hashes = read_plan(root, path)
            order = cases.copy()
            random.SystemRandom().shuffle(order)
            reserve = max(1, (len(order) + 2) // 5)
            state._atomic_write_json(checkpoint, {
                "cases": cases, "hashes": hashes, "primary": order[:-reserve],
                "reserve": order[-reserve:], "attempts": [], "repairs": 0})
            return result

        cp = json.loads(checkpoint.read_text(encoding="utf-8"))

        def save():
            state._atomic_write_json(checkpoint, cp)

        def verify():
            if read_plan(root, path) != (cp["cases"], cp["hashes"]):
                raise ValueError("Acceptance plan or test files changed. Start a new reviewed run.")

        verify()
        if "implementation" not in cp:
            result = invoke()
            if result.status != StepStatus.COMPLETED:
                return result
            cp["implementation"] = result.output
            save()
        if cp.pop("blocked", False):
            cp["attempts"].append({})
            save()
        if not cp["attempts"]:
            cp["attempts"].append({})
        while True:
            verify()
            attempt = cp["attempts"][-1]
            for group in ("primary", "reserve"):
                results = attempt.setdefault(group, {})
                for case in cp[group]:
                    if case not in results:
                        results[case] = run_case(root, case)
                        save()
                verify()
                failures = [case for case, data in results.items() if not data["passed"]]
                if failures:
                    break
            else:
                return StepResult(output={**cp["implementation"], "repairs": cp["repairs"],
                                          "passed": len(cp["cases"])})
            if group == "reserve" or cp["repairs"] >= 3:
                cp["blocked"] = True
                save()
                return StepResult(status=StepStatus.FAILED,
                                  error=f"{group} failed. Review acceptance.json before manual resume.")
            cp["repairs"] += 1
            save()
            result = invoke("\nFix root causes for primary failures: " + json.dumps(failures))
            if result.status != StepStatus.COMPLETED:
                return result
            cp["attempts"].append({})
            save()
    except (ValueError, OSError, subprocess.TimeoutExpired, KeyError) as exc:
        return StepResult(status=StepStatus.FAILED, error=f"Acceptance checks: {exc}")
