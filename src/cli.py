"""The pipeline commands behind `python3 onboard.py <command>`. One sub-command per step; `scripts/NN_*.py` are thin wrappers over it."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Sequence

from src import __version__
from src.aws.provision import provision
from src.console import echo
from src.log import configure_logging
from src.pipeline import run_all
from src.runner import run_for_tenants
from src.settings import Settings, load_settings

Handler = Callable[[Settings, argparse.Namespace], int]


def _tenant_step(module_name: str) -> Handler:
    def handler(s: Settings, _args: argparse.Namespace) -> int:
        from importlib import import_module

        mod = import_module(f"src.steps.{module_name}")
        return run_for_tenants(mod.NAME, mod.step, s)

    return handler


def _init(s: Settings, _args: argparse.Namespace) -> int:
    from src.steps import init

    return init.run(s)


def _standard(s: Settings, _args: argparse.Namespace) -> int:
    from src.steps import standard

    return standard.run(s)


def _run_all(s: Settings, _args: argparse.Namespace) -> int:
    return run_all(s)


def _reset(s: Settings, args: argparse.Namespace) -> int:
    from src.steps import reset

    echo(f"[reset] {reset.run(s, hard=args.hard)}")
    return 0


def _aws_bootstrap(s: Settings, _args: argparse.Namespace) -> int:
    echo(f"[aws bootstrap] {provision(s)}")
    return 0


def _simulate(s: Settings, args: argparse.Namespace) -> int:
    from src.simulation import commands
    from src.simulation.reconcile import run_reconcile

    actions = {
        "truth": [commands.make_truth_files],
        "render": [commands.render_clean],
        "inject": [commands.inject_defects],
        "all": [commands.make_truth_files, commands.inject_defects],
    }
    if args.what == "reconcile":
        return run_reconcile(s)
    for action in actions[args.what]:
        for line in action(s):
            echo(line)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="onboard.py", description="Multi-customer procurement data onboarding platform.")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    p.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    p.add_argument(
        "--tenant", metavar="CODE", help="run for this tenant only (it must be enabled in config/tenants.toml)"
    )
    sub = p.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def add(name: str, help_: str, handler: Handler) -> argparse.ArgumentParser:
        sp = sub.add_parser(name, help=help_, description=help_)
        sp.set_defaults(handler=handler)
        return sp

    add("init", "01 create the database, roles, schemas and grants, then prove isolation", _init)
    add("profile", "02 profile each tenant's sample files", _tenant_step("profile"))
    add("draft", "03 draft mappings and contracts for review", _tenant_step("draft"))
    add("land", "04 copy incoming files to landing with checksum and manifest", _tenant_step("land"))
    add("parse", "05 parse landed files into bronze", _tenant_step("parse_bronze"))
    add(
        "contracts",
        "06 compare headers with the approved contract and apply the drift policy",
        _tenant_step("contracts"),
    )
    add("conform", "07 conform bronze to the canonical silver model", _tenant_step("conform"))
    add("quality", "08 run the data-quality checks", _tenant_step("quality"))
    add("gold", "09 publish certified gold marts and the scorecard", _tenant_step("gold"))
    add("report", "10 write the customer-facing scorecard", _tenant_step("report"))
    add("standard", "11 lint the warehouse against the ten medallion rules", _standard)
    add("run-all", "run steps 04 to 10 for every tenant, then 11", _run_all)
    reset = add("reset", "drop warehouse objects and local data; keeps mappings and approvals unless --hard", _reset)
    reset.add_argument("--hard", action="store_true", help="also delete incoming files, mappings and simulation data")
    aws = add("aws", "AWS services on Floci", lambda _s, _a: 0)
    aws_sub = aws.add_subparsers(dest="aws_command", required=True, metavar="ACTION")
    boot = aws_sub.add_parser("bootstrap", help="create buckets, queues, topic, secret and log group (idempotent)")
    boot.set_defaults(handler=_aws_bootstrap)
    pub = aws_sub.add_parser(
        "publish-gold", help="12 export gold to S3, register Glue tables, run a sample Athena query"
    )
    pub.set_defaults(handler=_tenant_step("publish_aws"))
    sim = add("simulate", "generate and check the three simulated customers", _simulate)
    sim.add_argument(
        "what",
        choices=["truth", "render", "inject", "reconcile", "all"],
        help="truth | render (clean) | inject (defects + delivery) | reconcile (oracle) | all (truth + inject)",
    )
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    configure_logging(verbose=args.verbose)
    settings = load_settings()
    if args.tenant:
        known = {t.code for t in settings.tenants}
        if args.tenant not in known:
            echo(f"unknown tenant {args.tenant!r}; configured: {', '.join(sorted(known))}", err=True)
            return 2
        settings = settings.model_copy(
            update={"tenants": [t.model_copy(update={"enabled": t.code == args.tenant}) for t in settings.tenants]}
        )
    return int(args.handler(settings, args))
