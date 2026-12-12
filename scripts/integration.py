"""Repair or remove the router's marked global instruction block."""
import argparse
import re
import shutil

from common import ROOT, atomic, now

BEGIN = "<!-- BEGIN ADAPTIVE MODEL ROUTER -->"
END = "<!-- END ADAPTIVE MODEL ROUTER -->"
PATTERN = re.compile(r"(?ms)^" + re.escape(BEGIN) + r"\n.*?^" + re.escape(END) + r"\n?")


def active(home=None):
    home = home or ROOT.parent
    override = home / "AGENTS.override.md"
    return override if override.is_file() and override.read_text().strip() else home / "AGENTS.md"


def block(root=None):
    root = root or ROOT
    return (f"{BEGIN}\n"
            f"In Codex sessions using {root.parent}, read `{root / 'SOUL.md'}` and "
            f"`{root / 'ROUTING.md'}` once at startup. Apply both subject to safety, "
            f"project instructions and user direction.\n{END}\n")


def edit(path, remove=False, root=None):
    root = root or ROOT
    target = path.resolve()
    original = target.read_text() if target.exists() else ""
    if original.count(BEGIN) != original.count(END) or original.count(BEGIN) != len(PATTERN.findall(original)):
        raise ValueError(f"malformed router markers in {path}")
    if remove:
        updated = PATTERN.sub("", original)
    elif PATTERN.search(original):
        replaced = False

        def replace(_):
            nonlocal replaced
            result = "" if replaced else block(root)
            replaced = True
            return result

        updated = PATTERN.sub(replace, original)
    else:
        separator = "" if not original or original.endswith("\n") else "\n"
        updated = original + separator + block(root)
    if updated == original:
        return None
    backup = None
    if target.exists():
        stamp = now().strftime("%Y%m%dT%H%M%S%fZ")
        backup = root / "backups" / f"{stamp}-{path.name}"
        shutil.copy2(target, backup)
    atomic(target, updated)
    return backup


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("repair", "remove"))
    args = parser.parse_args()
    paths = [active()] if args.command == "repair" else [
        ROOT.parent / filename for filename in ("AGENTS.md", "AGENTS.override.md")]
    for path in paths:
        backup = edit(path, args.command == "remove")
        if backup:
            print(f"{path.resolve()} backed up at {backup}")


if __name__ == "__main__":
    main()
