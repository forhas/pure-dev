"""Models and effort by role (spec §5.6): the defaults table, per-project overrides, the schema."""
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "plugins/notion-dev/scripts"))
import roles
from runtime import Invalid

SCHEMA = ROOT / "plugins/notion-dev/schema/notion-dev.config.schema.json"


class DefaultTests(unittest.TestCase):
    def test_defaults_are_the_spec_table(self):
        self.assertEqual(roles.DEFAULTS, {
            "build-product": ("opus", "high"), "build-internal": ("sonnet", "high"),
            "review-product": ("opus", "high"), "review-internal": ("sonnet", "high"),
            "record": ("sonnet", "medium"), "exploration": ("opus", "high"),
            "scout": ("haiku", None), "fact-check": ("sonnet", None),
            "carlos": ("sonnet", "medium"), "carlos-advisor": ("opus", "high")})

    def test_fable_is_never_a_default(self):
        self.assertNotIn("fable", [model for model, _ in roles.DEFAULTS.values()])

    def test_no_config_gives_the_default(self):
        for role, pair in roles.DEFAULTS.items():
            self.assertEqual(roles.resolve({}, role), pair)
            self.assertEqual(roles.resolve(None, role), pair)


class OverrideTests(unittest.TestCase):
    def test_roles_config_override(self):
        config = {"models": {"build-product": {"model": "sonnet", "effort": "xhigh"},
                             "record": {"effort": "low"}, "review-product": {"model": "fable"}}}
        self.assertEqual(roles.resolve(config, "build-product"), ("sonnet", "xhigh"))
        self.assertEqual(roles.resolve(config, "record"), ("sonnet", "low"))      # model kept
        self.assertEqual(roles.resolve(config, "review-product"), ("fable", "high"))  # effort kept
        self.assertEqual(roles.resolve(config, "build-internal"), ("sonnet", "high"))  # untouched

    def test_an_invalid_override_is_refused_not_passed_through(self):
        for bad in ({"model": "gpt-5"}, {"effort": "huge"}, {"model": 3}, "opus"):
            with self.assertRaisesRegex(Invalid, "models.build-product"):
                roles.resolve({"models": {"build-product": bad}}, "build-product")

    def test_an_unknown_role_is_refused(self):
        with self.assertRaisesRegex(Invalid, "role"):
            roles.resolve({}, "karlos")
        with self.assertRaisesRegex(Invalid, "role"):
            roles.resolve({"models": {"karlos": {"model": "opus"}}}, "karlos")


class EscalationTests(unittest.TestCase):
    def test_escalation_never_retries_on_the_same_model_below_the_top(self):
        self.assertEqual(roles.escalate("haiku", None), ("sonnet", None))
        self.assertEqual(roles.escalate("sonnet", "high"), ("opus", "high"))
        self.assertEqual(roles.escalate("sonnet", "medium"), ("opus", "medium"))

    def test_at_the_top_effort_rises_one_step_to_at_most_high(self):
        self.assertEqual(roles.escalate("opus", "low"), ("opus", "medium"))
        self.assertEqual(roles.escalate("opus", "medium"), ("opus", "high"))
        self.assertEqual(roles.escalate("opus", "high"), ("opus", "high"))
        self.assertEqual(roles.escalate("opus", None), ("opus", "high"))
        self.assertEqual(roles.escalate("fable", "medium"), ("fable", "high"))
        self.assertEqual(roles.escalate("opus", "xhigh"), ("opus", "xhigh"))   # an override is never lowered

    def test_a_role_less_launch_has_no_tier(self):
        self.assertEqual(roles.escalate(None, None), (None, None))


class SchemaTests(unittest.TestCase):
    def test_schema_declares_models_per_role_and_split_review(self):
        document = json.loads(SCHEMA.read_text(encoding="utf-8"))
        schema = document["properties"]
        models = schema["models"]
        self.assertFalse(models["additionalProperties"])
        self.assertEqual(set(models["properties"]), set(roles.DEFAULTS))
        for role in roles.DEFAULTS:
            entry = models["properties"][role]
            if "$ref" in entry:
                self.assertTrue(entry["$ref"].startswith("#/definitions/"))   # draft-07
                entry = document["definitions"][entry["$ref"].rsplit("/", 1)[1]]
            self.assertFalse(entry["additionalProperties"])
            self.assertEqual(entry["properties"]["model"]["enum"], list(roles.MODELS))
            self.assertEqual(entry["properties"]["effort"]["enum"], list(roles.EFFORTS))
        split = schema["phases"]["properties"]["splitReview"]
        self.assertEqual((split["type"], split["default"]), ("boolean", True))
        self.assertEqual(roles.MODELS, ("opus", "sonnet", "haiku", "fable"))
        self.assertEqual(roles.EFFORTS, ("low", "medium", "high", "xhigh", "max"))


if __name__ == "__main__":
    unittest.main()
