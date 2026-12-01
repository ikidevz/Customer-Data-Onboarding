#!/usr/bin/env python3
"""Single command-line entry point:  python3 onboard.py <command> [options]

Environment commands (install, check, up, down, status, logs, tf, stage) use only the Python standard library, so they work before the
dependencies are installed. Pipeline commands (init, profile, ... run-all, simulate, aws) are handed to src/cli.py.
Use `-h` after any command for its options.
"""

from __future__ import annotations

import argparse
import importlib
import shutil
import socket
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

TERRAFORM_DIR = ROOT / "infra" / "terraform"
REQUIRED_PACKAGES = {
    "pydantic": "pydantic", "pydantic_settings": "pydantic-settings", "psycopg": "psycopg[binary]", "openpyxl": "openpyxl", "polars": "polars",
    "pyarrow": "pyarrow", "charset_normalizer": "charset-normalizer", "ftfy": "ftfy", "rapidfuzz": "rapidfuzz", "jinja2": "jinja2",
    "yaml": "pyyaml", "boto3": "boto3", "Iki_PII_Masker": "Iki_PII_Masker",
}
SERVICES = {"PostgreSQL": ("localhost", 5432), "Floci (AWS emulator)": ("localhost", 4566)}
CONFIG_FILES = ["config/settings.toml", "config/tenants.toml", "config/standard.toml", "config/masking_profile.yaml", "config/registry/table_registry.toml"]

PIPELINE = {
    "init": "01 create the database, roles, schemas and grants; prove tenant isolation",
    "profile": "02 profile each tenant's sample files",
    "draft": "03 draft mappings and contracts for review",
    "land": "04 copy incoming files to landing with checksum and manifest",
    "parse": "05 parse landed files into bronze",
    "contracts": "06 compare headers with the approved contract and apply the drift policy",
    "conform": "07 conform bronze to the canonical silver model",
    "quality": "08 run the data-quality checks",
    "gold": "09 publish certified gold marts and the scorecard",
    "report": "10 write the customer-facing scorecard",
    "standard": "11 lint the warehouse against the ten medallion rules",
    "run-all": "run stages 04 to 10 for every tenant, then 11",
    "reset": "drop warehouse objects and local data (--hard also deletes mappings and simulation data)",
    "aws": "AWS on Floci: `aws bootstrap`, `aws publish-gold`",
    "simulate": "generate and check the simulated customers: truth | render | inject | reconcile | all",
}


def run(cmd: list[str], cwd: Path = ROOT) -> int:
    print("$ " + " ".join(cmd), flush=True)
    try:
        return subprocess.call(cmd, cwd=cwd)
    except FileNotFoundError:
        print(f"command not found: {cmd[0]}", file=sys.stderr)
        return 127


def cmd_install(args: argparse.Namespace) -> int:
    return run([sys.executable, "-m", "pip", "install", "-r", "requirements.txt"])


def cmd_up(args: argparse.Namespace) -> int:
    return run(["docker", "compose", "up", "-d"] + ([] if args.no_wait else ["--wait"]))


def cmd_down(args: argparse.Namespace) -> int:
    return run(["docker", "compose", "down"] + (["-v"] if args.volumes else []))


def cmd_status(args: argparse.Namespace) -> int:
    return run(["docker", "compose", "ps"])


def cmd_logs(args: argparse.Namespace) -> int:
    return run(["docker", "compose", "logs", "-f"] + ([args.service] if args.service else []))


def cmd_check(args: argparse.Namespace) -> int:
    failures = 0

    def report(ok: bool, label: str, hint: str = "") -> None:
        nonlocal failures
        failures += 0 if ok else 1
        print(f"  [{'ok' if ok else 'XX'}] {label}" + ("" if ok or not hint else f"  ->  {hint}"))

    print("Python")
    report(sys.version_info >= (3, 11), f"Python {sys.version.split()[0]} (3.11 or newer needed)")
    print("Packages")
    for module, package in REQUIRED_PACKAGES.items():
        try:
            importlib.import_module(module)
            report(True, package)
        except ImportError:
            report(False, package, "python3 onboard.py install")
    print("Configuration")
    for rel in CONFIG_FILES:
        report((ROOT / rel).exists(), rel)
    print("Docker and services")
    report(shutil.which("docker") is not None, "docker on PATH", "install Docker with the Compose plugin")
    for name, (host, port) in SERVICES.items():
        with socket.socket() as s:
            s.settimeout(1.0)
            up = s.connect_ex((host, port)) == 0
        report(up, f"{name} on {host}:{port}", "python3 onboard.py up")
    print("All checks passed." if not failures else f"{failures} problem(s) found.")
    return 1 if failures else 0


def cmd_stage(args: argparse.Namespace) -> int:
    """Run one numbered stage script, for example `stage 04` or `stage land_files`."""
    wanted = args.stage.lower()
    matches = sorted(p for p in (ROOT / "scripts").glob("*.py") if p.stem.lower() == wanted or p.stem.lower().startswith(wanted + "_") or wanted in p.stem.lower())
    matches = [p for p in matches if p.stem[0].isdigit()] or matches
    if len(matches) != 1:
        names = ", ".join(p.stem for p in matches) or "none"
        print(f"stage {args.stage!r} matches {len(matches)} scripts ({names}); use the number, for example 04", file=sys.stderr)
        return 2
    return run([sys.executable, str(matches[0]), *args.rest])


def cmd_tf(args: argparse.Namespace) -> int:
    if not TERRAFORM_DIR.exists():
        print(f"{TERRAFORM_DIR} not found", file=sys.stderr)
        return 2
    cmd = ["terraform", args.action]
    if args.action in ("plan", "apply", "destroy"):
        cmd.append(f"-var-file={args.var_file}")
    if args.action in ("apply", "destroy") and args.yes:
        cmd.append("-auto-approve")
    return run(cmd, cwd=TERRAFORM_DIR)


def cmd_pipeline(args: argparse.Namespace) -> int:
    from src.cli import main as pipeline_main  # imported late: needs the dependencies from `install`

    forwarded = (["-v"] if args.verbose else []) + (["--tenant", args.tenant] if args.tenant else []) + [args.command, *args.rest]
    return int(pipeline_main(forwarded))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="onboard.py", description="Multi-customer procurement data onboarding platform.")
    p.add_argument("-v", "--verbose", action="store_true", help="debug logging (pipeline commands)")
    p.add_argument("--tenant", metavar="CODE", help="limit a pipeline command to one enabled tenant")
    sub = p.add_subparsers(dest="command", required=True, metavar="COMMAND")

    sub.add_parser("install", help="install the Python dependencies from requirements.txt").set_defaults(func=cmd_install)
    up = sub.add_parser("up", help="start PostgreSQL and the Floci AWS emulator (docker compose up -d --wait)")
    up.add_argument("--no-wait", action="store_true")
    up.set_defaults(func=cmd_up)
    down = sub.add_parser("down", help="stop the containers")
    down.add_argument("-v", "--volumes", action="store_true", help="also delete the database volume")
    down.set_defaults(func=cmd_down)
    sub.add_parser("status", help="show container status").set_defaults(func=cmd_status)
    logs = sub.add_parser("logs", help="follow container logs")
    logs.add_argument("service", nargs="?", choices=["postgres", "floci"])
    logs.set_defaults(func=cmd_logs)
    sub.add_parser("check", help="check Python, packages, configuration, Docker and the service ports").set_defaults(func=cmd_check)
    st = sub.add_parser("stage", help="run one numbered stage script, e.g. `stage 04`")
    st.add_argument("stage")
    st.set_defaults(func=cmd_stage)
    tf = sub.add_parser("tf", help="Terraform wrapper, run inside infra/terraform")
    tf.add_argument("action", choices=["init", "fmt", "validate", "plan", "apply", "destroy", "output"])
    tf.add_argument("--var-file", default="floci.tfvars", help="variables file (default: floci.tfvars, the emulator)")
    tf.add_argument("--yes", action="store_true", help="pass -auto-approve to apply and destroy")
    tf.set_defaults(func=cmd_tf)
    for name, text in PIPELINE.items():
        sub.add_parser(name, help=text, description=text, add_help=False).set_defaults(func=cmd_pipeline)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    # Options and words the wrapper does not know (`reset --hard`, `simulate all`, `aws bootstrap`) belong to the pipeline CLI.
    args, extra = parser.parse_known_args(argv)
    if args.func not in (cmd_pipeline, cmd_stage) and extra:
        parser.error(f"unrecognized arguments: {' '.join(extra)}")
    args.rest = extra
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
