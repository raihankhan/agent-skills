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
    # Values may arrive as ints (a board id parsed out of a URL); subprocess
    # only accepts strings.
    cmd = [str(part) for part in cmd]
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
    board_id = str(board_id)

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


def to_adf(text: str) -> dict:
    """Wrap plain text in an Atlassian Document Format paragraph.

    `acli jira workitem create --from-json` requires the description to be
    ADF; only the `--description` flag accepts plain text.
    """
    lines = text.splitlines() if text else [""]
    content = [
        {"type": "paragraph", "content": [{"type": "text", "text": line}]}
        for line in lines
    ]
    return {"version": 1, "type": "doc", "content": content}


def build_payload(args, sprint_id: int | None) -> dict:
    attributes: dict = {}
    if sprint_id:
        attributes[SPRINT_FIELD] = sprint_id

    # The keys here are the ones `acli jira workitem create --generate-json`
    # documents: `summary` (not `title`) and `type` (not `issueType`).
    payload: dict = {
        "projectKey": args.project_key,
        "type": args.issue_type,
        "summary": args.title,
        "description": to_adf(args.description),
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
    parser.add_argument(
        "--board-id",
        required=True,
        help="Jira board id. Accepts a number; it is passed to acli as a string.",
    )
    parser.add_argument("--title", required=True)
    parser.add_argument("--description", default="")
    parser.add_argument("--issue-type", default="Task")
    parser.add_argument("--assignee", default="", help="Jira email, or '@me'.")
    parser.add_argument("--label", action="append", default=[], dest="labels")
    parser.add_argument("--sprint", default="active", help="'active', a sprint id, or a sprint name.")
    parser.add_argument("--site", default="", help="Atlassian site to check against the acli config.")
    parser.add_argument("--no-verify", action="store_true", help="Skip the sprint membership check.")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    # The board id may arrive as an int when it comes from a parsed board
    # URL, but it has to be a string to go into a subprocess argument list.
    args.board_id = str(args.board_id)

    if args.site:
        code, out = acli(["board", "view", "--id", args.board_id])
        if code != 0:
            print(
                f"warning: board {args.board_id} was not found in the acli config — "
                f"the ticket may land on a different site",
                file=sys.stderr,
            )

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
        # `acli jira workitem create` has no --site flag; the site comes from the
        # authenticated acli config. `--site` is accepted for documentation and
        # cross-checking only.
        code, out = acli(["workitem", "create", "--from-json", payload_path])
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

    # Verify the sprint actually stuck. `acli jira sprint list-workitems` lags
    # behind newly created items, so read the field off the item itself.
    sprint_ok = None
    if key and not args.no_verify:
        sprint_ok = verify_sprint(key, sprint_id)

    result = {
        "key": key,
        "url": url,
        "sprintId": sprint_id,
        "sprint": sprint_name,
        "output": out.strip(),
    }
    if sprint_ok is not None:
        result["sprintVerified"] = sprint_ok
        if not sprint_ok:
            print(
                f"warning: {key} was created but is not in sprint {sprint_id} — "
                "delete it and recreate",
                file=sys.stderr,
            )
    print(json.dumps(result, indent=2))
    return 0 if key else 1


def extract_key(text: str) -> str:
    import re

    match = re.search(r"\b([A-Z][A-Z0-9]+-\d+)\b", text)
    return match.group(1) if match else ""


def verify_sprint(key: str, sprint_id: int) -> bool | None:
    """Check that the created work item carries the sprint field.

    The sprint field is not included in the default field set, so it has to be
    requested explicitly.
    """
    code, out = acli(["workitem", "view", key, "--fields", SPRINT_FIELD, "--json"])
    if code != 0:
        return None
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        return None
    field = data.get("fields", {}).get(SPRINT_FIELD)
    if not field:
        return False
    if isinstance(field, dict):
        field = [field]
    return any(entry.get("id") == sprint_id for entry in field)


def extract_url(text: str) -> str:
    import re

    match = re.search(r"https?://\S+", text)
    return match.group(0).rstrip(".,);") if match else ""


if __name__ == "__main__":
    sys.exit(main())
