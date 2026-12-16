"""One-time Slack setup after installing the app (run with AWS credentials for the recipe account):

    python scripts/slack_setup.py [--ops-channel C0123ABCD]

Reads the bot token from SSM, checks it with auth.test, and stores the workspace id (slack/team_id) — and the
ops channel id for budget/alarm notices, if given. Prints nothing secret.
"""

from __future__ import annotations

import argparse
import json
import urllib.request

import boto3

PREFIX = "/recipeagent/slack"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ops-channel", help="channel id (C…/G…) for budget and alarm notices; invite the bot there")
    args = ap.parse_args()
    ssm = boto3.client("ssm")
    token = ssm.get_parameter(Name=f"{PREFIX}/bot_token", WithDecryption=True)["Parameter"]["Value"]
    req = urllib.request.Request("https://slack.com/api/auth.test", method="POST",
                                 headers={"Authorization": f"Bearer {token}"})
    me = json.loads(urllib.request.urlopen(req, timeout=15).read())  # noqa: S310 — fixed https URL
    if not me.get("ok"):
        raise SystemExit(f"auth.test failed: {me.get('error')}")
    ssm.put_parameter(Name=f"{PREFIX}/team_id", Value=me["team_id"], Type="String", Overwrite=True)
    print(f"workspace: {me['team']} — saved team_id; bot user: {me['user']}")
    if args.ops_channel:
        ssm.put_parameter(Name=f"{PREFIX}/ops_channel", Value=args.ops_channel, Type="String", Overwrite=True)
        print("saved ops_channel")


if __name__ == "__main__":
    main()
