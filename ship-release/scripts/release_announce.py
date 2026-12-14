#!/usr/bin/env python3
"""Announce a release.

The last edge of the release loop: the release exists, and now the people
who need to know about it are told. Three channels are supported — a Slack
webhook, a plain webhook, and a file that another system picks up.

The announcement is not sent unless the release has been verified, unless
`--allow-unverified` is passed. A message about a release that does not
exist is worse than no message.

Exit codes:
  0  the announcement was sent
  1  the announcement failed, or a precondition failed
  2  bad usage
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bootstrap  # noqa: E402

bootstrap.add_shared_to_path(os.path.dirname(os.path.abspath(__file__)))


def render_slack(text: str) -> dict:
    """Wrap the message in Slack's block format."""
    return {"text": text, "blocks": [{"type": "section", "text": {"type": "mrkdwn", "text": text}}]}


def render_plain(text: str) -> dict:
    """A minimal JSON body for a generic webhook."""
    return {"text": text, "message": text, "release": text}


def post_json(url: str, payload: dict, timeout: int = 30) -> tuple[int, str]:
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
            return response.status, body
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        return exc.code, body
    except (urllib.error.URLError, OSError) as exc:
        return 1, str(exc)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True, help="The released version.")
    parser.add_argument(
        "--message", default="", help="The announcement text. Use - to read stdin."
    )
    parser.add_argument("--message-file", default="", help="File holding the text.")
    parser.add_argument(
        "--webhook",
        default="",
        help="The webhook URL. Slack is detected from the URL shape.",
    )
    parser.add_argument(
        "--output",
        default="",
        help="Write the announcement to a file instead of sending it.",
    )
    parser.add_argument(
        "--allow-unverified",
        action="store_true",
        help="Send even though the release has not been verified.",
    )
    parser.add_argument(
        "--verified",
        action="store_true",
        help="Assert that the release has already been verified.",
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    if args.message == "-":
        message = sys.stdin.read()
    elif args.message_file:
        try:
            with open(args.message_file, encoding="utf-8") as handle:
                message = handle.read()
        except OSError as exc:
            print(f"could not read {args.message_file}: {exc}", file=sys.stderr)
            return 2
    else:
        message = args.message

    if not message.strip():
        print("no announcement text", file=sys.stderr)
        return 2

    if not args.output and not args.webhook:
        print("either --webhook or --output is needed", file=sys.stderr)
        return 2

    # The gate: an announcement about a release that does not exist is
    # worse than no announcement.
    if not args.verified and not args.allow_unverified:
        print(
            "the release has not been verified — run release_verify.py first, "
            "or pass --allow-unverified if you know it is there",
            file=sys.stderr,
        )
        return 1

    if args.dry_run:
        print(
            json.dumps(
                {
                    "version": args.version,
                    "webhook": bool(args.webhook),
                    "output": args.output,
                    "message": message,
                },
                indent=2,
            )
        )
        return 0

    if args.output:
        try:
            directory = os.path.dirname(args.output)
            if directory:
                os.makedirs(directory, exist_ok=True)
            with open(args.output, "w", encoding="utf-8") as handle:
                handle.write(message)
        except OSError as exc:
            print(f"could not write {args.output}: {exc}", file=sys.stderr)
            return 1
        print(json.dumps({"written": args.output, "version": args.version}, indent=2))
        return 0

    is_slack = "hooks.slack.com" in args.webhook
    payload = render_slack(message) if is_slack else render_plain(message)

    status, body = post_json(args.webhook, payload)
    if status < 200 or status >= 300:
        print(
            f"the webhook answered {status}: {body.strip()[:500]}",
            file=sys.stderr,
        )
        return 1

    print(
        json.dumps(
            {
                "sent": True,
                "channel": "slack" if is_slack else "webhook",
                "status": status,
                "version": args.version,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
