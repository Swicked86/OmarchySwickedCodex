import copy
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import common
import integration
import refresh
from common import ROOT, load
from quota import mode
from route import decide, promotions
from validate import catalog

CLOCK = datetime(2026, 12, 12, tzinfo=timezone.utc)


class Routing(unittest.TestCase):
    def setUp(self):
        self.cfg = load("config.json")
        self.data = load("data/models.json")
        self.models = {m["id"]: m for m in self.data["models"]}
        self.obs = {
            m: {"state": "available", "observed_at": CLOCK.isoformat()}
            for m in ("gpt-6.2-astra", "gpt-6.2-sol", "gpt-6.1-terra", "gpt-6-luna")
        }

    def route(self, task="general", **kwargs):
        args = dict(task=task, new_session=True, current=None, current_effort=None,
            current_speed=None, override=None, modality=None, effort=None, speed=None,
            brief=False, near_done=False, material_change=False, declined=False, handoff_cost=False,
            optional=False, required_context=0, current_context_limit=0, context_percent=None,
            failure=None, failures=0)
        args.update(kwargs)
        return decide(SimpleNamespace(**args), self.models, self.obs, self.cfg, {}, CLOCK)

    def test_preferred_routes(self):
        for task, model in (("simple", "gpt-6-luna"), ("general", "gpt-6.2-sol"),
                            ("visual", "gpt-6.1-terra"), ("complex", "gpt-6.2-astra"),
                            ("large-context", "gpt-6.2-sol")):
            with self.subTest(task=task):
                self.assertEqual(self.route(task)["model"], model)
        self.assertEqual(self.route("image")["action"], "tool")
        self.assertEqual(self.route("deterministic")["action"], "tool")
        self.assertEqual(self.route("large-context", required_context=900000)["action"], "verify")

    def test_availability_and_lifecycle(self):
        astra = "gpt-6.3-astra"
        for state in ("unknown", "announced", "rolling_out", "unavailable", "retired"):
            self.obs[astra] = {"state": state, "observed_at": CLOCK.isoformat()}
            self.assertEqual(self.route("complex")["model"], "gpt-6.2-astra")
        self.obs[astra]["state"] = "available"
        self.assertEqual(self.route("complex")["model"], astra)
        self.obs[astra]["observed_at"] = (CLOCK - timedelta(days=15)).isoformat()
        self.assertEqual(self.route("complex")["model"], "gpt-6.2-astra")
        self.obs[astra]["observed_at"] = CLOCK.isoformat()
        self.models[astra]["lifecycle"] = "retired"
        self.assertEqual(self.route("complex")["model"], "gpt-6.2-astra")

    def test_settings_and_override(self):
        self.assertEqual(self.route("simple", override="gpt-6.2-sol")["action"], "override")
        self.assertEqual(self.route("simple", override="gpt-6-luna", effort="ultra")["action"], "verify")
        self.assertEqual(self.route("general", override="gpt-6.2-sol", speed="ultrafast")["action"], "verify")
        self.assertEqual(self.route("general", override="gpt-6.2-sol", speed="fast")["speed"], "fast")

    def test_hysteresis(self):
        args = dict(new_session=False, current="gpt-6.2-sol", material_change=True)
        for flag in ("brief", "near_done", "declined", "handoff_cost"):
            self.assertEqual(self.route("visual", **args, **{flag: True})["action"], "keep")
        self.assertEqual(self.route("visual", **args)["action"], "recommend")
        self.assertEqual(self.route(new_session=False)["action"], "keep")

    def test_failures_and_pressure(self):
        args = dict(current="gpt-6.2-sol", current_effort="medium", new_session=False)
        self.assertEqual(self.route(failure="environment", failures=4, **args)["action"], "keep")
        self.assertEqual(self.route(failure="information", failures=4, **args)["action"], "keep")
        self.assertEqual(self.route(failure="execution", failures=1, **args)["action"], "keep")
        self.assertEqual(self.route(failure="execution", failures=2, **args)["action"], "reassess")
        self.assertEqual(self.route(failure="reasoning", failures=2, **args)["effort"], "high")
        self.assertEqual(self.route(failure="capability", **args)["model"], "gpt-6.2-astra")
        self.assertIn("compact", self.route(context_percent=80)["context_advice"])

    def test_quota(self):
        self.assertEqual(mode({}, self.cfg, CLOCK), "UNKNOWN")
        def window(p, age=0, reset=None):
            return {"remaining": p, "reset": reset,
                    "observed_at": (CLOCK - timedelta(seconds=age)).isoformat()}
        usage = {"five_hour": window(42), "weekly": window(95)}
        self.assertEqual(mode(usage, self.cfg, CLOCK), "NORMAL")
        usage["weekly"] = window(40)
        self.assertEqual(mode(usage, self.cfg, CLOCK), "CONSERVATION")
        usage["weekly"] = window(20)
        self.assertEqual(mode(usage, self.cfg, CLOCK), "RESERVE")
        usage = {"five_hour": window(42, 5000), "weekly": window(20, reset=int(CLOCK.timestamp()))}
        self.assertEqual(mode(usage, self.cfg, CLOCK), "UNKNOWN")

    def test_schema_and_promotions(self):
        catalog(self.data, self.cfg)
        for field, value in (("five_hour_plus", [20, 2]), ("reasoning", ["magic"]),
                             ("plan_speeds", ["warp"]), ("id", self.data["models"][1]["id"])):
            bad = copy.deepcopy(self.data)
            bad["models"][0][field] = value
            with self.assertRaises(ValueError):
                catalog(bad, self.cfg)
        good = copy.deepcopy(self.data)
        good["models"][0]["five_hour_plus"] = None
        catalog(good, self.cfg)
        model = self.models["gpt-6.2-astra"]
        self.assertTrue(promotions(model, self.cfg, CLOCK))
        self.assertFalse(promotions(model, self.cfg, CLOCK + timedelta(days=120)))


class Publication(unittest.TestCase):
    def test_price_parser_and_change(self):
        body = """## Included usage
<th>Plus</th><tr><td>GPT-6 Luna</td><td>1,000–3,000</td><td>8–9</td></tr>
## Speed multipliers"""
        self.assertEqual(refresh.price_ranges(body), {"GPT-6 Luna": [1000, 3000]})
        with self.assertRaises(ValueError):
            refresh.price_ranges(body.replace("Plus", "Pro"))
        self.assertEqual(refresh.fingerprint(body), refresh.fingerprint(body + "\n\n"))
        self.assertNotEqual(refresh.fingerprint(body), refresh.fingerprint(body.replace("3,000", "3,001")))
        document = load("data/models.json")
        cfg = load("config.json")
        ranges = {row["name"]: row["five_hour_plus"] for row in document["models"] if row["five_hour_plus"]}
        self.assertEqual(refresh.apply_ranges(document, ranges, cfg, CLOCK), [])
        ranges["GPT-6 Luna"] = [400, 3000]
        self.assertEqual(refresh.apply_ranges(document, ranges, cfg, CLOCK), ["gpt-6-luna"])
        del ranges["GPT-6 Luna"]
        with self.assertRaises(ValueError):
            refresh.apply_ranges(document, ranges, cfg, CLOCK)

    def test_unchanged_and_failed_http(self):
        url = "https://learn.chatgpt.com/docs/models.md"
        old = {"url": url, "hash": "saved", "etag": "revision"}
        with patch("refresh.build_opener") as opener:
            opener.return_value.open.side_effect = HTTPError(url, 304, "", {}, None)
            self.assertEqual(refresh.retrieve("models", url, old)["hash"], "saved")
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual(request.get_header("If-none-match"), "revision")
            with self.assertRaises(HTTPError):
                refresh.retrieve("models", url, {**old, "url": url + "?changed"})
            opener.return_value.open.side_effect = HTTPError(url, 503, "", {}, None)
            with self.assertRaises(HTTPError):
                refresh.retrieve("models", url, old)

    def test_failed_publication_and_duplicate_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for folder in ("cache", "data", "research/history", "logs"):
                (root / folder).mkdir(parents=True)
            for path in ("config.json", "data/models.json", "data/sources.json", "cache/source_metadata.json"):
                (root / path).write_bytes((ROOT / path).read_bytes())
            original = (root / "data/models.json").read_bytes()
            with patch("common.ROOT", root), patch("refresh.ROOT", root):
                with common.lock("cache/review.lock"), self.assertRaises(BlockingIOError):
                    with common.lock("cache/review.lock"):
                        self.fail("duplicate review lock acquired")
                with patch("refresh.retrieve", side_effect=OSError("offline")), patch("builtins.print"):
                    self.assertTrue(refresh.refresh())
                self.assertEqual((root / "data/models.json").read_bytes(), original)
                with patch("common.os.replace", side_effect=OSError("interruption")):
                    with self.assertRaises(OSError):
                        common.atomic("data/models.json", "{}")
                self.assertEqual((root / "data/models.json").read_bytes(), original)

    def test_atomic_success_and_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for folder in ("cache", "data", "research/history", "logs"):
                (root / folder).mkdir(parents=True)
            for path in ("config.json", "data/models.json"):
                (root / path).write_bytes((ROOT / path).read_bytes())
            original = (root / "data/models.json").read_bytes()
            ranges = {row["name"]: row["five_hour_plus"] for row in load("data/models.json")["models"]
                      if row["five_hour_plus"]}
            ranges["GPT-6 Luna"] = [351, 3000]
            with patch("common.ROOT", root), patch("refresh.ROOT", root):
                common.save("data/sources.json", {"pricing": "https://learn.chatgpt.com/docs/pricing.md"})
                common.save("cache/source_metadata.json", {})
                row = {"hash": "abc", "ranges": ranges, "response": "retrieved"}
                with patch("refresh.retrieve", return_value=row), patch("builtins.print"):
                    self.assertFalse(refresh.refresh())
                self.assertNotEqual((root / "data/models.json").read_bytes(), original)
                snapshot, = (root / "research/history").glob("*.json")
                self.assertEqual(common.load(snapshot), json.loads(original))
        sizes = [common.estimate(integration.block()),
                 *[common.estimate((ROOT / name).read_text()) for name in ("SOUL.md", "ROUTING.md")]]
        self.assertTrue(all(n <= cap for n, cap in zip(sizes, (150, 350, 500))))

    def test_calendar(self):
        config = load("config.json")
        self.assertTrue(refresh.due({}, config, CLOCK))
        self.assertFalse(refresh.due({"last_success": CLOCK.isoformat()}, config, CLOCK))
        self.assertTrue(refresh.due({"last_success": CLOCK.isoformat()}, config, CLOCK + timedelta(days=14)))

    def test_integration_upgrade_idempotency_and_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "backups").mkdir()
            target = root / "shared.md"
            path = root / "AGENTS.md"
            path.symlink_to(target)
            baseline = "Existing instructions\n"
            target.write_text(baseline + integration.BEGIN + "\nOld 1.0 guidance\n" + integration.END + "\n")
            backup = integration.edit(path, root=root)
            self.assertIn("Old 1.0 guidance", backup.read_text())
            self.assertTrue(path.is_symlink())
            self.assertEqual(target.read_text(), baseline + integration.block(root))
            self.assertIsNone(integration.edit(path, root=root))
            integration.edit(path, remove=True, root=root)
            self.assertEqual(target.read_text(), baseline)
            self.assertEqual(integration.active(root), path)


if __name__ == "__main__":
    unittest.main()
