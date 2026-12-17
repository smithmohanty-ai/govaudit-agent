"""Command line entry point."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from pydantic import ValidationError

from .brand import CLI_NAME, PRODUCT_NAME
from .controls import load_controls
from .evidence import EvidenceStore
from .generator import generate, write_dataset
from .system import load_system

DEFAULT_WORKSPACE = Path(".govaudit")


def _evidence_path(args: argparse.Namespace) -> Path:
    return Path(args.workspace) / "evidence.db"


def _cmd_validate(args: argparse.Namespace) -> int:
    try:
        loaded = load_system(Path(args.system))
    except (ValidationError, ValueError) as exc:
        print(f"INVALID {args.system}\n{exc}", file=sys.stderr)
        return 1
    rec = loaded.record
    print(f"OK system {rec.id} (risk tier {rec.risk_tier}, owner {rec.owner.name})")
    print(f"   sha256 {loaded.digest}")
    if args.controls:
        try:
            controls = load_controls(Path(args.controls))
        except (ValidationError, ValueError) as exc:
            print(f"INVALID controls in {args.controls}\n{exc}", file=sys.stderr)
            return 1
        for lc in controls:
            c = lc.control
            print(f"OK control {c.id:<8} {c.severity:<8} rule {c.check.rule}")
    return 0


def _cmd_generate(args: argparse.Namespace) -> int:
    ds = generate(seed=args.seed, runs=args.runs, adversarial=args.adversarial, drop=args.drop)
    paths = write_dataset(ds, Path(args.out))
    counts: dict[str, int] = {}
    for p in ds.plan:
        counts[p.scenario] = counts.get(p.scenario, 0) + 1
    print(f"Generated {len(ds.plan)} runs, {ds.span_count} spans, {len(ds.approvals)} approvals")
    for scenario, n in sorted(counts.items()):
        print(f"   {scenario:<22} {n}")
    if args.drop:
        print(f"   dropped from export   {args.drop} (still listed in the manifest)")
    for kind, path in paths.items():
        print(f"   {kind:<9} {path}")
    return 0


def _cmd_ingest(args: argparse.Namespace) -> int:
    src = Path(args.source)
    with EvidenceStore(_evidence_path(args)) as store:
        manifest = store.ingest_manifest(src / "manifest.json")
        r = store.ingest_otlp(src / "spans.json")
        print(f"Ingested spans: {r.spans_read} read, {r.spans_new} new, {r.runs_seen} runs")
        print(f"   source '{manifest['source']}' reports {manifest['run_count']} runs")
        print(f"   evidence store {store.path} holds {store.span_count()} spans")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog=CLI_NAME, description=PRODUCT_NAME)
    p.add_argument("--workspace", default=str(DEFAULT_WORKSPACE), help="evidence and ledger folder")
    sub = p.add_subparsers(dest="command", required=True)

    v = sub.add_parser("validate", help="validate a system record")
    v.add_argument("system", help="path to system.yaml")
    v.add_argument("--controls", help="folder of control YAML files to validate too")
    v.set_defaults(func=_cmd_validate)

    g = sub.add_parser("generate", help="write seeded synthetic traces and approvals")
    g.add_argument("--seed", type=int, default=7)
    g.add_argument("--runs", type=int, default=25)
    g.add_argument("--adversarial", action="store_true", help="add three bad-approval runs")
    g.add_argument("--drop", type=int, default=0, help="runs to leave out of the export")
    g.add_argument("--out", default="data/refund-agent")
    g.set_defaults(func=_cmd_generate)

    i = sub.add_parser("ingest", help="load a generated or exported folder into the store")
    i.add_argument("source", help="folder with spans.json and manifest.json")
    i.set_defaults(func=_cmd_ingest)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
