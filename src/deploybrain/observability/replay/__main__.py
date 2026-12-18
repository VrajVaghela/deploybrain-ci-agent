"""CLI entry point: python -m deploybrain.observability.replay <bundle|--s3 id|--list>."""

import argparse

from deploybrain.observability.schema import create_schema
from deploybrain.observability.store import Store

from .bundle import list_bundles, load
from .runner import replay
from .s3 import reanalyze


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DeployBrain offline replay CLI")
    parser.add_argument("bundle", nargs="?", help="Bundle name or path to JSON file")
    parser.add_argument("--s3", metavar="INCIDENT_ID", help="Re-analyze archived S3 log")
    parser.add_argument("--list", action="store_true", help="List available offline bundles")
    args = parser.parse_args(argv)

    if args.list:
        for name in list_bundles():
            print(name)
        return 0

    if not args.bundle and not args.s3:
        parser.print_help()
        return 1

    store = Store.from_env()
    try:
        create_schema(store.engine)
        if args.s3:
            inc_id = reanalyze(args.s3, store)
            print(inc_id)
            return 0
        bundle = load(args.bundle)
        inc_id = replay(bundle, store)
        print(inc_id)
        return 0
    finally:
        store.engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
