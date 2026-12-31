"""Generic host-boundary and compact delta regressions; no live provider writes."""
import copy
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_handoffs as handoffs
from test_lean_workflow import runtime, workflow, ROOT
import github
import host_capture
from test_lean_workflow import account_findings
import test_runtime as support
from test_runtime import after_begin, typed_fixture  # noqa: F401 -- shared with the modules that borrow these fixtures


class TicketTests(unittest.TestCase):
    """A run reads its ticket from GitHub, and looks at it once more before the merge."""
    setUp = handoffs.HandoffTests.setUp
    run_git = handoffs.HandoffTests.run_git
    prepare = handoffs.HandoffTests.prepare
    result = handoffs.HandoffTests.result
    resolve = handoffs.HandoffTests.resolve
    reviewed = handoffs.HandoffTests.reviewed
    read_ticket = support.RuntimeTests.read_ticket
    refresh = support.RuntimeTests.refresh

    def bound(self):
        return runtime.read_json(self.state)['ticket_source']

    def edit(self, text, accept=False):
        self.board.change(body=self.board.issue()['body'] + text)
        if accept: self.board.accept()

    def said(self, *texts, session='fixture-session', offset=1, **row):
        """The session's transcript, with these as the owner's messages."""
        stamp = datetime.fromtimestamp(self.clock.stamp()['wall'] + offset, timezone.utc).isoformat()
        self.clock.seconds += 2
        path = self.root / 'said.jsonl'
        path.write_text(''.join(json.dumps({'type': 'user', 'sessionId': session, 'uuid': 'message-%d' % i, 'timestamp': stamp,
                                            'message': {'role': 'user', 'content': text}, **row}) + '\n'
                                for i, text in enumerate(texts)), encoding='utf-8')
        return path

    def test_ticket_file_is_title_and_requirements(self):
        body = '## Requirements\r\n\r\nA cart → שלום  \r\n\r\n## Notes\r\n<!-- keep -->\r\n<!-- notion-dev:create abc -->'
        self.board.change(title='[TEST-1] The "cart"', body=body)
        self.board.accept()
        found = self.read_ticket()
        self.assertEqual(Path(found['source']).read_bytes().decode('utf-8'),
                         '# The "cart"\n\n## Requirements\n\nA cart → שלום  \n\n## Notes\n<!-- keep -->\n')
        self.assertEqual((found['key'], found['source_sha256']), ('TEST-1', runtime.digest(found['source'])))
        self.assertEqual((self.bound()['number'], self.bound()['session']), (self.board.number, 'fixture-session'))

    def test_a_ticked_box_keeps_the_source_and_its_inventory(self):
        self.board.change(body='## Acceptance criteria\n\n- [ ] It adds')
        self.board.accept()
        before = self.read_ticket()
        self.board.change(body='## Acceptance criteria\r\n\r\n- [x] It adds\r\n\r\n## On hold\r\n\r\nWaiting', labels=['on hold'])
        self.assertEqual(self.read_ticket()['source_sha256'], before['source_sha256'])
        self.assertIn('- [ ] It adds', Path(before['source']).read_text(encoding='utf-8'))
        Path(before['source']).write_text('damaged', encoding='utf-8')
        self.read_ticket()
        self.assertNotIn('Waiting', Path(before['source']).read_text(encoding='utf-8'))
        self.assertIn('It adds', Path(before['source']).read_text(encoding='utf-8'))

    def test_changed_text_is_bound_only_after_the_owners_yes_to_it(self):
        before = self.bound()
        self.edit('\n- Works offline')
        asked = self.read_ticket()
        self.assertFalse(asked['passed'])
        self.assertEqual(asked['accepted'], 'changed')
        self.assertIn('\n+- Works offline', asked['changes'])
        self.assertNotIn('text', asked)
        self.assertEqual(self.bound(), before)
        self.assertEqual(runtime.digest(before['source']), before['source_sha256'])
        phrase = asked['approval_phrase']
        self.assertEqual(self.read_ticket()['approval_phrase'], phrase)
        # The flag alone is no yes, and neither is anything but the owner's own message in this session.
        for transcript in (None, self.said('go on'), self.said(phrase + ' please'), self.said(phrase, session='other'),
                           self.said(phrase, isSidechain=True), self.said(phrase, isMeta=True),
                           self.said(phrase, type='assistant'), self.said(phrase, toolUseResult={}),
                           self.said(phrase, offset=-1000)):
            with self.assertRaises(ValueError): self.read_ticket(transcript=transcript, confirmed=True)
            self.assertEqual(self.bound(), before)
        yes = self.said(phrase)
        self.edit('\n- And in Greek')      # not what the owner saw
        again = self.read_ticket(transcript=yes, confirmed=True)
        self.assertFalse(again['passed'])
        self.assertNotEqual(again['approval_phrase'], phrase)
        self.assertEqual(self.bound(), before)
        found = self.read_ticket(transcript=self.said(again['approval_phrase']), confirmed=True)
        self.assertIn('And in Greek', Path(found['source']).read_text(encoding='utf-8'))
        self.assertEqual(runtime.read_json(self.state)['ticket_agreed']['authority']['session'], 'fixture-session')
        # The yes is for this text in this run: the run's next session need not ask again.
        with self.rt.transaction() as state: state['host_session'] = 'review-host'
        self.assertEqual(self.read_ticket('review-host')['source_sha256'], found['source_sha256'])

    def test_confirmed_without_a_question_only_asks(self):
        self.edit('\n- Works offline')
        self.assertFalse(self.read_ticket(transcript=self.said('yes'), confirmed=True)['passed'])
        self.assertEqual(self.bound()['accepted'], 'yes')

    def test_a_ticket_nobody_accepted_shows_its_whole_text(self):
        with self.board.world.edit() as state: state['issues'][str(self.board.number)]['comments'] = []
        self.board.comment('Accepted, go ahead!', user='lee')
        with self.rt.transaction() as state: del state['ticket_source']
        asked = self.read_ticket()
        self.assertEqual((asked['passed'], asked['accepted']), (False, 'no'))
        self.assertIn('never accepted', asked['reasons'][0])
        self.assertIn(self.board.issue()['body'].strip(), asked['text'])
        self.assertNotIn('ticket_source', runtime.read_json(self.state))

    def test_ticket_refuses_a_foreign_session_a_missing_one_and_an_epic(self):
        with self.assertRaisesRegex(runtime.Invalid, 'foreign host session'): self.read_ticket('other')
        with self.assertRaisesRegex(runtime.Invalid, 'NOTION_DEV_SESSION_ID'): self.read_ticket('')
        self.board.change(labels=['epic'])
        self.assertIn('is an epic', self.read_ticket()['reasons'][0])

    def test_unavailable_github_leaves_the_state_as_it_is(self):
        key = self.reviewed(); self.resolve(key)
        self.assertTrue(self.refresh(key)['passed'])
        before, source = self.state.read_bytes(), Path(self.bound()['source']).read_bytes()
        for read in (self.read_ticket, lambda: self.refresh(key)):
            self.board.world.fail_next = 3
            with self.assertRaisesRegex(github.Unavailable, 'could not reach GitHub'): read()
            self.assertEqual(self.state.read_bytes(), before)
        self.assertEqual(Path(self.bound()['source']).read_bytes(), source)

    def test_refresh_is_one_read_and_needs_the_final_accepted_review(self):
        key = self.prepare()
        with self.assertRaisesRegex(runtime.Invalid, 'accepted independent review'): self.refresh(key)
        self.rt.publish(key, self.result()); self.rt.consume(key); self.rt.accept(key); self.resolve(key)
        self.board.world.calls = []
        self.assertTrue(self.refresh(key)['passed'])
        self.assertEqual(len(self.board.world.calls), 1)
        self.assertTrue(self.rt.merge_gate(key, self.repo)['passed'])
        later = self.reviewed(); self.resolve(later)
        self.assertIn('final review (refresh)', ' '.join(self.rt.merge_gate(later, self.repo)['reasons']))
        with self.assertRaisesRegex(runtime.Invalid, 'final independent review'): self.refresh(key)
        self.assertTrue(self.refresh(later)['passed'])
        self.assertTrue(self.rt.merge_gate(later, self.repo)['passed'])

    def test_refresh_reads_every_comment_before_it_misses_an_acceptance(self):
        key = self.reviewed()
        with self.board.world.edit() as state: state['issues'][str(self.board.number)]['comments'] = []
        self.board.world.page_size = 2
        for _ in range(4): self.board.comment('Busy.', user='lee')
        self.board.accept()
        self.board.world.calls = []
        self.assertTrue(self.refresh(key)['passed'])
        self.assertEqual(len(self.board.world.calls), 3)

    def test_what_stops_the_merge_while_the_text_stays(self):
        key = self.reviewed(); self.resolve(key)
        issue = self.board.issue()
        same = {name: issue[name] for name in ('body', 'state', 'reason', 'comments', 'labels')}
        cases = (({'comments': []}, 'no longer accepted'), ({'state': 'closed', 'reason': 'not_planned'}, 'is closed (dropped)'),
                 ({'state': 'closed', 'reason': 'completed'}, 'is closed (merged)'),
                 ({'labels': ['in progress', 'on hold']}, 'is on hold'),
                 ({'labels': ['on hold'], 'body': issue['body'] + '\n\n## On hold\n\nLegal\nlooks at it'}, 'is on hold: Legal looks at it'),
                 ({'title': '[TEST-1]  '}, 'changed since'))
        for change, reason in cases:
            with self.subTest(change=change):
                self.board.change(**{**same, 'title': issue['title'], **change})
                found = self.refresh(key)
                self.assertFalse(found['passed'])
                self.assertIn(reason, found['reasons'][0])
                self.assertIn(found['reasons'][0], self.rt.merge_gate(key, self.repo)['reasons'])
        self.board.change(**same, title=issue['title'])
        self.assertTrue(self.refresh(key)['passed'])
        self.assertTrue(self.rt.merge_gate(key, self.repo)['passed'])
        with self.board.world.edit() as state: del state['issues'][str(self.board.number)]
        self.assertFalse(self.refresh(key)['passed'])
        self.assertFalse(self.rt.merge_gate(key, self.repo)['passed'])

    def test_a_yes_in_the_run_lasts_until_the_acceptance_changes(self):
        self.edit('\n- Works offline')
        asked = self.read_ticket()
        self.source = Path(self.read_ticket(transcript=self.said(asked['approval_phrase']), confirmed=True)['source'])
        self.inventory['source_sha256'] = runtime.digest(self.source)
        self.rt.requirements(self.source, self.inventory)
        key = self.reviewed()
        self.assertTrue(self.refresh(key)['passed'])
        with self.board.world.edit() as state: state['issues'][str(self.board.number)]['comments'] = []
        self.assertIn('no longer accepted', self.refresh(key)['reasons'][0])


class BoundaryTests(unittest.TestCase):
    setUp = handoffs.HandoffTests.setUp
    config = handoffs.HandoffTests.config
    fetch = handoffs.HandoffTests.fetch
    reviewed = handoffs.HandoffTests.reviewed
    result = handoffs.HandoffTests.result
    run_git = handoffs.HandoffTests.run_git
    facts = handoffs.HandoffTests.facts
    prepare = handoffs.HandoffTests.prepare
    resolve = handoffs.HandoffTests.resolve
    log = handoffs.HandoffTests.log
    fresh = handoffs.HandoffTests.fresh
    refresh = handoffs.HandoffTests.refresh
    read_ticket = support.RuntimeTests.read_ticket
    plan = handoffs.HandoffTests.plan

    def test_capture_rejects_foreign_failed_missing_and_wrong_tool(self):
        response = runtime.read_json(self.fetch())
        for changes in ({'session': 'foreign'}, {'error': True}, {'name': 'mcp__notion__notion-query-data-sources'}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                host_capture.notion_fetch(self.log(response, **changes), 'fixture-session', 'actual-1')
        with self.assertRaisesRegex(ValueError, 'completed tool exchange'):
            host_capture.notion_fetch(self.log(response), 'fixture-session', 'invented-call')
        with self.assertRaises(ValueError):
            host_capture.notion_fetch(self.log(response, offset=1), 'fixture-session', 'actual-1', before=self.clock.stamp()['wall'])

    def test_automatic_capture_selects_exact_page_without_model_visible_call_id(self):
        fetched = runtime.read_json(self.fetch())
        old = self.log(fetched, 'old'); latest = self.log(fetched, 'latest')
        other = self.log(fetched, 'other', args={'id': 'b' * 32})
        old.write_bytes(old.read_bytes() + latest.read_bytes() + other.read_bytes())
        self.assertEqual(host_capture.notion_fetch(old, 'fixture-session', page='a' * 32)[1]['call_id'], 'latest')
        with self.assertRaisesRegex(ValueError, 'UUID'): host_capture.latest_call(old, 'fixture-session', 'mcp__notion__notion-fetch', page='a')

    def test_automatic_capture_does_not_fall_back_from_incomplete_or_failed_latest(self):
        fetched = runtime.read_json(self.fetch()); old = self.log(fetched, 'old'); complete = old.read_bytes()
        failed = self.log(fetched, 'latest', error=True).read_bytes()
        for tail in (failed.splitlines(keepends=True)[0], failed, failed.splitlines()[0]):
            old.write_bytes(complete + tail)
            with self.assertRaises(ValueError): host_capture.notion_fetch(old, 'fixture-session', page='a' * 32)

    def test_host_request_mirror_rows_are_not_exchange_records(self):
        # Claude Code 2.1.306+ also writes each API request's blocks as `api-request-blob`
        # rows: no timestamp or uuid, and the result's copy lands before its user row.
        path = self.log(runtime.read_json(self.fetch())); call, result = (json.loads(r) for r in path.read_bytes().splitlines())
        mirror = lambda row: {'type': 'api-request-blob', 'sessionId': row['sessionId'], 'hash': '0' * 64,
                              'message': copy.deepcopy(row['message'])}
        stale = mirror(result); stale['message']['content'][0]['content'] = 'request copy, not the record'
        write = lambda rows: path.write_bytes(b''.join((json.dumps(r) + '\n').encode() for r in rows))
        write([call, mirror(call), stale, result])
        self.assertEqual(host_capture.exchange(path, 'fixture-session', 'actual-1')['result']['line'], 4)
        write([mirror(call), mirror(result)])
        with self.assertRaisesRegex(ValueError, 'completed tool exchange'): host_capture.exchange(path, 'fixture-session', 'actual-1')
        result['type'] = 'assistant'
        write([call, result])
        with self.assertRaisesRegex(ValueError, 'record role'): host_capture.exchange(path, 'fixture-session', 'actual-1')

    def test_conflicting_or_partial_result_never_becomes_a_receipt(self):
        path = self.log(runtime.read_json(self.fetch()))
        rows = path.read_bytes().splitlines(keepends=True)
        path.write_bytes(rows[0] + rows[1][:-1])
        with self.assertRaises(ValueError): host_capture.exchange(path, 'fixture-session', 'actual-1')
        conflict = json.loads(rows[1]); conflict['message']['content'][0]['content'] = 'different'
        path.write_bytes(b''.join(rows) + (json.dumps(conflict) + '\n').encode())
        with self.assertRaisesRegex(ValueError, 'conflicting'): host_capture.exchange(path, 'fixture-session', 'actual-1')

    def delta(self):
        key = self.reviewed(); self.resolve(key)
        prepared = self.rt.prepare('completeness', {}, self.repo, previous=key)
        worker = runtime.read_json(self.state)['workers'][prepared['worker']]
        packet = runtime.read_json(prepared['packet'])
        compact = {'report': 'Checked changed claims and indirect effects; no duplicate narrative.',
                   'requirements_complete': True,
                   'delta_review': {**packet['result_contract']['required']['delta_review'], 'disposition': 'sufficient'},
                   'delta_result': {'baseline_sha256': packet['delta_publication']['baseline_sha256'],
                       'changed_requirements': [], 'reused_requirement_ids': [v['id'] for v in self.inventory['items']],
                       'updated_sections': {}, 'reused_sections': ['code_review', 'blocking_findings', 'claims', 'caveats', 'triage', 'recording']}}
        self.rt.attach(worker['id'], 'delta-host')
        return key, worker, compact

    def test_compact_delta_expands_complete_verdicts_and_citations(self):
        key, worker, value = self.delta()
        self.rt.publish(worker['id'], value)
        self.rt.publish(worker['id'], value)  # Immutable retry is idempotent.
        result = self.rt.consume(worker['id'])['result']; self.rt.accept(worker['id'])
        state = runtime.read_json(self.state)
        self.assertEqual(result['requirements'], state['workers'][key]['result']['requirements'])
        self.assertEqual(state['workers'][worker['id']]['citation_resolutions'], state['workers'][key]['citation_resolutions'])
        self.assertEqual(result['recording'], state['workers'][key]['result']['recording'])

    def test_compact_delta_missing_duplicate_and_foreign_ids_fail(self):
        _, worker, value = self.delta()
        for ids in ([], ['foreign'], value['delta_result']['reused_requirement_ids'] * 2):
            bad = copy.deepcopy(value); bad['delta_result']['reused_requirement_ids'] = ids
            with self.assertRaisesRegex(runtime.Invalid, 'partition'): self.rt.publish(worker['id'], bad)
        bad = copy.deepcopy(value); bad['delta_result']['reused_sections'].remove('claims')
        with self.assertRaisesRegex(runtime.Invalid, 'partition'): self.rt.publish(worker['id'], bad)
        bad = copy.deepcopy(value); bad['delta_result']['baseline_sha256'] = 'wrong'
        with self.assertRaisesRegex(runtime.Invalid, 'baseline'): self.rt.publish(worker['id'], bad)

    def test_compact_delta_stale_dependency_cannot_inherit(self):
        _, worker, value = self.delta()
        self.code.write_text('changed behavior', encoding='utf-8')
        # Fixture evidence is the source, so invalidate that too, without altering
        # the snapshot; this covers a dependency/source changing after preparation.
        self.source.write_text('changed source', encoding='utf-8')
        with self.assertRaisesRegex(runtime.Invalid, 'stale/unknown'): self.rt.publish(worker['id'], value)

    def test_compact_delta_updated_findings_are_not_cleared_by_old_clean_sections(self):
        _, worker, value = self.delta()
        value['delta_result']['reused_sections'].remove('claims')
        value['delta_result']['updated_sections']['claims'] = {'status': 'checked', 'evidence': 'new claim',
            'findings': [{'finding': 'unsupported prerequisite', 'disposition': 'blocked', 'rationale': 'source contradicts claim', 'blocking': True,
                          'obligation': 'mandatory', 'resolved': False}]}
        self.rt.publish(worker['id'], value)
        result = self.rt.consume(worker['id'])['result']
        self.assertFalse(runtime.audits_pass(result))
        self.assertTrue(result['claims']['findings'][0]['blocking'])

    def test_compact_delta_replaces_one_judgment_and_preserves_obligations(self):
        value = self.result()
        value['recording']['release_obligations'] = ['Operator verifies service readiness.']
        value['recording']['claim_corrections'] = ['Do not claim network isolation.']
        key = self.prepare(); self.rt.publish(key, value); self.rt.consume(key); account_findings(self.rt, key); self.rt.accept(key); self.resolve(key)
        prepared = self.rt.prepare('completeness', {}, self.repo, previous=key)
        packet = runtime.read_json(prepared['packet']); worker = prepared['worker']
        changed = {**value['requirements'][0], 'citation': 'new independently checked evidence'}
        compact = {'report': 'One revised judgment.', 'requirements_complete': True,
            'delta_review': {**packet['result_contract']['required']['delta_review'], 'disposition': 'sufficient'},
            'delta_result': {'baseline_sha256': packet['delta_publication']['baseline_sha256'],
                'changed_requirements': [changed], 'reused_requirement_ids': [v['id'] for v in value['requirements'][1:]],
                'updated_sections': {}, 'reused_sections': ['code_review', 'blocking_findings', 'claims', 'caveats', 'triage', 'recording']}}
        self.rt.attach(worker, 'delta-host'); self.rt.publish(worker, compact)
        result = self.rt.consume(worker)['result']; account_findings(self.rt, worker); self.rt.accept(worker)
        self.assertEqual(result['requirements'][0], changed)
        self.assertEqual(result['recording'], value['recording'])
        resolutions = runtime.read_json(self.state)['workers'][worker]['citation_resolutions']
        self.assertNotIn(changed['id'], [r['id'] for r in resolutions])
        self.assertFalse(self.rt.merge_gate(worker, self.repo)['passed'])

    def test_compact_prior_section_tampering_is_rejected(self):
        _, worker, value = self.delta()
        prior = runtime.read_json(worker['delta_publication']['prior']['path'])
        runtime.atomic_json(prior['sections']['recording']['path'], {'release_obligations': []})
        with self.assertRaisesRegex(runtime.Invalid, 'prior section'): self.rt.publish(worker['id'], value)

    def test_authorized_resume_changes_host_without_resetting_journal(self):
        self.config()
        pending = workflow.preflight(self.repo, 'new-host', True)
        with self.rt.transaction() as state: state['ticket_refresh'] = {'old': True}
        before = runtime.read_json(self.state)
        workflow.resume_pr(self.repo, pending['marker'], 'TEST-1', self.state, self.root / 'removed', 'ticket/TEST-1', True)
        after = runtime.read_json(self.state)
        self.assertEqual(after['host_session'], 'new-host')
        self.assertEqual(after['workers'], before['workers'])
        self.assertEqual(after['record_journal'], before['record_journal'])
        self.assertNotIn('ticket_refresh', after)

    def test_merged_recovery_without_review_keeps_unknown_visible(self):
        self.config(); facts = self.facts()
        with self.assertRaisesRegex(workflow.Invalid, 'final accepted'): workflow.record_plan(self.state, facts)
        pending = workflow.preflight(self.repo, 'fixture-session', True)
        workflow.resume_pr(self.repo, pending['marker'], 'TEST-1', self.state, self.root / 'removed', 'ticket/TEST-1', True)
        workflow.record_plan(self.state, facts)
        self.assertEqual(workflow.record_view(self.state, 'review')['data']['status'], 'unknown')
        self.assertIn('Unknown:', workflow.record_view(self.state, 'release_obligations')['data'][0])

    def test_takeover_makes_the_previous_sessions_ticket_not_ready(self):
        self.assertTrue(self.rt.ready()['passed'])
        with self.rt.transaction() as state: state['host_session'] = 'new-host'
        self.assertIn('ticket source predates this host session', self.rt.ready()['reasons'][0])

    def test_takeover_cannot_record_from_the_previous_sessions_ticket(self):
        self.config(); facts = self.facts()
        pending = workflow.preflight(self.repo, 'new-host', True)
        workflow.resume_pr(self.repo, pending['marker'], 'TEST-1', self.state, self.root / 'removed', 'ticket/TEST-1', True)
        with self.assertRaisesRegex(workflow.Invalid, 'predates this host session'):
            workflow.record_plan(self.state, facts)
        with self.assertRaisesRegex(runtime.Invalid, 'foreign host session'): self.read_ticket()
        self.read_ticket('new-host')
        workflow.record_plan(self.state, facts)

    def test_schema_five_claim_and_takeover_preserve_host_ownership(self):
        handoffs.lean.LeanTests.test_claim_and_stopped_resume_keep_identity_and_do_not_steal_live_runs(self)
        self.assertEqual(runtime.read_json(self.state)['host_session'], 'second-host')

    def test_no_epic_does_not_require_invented_provider_writes(self):
        _, _, plan = self.record()
        self.assertFalse(plan['epic-record']['requires_children'])

    def test_invalid_hook_plan_is_rejected_before_freezing_manifest(self):
        _, _, plan = self.record(); parent = plan['post-merge-hooks']['operation']
        with self.assertRaisesRegex(workflow.Invalid, 'argv strings'):
            self.child(parent, {'local_command': {'argv': 'shell string', 'cwd': str(self.repo)}})
        manifest = workflow.child_payload_path(self.state.parent / 'record', parent + ':manifest')
        self.assertFalse(manifest.exists())

    def record(self):
        key = self.reviewed(); path = self.facts()
        facts = runtime.read_json(path)
        facts['hooks'] = ['explicit-local-fixture']
        runtime.atomic_json(path, facts)
        plan = workflow.record_plan(self.state, path, key)
        return key, path, {p['kind']: p for p in plan['operations']}

    def epic_plan(self, lane, **extra):
        key = self.reviewed(); path = self.facts()
        runtime.atomic_json(path, {**runtime.read_json(path), 'epic': 'epic-page', **extra})
        with self.rt.transaction() as data:
            data['lane'] = lane
        return {p['kind']: p for p in workflow.record_plan(self.state, path, key)['operations']}

    def test_internal_lane_epic_record_needs_no_write_and_keeps_the_brief(self):
        plan = self.epic_plan('internal')
        epic = plan['epic-record']
        self.assertFalse(epic['requires_children'])
        self.assertEqual(plan['epic-brief']['target'], 'epic-page')
        workflow.record_input(self.state, epic['operation'], begin=True)
        workflow.record_outcome(self.state, epic['operation'], 'confirmed', 'no epic-page entry (internal lane)')

    def test_product_lane_epic_record_still_plans_its_writes(self):
        self.assertTrue(self.epic_plan('product')['epic-record']['requires_children'])

    def test_internal_lane_followups_still_plan_their_writes(self):
        self.assertTrue(self.epic_plan('internal', followups=[{'title': 'x'}])['epic-record']['requires_children'])

    def child(self, parent, data):
        manifest = self.root / 'writes.json'
        runtime.atomic_json(manifest, [{'name': 'one', 'target': 'fixture-target', 'data': data}])
        workflow.record_children(self.state, parent, manifest)
        return parent + ':child:one'

    def test_record_plan_selects_canonical_worker_not_consume_wrapper(self):
        key, path, plan = self.record()
        view = workflow.record_view(self.state, 'review')['data']
        canonical = runtime.read_json(self.state)['workers'][key]['result']
        self.assertEqual(view, {k: v for k, v in canonical.items() if k != 'report'})
        self.assertNotIn('worker', view)
        self.assertEqual(workflow.record_view(self.state, 'review', 'recording')['data'], canonical['recording'])
        with self.assertRaisesRegex(workflow.Invalid, 'final accepted'): workflow.record_plan(self.state, path, 'foreign')
        facts = runtime.read_json(path); facts['review'] = {'worker': key, 'result': canonical}; runtime.atomic_json(path, facts)
        with self.assertRaisesRegex(workflow.Invalid, 'do not copy'): workflow.record_plan(self.state, path, key)

    def test_record_next_is_scoped_and_unknown_outcome_never_replays(self):
        _, _, plan = self.record()
        self.assertEqual(workflow.record_next(self.state)['action'], 'plan-children')
        operation = self.child(plan['ticket-status']['operation'], {'host_call': {'name': 'ProviderWrite', 'input': {'status': 'done'}}})
        next_op = workflow.record_next(self.state, begin=True)
        self.assertEqual(next_op['operation'], operation)
        self.assertEqual(next_op['data'], {'host_call': {'name': 'ProviderWrite', 'input': {'status': 'done'}}})
        self.assertEqual(workflow.record_next(self.state, begin=True)['action'], 'reconcile')
        with self.assertRaisesRegex(workflow.Invalid, 'actual host receipt'):
            workflow.record_outcome(self.state, operation, 'confirmed', 'guessed')

    def test_host_receipt_binds_session_arguments_and_write_ahead(self):
        _, _, plan = self.record(); args = {'status': 'done'}
        operation = self.child(plan['ticket-status']['operation'], {'host_call': {'name': 'ProviderWrite', 'input': args}})
        workflow.record_input(self.state, operation, begin=True)
        # workflow uses the real clock; construct a host record just after begin.
        wall = runtime.read_json(self.state)['record_journal'][-1]['wall']
        self.clock.seconds = wall - 1790000000
        before = self.log({'ok': True}, name='ProviderWrite', args=args, offset=-1)
        with self.assertRaisesRegex(workflow.Invalid, 'predates'): workflow.record_receipt(self.state, operation, before, 'fixture-session', 'actual-1')
        # Successful wrong-argument calls now quarantine the operation; that negative
        # path is isolated in test_execution rather than overwritten with a good log.
        after_begin(self)
        correct = self.log({'ok': True}, name='ProviderWrite', args=args, offset=0)
        workflow.record_receipt(self.state, operation, correct, 'fixture-session')
        workflow.record_outcome(self.state, operation, 'confirmed', 'provider-readback')
        self.assertEqual(workflow.record_next(self.state)['action'], 'confirm-children')

    def test_duplicate_writes_after_one_begin_require_reconciliation(self):
        _, _, plan = self.record(); args = {'status': 'done'}
        operation = self.child(plan['ticket-status']['operation'], {'host_call': {'name': 'ProviderWrite', 'input': args}})
        workflow.record_input(self.state, operation, begin=True)
        after_begin(self)
        first = self.log({'ok': None}, 'first', name='ProviderWrite', args=args, offset=0)
        second = self.log({'ok': True}, 'second', name='ProviderWrite', args=args, offset=0)
        first.write_bytes(first.read_bytes() + second.read_bytes())
        for call_id in (None, 'second'):
            with self.assertRaisesRegex(workflow.Invalid, 'multiple matching'):
                workflow.record_receipt(self.state, operation, first, 'fixture-session', call_id)

    def test_unjournaled_effect_is_explicit_reconciliation_not_fake_begin(self):
        _, _, plan = self.record()
        operation = self.child(plan['ticket-status']['operation'], {'host_call': {'name': 'ProviderWrite', 'input': {}}})
        workflow.record_observed(self.state, operation, 'existing provider effect read back')
        self.assertEqual(workflow.record_input(self.state, operation, begin=True)['action'], 'reconcile')
        workflow.record_outcome(self.state, operation, 'confirmed', 'verified readback')
        entries = [e for e in runtime.read_json(self.state)['record_journal'] if e['operation'] == operation]
        self.assertNotIn('attempted', [e['outcome'] for e in entries])

    def test_observation_after_begin_cannot_bypass_host_receipt(self):
        _, _, plan = self.record()
        operation = self.child(plan['ticket-status']['operation'], {'host_call': {'name': 'ProviderWrite', 'input': {}}})
        workflow.record_input(self.state, operation, begin=True)
        with self.assertRaisesRegex(workflow.Invalid, 'before begin'):
            workflow.record_observed(self.state, operation, 'claimed readback')
        with self.assertRaisesRegex(workflow.Invalid, 'actual host receipt'):
            workflow.record_outcome(self.state, operation, 'confirmed', 'claimed readback')
        workflow.record_outcome(self.state, operation, 'unknown-outcome', 'unjournaled effect; forged')
        with self.assertRaisesRegex(workflow.Invalid, 'actual host receipt'):
            workflow.record_outcome(self.state, operation, 'confirmed', 'claimed readback')

    def test_retry_cannot_reuse_previous_attempt_receipt(self):
        _, _, plan = self.record(); args = {'status': 'done'}
        operation = self.child(plan['ticket-status']['operation'], {'host_call': {'name': 'ProviderWrite', 'input': args}})
        workflow.record_input(self.state, operation, begin=True)
        after_begin(self)
        log = self.log({'ok': False}, name='ProviderWrite', args=args, offset=0)
        workflow.record_receipt(self.state, operation, log, 'fixture-session', 'actual-1')
        workflow.record_outcome(self.state, operation, 'failed', 'provider confirms no write')
        workflow.record_input(self.state, operation, begin=True)
        with self.assertRaisesRegex(workflow.Invalid, 'actual host receipt'):
            workflow.record_outcome(self.state, operation, 'confirmed', 'old response')

    def test_reconciled_history_does_not_authorize_later_retry(self):
        _, _, plan = self.record()
        operation = self.child(plan['ticket-status']['operation'], {'host_call': {'name': 'ProviderWrite', 'input': {}}})
        workflow.record_observed(self.state, operation, 'inspect possible effect')
        workflow.record_outcome(self.state, operation, 'failed', 'readback confirms absence')
        workflow.record_input(self.state, operation, begin=True)
        with self.assertRaisesRegex(workflow.Invalid, 'actual host receipt'):
            workflow.record_outcome(self.state, operation, 'confirmed', 'unproven retry')

    def test_local_hook_begins_before_execution_and_runs_only_once(self):
        _, _, plan = self.record()
        out = self.root / 'quoted café output.txt'
        code = 'import pathlib; pathlib.Path(__import__("sys").argv[1]).write_text("executed", encoding="utf-8")'
        operation = self.child(plan['post-merge-hooks']['operation'], {'local_command': {'argv': [sys.executable, '-c', code, str(out)], 'cwd': str(self.repo)}})
        original = subprocess.run
        def observed(*args, **kwargs):
            self.assertEqual(workflow.record_input(self.state, operation)['action'], 'reconcile')
            return original(*args, **kwargs)
        with patch.object(workflow.subprocess, 'run', side_effect=observed):
            self.assertTrue(workflow.record_run(self.state, operation)['passed'])
        self.assertEqual(out.read_text(), 'executed')
        with patch.object(workflow.subprocess, 'run', side_effect=AssertionError('replayed')):
            self.assertEqual(workflow.record_run(self.state, operation)['action'], 'skip')

    def test_local_hook_that_loses_the_begin_race_never_launches(self):
        _, _, plan = self.record()
        operation = self.child(plan['post-merge-hooks']['operation'], {'local_command': {'argv': [sys.executable, '-c', 'pass'], 'cwd': str(self.repo)}})
        original = workflow.record_input
        def racing(state, op, begin=False, field=None):
            if begin:
                original(state, op, begin=True)  # the other dispatcher wins first
            return original(state, op, begin=begin, field=field)
        with patch.object(workflow, 'record_input', side_effect=racing), \
                patch.object(workflow.subprocess, 'run', side_effect=AssertionError('launched twice')):
            with self.assertRaisesRegex(workflow.Invalid, 'another dispatcher'):
                workflow.record_run(self.state, operation)

    def test_failed_hook_with_possible_partial_effect_requires_reconciliation(self):
        _, _, plan = self.record()
        operation = self.child(plan['post-merge-hooks']['operation'], {'local_command': {'argv': [sys.executable, '-c', 'raise SystemExit(2)'], 'cwd': str(self.repo)}})
        self.assertFalse(workflow.record_run(self.state, operation)['passed'])
        self.assertEqual(workflow.record_run(self.state, operation)['action'], 'reconcile')

    def test_session_bridge_quotes_windows_paths_without_shell_execution(self):
        target = self.root / 'env'
        path = "C:\\Users\\O'Brien & cafe\\session.jsonl"
        with patch.dict(os.environ, {'CLAUDE_ENV_FILE': str(target)}), patch.object(sys, 'stdin', io.StringIO(json.dumps({'transcript_path': path}))):
            host_capture.session_env()
        proc = subprocess.run([runtime.bash_exe(), '-c', '. "$1"; printf "%s" "$NOTION_DEV_TRANSCRIPT"', 'fixture', str(target)], capture_output=True, check=True)
        self.assertEqual(proc.stdout.decode('utf-8'), path)

    def test_session_hook_and_ticket_cli_preserve_native_paths_and_utf8(self):
        self.board.change(title='[TEST-1] Quoted "café" → value $(touch never)')
        self.board.accept()
        transcript = self.root / "parent's café log.jsonl"
        target = self.root / 'host env'
        env = {**os.environ, 'CLAUDE_ENV_FILE': str(target), 'PYTHONUTF8': '1', 'PYTHONIOENCODING': 'utf-8'}
        subprocess.run([runtime.bash_exe(), str(ROOT / 'plugins/notion-dev/hooks/session-env.sh')],
            input=json.dumps({'session_id': 'fixture-session', 'cwd': str(self.repo), 'transcript_path': str(transcript)}),
            encoding='utf-8', capture_output=True, check=True, env=env)
        proc = subprocess.run([runtime.bash_exe(), '-c', '. "$1"; printf "%s\\n%s" "$NOTION_DEV_SESSION_ID" "$NOTION_DEV_TRANSCRIPT"',
            'fixture', str(target)], capture_output=True, check=True)
        session, path = proc.stdout.decode('utf-8').split('\n', 1)
        self.assertEqual(session, 'fixture-session'); self.assertEqual(path, str(transcript))
        env.update(NOTION_DEV_TRANSCRIPT=path, NOTION_DEV_SESSION_ID=session, **self.board.world.env())
        self.board.world.calls = []
        command = [sys.executable, str(ROOT / 'plugins/notion-dev/scripts/runtime.py'), '--state', str(self.state),
                   'ticket', '--config', str(self.board.config)]
        proc = subprocess.run(command, encoding='utf-8', capture_output=True, env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual(Path(result['source']).read_bytes(),
                         ('# Quoted "café" → value $(touch never)\n\n' + self.board.issue()['body'].strip('\n') + '\n').encode('utf-8'))
        self.assertNotIn('café', json.dumps(self.board.world.calls, ensure_ascii=False))
        # GitHub away: the exit code of the tickets command, and nothing written.
        before = self.state.read_bytes()
        self.board.world.signed_out = True
        proc = subprocess.run(command, encoding='utf-8', capture_output=True, env=env)
        self.assertEqual((proc.returncode, proc.stdout), (2, ''))
        self.assertIn('gh auth login', proc.stderr)
        self.assertEqual(self.state.read_bytes(), before)
        self.board.world.signed_out = False
        self.board.change(title='[TEST-2] Another')
        proc = subprocess.run(command, encoding='utf-8', capture_output=True, env=env)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn('There is no ticket TEST-1', json.loads(proc.stdout)['reasons'][0])

    def test_version_four_report_does_not_repeat_structured_audits(self):
        key = self.prepare(); result = self.result()
        result['claims']['evidence'] = 'Distinctive full audit evidence ' * 200
        worker = runtime.read_json(self.state)['workers'][key]
        rendered = runtime.render_result(worker, result)
        self.assertEqual(rendered['claims'], result['claims'])
        self.assertNotIn(result['claims']['evidence'], rendered['report'])
        self.assertEqual(runtime.render_result(worker, rendered), rendered)
