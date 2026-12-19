"""Command line interface: serve, make-sample, validate, plan, apply, verify, teardown."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .planner.apply import apply_plan
from .planner.plan import build_plan
from .planner.teardown import teardown
from .planner.verify import verify
from .spreadsheet.dummy import write_csv, write_xlsx
from .spreadsheet.parser import load_spreadsheet
from .verkada.client import DEFAULT_BASE_URL, VerkadaApiError, VerkadaClient

DEFAULT_KEY_FILE = "~/.cache/acc-sandbox-api-key"


def _resolve_api_key(args) -> str:
    if getattr(args, "api_key", None):
        return args.api_key
    env = os.environ.get("ACC_API_KEY")
    if env:
        return env
    key_file = getattr(args, "key_file", None) or DEFAULT_KEY_FILE
    path = Path(key_file).expanduser()
    if path.exists():
        return path.read_text().strip()
    print(
        "error: no API key. Use --api-key, the ACC_API_KEY environment variable, "
        f"or --key-file (default {DEFAULT_KEY_FILE}).",
        file=sys.stderr,
    )
    raise SystemExit(2)


def _client(args) -> VerkadaClient:
    base_url = args.base_url or os.environ.get("ACC_BASE_URL", DEFAULT_BASE_URL)
    return VerkadaClient(_resolve_api_key(args), base_url=base_url)


def _print(obj) -> None:
    print(json.dumps(obj, indent=2, default=str))


def _load_or_die(path: str):
    parsed = load_spreadsheet(path)
    if parsed.errors:
        _print({"ok": False, "errors": [e.to_dict() for e in parsed.errors]})
        raise SystemExit(1)
    if not parsed.people:
        print("error: spreadsheet has no data rows", file=sys.stderr)
        raise SystemExit(1)
    return parsed


def _snapshot(client: VerkadaClient, site_id: str | None):
    return {
        "access_users": client.list_access_users(),
        "access_groups": client.list_access_groups(),
        "access_levels": client.list_access_levels(),
        "doors": client.list_doors(),
        "site_id": site_id,
    }


def cmd_serve(args) -> int:
    from .web.server import create_app

    app = create_app()
    print(f"serving on http://{args.host}:{args.port}")
    app.run(host=args.host, port=args.port, debug=False)
    return 0


def cmd_make_sample(args) -> int:
    out = Path(args.out).expanduser()
    csv_path = write_csv(out / "dummy_staff.csv", classrooms=args.classrooms)
    xlsx_path = write_xlsx(out / "dummy_staff.xlsx", classrooms=args.classrooms)
    print(f"wrote {csv_path}")
    print(f"wrote {xlsx_path}")
    return 0


def cmd_validate(args) -> int:
    parsed = load_spreadsheet(args.file)
    _print({
        "ok": parsed.ok,
        "summary": parsed.summary(),
        "errors": [e.to_dict() for e in parsed.errors],
    })
    return 0 if parsed.ok else 1


def cmd_plan(args) -> int:
    parsed = _load_or_die(args.file)
    client = _client(args)
    plan = build_plan(parsed, **_snapshot(client, args.site_id))
    _print(plan.to_dict())
    return 0


def cmd_apply(args) -> int:
    parsed = _load_or_die(args.file)
    client = _client(args)
    plan = build_plan(parsed, **_snapshot(client, args.site_id))
    if args.dry_run:
        _print(plan.to_dict())
        return 0
    report = apply_plan(plan, client)
    _print({"plan_summary": plan.summary(), "apply": report.to_dict(), "apply_counts": report.counts()})
    return 1 if report.failed else 0


def cmd_verify(args) -> int:
    parsed = _load_or_die(args.file)
    client = _client(args)
    report = verify(parsed, client, negative_samples=args.negative_samples)
    _print(report.to_dict())
    return 0 if report.passed else 1


def cmd_teardown(args) -> int:
    if args.confirm != "TEARDOWN":
        print("error: teardown requires --confirm TEARDOWN", file=sys.stderr)
        return 2
    client = _client(args)
    org_id = client.get_org_id()
    if args.org_id and org_id != args.org_id:
        print(
            f"error: org guard failed. The API key belongs to org {org_id}, "
            f"you asked to tear down org {args.org_id}. Nothing was deleted.",
            file=sys.stderr,
        )
        return 1
    doors = client.list_doors()
    report = teardown(client, doors=doors)
    _print({"org_id": org_id, **report.to_dict(), "counts": report.counts()})
    return 1 if report.errors else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ac-configurator",
        description="Declarative, idempotent Verkada access control from a spreadsheet.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def add_common(p):
        p.add_argument("--api-key", help="Verkada API key (else ACC_API_KEY env, else --key-file)")
        p.add_argument("--key-file", help="file holding the API key (default ~/.cache/acc-sandbox-api-key)")
        p.add_argument("--base-url", help=f"API base URL (default {DEFAULT_BASE_URL}, or ACC_BASE_URL env)")

    p = sub.add_parser("serve", help="run the local web GUI and API")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8901)
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("make-sample", help="write the dummy spreadsheet (CSV and XLSX)")
    p.add_argument("--out", default="samples", help="output directory (default ./samples)")
    p.add_argument("--classrooms", type=int, default=20, help="number of classrooms (default 20)")
    p.set_defaults(func=cmd_make_sample)

    p = sub.add_parser("validate", help="validate a spreadsheet, printing row-level errors")
    p.add_argument("file")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("plan", help="print the idempotent plan without applying")
    p.add_argument("file")
    add_common(p)
    p.add_argument("--site-id", help="restrict door matching to this site id")
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser("apply", help="plan and apply; add --dry-run to only print the plan")
    p.add_argument("file")
    add_common(p)
    p.add_argument("--site-id", help="restrict door matching to this site id")
    p.add_argument("--dry-run", action="store_true", help="print the plan, change nothing")
    p.set_defaults(func=cmd_apply)

    p = sub.add_parser("verify", help="verify each person can access only their classroom")
    p.add_argument("file")
    add_common(p)
    p.add_argument("--negative-samples", type=int, default=2,
                   help="other classrooms sampled per person for negative checks (default 2)")
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("teardown", help="delete ACCFG-prefixed access levels/groups and test users")
    add_common(p)
    p.add_argument("--confirm", required=True, metavar="TEARDOWN", help="must be the literal string TEARDOWN")
    p.add_argument("--org-id", help="org id the key must belong to (org guard; strongly recommended)")
    p.set_defaults(func=cmd_teardown)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except VerkadaApiError as exc:
        print(f"verkada api error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
