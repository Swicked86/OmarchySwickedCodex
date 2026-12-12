"""Read documented account windows or enter a user-observed snapshot."""
import argparse
import math
from datetime import datetime

from client import metadata
from common import load, lock, now, save

WINDOWS = {300: "five_hour", 10080: "weekly"}


def fresh(window, clock, ttl):
    age = (clock - datetime.fromisoformat(window["observed_at"])).total_seconds()
    return 0 <= age <= ttl and (window["reset"] is None or clock.timestamp() < window["reset"])


def mode(usage, cfg, clock=None):
    clock = clock or now()
    result = []
    for name, window in usage.items():
        if name not in WINDOWS.values() or not window or not fresh(window, clock, cfg["quota_ttl_seconds"]):
            continue
        reserve = cfg[name + "_reserve_percent"]
        value = window["remaining"]
        result.append(3 if value <= reserve else 2 if value <= reserve + cfg["conservation_margin_percent"] else 1)
    return ("UNKNOWN", "NORMAL", "CONSERVATION", "RESERVE")[max(result, default=0)]


def window(value, reset, source):
    if not math.isfinite(value) or not 0 <= value <= 100:
        raise ValueError("remaining percent must be between 0 and 100")
    return {"remaining": value, "reset": reset, "source": source, "observed_at": now().isoformat()}


def observe():
    reply, = metadata([("account/rateLimits/read", None)])
    limits = reply.get("rateLimitsByLimitId") or {}
    snapshot = limits.get("codex") or reply.get("rateLimits") or {}
    if snapshot.get("limitId") not in (None, "codex"):
        raise RuntimeError("Shared Codex limits were not returned")
    observations = dict.fromkeys(WINDOWS.values())
    for key in ("primary", "secondary"):
        row = snapshot.get(key) or {}
        name = WINDOWS.get(row.get("windowDurationMins"))
        if name:
            observations[name] = window(100 - row["usedPercent"], row.get("resetsAt"), "app-server")
    save("data/usage.json", observations)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["show", "read", "set", "clear"])
    parser.add_argument("--window", choices=WINDOWS.values())
    parser.add_argument("--remaining", type=float)
    parser.add_argument("--reset", type=int, help="Unix timestamp")
    args = parser.parse_args()
    try:
        if args.command == "read":
            with lock("cache/quota.lock"):
                observe()
        if args.command == "set":
            if args.window is None or args.remaining is None:
                parser.error("set requires --window and --remaining")
            with lock("cache/quota.lock"):
                data = load("data/usage.json")
                data[args.window] = window(args.remaining, args.reset, "manual")
                save("data/usage.json", data)
        if args.command == "clear":
            with lock("cache/quota.lock"):
                save("data/usage.json", dict.fromkeys(WINDOWS.values()))
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, str(error) + "\n")
    data = load("data/usage.json")
    print(mode(data, load("config.json")), data)


if __name__ == "__main__":
    main()
