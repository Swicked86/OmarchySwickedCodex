"""Make a local recommendation from explicitly classified work and observed inputs."""
import argparse
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from client import metadata
from common import EFFORTS, journal, load, now, save
from quota import mode

EFFORT = {"simple": "low", "visual": "medium", "general": "medium",
          "complex": "high", "high-risk": "high", "large-context": "medium"}
FAILURES = ("environment", "information", "execution", "reasoning", "capability")
TASKS = ("deterministic", "image", *EFFORT)


def discover():
    result = {}
    cursor = None
    for _ in range(5):
        reply, = metadata([("model/list", {"limit": 100, "cursor": cursor})])
        for row in reply["data"]:
            if not row.get("hidden", False):
                result[row["model"]] = {
                    "state": "available", "evidence": "app-server picker listing; inference untested",
                    "observed_at": now().isoformat(),
                    "reasoning": [item["reasoningEffort"] for item in row["supportedReasoningEfforts"]],
                    "default_effort": row.get("defaultReasoningEffort"),
                    "modalities": row.get("inputModalities"),
                }
        cursor = reply.get("nextCursor")
        if not cursor:
            save("data/availability.json", result)
            return result
    raise ValueError("Picker listing exceeded pagination bound")


def promotions(model, config, clock=None):
    today = (clock or now()).astimezone(ZoneInfo(config["promotion_timezone"])).date().isoformat()
    return [p for p in model["promotions"] if p["ends"] is not None and p["ends"] >= today]


def decide(args, models, observed, config, usage, clock=None):
    clock = clock or now()
    quota = mode(usage, config, clock)
    pressure = sum(args.context_percent is not None and args.context_percent >= t
                   for t in config["context_thresholds_percent"])

    def result(action, reason, model=None, effort=None, speed=None):
        return {"action": action, "reason": reason, "current": args.current,
                "model": model, "effort": effort, "speed": speed, "quota": quota,
                "context_advice": [None, "Narrow retrieval.", "Preserve constraints and consider /compact.",
                                   "Preserve state and avoid unrelated large work."][pressure]}

    if args.task == "deterministic":
        return result("tool", "Use the existing deterministic utility.")
    if args.optional and quota in ("CONSERVATION", "RESERVE"):
        return result("defer", "Defer optional work until the allowance recovers.")
    if args.task == "image":
        return result("tool", "Use the dedicated image generation tool.")
    if args.failure in ("environment", "information"):
        return result("keep", {"environment": "Resolve the environment.", "information": "Retrieve missing information."}[args.failure])
    if args.failure == "execution":
        if args.failures >= 2:
            return result("reassess", "Reassess the implementation strategy using diagnostics.")
        return result("keep", "Inspect diagnostics and make a targeted correction.")
    escalate = args.failure == "capability" or args.failure == "reasoning" and args.failures >= 2

    def eligible(identifier):
        row = models.get(identifier)
        obs = observed.get(identifier, {})
        if not row or row["lifecycle"] in ("retired", "deprecated"):
            return False
        if obs.get("state") in ("retired", "deprecated", "unavailable"):
            return False
        if identifier != args.current:
            if obs.get("state") != "available" or not obs.get("observed_at"):
                return False
            age = clock - datetime.fromisoformat(obs["observed_at"])
            if not timedelta() <= age <= timedelta(days=config["availability_ttl_days"]):
                return False
        if args.modality and args.modality not in (obs.get("modalities") or row["modalities"] or []):
            return False
        capacity = row["default_context"] or 0
        if identifier == args.current and args.current_context_limit:
            capacity = args.current_context_limit
        if args.required_context > capacity:
            return False
        if args.task == "large-context" and not row["default_context"]:
            return False
        if args.effort and args.effort not in efforts(identifier):
            return False
        if args.speed and args.speed not in row["plan_speeds"]:
            return False
        return True

    def efforts(identifier):
        return observed.get(identifier, {}).get("reasoning") or models[identifier]["reasoning"] or []

    def settings(identifier, minimum):
        supported = efforts(identifier)
        target = next((e for e in EFFORTS[EFFORTS.index(minimum):4] if e in supported), None)
        return args.effort or target, args.speed or "standard"

    workload = "complex" if args.task == "general" and escalate else args.task
    preferred = config["preferences"][workload]
    if args.override:
        if not eligible(args.override):
            return result("verify", "Verify the requested model and settings in your picker.", args.override)
        effort, speed = settings(args.override, EFFORT[args.task])
        return result("override", "Use the explicit model selection.", args.override, effort, speed)
    current_ok = bool(args.current and eligible(args.current))
    if current_ok and ((args.effort and args.effort != args.current_effort)
                       or (args.speed and args.speed != args.current_speed)):
        effort, speed = settings(args.current, EFFORT[workload])
        return result("adjust", "Apply the requested settings.", args.current, effort, speed)
    hard_requirement = bool(args.required_context or args.modality or args.failure == "capability")
    if current_ok and args.failure == "reasoning" and escalate and args.current_effort:
        minimum = EFFORTS[min(EFFORTS.index(args.current_effort) + 1, 4)]
        effort, speed = settings(args.current, minimum)
        if effort and EFFORTS.index(effort) > EFFORTS.index(args.current_effort):
            return result("adjust", "Raise effort on the capable current model.", args.current, effort, speed)
    if not args.current and not (args.new_session or hard_requirement or escalate):
        return result("keep", "Current model is unobserved. Continue if suitable.")
    if not escalate and (current_ok or not hard_requirement) and not args.new_session and (
        args.brief or args.near_done or args.declined or args.handoff_cost or not args.material_change
    ):
        return result("keep", "Continuity outweighs an ordinary transition.")
    if current_ok and not escalate and preferred[0] == args.current:
        effort, speed = settings(args.current, EFFORT[workload])
        if ((args.current_effort and effort and EFFORTS.index(args.current_effort) < EFFORTS.index(effort))
                ):
            return result("adjust", "Match settings to the workload.", args.current, effort, speed)
        return result("keep", "Current model suits the work.")
    for identifier in preferred:
        if eligible(identifier) and (identifier != args.current or not escalate):
            if identifier == args.current and not args.new_session:
                return result("keep", "Current model is the best observed suitable option.")
            effort, speed = settings(identifier, EFFORT[workload])
            return result("recommend", "Observed picker option suited to the sustained workload.", identifier, effort, speed)
    return result("verify" if hard_requirement or escalate else "keep",
                  "Check current picker and configured context for a suitable option.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", choices=(*TASKS, "discover"))
    for flag in ("current", "override", "modality"):
        parser.add_argument("--" + flag)
    for flag in ("effort", "current-effort"):
        parser.add_argument("--" + flag, choices=EFFORTS)
    for flag in ("speed", "current-speed"):
        parser.add_argument("--" + flag, choices=("standard", "fast", "ultrafast"))
    for flag in ("brief", "near-done", "material-change", "declined", "handoff-cost", "new-session", "optional", "json"):
        parser.add_argument("--" + flag, action="store_true")
    parser.add_argument("--required-context", type=int, default=0)
    parser.add_argument("--current-context-limit", type=int, default=0)
    parser.add_argument("--context-percent", type=float)
    parser.add_argument("--failure", choices=FAILURES)
    parser.add_argument("--failures", type=int, default=0)
    args = parser.parse_args()
    if min(args.required_context, args.current_context_limit, args.failures) < 0 or (
        args.context_percent is not None and not 0 <= args.context_percent <= 100
    ):
        parser.error("invalid context or failure count")
    if args.task == "discover":
        try:
            print("\n".join(discover()))
        except (OSError, RuntimeError, ValueError) as error:
            parser.exit(1, str(error) + "\n")
        return
    models = {row["id"]: row for row in load("data/models.json")["models"]}
    config = load("config.json")
    decision = decide(args, models, load("data/availability.json"), config, load("data/usage.json"))
    if config["routing_log"]:
        journal("routing", {"task": args.task, "action": decision["action"],
                            "model": decision["model"] if decision["model"] in models else None,
                            "effort": decision["effort"], "speed": decision["speed"]})
    if args.json:
        print(json.dumps(decision))
    elif decision["action"] in ("recommend", "adjust", "override"):
        target = decision["model"]
        estimate = models[target]["five_hour_plus"]
        print(f"ROUTE: {args.current or 'unknown'} -> {target}\n"
              f"EFFORT: {decision['effort'] or 'picker default'}\nSPEED: {decision['speed']}\n"
              f"WHY: {decision['reason']}\n"
              f"5H ESTIMATE: {'–'.join(map(str, estimate)) if estimate else 'unpublished'}\n"
              "ACTION: Select in /model, confirm with /status.")
    elif decision["action"] != "keep" or args.failure:
        print(decision["reason"])
    if not args.json and decision["context_advice"]:
        print(decision["context_advice"])


if __name__ == "__main__":
    main()
