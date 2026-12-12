"""Opt-in local outcome metrics with no prompts or project metadata."""
import argparse
import json
from collections import defaultdict
from statistics import mean
from uuid import uuid4

from common import EFFORTS, ROOT, SPEEDS, journal, load
from route import FAILURES, TASKS


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("record", "summary"))
    parser.add_argument("--task", choices=TASKS)
    parser.add_argument("--complexity", choices=("low", "medium", "high"))
    parser.add_argument("--model", choices=[m["id"] for m in load("data/models.json")["models"]])
    parser.add_argument("--effort", choices=EFFORTS)
    parser.add_argument("--speed", choices=sorted(SPEEDS))
    parser.add_argument("--failure", choices=FAILURES)
    for field in ("seconds", "retries", "escalations", "context-tokens", "router-ms", "duplicate-calls"):
        parser.add_argument("--" + field, type=int)
    for field in ("acceptance", "validation"):
        parser.add_argument("--" + field, choices=("yes", "no"))
    args = parser.parse_args()
    if args.command == "record":
        if not load("config.json")["metrics"]:
            parser.error("local metrics are disabled in config.json")
        if not args.task or not args.complexity:
            parser.error("record requires --task and --complexity")
        row = {key: value for key, value in vars(args).items() if key != "command" and value is not None}
        if any(value < 0 for value in row.values() if isinstance(value, int)):
            parser.error("measurements must be nonnegative")
        journal("metrics", {"id": uuid4().hex, **row})
        return
    buckets = defaultdict(list)
    for line in (ROOT / "logs/metrics.jsonl").read_text().splitlines():
        row = json.loads(line)
        buckets[(row["task"], row["complexity"], row.get("model", "unknown"))].append(row)
    for key, rows in sorted(buckets.items()):
        print(*key, json.dumps({"samples": len(rows), "accepted": sum(r.get("acceptance") == "yes" for r in rows),
              "acceptance_observed": sum("acceptance" in r for r in rows),
              "validated": sum(r.get("validation") == "yes" for r in rows),
              "validation_observed": sum("validation" in r for r in rows),
              "accepted_first_attempt": sum(r.get("acceptance") == "yes" and r.get("retries") == 0 for r in rows),
              **{f"mean_{field}": mean(r[field] for r in rows if field in r)
                 for field in ("seconds", "retries", "router_ms") if any(field in r for r in rows)}}))
    if not buckets:
        print("No recorded task outcomes.")


if __name__ == "__main__":
    main()
