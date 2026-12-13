"""`specSources`: cited spec sections in the review packet, opt-in, and nothing changes without it.

Synthetic repositories only. The no-key tests pin the exact shapes the review inputs, the packet and
its contract had before the feature existed, and prove the new module is never imported.
"""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_boundaries as support
import test_lifecycle as lifecycle
from test_lean_workflow import runtime, workflow, ROOT
import review_inputs

SHOW = """import sys
from pathlib import Path
spec = Path(sys.argv[3]) / (sys.argv[1] + ".md")
if not spec.is_file():
    sys.exit("unknown id " + sys.argv[1])
sys.stdout.write(spec.read_text(encoding="utf-8"))
"""
CITES_HMAC_AND_HTTP = r"\b(HMAC|HTTP)\b"    # the synthetic ticket mentions both words


class SpecSourceTests(unittest.TestCase):
    setUp = support.BoundaryTests.setUp
    config = support.BoundaryTests.config
    fetch = support.BoundaryTests.fetch
    capture = support.BoundaryTests.capture
    log = support.BoundaryTests.log
    run_git = support.BoundaryTests.run_git
    prepare = support.BoundaryTests.prepare
    result = support.BoundaryTests.result
    resolve = support.BoundaryTests.resolve
    project = lifecycle.LifecycleTests.project
    inputs = lifecycle.LifecycleTests.inputs

    def opt_in(self, **changes):
        """Commit a spec folder, its resolver and a config that declares it, then return the PR."""
        self.capture()
        (self.repo / "spec").mkdir(exist_ok=True)
        (self.repo / "tools").mkdir(exist_ok=True)
        (self.repo / "spec/HMAC.md").write_text("HMAC: every request is signed.\n", encoding="utf-8")
        (self.repo / "spec/HTTP.md").write_text("HTTP: refuse beyond the bound.\n", encoding="utf-8")
        (self.repo / "tools/show.py").write_text(SHOW, encoding="utf-8")
        path = self.repo / ".claude/notion-dev.config.json"
        config = runtime.read_json(path)
        config["knowledge"] = {"python": sys.executable}
        config["specSources"] = [{"name": "tree", "path": "spec", "citation": CITES_HMAC_AND_HTTP,
                                  "resolve": ["{python}", "tools/show.py", "{id}", "--root", "{path}"], **changes}]
        runtime.atomic_json(path, config)
        self.run_git("add", ".")
        self.run_git("commit", "-qm", "spec")
        head = runtime.git(self.repo, "rev-parse", "HEAD")
        return {"number": 7, "url": "https://github.com/example/project/pull/7", "state": "OPEN",
                "headRefOid": head, "baseRefOid": head, "body": "Current reviewed facts"}

    def prepared(self, observed, specs):
        with patch.object(review_inputs, "github", return_value=observed), \
                patch.object(review_inputs, "Runtime", return_value=self.rt):
            return review_inputs.prepare(self.state, self.repo, "example/project#7", None, specs)

    def packet(self, result):
        files = review_inputs.validate(self.state, self.repo, result["inputs"])
        key = self.rt.prepare("completeness", files, self.repo)["worker"]
        return runtime.read_json(runtime.read_json(self.state)["workers"][key]["packet"])

    # ---- no key: nothing changes --------------------------------------------------------------

    def test_no_key_review_inputs_and_packet_keep_their_pre_feature_shape(self):
        observed = self.project()
        self.assertIsNone(workflow.spec_config(self.repo))
        result = self.inputs(observed)
        self.assertEqual(sorted(result), ["files", "head", "inputs", "instruction"])
        self.assertEqual(result["files"], ["diff", "inventory", "pr_body", "ticket"])
        manifest = runtime.read_json(result["inputs"])
        self.assertEqual(sorted(manifest), ["base", "files", "pr", "revision", "sources", "version"])
        self.assertEqual(manifest["sources"], {})
        packet = self.packet(result)
        self.assertEqual(sorted(packet["inputs"]), ["diff", "inventory", "pr_body", "review_inputs", "ticket"])
        self.assertNotIn("spec_rules", packet["result_contract"])
        self.assertEqual(sorted(packet["result_contract"]),
                         ["audit_rules", "delivery", "finding_rules", "recording_rules", "required", "scope_rules", "version"])

    def test_no_key_never_loads_the_spec_module(self):
        observed = self.project()
        with patch.dict(sys.modules, {"specs": None}):    # any `import specs` now raises ImportError
            self.assertIsNone(workflow.spec_config(self.repo))
            result = self.inputs(observed)
            self.packet(result)

    def test_no_key_ignores_ticket_text_that_would_match_a_citation(self):
        observed = self.project()
        self.assertIn("HMAC", Path(runtime.read_json(self.state)["ticket_source"]["source"]).read_text(encoding="utf-8"))
        result = self.inputs(observed)
        self.assertFalse([n for n in result["files"] if n.startswith("specsource-")])
        self.assertNotIn("specs", result)

    def test_empty_or_unreadable_config_is_not_an_opt_in(self):
        self.assertIsNone(workflow.spec_config(self.root / "nowhere"))
        (self.repo / ".claude").mkdir(exist_ok=True)
        config = self.repo / ".claude/notion-dev.config.json"
        for text in ("not json", "[]", '{"specSources": []}', '{"specSources": null}'):
            config.write_text(text, encoding="utf-8")
            self.assertIsNone(workflow.spec_config(self.repo), text)

    # ---- opted in ------------------------------------------------------------------------------

    def test_cited_sections_are_frozen_with_the_pinned_revision_and_reach_the_packet(self):
        observed = self.opt_in()
        specs = workflow.spec_config(self.repo)
        result = self.prepared(observed, specs)
        self.assertEqual(result["specs"], {"tree": {"ids": ["HMAC", "HTTP"], "revision": observed["headRefOid"]}})
        manifest = runtime.read_json(result["inputs"])
        value = runtime.read_json(manifest["files"]["specsource-tree"]["path"])
        self.assertEqual(value["kind"], "spec-source")
        self.assertEqual(value["revision"], observed["headRefOid"])
        self.assertEqual([s["id"] for s in value["sections"]], ["HMAC", "HTTP"])
        self.assertEqual(value["sections"][0]["text"], "HMAC: every request is signed.\n")
        packet = self.packet(result)
        self.assertIn("specsource-tree", packet["inputs"])
        self.assertIn("missing", packet["result_contract"]["spec_rules"])
        self.assertEqual(runtime.SPEC_INPUT_PREFIX, "specsource-")

    def test_the_spec_input_is_immutable_once_frozen(self):
        observed = self.opt_in()
        result = self.prepared(observed, workflow.spec_config(self.repo))
        manifest = runtime.read_json(result["inputs"])
        Path(manifest["files"]["specsource-tree"]["path"]).write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "review source changed"):
            review_inputs.validate(self.state, self.repo, result["inputs"])

    def test_an_unresolvable_id_stops_the_run(self):
        observed = self.opt_in()
        (self.repo / "spec/HTTP.md").unlink()
        self.run_git("commit", "-qam", "drop")
        head = runtime.git(self.repo, "rev-parse", "HEAD")
        with self.assertRaisesRegex(ValueError, "HTTP does not resolve"):
            self.prepared({**observed, "headRefOid": head, "baseRefOid": head}, workflow.spec_config(self.repo))

    def test_a_citation_that_matches_nothing_is_reported_not_silent(self):
        observed = self.opt_in(citation=r"\[(NOPE_[A-Z]+)\]")
        result = self.prepared(observed, workflow.spec_config(self.repo))
        self.assertEqual(result["specs"], {"tree": {"ids": []}})
        self.assertFalse([n for n in result["files"] if n.startswith("specsource-")])

    def test_a_missing_spec_directory_names_the_submodule_cause(self):
        observed = self.opt_in(path="absent")
        with self.assertRaisesRegex(ValueError, "submodule not initialised"):
            self.prepared(observed, workflow.spec_config(self.repo))

    def test_a_hostile_cited_id_never_reaches_a_command(self):
        import specs as spec_module
        with self.assertRaisesRegex(ValueError, "not a plain identifier"):
            spec_module.cited({"name": "tree", "citation": r"(\S+;rm -rf \S+)"}, "x;rm -rf /tmp")
        self.assertEqual(spec_module.cited({"name": "tree", "citation": r"\[(A_B)\]"}, "[A_B] [A_B]"), ["A_B"])

    def test_config_validation_rejects_shell_strings_and_escaping_paths(self):
        import specs as spec_module
        good = {"name": "t", "path": "spec", "citation": "(x)", "resolve": ["a"]}
        self.assertEqual(spec_module.sources({"specSources": [good]}), [good])
        for bad in ({**good, "resolve": "python3 show {id}"}, {**good, "path": "../spec"}, {**good, "path": "/abs"},
                    {**good, "path": "C:/spec"}, {**good, "citation": "("}, {**good, "name": "1x"}, {**good, "extra": 1},
                    {**good, "resolve": []}):
            with self.assertRaises(ValueError, msg=str(bad)):
                spec_module.sources({"specSources": [good, bad]})
        with self.assertRaises(ValueError):
            spec_module.sources({"specSources": [good, good]})
        self.assertIsNone(spec_module.sources({}))

    def test_python_placeholder_expands_to_words_or_one_existing_file(self):
        import specs as spec_module
        source = {"resolve": ["{python}", "x", "{id}", "--root", "{path}"], "path": "spec"}
        self.assertEqual(spec_module.argv(source, "A", self.repo, "py -3")[:3], ["py", "-3", "x"])
        self.assertEqual(spec_module.argv(source, "A", self.repo, sys.executable)[0], sys.executable)
        with self.assertRaisesRegex(ValueError, "knowledge.python"):
            spec_module.argv(source, "A", self.repo, None)

    reviewed = lifecycle.LifecycleTests.reviewed

    def test_a_dropped_spec_input_must_be_removed_explicitly_from_a_delta_review(self):
        observed = self.opt_in()
        first = self.prepared(observed, workflow.spec_config(self.repo))
        self.assertEqual(runtime.read_json(first["inputs"])["sources"]["specsource-tree"]["kind"], "spec-source")
        key = self.rt.prepare("completeness", review_inputs.validate(self.state, self.repo, first["inputs"]), self.repo)["worker"]
        self.rt.attach(key, "agent-" + key); self.rt.publish(key, self.result()); self.rt.consume(key)
        self.rt.accept(key); self.resolve(key)
        path = self.repo / ".claude/notion-dev.config.json"
        config = runtime.read_json(path)
        del config["specSources"]
        runtime.atomic_json(path, config)
        self.run_git("commit", "-qam", "stop citing the spec")
        head = runtime.git(self.repo, "rev-parse", "HEAD")
        now = {**observed, "headRefOid": head, "baseRefOid": head}
        second = self.prepared(now, workflow.spec_config(self.repo))
        self.assertNotIn("specs", second)
        with patch.object(review_inputs, "github", return_value=now), \
                self.assertRaisesRegex(ValueError, "explicitly remove previous typed sources"):
            workflow.review_prepare(self.state, self.repo, self.repo, {}, previous=key, inputs_file=second["inputs"])

    def test_an_omitted_knowledge_python_means_the_schema_default(self):
        self.opt_in()
        path = self.repo / ".claude/notion-dev.config.json"
        config = runtime.read_json(path)
        self.assertEqual(workflow.spec_config(self.repo)["python"], sys.executable)
        del config["knowledge"]
        runtime.atomic_json(path, config)
        self.assertEqual(workflow.spec_config(self.repo)["python"], "python3")

    def test_a_relative_worktree_still_resolves_the_spec_path(self):
        import os
        import specs as spec_module
        self.opt_in()
        source = workflow.spec_config(self.repo)["sources"][0]
        previous = os.getcwd()
        self.addCleanup(os.chdir, previous)
        os.chdir(self.root)
        values, summary = spec_module.snapshot([source], "HMAC", Path(self.repo.name), sys.executable)
        self.assertEqual(values["specsource-tree"]["sections"][0]["text"], "HMAC: every request is signed.\n")
        self.assertEqual(summary["tree"]["ids"], ["HMAC"])

    def test_a_bumped_spec_pin_makes_the_inputs_stale(self):
        observed = self.opt_in()
        result = self.prepared(observed, workflow.spec_config(self.repo))
        (self.repo / "spec/HMAC.md").write_text("HMAC: changed.\n", encoding="utf-8")
        self.run_git("commit", "-qam", "bump")
        with self.assertRaisesRegex(ValueError, "stale revision"):
            review_inputs.validate(self.state, self.repo, result["inputs"])

    # ---- claim: a bad citation stops before anything is built (#120) ---------------------------

    def claimable(self, **changes):
        """A project with an origin that already holds the spec, ready for `workflow.claim`."""
        self.opt_in(**changes)
        self.run_git("branch", "-M", "main")
        remote = self.root / "claim-origin.git"
        subprocess.run(["git", "clone", "--bare", str(self.repo), str(remote)], check=True, capture_output=True)
        self.run_git("remote", "add", "origin", str(remote))
        return workflow.preflight(self.repo, "host", True)

    def claim(self, pending, resume=False):
        return workflow.claim(self.repo, pending["marker"], "TEST-1", "A feature", self.state, resume)

    def test_claim_records_each_cited_id_and_the_revision(self):
        claimed = self.claim(self.claimable())
        recorded = runtime.read_json(self.state)["spec_citations"]["tree"]
        self.assertEqual(recorded["revision"], runtime.git(claimed["worktree"], "rev-parse", "HEAD"))
        self.assertEqual(recorded["ids"]["HMAC"], hashlib.sha256(b"HMAC: every request is signed.\n").hexdigest())
        self.assertEqual(sorted(recorded["ids"]), ["HMAC", "HTTP"])

    def test_a_resume_does_not_check_citations_again(self):
        claimed = self.claim(self.claimable())
        (Path(claimed["worktree"]) / "spec/HTTP.md").unlink()
        workflow.marker_update(claimed["marker"], "host", "implementation", "stopped", "handoff")
        self.assertTrue(self.claim(workflow.preflight(self.repo, "second", True), True)["resumed"])

    def test_claim_with_an_unresolvable_id_leaves_no_worktree_or_branch(self):
        pending = self.claimable()
        # The resolver litters the fresh worktree and knows no HTTP: the claim must still clean up.
        (self.repo / "tools/show.py").write_text(
            "from pathlib import Path\nPath('litter').write_text('x')\n" + SHOW, encoding="utf-8")
        (self.repo / "spec/HTTP.md").unlink()
        self.run_git("commit", "-qam", "break"); self.run_git("push", "-q", "origin", "main")
        with self.assertRaisesRegex(ValueError, "HTTP does not resolve"):
            self.claim(pending)
        self.assertEqual(runtime.git(self.repo, "branch", "--list", "ticket/*"), "")
        self.assertEqual(len(runtime.git(self.repo, "worktree", "list", "--porcelain").split("\n\n")), 1)
        self.assertNotIn("spec_citations", runtime.read_json(self.state))
        (self.repo / "spec/HTTP.md").write_text("HTTP: back.\n", encoding="utf-8")
        self.run_git("add", "spec"); self.run_git("commit", "-qm", "fix"); self.run_git("push", "-q", "origin", "main")
        self.assertFalse(self.claim(pending)["resumed"])    # the same preflight retries cleanly

    def test_an_uninitialised_spec_submodule_is_a_warning_not_a_bad_citation(self):
        self.uninitialised_spec_claim("spec", "spec")

    def test_the_same_holds_for_a_folder_inside_the_submodule(self):
        self.uninitialised_spec_claim("spec/docs", "docs")

    def uninitialised_spec_claim(self, path, folder):
        pending = self.claimable()
        config_file = self.repo / ".claude/notion-dev.config.json"
        config = runtime.read_json(config_file)
        config["specSources"][0]["path"] = path
        runtime.atomic_json(config_file, config)
        git_file = ["-c", "protocol.file.allow=always"]
        upstream = self.root / "upstream"
        upstream.mkdir()
        for args in (["init", "-q"], ["config", "user.email", "t@example.invalid"], ["config", "user.name", "t"]):
            subprocess.run(["git", "-C", str(upstream), *args], check=True, capture_output=True)
        (upstream / "docs").mkdir()
        (upstream / "docs/HMAC.md").write_text("x\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(upstream), "add", "-A"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(upstream), "commit", "-qm", "seed"], check=True, capture_output=True)
        self.run_git("rm", "-rq", "spec")
        self.run_git(*git_file, "submodule", "add", "-q", str(upstream), "spec")
        self.run_git("add", ".claude")
        self.run_git("commit", "-qm", "spec as a submodule"); self.run_git("push", "-q", "origin", "main")
        with patch.object(workflow, "init_submodules", return_value="submodules not initialised in the worktree"):
            claimed = self.claim(pending)
        self.assertIn("not checked", claimed["submodules"])
        self.assertTrue(Path(claimed["worktree"]).is_dir())
        self.assertNotIn("spec_citations", runtime.read_json(self.state))

    def test_claim_without_the_key_records_nothing_and_loads_nothing(self):
        self.config(); self.capture()
        self.run_git("add", "."); self.run_git("commit", "-qm", "config"); self.run_git("branch", "-M", "main")
        remote = self.root / "plain-origin.git"
        subprocess.run(["git", "clone", "--bare", str(self.repo), str(remote)], check=True, capture_output=True)
        self.run_git("remote", "add", "origin", str(remote))
        with patch.dict(sys.modules, {"specs": None}):
            self.claim(workflow.preflight(self.repo, "host", True))
        self.assertNotIn("spec_citations", runtime.read_json(self.state))

    # ---- the client config shapes in use -------------------------------------------------------

    SHAPES = ("bare", "epics", "epics-bundle", "epics-bundle-convergence")

    def shape(self, name, specs=False):
        """Commit one fixture config as the project's, then return the PR the review inputs observe."""
        self.capture()
        value = json.loads((ROOT / "scripts/fixtures/configs" / (name + ".json")).read_text(encoding="utf-8"))
        if specs:
            value["specSources"] = [{"name": "tree", "path": "spec", "citation": CITES_HMAC_AND_HTTP,
                                     "resolve": ["{python}", "tools/show.py", "{id}", "--root", "{path}"]}]
            value["knowledge"] = {**value.get("knowledge", {}), "python": sys.executable}
            (self.repo / "spec").mkdir(exist_ok=True); (self.repo / "tools").mkdir(exist_ok=True)
            (self.repo / "spec/HMAC.md").write_text("HMAC\n", encoding="utf-8")
            (self.repo / "spec/HTTP.md").write_text("HTTP\n", encoding="utf-8")
            (self.repo / "tools/show.py").write_text(SHOW, encoding="utf-8")
        runtime.atomic_json(self.repo / ".claude/notion-dev.config.json", value)
        self.run_git("add", "."); self.run_git("commit", "-qm", "shape " + name)
        head = runtime.git(self.repo, "rev-parse", "HEAD")
        return {"number": 7, "url": "https://github.com/example/project/pull/7", "state": "OPEN",
                "headRefOid": head, "baseRefOid": head, "body": "Current reviewed facts"}

    def test_fixture_configs_validate_against_the_schema_without_migration(self):
        schema = runtime.read_json(ROOT / "plugins/notion-dev/schema/notion-dev.config.schema.json")
        for name in self.SHAPES:
            value = runtime.read_json(ROOT / "scripts/fixtures/configs" / (name + ".json"))
            with self.subTest(shape=name):
                self.assertLessEqual(set(schema["required"]), set(value))
                self.assertLessEqual(set(value), set(schema["properties"]))
                self.assertLessEqual(set(value["ticketSystem"]), set(schema["properties"]["ticketSystem"]["properties"]))
                self.assertNotIn("specSources", value)

    def test_every_client_shape_without_the_key_is_unchanged(self):
        for name in self.SHAPES:
            with self.subTest(shape=name), patch.dict(sys.modules, {"specs": None}):
                self.setUp()
                observed = self.shape(name)
                self.assertIsNone(workflow.spec_config(self.repo))
                result = self.prepared(observed, workflow.spec_config(self.repo))
                self.assertEqual(sorted(result), ["files", "head", "inputs", "instruction"])
                self.assertEqual(result["files"], ["diff", "inventory", "pr_body", "ticket"])
                self.assertEqual(sorted(runtime.read_json(result["inputs"])), ["base", "files", "pr", "revision", "sources", "version"])
                self.assertNotIn("spec_rules", self.packet(result)["result_contract"])

    def test_every_client_shape_can_opt_in_without_disturbing_its_other_keys(self):
        for name in self.SHAPES:
            with self.subTest(shape=name):
                self.setUp()
                observed = self.shape(name, specs=True)
                result = self.prepared(observed, workflow.spec_config(self.repo))
                self.assertEqual(result["specs"]["tree"]["ids"], ["HMAC", "HTTP"])
                self.assertIn("spec_rules", self.packet(result)["result_contract"])


if __name__ == "__main__":
    unittest.main()
