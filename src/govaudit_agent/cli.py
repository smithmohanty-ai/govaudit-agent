"""Command line entry point."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from pydantic import ValidationError

from .brand import CLI_NAME, PRODUCT_NAME
from .system import load_system


def _cmd_validate(args: argparse.Namespace) -> int:
    try:
        loaded = load_system(Path(args.system))
    except (ValidationError, ValueError) as exc:
        print(f"INVALID {args.system}\n{exc}", file=sys.stderr)
        return 1
    rec = loaded.record
    print(f"OK system {rec.id} (risk tier {rec.risk_tier}, owner {rec.owner.name})")
    print(f"   sha256 {loaded.digest}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog=CLI_NAME, description=PRODUCT_NAME)
    sub = p.add_subparsers(dest="command", required=True)

    v = sub.add_parser("validate", help="validate a system record")
    v.add_argument("system", help="path to system.yaml")
    v.set_defaults(func=_cmd_validate)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
