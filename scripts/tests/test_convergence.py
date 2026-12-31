"""Sanitized two-host failure replays. No network, credentials or provider writes."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_boundaries as boundaries
from test_lean_workflow import runtime, workflow
import knowledge
import review_inputs


class ConvergenceTests(unittest.TestCase):
    setUp = boundaries.BoundaryTests.setUp
    config = boundaries.BoundaryTests.config
    prepare = boundaries.BoundaryTests.prepare
    result = boundaries.BoundaryTests.result
    reviewed = boundaries.BoundaryTests.reviewed
    resolve = boundaries.BoundaryTests.resolve
    run_git = boundaries.BoundaryTests.run_git
    facts = boundaries.BoundaryTests.facts
    record = boundaries.BoundaryTests.record
    child = boundaries.BoundaryTests.child
    log = boundaries.BoundaryTests.log

    def verified_project(self):
        config = self.config()
        config['verify']['steps'][0].update(cmd="printf 'measured café' > report.json", outputs=['report.json'])
        runtime.atomic_json(self.repo / '.claude/notion-dev.config.json', config)
        (self.repo / '.gitignore').write_text('report.json\n', encoding='utf-8')
        self.run_git('add', '.'); self.run_git('commit', '-qm', 'verification setup')

    def observed(self):
        """The live PR, offline: open at the worktree head."""
        head = runtime.git(self.repo, 'rev-parse', 'HEAD')
        return {'number': 7, 'url': 'https://github.com/example/project/pull/7', 'state': 'OPEN',
                'headRefOid': head, 'baseRefOid': head, 'body': 'Current reviewed facts'}

    def typed_inputs(self):
        with patch.object(review_inputs, 'github', return_value=self.observed()), \
                patch.object(review_inputs, 'Runtime', return_value=self.rt):
            return review_inputs.prepare(self.state, self.repo, 'example/project#7')['inputs']

    def review_prepare(self, files):
        inputs = self.typed_inputs()
        with patch.object(review_inputs, 'github', return_value=self.observed()):
            return workflow.review_prepare(self.state, self.repo, self.repo, files, inputs_file=inputs)

    def test_review_inputs_freeze_the_live_body_when_no_build_rendered_one(self):
        # finalize's existing-PR recovery has no build: the reviewed live body is the frozen one.
        frozen = workflow.pr_body_path(self.state)
        self.assertFalse(frozen.exists())
        self.typed_inputs()
        self.assertEqual(frozen.read_bytes(), b'Current reviewed facts')
        import pr_gate
        self.assertEqual(pr_gate.lf(frozen.read_text(encoding='utf-8')), pr_gate.lf(self.observed()['body']))
        # A body the build rendered stays the build's: the gate compares it with the live PR.
        frozen.write_text('rendered by the build', encoding='utf-8')
        self.typed_inputs()
        self.assertEqual(frozen.read_text(encoding='utf-8'), 'rendered by the build')

    def test_a_recovery_frozen_body_follows_a_reviewed_correction(self):
        frozen = workflow.pr_body_path(self.state)
        self.typed_inputs()
        self.assertEqual(frozen.read_bytes(), b'Current reviewed facts')
        corrected = dict(self.observed(), body='Corrected reviewed facts')
        with patch.object(review_inputs, 'github', return_value=corrected), \
                patch.object(review_inputs, 'Runtime', return_value=self.rt):
            review_inputs.prepare(self.state, self.repo, 'example/project#7')
        self.assertEqual(frozen.read_bytes(), b'Corrected reviewed facts')

    def test_outputs_are_archived_and_live_regeneration_does_not_destroy_review(self):
        self.verified_project()
        prepared = self.review_prepare({})
        manifest = runtime.read_json(prepared['verification'])
        archived = manifest['receipts'][0]['outputs'][0]
        (self.repo / 'report.json').write_text('later coverage', encoding='utf-8')
        self.assertEqual(Path(archived['path']).read_text(encoding='utf-8'), 'measured café')
        state = runtime.read_json(self.state)
        self.assertEqual(runtime.Runtime.verification_reasons(state, manifest['verifications'], runtime.revision(self.repo)), [])
        Path(archived['path']).write_bytes(b'tampered')
        self.assertTrue(runtime.Runtime.verification_reasons(state, manifest['verifications'], runtime.revision(self.repo)))
        self.assertIn('verification archive missing or changed', ' '.join(self.rt.merge_gate(prepared['worker'], self.repo)['reasons']))

    def test_review_rejects_dirty_source_before_spending_verification(self):
        self.verified_project(); self.code.write_text('correction', encoding='utf-8')
        with patch.object(workflow, 'verify_config', side_effect=AssertionError('ran before commit')):
            with self.assertRaisesRegex(workflow.Invalid, 'commit'):
                workflow.review_prepare(self.state, self.repo, self.repo, {'ticket': self.source})

    def test_precommit_receipt_cannot_be_named_as_current_review_evidence(self):
        self.verified_project(); self.code.write_text('correction', encoding='utf-8')
        receipt = workflow.verify_config(self.state, self.repo, self.repo)['receipts'][0]
        self.run_git('add', 'code.txt'); self.run_git('commit', '-qm', 'correction')
        with self.assertRaisesRegex(ValueError, 'named test log is stale'):
            self.review_prepare({'test_log': receipt['log']})
        self.assertEqual(runtime.read_json(self.state)['workers'], {})

    def test_stale_output_is_not_archived_as_new_evidence(self):
        self.verified_project()
        (self.repo / 'report.json').write_text('old', encoding='utf-8')
        receipt = self.rt.verify(self.repo, 'printf pass', outputs=['report.json'])
        self.assertTrue(receipt['output_errors'])
        self.assertFalse(receipt['outputs'])
        self.assertTrue(runtime.Runtime.receipt_reusable(receipt, runtime.revision(self.repo), runtime.environment_signature()))

    def test_later_failed_or_different_measurement_invalidates_old_pass(self):
        self.verified_project()
        first = self.rt.verify(self.repo, 'printf measured > report.json', outputs=['report.json'])
        state = runtime.read_json(self.state)
        failed = copy.deepcopy(first); failed.update(verification='later', exit_code=1)
        state['verifications'].append(failed)
        self.assertIn('later verification contradicted', ' '.join(runtime.Runtime.verification_reasons(state, [first['verification']], runtime.revision(self.repo))))
        failed['exit_code'] = 0; failed['outputs'][0]['sha256'] = 'changed'
        self.assertIn('generated evidence changed', ' '.join(runtime.Runtime.verification_reasons(state, [first['verification']], runtime.revision(self.repo))))

    def test_review_prepare_cli_uses_configured_steps_and_native_paths(self):
        self.verified_project()
        inputs = self.typed_inputs()
        # Offline: the live PR read is the one stub; argument parsing, verification and output are the real CLI.
        stub = ('import json, runpy, sys; sys.path.insert(0, sys.argv[1]); import review_inputs; '
                'observed = json.loads(sys.argv[2]); review_inputs.github = lambda pr: observed; '
                'sys.argv = sys.argv[3:]; runpy.run_path(sys.argv[0], run_name="__main__")')
        proc = subprocess.run([sys.executable, '-c', stub, str(Path(workflow.__file__).parent), json.dumps(self.observed()),
            workflow.__file__, 'review-prepare', '--project', str(self.repo),
            '--worktree', str(self.repo), '--state', str(self.state), '--inputs', inputs],
            capture_output=True, encoding='utf-8')
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn('verification_sha256', proc.stdout)

    def test_newer_failed_run_cannot_resurrect_older_cached_pass(self):
        self.verified_project()
        first = self.rt.verify(self.repo, 'printf measured')
        with self.rt.transaction() as state:
            state['verifications'].append({**copy.deepcopy(first), 'verification': 'later-failure', 'exit_code': 1})
        self.assertFalse(self.rt.verifications(self.repo)['verifications'][0]['reusable'])
        fresh = self.rt.verify(self.repo, 'printf measured', reuse=True)
        self.assertFalse(fresh['reused'])
        self.assertNotEqual(fresh['verification'], first['verification'])

    def test_config_schema_accepts_declared_evidence_outputs(self):
        schema = runtime.read_json(boundaries.ROOT / 'plugins/notion-dev/schema/notion-dev.config.schema.json')
        output = schema['properties']['verify']['properties']['steps']['items']['properties']['outputs']
        self.assertEqual(output['type'], 'array')
        self.assertEqual(output['items'], {'type': 'string', 'minLength': 1})

    def test_progressive_schedule_does_not_claim_unknown_dependencies_are_ready(self):
        children = [{'key': 'TEST-' + str(i), 'id': i, 'title': 'candidate', 'status_class': 'open',
                     'blocked_by': [], 'dependencies_known': False} for i in (1, 2)]
        state = {'epic': {'key': 'TEST-9', 'status_class': 'open'}, 'children': children}
        knowledge._validate_state(state)
        ip, blocked, numbered, first, resolved = knowledge.derive_next(state, [])
        self.assertIsNone(first)
        text = '\n'.join(knowledge.render_next(state, ip, blocked, numbered, first, resolved, [], {}, 'today'))
        self.assertEqual(text.count('dependency check pending'), 2)
        children[1]['dependencies_known'] = True
        self.assertEqual(knowledge.derive_next(state, [])[3]['key'], 'TEST-2')
        children[1]['blocked_by'] = ['OTHER-1']
        self.assertIsNone(knowledge.derive_next(state, [])[3])
        state['external_statuses'] = {'OTHER-1': 'resolved'}
        self.assertEqual(knowledge.derive_next(state, [])[3]['key'], 'TEST-2')


if __name__ == '__main__': unittest.main()
