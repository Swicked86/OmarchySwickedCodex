"""Install a new router under the selected CODEX_HOME."""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

SOURCE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codex-home", type=Path, default=Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex"))
    args = parser.parse_args()
    target = args.codex_home.expanduser().resolve() / "model-router"
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        target.mkdir(mode=0o700)
    except FileExistsError:
        parser.exit(1, f"Existing router at {target}. Back it up and merge changes in place.\n")
    for directory in ("scripts", "data", "templates", "tests"):
        shutil.copytree(SOURCE / directory, target / directory, ignore=shutil.ignore_patterns("__pycache__"))
    for filename in ("SOUL.md", "ROUTING.md", "VERSION", "CHANGELOG.md", "config.json", "README.md"):
        shutil.copy2(SOURCE / filename, target / filename)
    for directory in ("logs", "cache", "research/history", "backups"):
        (target / directory).mkdir(parents=True)
    for filename, value in {
        "data/availability.json": "{}\n",
        "data/usage.json": '{"five_hour":null,"weekly":null}\n',
        "cache/source_metadata.json": "{}\n",
        "logs/reviews.jsonl": "",
        "logs/routing.jsonl": "",
        "logs/metrics.jsonl": "",
    }.items():
        (target / filename).write_text(value)
    for script in ("integration.py", "validate.py"):
        argv = [sys.executable, str(target / "scripts" / script)]
        subprocess.run(argv + (["repair"] if script == "integration.py" else []), check=True)
    print(f"Installed {target}")


if __name__ == "__main__":
    main()
