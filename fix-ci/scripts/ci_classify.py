#!/usr/bin/env python3
"""Classify a CI failure and decide whether the agent can fix it.

A failing check falls into one of four classes, and the class decides what
happens next:

  bug        the change broke something — the agent fixes the code
  flaky      the test is unreliable — do not "fix" it by weakening it
  environment  the check is broken independently of the change
  pipeline   the CI configuration is wrong, not the code

The classification is made from evidence in the log, and every claim
records the evidence it was based on. A failure that cannot be reproduced
locally is a finding, not a dead end — it is reported as such, with the
differences that might explain it.

Exit codes:
  0  the failure was classified
  1  the input could not be read
  2  bad usage
"""

from __future__ import annotations

import argparse
import json
import re
import sys

# --- evidence patterns -------------------------------------------------------

# Each rule maps a log signature to a class and a reason. `strong` means the
# signature is decisive on its own; `weak` means it only tilts the balance.
RULES = (
    {
        "class": "bug",
        "strength": "strong",
        "reason": "a test assertion failed in the changed code",
        "patterns": (
            r"--- FAIL:",
            r"AssertionError",
            r"expected .{0,40} but got",
            r"expected: .*\n.*actual:",
            r"Assertion failed",
        ),
    },
    {
        "class": "bug",
        "strength": "strong",
        "reason": "the code failed to compile or typecheck",
        "patterns": (
            r"cannot find (module|name|package)",
            r"undefined (symbol|reference|variable)",
            r"undefined:",
            r"no such file or directory: .*\.(go|ts|js|py)",
            r"syntax error",
            r"TS\d{4}",
            r"error TS\d+",
            r"\.go:\d+:\d+:",
            r"pkg-config: error",
            r"undefined reference to",
            r"expected .* but found .* in",
            r"Compilation failed",
            r"error: expected",
        ),
    },
    {
        "class": "bug",
        "strength": "strong",
        "reason": "a runtime error in the changed code",
        "patterns": (
            r"panic:",
            r"Traceback \(most recent call last\)",
            r"TypeError:",
            r"ReferenceError:",
            r"KeyError:",
            r"NullPointerException",
            r"nil pointer dereference",
            r"index out of range",
        ),
    },
    {
        "class": "security",
        "strength": "strong",
        "reason": "a security scan found vulnerabilities or secrets",
        "patterns": (
            r"CRITICAL Vulnerabilities Found",
            r"High Vulnerabilities Found",
            r"contains \d+ CRITICAL",
            r"CVE-\d{4}-\d+",
            r"Total: \d+ \(HIGH: \d+",
            r"Secret scanning is enabled",
            r"secrets? found",
            r"vulnerabilities found",
            r"Total: \d+ \(CRITICAL: \d+",
            r"CRITICAL: \d+",
            r"HIGH: \d+",
        ),
    },
    {
        "class": "environment",
        "strength": "strong",
        "reason": "the check could not reach a dependency it needs",
        "patterns": (
            r"connection refused",
            r"could not resolve host",
            r"no such host",
            r"i/o timeout",
            r"ETIMEDOUT",
            r"ECONNREFUSED",
            r"502 Bad Gateway",
            r"503 Service Unavailable",
            r"dial tcp .*: connect: connection refused",
            r"TLS handshake timeout",
            r"certificate has expired",
            r"x509: certificate",
            r"Unable to locate package",
            r"404 Not Found",
        ),
    },
    {
        "class": "environment",
        "strength": "strong",
        "reason": "a required credential or secret was not available",
        "patterns": (
            r"could not find credentials",
            r"Unable to locate credentials",
            r"authentication required",
            r"401 Unauthorized",
            r"403 Forbidden",
            r"permission denied",
            r"secret.*not found",
            r"token.*not found",
            r"missing.*environment variable",
        ),
    },
    {
        "class": "pipeline",
        "strength": "strong",
        "reason": "the CI configuration itself is wrong",
        "patterns": (
            r"Invalid workflow file",
            r"Invalid workflow syntax",
            r"error validating workflow",
            r"workflow_dispatch",
            r"unexpected key",
            r"missing required argument",
            r"no such file or directory: .*\.ya?ml",
            r"YAMLException",
            r"could not find or load .*\.ya?ml",
            r"Unknown runner label",
            r"no runner matching",
        ),
    },
    {
        "class": "flaky",
        "strength": "weak",
        "reason": "the failure mentions timing or ordering, which points at a race",
        "patterns": (
            r"timeout",
            r"timed out",
            r"deadlock",
            r"race condition",
            r"flaky",
            r"intermittent",
            r"not deterministic",
            r"order of execution",
            r"eventually consistent",
        ),
    },
)

# A test that failed only in some runs is flaky even if the error text
# looks like a real assertion failure.
FLAKY_MARKERS = (
    r"failed \d+ times? out of",
    r"\d+/\d+ tests? passed",
    r"passed on retry",
    r"retry \d+ of",
    r"flakiness detected",
)


def find_evidence(log: str) -> list[dict]:
    """Return the rules whose patterns appear in the log."""
    evidence = []
    for rule in RULES:
        for pattern in rule["patterns"]:
            match = re.search(pattern, log, re.IGNORECASE | re.MULTILINE)
            if match:
                evidence.append(
                    {
                        "class": rule["class"],
                        "strength": rule["strength"],
                        "reason": rule["reason"],
                        "matched": match.group(0)[:200],
                        "pattern": pattern,
                    }
                )
                break
    return evidence


def find_flaky_markers(log: str) -> list[str]:
    """Return the flaky-specific markers found in the log."""
    found = []
    for pattern in FLAKY_MARKERS:
        for match in re.finditer(pattern, log, re.IGNORECASE):
            found.append(match.group(0))
    return found


ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]|\x1b\][^\x07]*\x07")


def strip_ansi(text: str) -> str:
    """Remove ANSI escape sequences from a CI log.

    GitLab traces are wrapped in colour codes, and a pattern that is
    split across an escape sequence will not match. Stripping them first
    makes the patterns reliable.
    """
    return ANSI_RE.sub("", text or "")


def classify(log: str) -> dict:
    """Classify a failure from its log.

    Strong evidence wins. When several strong rules of different classes
    match, the first is reported but the conflict is recorded — a log that
    says both "connection refused" and "AssertionError" is usually a
    cascading failure where the connection error came first.
    """
    evidence = find_evidence(log)
    flaky_markers = find_flaky_markers(log)

    strong = [e for e in evidence if e["strength"] == "strong"]
    weak = [e for e in evidence if e["strength"] == "weak"]

    conflicts = sorted({e["class"] for e in strong})
    if len(conflicts) > 1:
        # Prefer the class whose evidence appears earliest in the log —
        # the first failure is the cause, later ones are consequences.
        first_positions = {}
        for entry in strong:
            position = log.lower().find(entry["matched"].lower())
            if position == -1:
                position = len(log)
            current = first_positions.get(entry["class"])
            if current is None or position < current:
                first_positions[entry["class"]] = position
        chosen = min(first_positions, key=lambda key: first_positions[key])
    elif strong:
        chosen = strong[0]["class"]
    elif flaky_markers:
        chosen = "flaky"
    elif weak:
        chosen = weak[0]["class"]
    else:
        chosen = "unknown"

    if flaky_markers and chosen not in ("flaky", "environment"):
        # A retry that passed is decisive evidence of flakiness.
        chosen = "flaky"

    if chosen == "flaky" and flaky_markers:
        confidence = "high"
    elif strong:
        confidence = "high"
    elif weak:
        confidence = "low"
    else:
        confidence = "none"

    guidance = {
        "bug": "Fix the code, verify locally, push, and re-watch the check.",
        "flaky": (
            "Do NOT weaken the test, add a retry, or set continue-on-error. "
            "Find the source of the nondeterminism and fix that; if it cannot "
            "be fixed now, quarantine it with an owner and a removal date."
        ),
        "environment": (
            "The code is probably fine. Check whether the failure also happens "
            "on the base branch — if it does, it is not caused by this change."
        ),
        "pipeline": "Fix the CI configuration, not the application code.",
        "security": (
            "A security scan found vulnerabilities. This is not a test failure — "
            "do not suppress the scan or lower its threshold. Either upgrade the "
            "affected dependency or base image, or record an accepted risk with "
            "a justification and an owner."
        ),
        "unknown": (
            "Not enough signal to classify. Read the full log, or reproduce it "
            "locally, before changing anything."
        ),
    }[chosen]

    return {
        "classification": chosen,
        "confidence": confidence,
        "evidence": evidence,
        "flakyMarkers": flaky_markers,
        "conflictingClasses": conflicts if len(conflicts) > 1 else [],
        "guidance": guidance,
        "actionable": chosen in ("bug", "pipeline", "security"),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--log-file",
        "--log",
        dest="log_file",
        help="Path to a log file. Use - to read stdin.",
    )
    parser.add_argument("--log-text", default="", help="The log itself, if short.")
    parser.add_argument("--json", action="store_true", help="Print the result as JSON.")
    args = parser.parse_args()

    if args.log_file == "-":
        log = sys.stdin.read()
    elif args.log_file:
        try:
            with open(args.log_file, encoding="utf-8", errors="replace") as handle:
                log = handle.read()
        except OSError as exc:
            print(f"could not read {args.log_file}: {exc}", file=sys.stderr)
            return 1
    else:
        log = args.log_text

    if not log.strip():
        print("no log to classify", file=sys.stderr)
        return 1

    log = strip_ansi(log)
    result = classify(log)
    result["logLength"] = len(log)

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"Classification: {result['classification']}")
        print(f"Confidence:      {result['confidence']}")
        print(f"Guidance:        {result['guidance']}")
        if result["evidence"]:
            print("\nEvidence:")
            for entry in result["evidence"]:
                print(f"  [{entry['strength']}] {entry['reason']}")
                print(f"      matched: {entry['matched']!r}")
        if result["flakyMarkers"]:
            print(f"\nFlaky markers: {', '.join(result['flakyMarkers'])}")
        if result["conflictingClasses"]:
            print(
                f"\nNote: conflicting evidence {result['conflictingClasses']} — "
                "the earliest one was taken as the cause"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
