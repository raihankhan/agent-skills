#!/usr/bin/env python3
"""Create a Jira work item with acli, in a sprint on the target board.

Sprint membership is only settable at create time: the Jira sprint field is
`customfield_10020` and must be passed through `additionalAttributes`.

Exit codes:
  0  the work item was created; its key and URL are printed on stdout
  1  acli refused to create it (message on stderr)
  2  bad usage / missing configuration
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

SPRINT_FIELD = "customfield_10020"


def run(cmd: list[str]) -> tuple[int, str]:
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, str(exc)
    return result.returncode, (result.stdout or "") + (result.stderr or "")


def acli(args: list[str]) -> tuple[int, str]:
    return run(["acli", "jira"] + args)


def resolve_sprint(board_id: str, sprint: str) -> tuple[int | None, str]:
    """Resolve a sprint selector to a numeric sprint id.

    `sprint` may be "active", a numeric id, or a sprint name.
    """
    if sprint.isdigit():
        return int(sprint), sprint

    code, out = acli(["board", "list-sprints", "--id", board_id, "--json"])
    if code != 0:
        return None, out.strip()
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        return None, out.strip()

    sprints = data.get("sprints", data if isinstance(data, list) else [])
    if sprint == "active":
        for entry in sprints:
            if entry.get("state") == "active":
                return entry.get("id"), entry.get("name", "active")
        return None, "no active sprint on board " + board_id

    for entry in sprints:
        if entry.get("name", "").lower() == sprint.lower():
            return entry.get("id"), entry.get("name", sprint)
    return None, f"sprint '{sprint}' not found on board {board_id}"


def build_payload(args, sprint_id: int | None) -> dict:
    attributes: dict = {}
    if sprint_id:
        attributes[SPRINT_FIELD] = sprint_id

    payload: dict = {
        "projectKey": args.project_key,
        "issueType": args.issue_type,
        "title": args.title,
        "description": args.description,
    }
    if args.assignee:
        payload["assignee"] = args.assignee
    if args.labels:
        payload["labels"] = args.labels
    if attributes:
        payload["additionalAttributes"] = attributes
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-key", required=True)
    parser.add_argument("--board-id", required=True)
    parser.add_argument("--title", required=True)
    parser.add_argument("--description", default="")
    parser.add_argument("--issue-type", default="Task")
    parser.add_argument("--assignee", default="", help="Jira email, or '@me'.")
    parser.add_argument("--label", action="append", default=[], dest="labels")
    parser.add_argument("--sprint", default="active", help="'active', a sprint id, or a sprint name.")
    parser.add_argument("--site", default="", help="Atlassian site. Empty = the acli default.")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    sprint_id, sprint_name = resolve_sprint(args.board_id, args.sprint)
    if sprint_id is None:
        print(f"could not resolve a sprint: {sprint_name}", file=sys.stderr)
        return 1

    payload = build_payload(args, sprint_id)

    if args.dry_run:
        print(json.dumps({"payload": payload, "sprint": sprint_name}, indent=2))
        return 0

    payload_path = os.path.join(
        os.environ.get("TMPDIR", "/tmp"), f"ship-change-workitem-{os.getpid()}.json"
    )
    try:
        with open(payload_path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle)
        create_args = ["workitem", "create", "--from-json", payload_path]
        if args.site:
            create_args += ["--site", args.site]
        code, out = acli(create_args)
    finally:
        try:
            os.unlink(payload_path)
        except OSError:
            pass

    if code != 0:
        print(out.strip() or "acli failed to create the work item", file=sys.stderr)
        return 1

    key = extract_key(out)
    url = extract_url(out)
    print(
        json.dumps(
            {"key": key, "url": url, "sprintId": sprint_id, "sprint": sprint_name, "output": out.strip()},
            indent=2,
        )
    )
    return 0 if key else 1


def extract_key(text: str) -> str:
    import re

    match = re.search(r"\b([A-Z][A-Z0-9]+-\d+)\b", text)
    return match.group(1) if match else ""


def extract_url(text: str) -> str:
    import re

    match = re.search(r"https?://\S+", text)
    return match.group(0).rstrip(".,);") if match else ""


if __name__ == "__main__":
    sys.exit(main())
