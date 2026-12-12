"""Show router state without network calls."""
import argparse
import json
import subprocess
from datetime import datetime, timedelta

from common import ROOT, estimate, load, now
from integration import block
from quota import fresh, mode
from route import promotions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--brief", action="store_true")
    args = parser.parse_args()
    cfg = load("config.json")
    usage = load("data/usage.json")
    meta = load("cache/source_metadata.json")
    clock = now()
    last = meta.get("last_success")
    next_due = (datetime.fromisoformat(last).astimezone().date() + timedelta(days=cfg["review_days"])).isoformat() if last else None
    reserve = mode(usage, cfg, clock)
    if args.brief:
        print(f"Review due {next_due or 'now'} | quota {reserve}", end="")
        if meta.get("errors"):
            print(" | last attempt incomplete", end="")
        print()
        return
    print("Router", (ROOT / "VERSION").read_text().strip(), ROOT)
    print("Last attempt:", meta.get("last_attempt"), "| last successful retrieval:", last, "| review due:", next_due)
    print("Last structured change:", meta.get("last_substantive_change"), "| manual review:", meta.get("pending_review"))
    try:
        scheduler = subprocess.run(["systemctl", "--user", "show", "codex-model-router.timer",
            "-p", "LoadState", "-p", "ActiveState", "-p", "UnitFileState", "-p", "NextElapseUSecRealtime"],
            text=True, capture_output=True, timeout=3, check=False)
        print(scheduler.stdout.strip() or "Scheduler state unavailable")
    except (OSError, subprocess.TimeoutExpired):
        print("systemd user scheduler unavailable")
    print("Quota:", reserve, "| reserves:", cfg["five_hour_reserve_percent"], cfg["weekly_reserve_percent"],
          "| conservation margin:", cfg["conservation_margin_percent"])
    for name, window in usage.items():
        state = "fresh" if window and fresh(window, clock, cfg["quota_ttl_seconds"]) else "unknown/stale"
        print(" ", name, state, window)
    observations = load("data/availability.json")
    for model in load("data/models.json")["models"]:
        obs = observations.get(model["id"], {})
        print(model["id"], model["lifecycle"], obs.get("state", "unknown"), obs.get("observed_at", ""),
              "| 5h", model["five_hour_plus"], "| context", model["default_context"], "/", model["max_context"],
              "| efforts", ",".join(obs.get("reasoning") or model["reasoning"] or []) or "unknown",
              "| speed", "/".join(model["plan_speeds"]),
              "| dated offers", json.dumps(promotions(model, cfg, clock)))
    print("Preferences:", json.dumps(cfg["preferences"]))
    print("Estimated startup tokens:", estimate(block()) + sum(
        estimate((ROOT / name).read_text()) for name in ("SOUL.md", "ROUTING.md")))
    print("Routing log:", cfg["routing_log"], "| local metrics:", cfg["metrics"], "| live switching: disabled")
    print("Current session model, effort, speed and context: use /status where exposed")
    print("Source failures:", meta.get("errors") or "none")
    for name, record in sorted(meta.get("sources", {}).items()):
        print(" ", name, record["verified_at"], record.get("response", "unknown"))
    print("Astra access: check /model if absent from the observed picker. No inference probe.")
    print("Usage dashboard: https://chatgpt.com/codex/settings/usage")


if __name__ == "__main__":
    main()
