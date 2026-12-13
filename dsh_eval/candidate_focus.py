"""Extract required failure roots and verify them against a second evaluation of the same evidence."""
from copy import deepcopy

from .diagnostics import assertion_causes
from .environment import snapshot_digest
from .evaluate import assertion_outcome
from .formats import require, validate_case


_POSITIONS = ("seq", "callSeq", "resultSeq", "afterResultSeq", "answerSeq", "endSeq")


def _locations(evidence):
    locations = []
    entries = evidence if isinstance(evidence, list) else [evidence]
    for item in entries:
        if isinstance(item, dict):
            position = {key: item[key] for key in _POSITIONS if type(item.get(key)) is int and item[key] >= 0}
            if position:
                locations.append(position)
    return locations


def build_focus(evaluation):
    """Retain each failed required root and the transitive prerequisites of its original rule."""
    require(isinstance(evaluation, dict) and evaluation.get("outcome") == "failed"
            and isinstance(evaluation.get("execution"), dict) and evaluation["execution"].get("status") == "completed"
            and isinstance(evaluation.get("recording"), dict) and evaluation["recording"].get("outcome") == "complete"
            and isinstance(evaluation.get("assertions"), dict) and evaluation["assertions"].get("outcome") == "failed",
            "Candidate requires completed execution, complete recording and failed required assertions")
    case = validate_case(evaluation.get("case"))
    require(evaluation.get("caseId") == case["caseId"], "Candidate case identity mismatch")
    causes = assertion_causes(evaluation)
    require(causes["status"] == "available", "Candidate requires verified assertion diagnostics")
    required = causes["byRole"]["required"]
    results = {row["id"]: row for row in evaluation["assertions"]["results"]}
    rules = case["assertions"]
    require(list(results) == [rule["id"] for rule in rules] and assertion_outcome(results.values()) == "failed",
            "Candidate assertion results disagree with the failed case")

    roots = []
    for issue in required["rootIssues"]:
        row = results[issue["id"]]
        if row["outcome"] == "failed":
            roots.append({"id": row["id"], "type": row["type"], "reasonCode": issue["reasonCode"],
                          "locations": _locations(row.get("evidence"))})
    require(roots, "Candidate requires a failed required root assertion")
    root_ids = {root["id"] for root in roots}
    retained = root_ids.copy()
    # validate_case guarantees every after edge points to an earlier rule.
    for rule in reversed(rules):
        if rule["id"] in retained and "after" in rule:
            retained.add(rule["after"])

    candidate = deepcopy({**case, "assertions": [rule for rule in rules if rule["id"] in retained]})
    validate_case(candidate)
    return candidate, {
        "roots": roots,
        "prerequisiteIds": [key for key in results if key in retained and key not in root_ids],
        "omittedAssertionIds": [key for key in results if key not in retained],
        "blockedAssertionIds": [row["id"] for row in required["blockedAssertions"]],
        "caseSha256": snapshot_digest(candidate),
    }


def _comparable(evaluation):
    # The focused evaluation uses a new case path and runs at a different time.
    require(isinstance(evaluation, dict) and isinstance(evaluation.get("association"), dict),
            "Missing candidate evaluation association")
    result = {key: value for key, value in evaluation.items() if key != "evaluatedAt"}
    result["association"] = {key: value for key, value in evaluation["association"].items() if key != "casePath"}
    return result


def verify_focus(original_evaluation, focused_evaluation, focus):
    """Check the entire retained evaluation, including exact definitions, evidence, and diagnostics."""
    candidate, expected_focus = build_focus(original_evaluation)
    require(snapshot_digest(focus) == snapshot_digest(expected_focus), "Candidate focus differs from original failure")
    retained = {rule["id"] for rule in candidate["assertions"]}
    expected = _comparable(original_evaluation)
    expected["case"] = candidate
    for key in ("assertions", "assertionDiagnostics"):
        section = original_evaluation[key]
        expected[key] = {**section, "results": [row for row in section["results"] if row["id"] in retained]}
    require(snapshot_digest(_comparable(focused_evaluation)) == snapshot_digest(expected),
            "Focused evaluation does not reproduce the original required failure on the same evidence")
