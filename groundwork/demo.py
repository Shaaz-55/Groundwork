"""Small labeled fixtures for inspection, repeatable pipeline tests and live evaluation."""
import difflib
import json
import time

from .review import Incomplete, review
from .services import openai_model

BASE = """def session_status(expired):
    if expired:
        return "expired"
    return "valid"
"""
TEST = """from session import session_status

def test_expired():
    assert session_status(True) == "expired"
"""
BUG = BASE.replace('return "expired"', 'return "valid"')
CASES = {
    "normal": BASE.replace("if expired:", "if expired:  # Reject expired sessions."),
    "known defect": BUG,
    "ambiguous": BASE.replace('return "valid"', 'return "active"'),
    "tool failure": BUG,
}


def inputs(source):
    diff = list(difflib.unified_diff(BASE.splitlines(), source.splitlines(), lineterm=""))[2:]
    files = [dict(filename="session.py", status="modified", patch="\n".join(diff),
                  additions=sum(x.startswith("+") for x in diff),
                  deletions=sum(x.startswith("-") for x in diff))]
    docs = {"session.py": source, "tests/test_session.py": TEST}
    return files, list(docs), docs.__getitem__


def fixture_model(case):
    def respond(stage, evidence):
        if case == "tool failure":
            raise Incomplete("Simulated model service outage.")
        if stage == "verify":
            return [0] if case == "known defect" else []
        if case == "normal":
            return []
        line = 3 if case == "known defect" else 4
        item = dict(file="session.py", side="R", line=line,
                    quote=CASES[case].splitlines()[line - 1], severity="medium",
                    behavior="An expired session returns valid." if case == "known defect"
                    else "A caller may depend on the old spelling.",
                    reason="The expired branch returns valid. test_expired expects expired."
                    if case == "known defect" else "No caller contract was supplied.")
        return [item, dict(item, line=88)]
    return respond


def run(command, live):
    cases = ["known defect"] if command == "demo" else list(CASES)
    tp = fp = found = noisy = incomplete = incorrect = 0
    print("Live model" if live else "Offline scripted model responses")
    for case in cases:
        files, paths, read = inputs(CASES[case])
        provider = openai_model if live and case != "tool failure" else fixture_model(case)
        def traced(stage, evidence):
            result = provider(stage, evidence)
            if command == "demo":
                print(stage, json.dumps(result, indent=2))
            return result
        if command == "demo":
            print(files[0]["patch"])
        started = time.monotonic()
        try:
            report = review(files, paths, read, traced)
        except Incomplete as exc:
            print(case, "INCOMPLETE:", exc)
            incomplete += 1
            incorrect += case != "tool failure"
            continue
        findings = report["findings"]
        # For live runs, the location metric is automated. A person must assess semantics.
        matches = [f for f in findings if case == "known defect" and f["file"] == "session.py"
                   and f["line"] == 3 and "expir" in f["behavior"].lower() and "valid" in f["behavior"].lower()]
        tp += min(1, len(matches))
        fp += len(findings) - min(1, len(matches))
        found += bool(matches)
        noisy += case in ("normal", "ambiguous") and bool(findings)
        incorrect += (case == "tool failure" or (case == "known defect" and not matches)
                      or len(findings) != min(1, len(matches)))
        print(case, json.dumps(report, indent=2), f"agent elapsed {time.monotonic()-started:.3f}s")
    if command == "evaluate":
        precision = f"{tp}/{tp + fp}" if tp + fp else "undefined (0 findings)"
        print(f"Labeled finding precision: {precision} | known-defect coverage: {found}/1 | "
              f"non-issue cases flagged: {noisy}/2 | incomplete cases: {incomplete}/4")
    return int(bool(incorrect))
