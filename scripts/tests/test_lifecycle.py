"""Scoped lifecycle regressions on synthetic repositories; no provider writes."""
import copy
import inspect
import json
from pathlib import Path
import subprocess
import sys
import textwrap
import unittest
from unittest.mock import patch

import test_boundaries as support
import test_runtime
import test_review_repair as repair
from test_lean_workflow import runtime, workflow, ROOT
import knowledge
import recording
import review_inputs


class RetrievalTests(unittest.TestCase):
    def state(self):
        return {"boundary": "live-1", "epic": {"key": "TEST-100", "status_class": "open"},
                "children": [{"key": "TEST-" + str(i), "id": i, "title": "Task " + str(i),
                              "status_class": "open", "blocked_by": []} for i in range(1, 26)]}

    def test_lifecycle_never_requests_sibling_bodies_or_implies_readiness(self):
        value = knowledge.retrieval_plan(self.state())
        self.assertEqual(value['fetch'], [])
        self.assertTrue(all(not c['dependencies_known'] for c in value['state']['children']))
        self.assertIsNone(knowledge.derive_next(value['state'], set())[3])

    def test_selection_requests_one_candidate_not_twenty_five(self):
        result = knowledge.retrieval_plan(self.state(), 'select')
        self.assertEqual([r['key'] for r in result['fetch']], ['TEST-1'])
        self.assertIsNone(result['candidate'])

    def test_revision_and_boundary_are_required_for_dependency_reuse(self):
        state = self.state(); child = state['children'][0]
        child.update(dependencies_known=True, content_revision='r2', dependency_revision='r1')
        self.assertEqual(knowledge.retrieval_plan(state, 'select')['fetch'][0]['key'], 'TEST-1')
        child['dependency_revision'] = 'r2'
        self.assertEqual(knowledge.retrieval_plan(state, 'select')['candidate'], 'TEST-1')
        child.pop('content_revision'); child['checked_boundary'] = 'live-1'
        self.assertEqual(knowledge.retrieval_plan(state, 'select')['candidate'], 'TEST-1')
        state['boundary'] = 'after-write'
        self.assertIsNone(knowledge.retrieval_plan(state, 'select')['candidate'])

    def test_blocked_external_dependency_and_claimed_children_are_not_eligible(self):
        state = self.state(); child = state['children'][0]
        child.update(dependencies_known=True, checked_boundary='live-1', blocked_by=['EXT-9'])
        result = knowledge.retrieval_plan(state, 'select')
        self.assertEqual(result['fetch'][0]['kind'], 'status')
        state['external_statuses'] = {'EXT-9': 'open'}
        self.assertEqual(knowledge.retrieval_plan(state, 'select')['fetch'][0]['key'], 'TEST-2')
        state['external_statuses']['EXT-9'] = 'resolved'
        self.assertEqual(knowledge.retrieval_plan(state, 'select')['candidate'], 'TEST-1')
        child['status_class'] = 'in_progress'
        self.assertEqual(knowledge.retrieval_plan(state, 'select')['fetch'][0]['key'], 'TEST-2')

    def test_threads_stops_and_brief_order_survive_progressive_selection(self):
        state = self.state(); state.update(thread_blocked=['TEST-3'], stopped_keys=['TEST-4'],
                                         candidate_order=['TEST-3', 'TEST-4', 'TEST-8'])
        self.assertEqual(knowledge.retrieval_plan(state, 'select')['fetch'][0]['key'], 'TEST-8')
        state['epic']['status_class'] = 'resolved'
        self.assertEqual(knowledge.retrieval_plan(state, 'select')['fetch'], [])

    def test_unavailable_reads_do_not_create_an_infinite_fetch_loop(self):
        state = self.state(); state['unavailable_keys'] = ['TEST-' + str(i) for i in range(1, 26)]
        result = knowledge.retrieval_plan(state, 'select')
        self.assertEqual(result['fetch'], [])
        self.assertIsNone(result['candidate'])
        self.assertEqual(result['state']['epic']['status_class'], 'open')

    def test_malformed_optional_key_lists_are_malformed_state(self):
        for field, value in (('candidate_order', None), ('stopped_keys', [['TEST-1']]), ('unavailable_keys', 'TEST-1'),
                             ('thread_blocked', [['TEST-1']])):
            state = self.state(); state[field] = value
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                knowledge.retrieval_plan(state, 'select')

    def test_progressive_next_exits_two_on_duplicate_children(self):
        state = self.state(); state['children'].append(dict(state['children'][0]))
        import tempfile
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup); root = Path(temp.name)
        path = root / 'dup state.json'; path.write_text(json.dumps(state), encoding='utf-8')
        brief = root / 'brief.md'; brief.write_text('# brief\n', encoding='utf-8')
        proc = subprocess.run([sys.executable, str(ROOT / 'plugins/notion-dev/scripts/knowledge.py'), 'next',
                               '--brief', str(brief), '--state', str(path), '--progressive'],
                              capture_output=True, encoding='utf-8')
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertEqual(proc.stdout, '')

    def test_cli_and_unknown_as_ready_mutation(self):
        original = knowledge.retrieval_plan
        def broken(*args, **kwargs):
            value = original(*args, **kwargs)
            for c in value['state']['children']: c['dependencies_known'] = True
            return value
        with patch.object(knowledge, 'retrieval_plan', side_effect=broken):
            with self.assertRaises(AssertionError): self.test_lifecycle_never_requests_sibling_bodies_or_implies_readiness()


class LifecycleTests(unittest.TestCase):
    setUp = support.BoundaryTests.setUp
    config = support.BoundaryTests.config
    fetch = support.BoundaryTests.fetch
    capture = support.BoundaryTests.capture
    log = support.BoundaryTests.log
    run_git = support.BoundaryTests.run_git
    prepare = support.BoundaryTests.prepare
    result = support.BoundaryTests.result
    resolve = support.BoundaryTests.resolve
    reviewed = support.BoundaryTests.reviewed
    exhausted = repair.ReviewRepairTests.exhausted
    delta_finish = repair.ReviewRepairTests.delta_finish
    approval = repair.ReviewRepairTests.approval

    def project(self):
        self.capture()
        self.run_git('add', '.'); self.run_git('commit', '-qm', 'config')
        head = runtime.git(self.repo, 'rev-parse', 'HEAD')
        return {'number': 7, 'url': 'https://github.com/example/project/pull/7', 'state': 'OPEN',
                'headRefOid': head, 'baseRefOid': head, 'body': 'Current reviewed facts'}

    def inputs(self, observed=None, sources=None):
        observed = observed or self.project()
        with patch.object(review_inputs, 'github', return_value=observed), patch.object(review_inputs, 'Runtime', return_value=self.rt):
            return review_inputs.prepare(self.state, self.repo, 'example/project#7', sources)

    def test_resume_is_read_only_small_and_preserves_every_budget_and_outcome(self):
        with self.rt.transaction() as state:
            state['record_journal'] = [{'operation': 'op1', 'outcome': 'attempted'}, {'operation': 'op1', 'outcome': 'confirmed'}]
            state['review_allowances'] = [{'authority': {'private': 'SECRET_APPROVAL'}, 'session': 'old'}]
            state['events'].append({'huge_history': 'x' * 500000})
        before = self.state.read_bytes()
        value = workflow.resume_view(self.state, self.repo)
        self.assertEqual(before, self.state.read_bytes())
        self.assertEqual(value['record_outcomes'], {'op1': 'confirmed'})
        self.assertFalse(value['approval_transfer'])
        self.assertEqual(value['attempts']['authorized_corrections'], 1)
        self.assertLess(len(json.dumps(value)), 6000)
        self.assertNotIn('SECRET_APPROVAL', json.dumps(value))

    def test_resume_reports_unaccepted_worker_and_real_head(self):
        key = self.prepare()
        value = workflow.resume_view(self.state, self.repo)
        self.assertEqual(value['outstanding_workers'], [key])
        self.assertEqual(value['review']['worker'], key)
        self.assertEqual(value['revision']['head'], runtime.git(self.repo, 'rev-parse', 'HEAD'))

    def test_generated_inputs_reject_head_body_and_arbitrary_spec(self):
        observed = self.project(); result = self.inputs(observed)
        with patch.object(review_inputs, 'github', return_value=observed):
            files = review_inputs.validate(self.state, self.repo, result['inputs'], live=True)
        self.assertEqual(runtime.read_json(files['diff'])['head'], observed['headRefOid'])
        self.assertEqual(runtime.read_json(files['pr_body'])['body'], observed['body'])
        with patch.object(review_inputs, 'github', return_value={**observed, 'body': 'new requirement'}):
            with self.assertRaisesRegex(ValueError, 'live PR changed'):
                review_inputs.validate(self.state, self.repo, result['inputs'], live=True)
        with self.assertRaisesRegex(ValueError, 'actual host page capture'):
            self.inputs(observed, {'spec': self.code})
        self.code.write_text('changed\n', encoding='utf-8')
        self.run_git('add', '.'); self.run_git('commit', '-qm', 'changed')
        with self.assertRaisesRegex(ValueError, 'stale revision'):
            review_inputs.validate(self.state, self.repo, result['inputs'])
        with self.assertRaisesRegex(ValueError, 'HEAD/state'):
            self.inputs(observed)

    def test_captured_spec_is_typed_and_immutable(self):
        observed = self.project()
        with patch.object(workflow, 'Runtime', return_value=self.rt):
            capture = workflow.record_capture(self.state, self.log(runtime.read_json(self.fetch())), 'fixture-session', 'a' * 32)
        prepared = self.inputs(observed, {'spec': capture['snapshot']})
        manifest = runtime.read_json(prepared['inputs'])
        self.assertEqual(manifest['sources']['spec']['kind'], 'notion-page')
        Path(capture['snapshot']).write_text('changed', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'review source changed'):
            review_inputs.validate(self.state, self.repo, prepared['inputs'])

    def test_identical_source_refetch_does_not_manufacture_a_review_delta(self):
        observed = self.project(); paths = []
        for call_id in ('first-source', 'second-source'):
            self.clock.seconds += 1
            with patch.object(workflow, 'Runtime', return_value=self.rt):
                capture = workflow.record_capture(self.state, self.log(runtime.read_json(self.fetch()), call_id), 'fixture-session', 'a' * 32)
            paths.append(self.inputs(observed, {'spec': capture['snapshot']})['inputs'])
        self.assertEqual(paths[0], paths[1])

    def test_schema_five_review_without_typed_inputs_is_refused_before_verification(self):
        self.project()
        with patch.object(workflow, 'verify_config', side_effect=AssertionError('verified untyped review')):
            with self.assertRaisesRegex(ValueError, 'typed --inputs'):
                workflow.review_prepare(self.state, self.repo, self.repo, {'ticket': self.source})
        self.assertEqual(runtime.read_json(self.state)['workers'], {})

    def test_raw_schema_five_prepare_cli_rejects_untyped_review_without_artifacts(self):
        self.project()
        before = self.state.read_bytes()
        with self.assertRaisesRegex(ValueError, 'bound typed review inputs'):
            self.rt.prepare('completeness', {'ticket': self.source}, self.repo)
        process = subprocess.run([sys.executable, runtime.__file__, '--state', str(self.state), 'prepare',
                                  '--role', 'completeness', '--worktree', str(self.repo),
                                  '--file', 'ticket=' + str(self.source)], capture_output=True, encoding='utf-8')
        self.assertEqual(process.returncode, 2, process.stderr)
        self.assertIn('bound typed review inputs', process.stderr)
        self.assertEqual(self.state.read_bytes(), before)
        self.assertEqual(list(self.state.parent.glob('worker-*')), [])

    def test_merge_gate_rejects_preexisting_untyped_schema_five_worker(self):
        # A worker issued before this repair remains readable, not merge-authorizing.
        key = self.reviewed(); self.resolve(key); test_runtime.RuntimeTests.fresh(self, key)
        self.assertTrue(self.rt.merge_gate(key, self.repo)['passed'])
        # The same worker as a pre-repair 1.x release issued it: no typed review inputs.
        with self.rt.transaction() as state: del state['workers'][key]['files']['review_inputs']
        gate = self.rt.merge_gate(key, self.repo)
        self.assertFalse(gate['passed'])
        self.assertIn('schema 5 review lacks typed inputs', ' '.join(gate['reasons']))
        self.assertEqual(self.rt.summary()['full_completeness_attempts'], 1)

    def obsolete_source_review(self):
        observed = self.project()
        with patch.object(workflow, 'Runtime', return_value=self.rt):
            capture = workflow.record_capture(self.state, self.log(runtime.read_json(self.fetch())), 'fixture-session', 'a' * 32)
        inputs = self.inputs(observed, {'spec': capture['snapshot'], 'old_notes': capture['snapshot']})
        files = review_inputs.validate(self.state, self.repo, inputs['inputs'])
        prepared = self.rt.prepare('completeness', files, self.repo)
        key = prepared['worker']
        self.rt.attach(key, 'source-review'); self.rt.publish(key, self.result()); self.rt.consume(key)
        self.rt.accept(key); self.resolve(key)
        key = self.delta_finish(self.delta_finish(key))
        return observed, key, self.inputs(observed)

    def test_explicit_removal_approval_dispatches_exact_scope_and_preserves_archive(self):
        observed, key, inputs = self.obsolete_source_review()
        baseline = runtime.read_json(self.state)['workers'][key]
        snapshot = Path(baseline['files']['spec']['snapshot']); before = snapshot.read_bytes()
        # Removal binds old reviewed identity; it must not need a deleted live source.
        Path(baseline['files']['spec']['path']).unlink()
        request = self.rt.budget_request(key, self.repo, 'obsolete sources', 'remove superseded sources', ['spec', 'old_notes'])
        self.assertEqual(request['removed_inputs'], {n: baseline['files'][n]['sha256'] for n in ('spec', 'old_notes')})
        self.rt.budget_extend(request['request'], self.approval(request), 'fixture-session', None, self.repo)
        for removed in ([], ['spec']):
            with self.subTest(removed=removed), self.assertRaises(ValueError):
                self.rt.prepare('completeness', review_inputs.validate(self.state, self.repo, inputs['inputs']),
                                self.repo, previous=key, remove_inputs=removed)
        with patch.object(review_inputs, 'github', return_value=observed):
            prepared = workflow.review_prepare(self.state, self.repo, self.repo, {}, previous=key,
                                               inputs_file=inputs['inputs'], remove_inputs=['old_notes', 'spec'])
        packet = runtime.read_json(prepared['packet'])
        self.assertNotIn('spec', packet['inputs']); self.assertNotIn('old_notes', packet['inputs'])
        self.assertEqual(snapshot.read_bytes(), before)
        self.assertEqual(self.rt.summary()['delta_attempts'], 3)
        index = runtime.read_json(packet['delta']['path'])
        changes = runtime.read_json(runtime.Runtime.ref_path(index, index['inputs']))['changes']
        self.assertTrue({'spec', 'old_notes'} <= {c['name'] for c in changes})
        self.assertEqual(runtime.read_json(self.state)['review_allowances'][-1]['worker'], prepared['worker'])

    def test_removal_outside_approved_scope_is_rejected_without_spending_grant(self):
        observed, key, inputs = self.obsolete_source_review()
        request = self.rt.budget_request(key, self.repo, 'obsolete spec', 'remove spec only', ['spec'])
        self.rt.budget_extend(request['request'], self.approval(request), 'fixture-session', None, self.repo)
        before = self.state.read_bytes()
        with self.assertRaisesRegex(ValueError, 'authorized correction inputs changed'):
            self.rt.prepare('completeness', review_inputs.validate(self.state, self.repo, inputs['inputs']),
                            self.repo, previous=key, remove_inputs=['spec', 'old_notes'])
        self.assertEqual(self.state.read_bytes(), before)
        self.assertNotIn('worker', runtime.read_json(self.state)['review_allowances'][-1])
        with patch.object(workflow, 'verify_config') as verify:
            with self.assertRaisesRegex(ValueError, 'authorized correction inputs changed'):
                workflow.review_prepare(self.state, self.repo, self.repo, {}, previous=key,
                                        inputs_file=inputs['inputs'], remove_inputs=['spec', 'old_notes'])
            verify.assert_not_called()

    def test_removal_request_rejects_unknown_mandatory_and_current_sources(self):
        observed, key, _ = self.obsolete_source_review()
        for removed in (['missing'], ['ticket'], ['review_inputs'], ['verification_receipts']):
            with self.subTest(removed=removed), self.assertRaises(ValueError):
                self.rt.budget_request(key, self.repo, 'reason', 'scope', removed)
        # Reintroducing the source into the current manifest invalidates its removal.
        with patch.object(workflow, 'Runtime', return_value=self.rt):
            capture = workflow.record_capture(self.state, self.log(runtime.read_json(self.fetch())), 'fixture-session', 'a' * 32)
        self.inputs(observed, {'spec': capture['snapshot']})
        with self.assertRaisesRegex(ValueError, 'current managed'):
            self.rt.budget_request(key, self.repo, 'reason', 'scope', ['spec'])

    def test_removal_approval_is_invalidated_by_changed_inputs_and_owner(self):
        observed, key, _ = self.obsolete_source_review()
        request = self.rt.budget_request(key, self.repo, 'reason', 'scope', ['spec'])
        approval = self.approval(request)
        self.inputs({**observed, 'body': 'Changed scope'})
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.rt.budget_extend(request['request'], approval, 'fixture-session', None, self.repo)
        self.inputs(observed)
        with self.rt.transaction() as state: state['host_session'] = 'other-owner'
        with self.assertRaisesRegex(ValueError, 'different owner'):
            self.rt.budget_extend(request['request'], approval, 'fixture-session', None, self.repo)

    def test_repairs_kill_guard_mutations_without_editing_files(self):
        require = runtime.require
        for test, message in [
            ('test_raw_schema_five_prepare_cli_rejects_untyped_review_without_artifacts',
             'schema 5 completeness requires bound typed review inputs'),
            ('test_removal_outside_approved_scope_is_rejected_without_spending_grant',
             'authorized correction inputs changed'),
        ]:
            def skip_guard(condition, text):
                if not text.startswith(message): require(condition, text)
            outcome = unittest.TestResult()
            with self.subTest(guard=message), patch.object(runtime, 'require', side_effect=skip_guard):
                LifecycleTests(test).run(outcome)
                self.assertTrue(outcome.failures, 'guard mutation was not caught by an assertion: ' + str(outcome.errors))
        source = textwrap.dedent(inspect.getsource(runtime.Runtime.merge_gate))
        guard = 'if "review_inputs" not in worker["files"]:'
        self.assertIn(guard, source)
        mutated = {}
        exec(compile(source.replace(guard, 'if False:'), '<merge-gate mutation>', 'exec'), vars(runtime), mutated)
        outcome = unittest.TestResult()
        with patch.object(runtime.Runtime, 'merge_gate', mutated['merge_gate']):
            LifecycleTests('test_merge_gate_rejects_preexisting_untyped_schema_five_worker').run(outcome)
        self.assertTrue(outcome.failures, 'merge-gate mutation survived: ' + str(outcome.errors))

    def test_budget_request_cli_exposes_exact_removal_scope(self):
        _, key, _ = self.obsolete_source_review()
        process = subprocess.run([sys.executable, runtime.__file__, '--state', str(self.state), 'budget-request',
                                  '--previous', key, '--worktree', str(self.repo), '--reason', 'obsolete',
                                  '--scope', 'remove obsolete sources', '--remove-input', 'spec',
                                  '--remove-input', 'old_notes'], capture_output=True, encoding='utf-8')
        self.assertEqual(process.returncode, 0, process.stderr)
        value = json.loads(process.stdout)
        self.assertEqual(set(value['removed_inputs']), {'spec', 'old_notes'})
        binding = runtime.read_json(self.state)['review_allowances'][-1]['binding']
        self.assertEqual(binding['removed_inputs'], value['removed_inputs'])
        self.assertFalse(set(value['removed_inputs']) & set(binding['inputs']))

    def test_review_dispatch_uses_typed_files_and_cannot_downgrade(self):
        observed = self.project(); inputs = self.inputs(observed)
        with patch.object(review_inputs, 'github', return_value=observed):
            prepared = workflow.review_prepare(self.state, self.repo, self.repo, {}, inputs_file=inputs['inputs'])
        packet = runtime.read_json(prepared['packet'])
        self.assertIn('review_inputs', packet['inputs'])
        self.assertIn('verification_receipts', packet['inputs'])
        # Even the lower-level dispatch cannot replace managed files with a stale prompt.
        with self.assertRaises(ValueError):
            self.rt.prepare('completeness', {'ticket': self.source}, self.repo)

    def test_typed_binding_and_authorization_bind_current_inputs_not_old_diff(self):
        observed = self.project()
        key = self.reviewed(); self.resolve(key)
        before = runtime.Runtime.budget_binding(runtime.read_json(self.state), key, runtime.revision(self.repo))
        inputs = self.inputs(observed)
        after = runtime.Runtime.budget_binding(runtime.read_json(self.state), key, runtime.revision(self.repo))
        self.assertNotEqual(before['inputs']['review_inputs'], after['inputs']['review_inputs'])
        self.assertEqual(after['inputs']['review_inputs'], runtime.digest(inputs['inputs']))
        self.inputs({**observed, 'body': 'Corrected claim'})
        changed = runtime.Runtime.budget_binding(runtime.read_json(self.state), key, runtime.revision(self.repo))
        self.assertNotEqual(changed, after)

    def test_typed_pr_body_only_delta_includes_changed_claims_and_retains_evidence(self):
        observed = self.project(); inputs = self.inputs(observed)
        prepared = self.rt.prepare('completeness', review_inputs.validate(self.state, self.repo, inputs['inputs']), self.repo)
        key = prepared['worker']
        self.rt.attach(key, 'body-review'); self.rt.publish(key, self.result()); self.rt.consume(key)
        self.rt.accept(key); self.resolve(key)
        inputs = self.inputs({**observed, 'body': 'Corrected independently checkable claim'})
        delta = self.rt.prepare('completeness', review_inputs.validate(self.state, self.repo, inputs['inputs']),
                                self.repo, previous=key)
        index = runtime.read_json(runtime.read_json(delta['packet'])['delta']['path'])
        changes = runtime.read_json(runtime.Runtime.ref_path(index, index['inputs']))['changes']
        self.assertEqual({c['name'] for c in changes}, {'pr_body', 'review_inputs'})
        body = next(c for c in changes if c['name'] == 'pr_body')
        self.assertIn('Current reviewed facts', body['diff'])
        self.assertIn('Corrected independently checkable claim', body['diff'])
        self.assertEqual(index['evidence']['reuse_applicable'], len(self.inventory['items']))
        self.assertEqual(Path(runtime.Runtime.ref_path(index, index['patch'])).stat().st_size, 0)

    def test_foreign_session_cannot_reuse_typed_inputs(self):
        inputs = self.inputs()
        with self.rt.transaction() as state: state['host_session'] = 'new-owner'
        with self.assertRaisesRegex(ValueError, 'this session'):
            review_inputs.validate(self.state, self.repo, inputs['inputs'])

    def test_unspent_approval_can_be_reauthorized_without_granting_another_worker(self):
        key = self.exhausted()
        first = self.rt.budget_request(key, self.repo, 'reason', 'scope')
        old = self.approval(first)
        self.rt.budget_extend(first['request'], old, 'fixture-session', None, self.repo)
        with self.rt.transaction() as state: state['host_session'] = 'new-owner'
        with self.assertRaises(ValueError): self.rt.prepare('completeness', {}, self.repo, previous=key)
        test_runtime.RuntimeTests.recapture(self, 'new-owner')  # Recapture under the new owner before approval.
        support.typed_fixture(self, {'ticket': self.source})
        second = self.rt.budget_request(key, self.repo, 'same allowance, new owner', 'scope')
        with self.assertRaises(ValueError): self.rt.budget_extend(first['request'], old, 'fixture-session', None, self.repo)
        fresh = self.approval(second, sessionId='new-owner')
        self.rt.budget_extend(second['request'], fresh, 'new-owner', None, self.repo)
        key = self.delta_finish(key)
        self.assertEqual(self.rt.summary()['delta_attempts'], 3)
        with self.assertRaises(ValueError): self.rt.budget_request(key, self.repo, 'no fourth', 'scope')

    def test_extra_correction_dispatch_uses_new_diff_not_stale_baseline(self):
        observed = self.project(); key = self.exhausted()
        self.code.write_text('corrected claim\n', encoding='utf-8')
        self.run_git('add', '.'); self.run_git('commit', '-qm', 'correct claim')
        observed['headRefOid'] = runtime.git(self.repo, 'rev-parse', 'HEAD')
        inputs = self.inputs(observed)
        request = self.rt.budget_request(key, self.repo, 'correct claim', 'one correction')
        self.rt.budget_extend(request['request'], self.approval(request), 'fixture-session', None, self.repo)
        with patch.object(review_inputs, 'github', return_value=observed):
            prepared = workflow.review_prepare(self.state, self.repo, self.repo, {}, previous=key, inputs_file=inputs['inputs'])
        packet = runtime.read_json(prepared['packet'])
        diff = runtime.read_json(packet['inputs']['diff']['path'])
        self.assertIn('+corrected claim', diff['diff'])
        self.assertEqual(diff['head'], observed['headRefOid'])
        self.assertEqual(self.rt.summary()['delta_attempts'], 3)

    def test_instruction_routes_remain_scoped(self):
        plugin = ROOT / 'plugins/notion-dev'
        for name, text in [('commands/finalize.md', 'workflow.py resume-view'),
                           ('references/boundaries.md', 'review-inputs --state'),
                           ('skills/epic-doc/references/refresh.md', '--purpose lifecycle'),
                           ('skills/epic-doc/references/schedule.md', '--purpose select'),
                           ('skills/epic-doc/references/bootstrap.md', 'lifecycle retrieval planner'),
                           ('skills/epic-update/references/approved-followup.md', 'reconciles its\nexisting child journal'),
                           ('skills/epic-update/SKILL.md', 'references/approved-followup.md')]:
            source = (plugin / name).read_text(encoding='utf-8')
            self.assertIn(text, source)
            with self.assertRaises(AssertionError): self.assertIn(text, source.replace(text, 'REMOVED'))
        review = (plugin / 'skills/review-and-merge/SKILL.md').read_text(encoding='utf-8')
        self.assertLess(review.index('workflow.py review-check'), review.index('merge-gate --worker'))

    def test_review_check_is_bound_to_accepted_worker_and_expires(self):
        observed = self.project(); inputs = self.inputs(observed)
        with patch.object(review_inputs, 'github', return_value=observed):
            prepared = workflow.review_prepare(self.state, self.repo, self.repo, {}, inputs_file=inputs['inputs'])
            key = prepared['worker']
            with self.assertRaisesRegex(ValueError, 'accepted review'): review_inputs.check(self.state, self.repo, key)
            self.rt.attach(key, 'host-agent'); self.rt.publish(key, self.result()); self.rt.consume(key); self.rt.accept(key)
            self.assertIn('live reviewed PR inputs', ' '.join(self.rt.merge_gate(key, self.repo)['reasons']))
            with patch.object(review_inputs, 'Runtime', return_value=self.rt): review_inputs.check(self.state, self.repo, key)
            self.assertNotIn('live reviewed PR inputs', ' '.join(self.rt.merge_gate(key, self.repo)['reasons']))
            self.clock.seconds += 301
            self.assertIn('live reviewed PR inputs', ' '.join(self.rt.merge_gate(key, self.repo)['reasons']))
        self.inputs({**observed, 'body': 'different'})
        with patch.object(review_inputs, 'github', return_value={**observed, 'body': 'different'}):
            with self.assertRaisesRegex(ValueError, 'this session'): review_inputs.check(self.state, self.repo, key)

    def test_cli_handoff_and_retrieval_are_utf8_and_read_only(self):
        value = RetrievalTests().state(); value['children'][0]['title'] = 'café'
        source = self.root / 'live state.json'; runtime.atomic_json(source, value)
        for script, args in [('workflow', ['resume-view', '--state', str(self.state)]),
                             ('knowledge', ['retrieval-plan', '--state', str(source)])]:
            result = subprocess.run([sys.executable, str(ROOT / 'plugins/notion-dev/scripts' / (script + '.py'))] + args, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8'))
            json.loads(result.stdout.decode('utf-8')); self.assertNotIn(b'\r\n', result.stdout)


class FactTests(unittest.TestCase):
    def packet(self):
        return {'title': 'Bound retry', 'goal': 'Keep failures bounded', 'scope': 'Worker retry only',
                'evidence': 'Accepted finding evidence', 'provenance': 'Follow-up-of: TEST-1 · finding-hash: abc',
                'source': 'https://example.invalid/pr/7', 'decision': 'file',
                'requirements': [{'text': 'Retry once', 'facts': [1]}],
                'verified_facts': [{'fact': 'A transient failure is not retried', 'citation': 'worker.py:42'}],
                'premises_to_verify': [], 'hypothesis': ['A single retry is enough'],
                'blocks_goal': {'value': 'no', 'reason': 'hardening beyond the epic goal'}, 'destination': 'backlog',
                'acceptance': ['Transient failure recovers once'], 'edge_cases': ['Permanent failure'],
                'dependencies': [], 'open_questions': []}

    def test_followup_preserves_requirements_and_atomic_marker(self):
        packet = self.packet(); result = recording.followup_body(packet)
        self.assertEqual(result['title'], packet['title'])
        self.assertEqual(result['body'].count(packet['provenance']), 1)
        self.assertIn('- [ ] Transient failure recovers once', result['body'])
        self.assertIn('## Blocked by', result['body'])

    def test_followup_missing_answers_and_unapproved_decision_fail(self):
        for field in self.packet():
            packet = self.packet(); packet.pop(field)
            with self.subTest(field=field), self.assertRaises(ValueError): recording.followup_body(packet)
        for changes in ({'decision': 'absorb'}, {'open_questions': ['Which timeout?']}, {'acceptance': []}):
            with self.assertRaises(ValueError): recording.followup_body({**self.packet(), **changes})

    def test_named_pr_facts_replace_in_place_and_reject_duplicate_paragraph(self):
        facts = {'requirement': 'Bound retry', 'behavior': {'bounded': 'One retry'}, 'validation': {'suite': 'Passed'},
                 'risks': {'rate-shortfall': 'Old explanation'}, 'mandatory': {}}
        facts['risks']['rate-shortfall'] = 'Corrected explanation'
        body = recording.pr_body(facts)
        self.assertNotIn('Old explanation', body)
        self.assertEqual(body.count('Corrected explanation'), 1)
        facts['risks']['duplicate'] = 'Corrected explanation'
        with self.assertRaisesRegex(ValueError, 'duplicate'): recording.pr_body(facts)

    def test_arithmetic_keeps_count_denominator_and_population(self):
        ratio = {'kind': 'ratio', 'numerator': 19, 'denominator': 71, 'unit': 'errors',
                 'population': 'retained tail only', 'source': 'immutable archive'}
        text = recording.measured_fact(ratio)
        self.assertIn('19/71 errors (26.76%)', text)
        self.assertIn('retained tail only', text)
        self.assertIn('No causal or significance inference', text)
        with self.assertRaises(ValueError): recording.measured_fact({**ratio, 'denominator': 0})

    def test_nonincrease_claim_checks_every_column(self):
        value = {'kind': 'comparison', 'baseline': {'p50': 100, 'p95': 200},
                 'observed': {'p50': 104, 'p95': 190}, 'nonincrease': True,
                 'unit': 'ms', 'population': 'one run', 'source': 'immutable archive'}
        with self.assertRaisesRegex(ValueError, 'contradicted'): recording.measured_fact(value)
        self.assertIn('p50: 100 → 104', recording.measured_fact({**value, 'nonincrease': False}))


if __name__ == '__main__': unittest.main()
