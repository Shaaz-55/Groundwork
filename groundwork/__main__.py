import argparse
import json
import os
import sys
from pathlib import Path

from .review import Incomplete, render, review
from .services import GitHub, openai_model


def run_pr(client, model=openai_model):
    initial = client.call(client.pr)
    def version(pr):
        return pr["base"]["sha"], pr["head"]["sha"], pr["state"]
    if initial["state"] != "open":
        return 0
    sha = initial["head"]["sha"]
    status = 0
    try:
        report = review(*client.snapshot(initial), model)
        body = render(report, client.repo, client.number, sha)
        if len(body) > 59000:
            raise Incomplete("The review exceeds the comment size limit.")
        print("Changed-line gate:", report["proposed"], "proposed,", report["anchored"],
              "anchored,", len(report["findings"]), "verified.")
    except Exception as exc:
        # Keep provider payloads, source text and secrets out of failure messages.
        detail = str(exc) if isinstance(exc, Incomplete) else f"Unexpected {type(exc).__name__}."
        body = f"## Groundwork review incomplete · `{sha[:12]}`\n\n{detail}"
        status = 1
    if version(initial) != version(client.call(client.pr)):
        raise Incomplete("The PR changed during review. Discarded this result.")
    print(body if status else "Publishing the review for " + sha[:12])
    client.publish(body)
    return status


def main():
    parser = argparse.ArgumentParser(description="Evidence-backed GitHub PR reviewer")
    parser.add_argument("command", choices=["github", "demo", "evaluate"])
    parser.add_argument("--live-model", action="store_true", help="Use the configured model for demo/evaluation")
    args = parser.parse_args()
    if args.command != "github":
        from .demo import run
        return run(args.command, args.live_model)
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    client = GitHub(os.environ["GITHUB_REPOSITORY"], int(event["number"]), os.environ["GITHUB_TOKEN"])
    return run_pr(client)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print("Groundwork review incomplete.", str(exc) if isinstance(exc, Incomplete)
              else type(exc).__name__, file=sys.stderr)
        sys.exit(1)
