"""Synthetic Bedrock pilot. Only preflight is offline."""

import argparse
import json

from .budget import Blocked
from .runner import run


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("preflight", help="Check local pilot and SDK shapes without AWS.")
    for name in ("qualify", "investigate"):
        command = commands.add_parser(name, allow_abbrev=False)
        command.add_argument("--authorize-live", action="store_true",
                             help="Authorize paid in-region Nova Lite requests for this command.")
    args = parser.parse_args(argv)
    try:
        report = run(args.action, getattr(args, "authorize_live", False))
    except Blocked as error:
        report = {"state": "blocked", "reason": str(error)}
    except Exception:
        report = {"state": "blocked", "reason": "local_check_failed"}
    print(json.dumps(report, allow_nan=False))
    return 0 if report["state"] in {"preflight_ok", "qualified", "preview_ready"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
