"""Verify data, local policy budgets and startup integration."""
import re
from datetime import date, datetime

from common import EFFORTS, ROOT, SPEEDS, STATES, estimate, load


def require(condition, message):
    if not condition:
        raise ValueError(message)


def catalog(document, config):
    identifiers = set()
    require(document["schema"] == 1 and document["models"], "invalid catalog schema")
    for row in document["models"]:
        name = row["id"]
        require(re.fullmatch(r"gpt-[a-z0-9.\-]+", name) and name not in identifiers,
                f"invalid or duplicate identifier {name}")
        identifiers.add(name)
        require(row["lifecycle"] in {"active", "rolling_out", "retired", "deprecated", "unknown"}, f"{name} lifecycle")
        require(set(row["reasoning"] or []) <= set(EFFORTS), f"{name} reasoning")
        require(set(row["plan_speeds"]) <= SPEEDS, f"{name} speed")
        bounds = row["five_hour_plus"]
        require(bounds is None or len(bounds) == 2 and all(type(v) is int and v > 0 for v in bounds)
                and bounds[0] <= bounds[1], f"{name} quota range")
        for field in ("default_context", "max_context", "max_output"):
            require(row[field] is None or type(row[field]) is int and row[field] > 0, f"{name} {field}")
        require(not (row["default_context"] and row["max_context"]) or row["default_context"] <= row["max_context"],
                f"{name} context ordering")
        require(row["sources"] and all(s.startswith("https://") for s in row["sources"]), f"{name} sources")
        date.fromisoformat(row["verified"])
        for promotion in row["promotions"]:
            if promotion["ends"] is not None:
                date.fromisoformat(promotion["ends"])
    require(all(order and set(order) <= identifiers for order in config["preferences"].values()), "invalid preferences")


def main():
    from integration import active, block
    cfg = load("config.json")
    require(all(0 <= cfg[key] <= 100 for key in ("five_hour_reserve_percent",
            "weekly_reserve_percent", "conservation_margin_percent")), "invalid reserve config")
    require(len(cfg["context_thresholds_percent"]) == 3
            and sorted(set(cfg["context_thresholds_percent"])) == cfg["context_thresholds_percent"]
            and all(0 < v <= 100 for v in cfg["context_thresholds_percent"]), "invalid context thresholds")
    require(all(type(cfg[k]) is int and cfg[k] > 0 for k in ("review_days", "availability_ttl_days",
            "quota_ttl_seconds", "log_entries", "history_entries")), "invalid retention/freshness")
    catalog(load("data/models.json"), cfg)
    for name, row in load("data/availability.json").items():
        require(row["state"] in STATES and set(row.get("reasoning", [])) <= set(EFFORTS), f"{name} observation")
        datetime.fromisoformat(row["observed_at"])
    usage = load("data/usage.json")
    require(set(usage) == {"five_hour", "weekly"}, "invalid usage windows")
    for row in filter(None, usage.values()):
        require(0 <= row["remaining"] <= 100, "invalid remaining quota")
        require(row["reset"] is None or type(row["reset"]) is int, "invalid reset")
        datetime.fromisoformat(row["observed_at"])
    sizes = [estimate(block()), *[estimate((ROOT / name).read_text()) for name in ("SOUL.md", "ROUTING.md")]]
    require(all(size <= cap for size, cap in zip(sizes, (150, 350, 500))), f"startup budget {sizes}")
    require(active().read_text().count(block()) == 1, "startup guidance absent or duplicated")
    print("Valid catalog, observations, policy and integration. Estimated startup tokens:", sizes, "total", sum(sizes))


if __name__ == "__main__":
    main()
