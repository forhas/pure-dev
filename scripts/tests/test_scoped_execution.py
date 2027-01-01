"""Sanitized STO-159 failure shapes, not client-specific behavior or provider writes."""
from contextlib import contextmanager
import json
import os
import re
from pathlib import Path
import shlex
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_boundaries as boundaries
from test_lean_workflow import runtime, workflow, account_findings
import github
import knowledge
import recording
import ticket_model
import ticket_store


class ScopedExecutionTests(unittest.TestCase):
    setUp = boundaries.BoundaryTests.setUp
    config = boundaries.BoundaryTests.config
    reviewed = boundaries.BoundaryTests.reviewed
    prepare = boundaries.BoundaryTests.prepare
    result = boundaries.BoundaryTests.result
    resolve = boundaries.BoundaryTests.resolve
    run_git = boundaries.BoundaryTests.run_git
    record = boundaries.BoundaryTests.record
    facts = boundaries.BoundaryTests.facts
    log = boundaries.BoundaryTests.log

    def test_publication_kit_is_nonpassing_and_command_is_exact_on_native_paths(self):
        key = self.prepare()
        packet = runtime.read_json(runtime.read_json(self.state)['workers'][key]['packet'])
        kit = packet['publication']
        self.assertEqual(shlex.split(kit['command']), kit['argv'])
        self.assertEqual(kit['argv'][0], sys.executable)
        self.assertIn('do not try another writing tool', kit['host_return'])
        with self.assertRaises(runtime.Invalid): self.rt.publish(key, runtime.read_json(kit['submission']))
        # Supported host-return: parent stores the unchanged final JSON, never rewrites
        # the review or dispatches a replacement worker to fix the transport.
        returned = json.dumps(self.result(), ensure_ascii=False)
        runtime.atomic_json(kit['submission'], json.loads(returned))
        proc = subprocess.run(kit['argv'], capture_output=True, encoding='utf-8')
        self.assertEqual(proc.returncode, 0, proc.stderr)
        locator = json.loads(proc.stdout)['artifact']
        self.assertEqual(Path(locator['path']).parent, Path(kit['result_directory']))
        self.assertEqual(runtime.digest(locator['path']), locator['sha256'])
        consumed = self.rt.consume(key, summary=True)
        self.assertNotIn('result', consumed)
        self.assertEqual(consumed['verdict_counts']['met'], len(self.inventory['items']))
        self.assertEqual(self.rt.result_view(key, 'requirements')['data'], self.result()['requirements'])
        self.assertEqual(len(runtime.read_json(self.state)['workers']), 1)

    def test_published_artifact_tampering_does_not_change_canonical_result(self):
        key = self.prepare(); published = self.rt.publish(key, self.result())
        runtime.atomic_json(published['artifact']['path'], {'report': 'fabricated'})
        with self.assertRaisesRegex(runtime.Invalid, 'artifact changed'): self.rt.result_view(key)
        self.assertEqual(runtime.read_json(self.state)['workers'][key]['result']['requirements'], self.result()['requirements'])

    def test_claim_only_delta_supplies_exact_hunks_and_preserves_all_reuse_candidates(self):
        body = self.root / 'pr body café.md'; body.write_text('Four cases.\nOld test count.\n', encoding='utf-8')
        baseline = self.reviewed(inputs={'ticket': self.source, 'claim_text': body}); self.resolve(baseline)
        body.write_text('Four cases.\nCurrent verification receipt.\n', encoding='utf-8')
        prepared = self.rt.prepare('completeness', {'claim_text': body}, self.repo, previous=baseline)
        packet = runtime.read_json(prepared['packet']); index = runtime.read_json(packet['delta']['path'])
        inputs = runtime.read_json(runtime.Runtime.ref_path(index, index['inputs']))
        self.assertEqual(len(inputs['changes']), 1)
        self.assertEqual(inputs['changes'][0]['name'], 'claim_text')
        self.assertIn('-Old test count.', inputs['changes'][0]['diff'])
        self.assertIn('+Current verification receipt.', inputs['changes'][0]['diff'])
        self.assertEqual(index['evidence']['reuse_applicable'], len(self.inventory['items']))
        self.assertEqual(Path(runtime.Runtime.ref_path(index, index['patch'])).stat().st_size, 0)
        self.assertNotIn('workers', packet)
        self.assertIn('delta_result', runtime.read_json(packet['publication']['submission']))

    def test_changed_input_includes_add_remove_and_does_not_read_live_old_path(self):
        old = self.root / 'old.txt'; old.write_text('frozen old\n', encoding='utf-8')
        key = self.reviewed(inputs={'ticket': self.source, 'removed': old}); self.resolve(key)
        old.write_text('changed after snapshot\n', encoding='utf-8')
        added = self.root / 'added.txt'; added.write_text('new\n', encoding='utf-8')
        prepared = self.rt.prepare('completeness', {'added': added}, self.repo, previous=key, remove_inputs=['removed'])
        packet = runtime.read_json(prepared['packet']); index = runtime.read_json(packet['delta']['path'])
        changes = runtime.read_json(runtime.Runtime.ref_path(index, index['inputs']))['changes']
        self.assertEqual({c['name'] for c in changes}, {'added', 'removed'})
        removed = next(c for c in changes if c['name'] == 'removed')
        self.assertIn('-frozen old', removed['diff'])
        self.assertNotIn('changed after snapshot', removed['diff'])

    def test_input_diff_keeps_records_distinct_without_trailing_newline(self):
        body = self.root / 'body.md'; body.write_text('old', encoding='utf-8')
        key = self.reviewed(inputs={'ticket': self.source, 'claim_text': body}); self.resolve(key)
        body.write_text('new', encoding='utf-8')
        prepared = self.rt.prepare('completeness', {'claim_text': body}, self.repo, previous=key)
        index = runtime.read_json(runtime.read_json(prepared['packet'])['delta']['path'])
        diff = runtime.read_json(runtime.Runtime.ref_path(index, index['inputs']))['changes'][0]['diff']
        self.assertIn('\n-old\n\\ No newline at end of file\n+new\n', diff)

    def test_stable_pr_renderer_preserves_disclosures_and_refuses_overwriting_human_body(self):
        facts = {'requirement': 'Exact requirement', 'behavior': ['Four outcomes.'], 'validation': ['See passing receipt.'],
                 'risks': ['Operator judgment required.'], 'mandatory': ['- [ ] Obtain release sign-off.']}
        source = self.root / 'facts café.json'; runtime.atomic_json(source, facts)
        target = self.root / 'PR body.md'
        first = workflow.render_pr_body(source, target)
        self.assertEqual(first, workflow.render_pr_body(source, target))
        self.assertIn('- [ ] Obtain release sign-off.', target.read_text(encoding='utf-8'))
        self.assertNotIn(b'\r', target.read_bytes())
        with self.assertRaises(ValueError): recording.pr_body({**facts, 'review_history': 'Round 1 passed'})
        target.write_text('human content', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'different content'): workflow.render_pr_body(source, target)
        self.assertEqual(target.read_text(), 'human content')

    def test_pr_body_under_state_lands_beside_the_runtime_for_the_review_phase(self):
        facts = {'requirement': 'Exact requirement', 'behavior': ['Four outcomes.'], 'validation': ['See receipt.'],
                 'risks': ['None known.'], 'mandatory': []}
        source = self.root / 'facts.json'; runtime.atomic_json(source, facts)
        state = self.root / 'run café/state.json'
        result = workflow.render_pr_body(source, state=state)
        self.assertEqual(Path(result['body']), workflow.pr_body_path(state))
        self.assertEqual(workflow.pr_body_path(state), state.resolve().parent / 'pr-body.md')
        runtime.atomic_json(source, {**facts, 'risks': ['Corrected.']})
        again = workflow.render_pr_body(source, state=state)       # a script-owned file: a correction replaces it
        self.assertIn('Corrected.', workflow.pr_body_path(state).read_text(encoding='utf-8'))
        self.assertNotEqual(result['sha256'], again['sha256'])
        for both in ({'output': self.root / 'x.md', 'state': state}, {}):
            with self.assertRaisesRegex(ValueError, 'exactly one'): workflow.render_pr_body(source, **both)

    def test_flat_host_recipes_freeze_the_same_protocol_and_reject_mixed_shapes(self):
        _, _, plan = self.record(); parent = plan['epic-record']['operation']
        source = self.root / 'recipes.json'
        recipe = {'name': 'authorized-followup', 'target': 'fixture-target',
                  'tool': 'ProviderWrite',
                  'input': {'pages': [{'properties': {'Title': 'Approved café "follow-up"'}, 'content': 'Authorized facts.'}]}}
        runtime.atomic_json(source, [recipe])
        result = workflow.record_children(self.state, parent, source)
        op = result['children'][0]['operation']
        self.assertEqual(workflow.record_input(self.state, op)['data'],
                         {'host_call': {'name': recipe['tool'], 'input': recipe['input']}})
        runtime.atomic_json(source, [{'name': recipe['name'], 'target': recipe['target'],
                                    'data': {'host_call': {'name': recipe['tool'], 'input': recipe['input']}}}])
        workflow.record_children(self.state, parent, source)  # normalized retry is identical
        runtime.atomic_json(source, [{**recipe, 'data': {}}])
        with self.assertRaisesRegex(ValueError, 'mixed payload'): workflow.record_children(self.state, parent, source)


TICKET = """## Requirements

- Shoppers see שלום at the till

## Acceptance criteria

- [ ] The cart adds up
- [x] It works offline
- [ ] Totals are <b>bold</b>
- [ ] It is fast

## Notes

- [ ] The cart adds up"""


class TicketWriteTests(unittest.TestCase):
    """A run changes its ticket on GitHub through its journal."""
    setUp = boundaries.BoundaryTests.setUp
    prepare = boundaries.BoundaryTests.prepare
    resolve = boundaries.BoundaryTests.resolve
    run_git = boundaries.BoundaryTests.run_git
    facts = boundaries.BoundaryTests.facts
    read_ticket = boundaries.BoundaryTests.read_ticket
    fixture_result = boundaries.BoundaryTests.result

    PR = 'https://github.com/dana/shop/pull/7'
    VERDICTS = {'R1': 'met', 'AC1': 'met', 'AC2': 'not-met', 'AC3': 'unverified', 'AC4': 'met'}

    def result(self):
        value = self.fixture_result()
        for row in value['requirements']:
            row.update(verdict=self.VERDICTS[row['id']], citation='cart.py:12 shows it')
        return value

    def record(self, more=(), **changes):
        """The plan of a merged run whose review said VERDICTS."""
        self.board.change(body=TICKET); self.board.accept()
        bound = self.read_ticket()
        items = [('R1', 'requirement', 'Shoppers see שלום at the till'), ('AC1', 'acceptance', 'The cart adds up'),
                 ('AC2', 'acceptance', '- [x] It works offline'), ('AC3', 'acceptance', 'Totals are <b>bold</b>'),
                 ('AC4', 'acceptance', 'is fast')]      # a part of the line: no box of its own
        self.inventory = {'source_sha256': bound['source_sha256'], 'reviewed_whole_ticket': True, 'items': [
            {'id': i, 'kind': kind, 'text': text, 'readiness': 'ready'} for i, kind, text in items]}
        self.rt.requirements(bound['source'], self.inventory)
        key, value = self.prepare(), self.result()
        value.update(changes)
        value['recording'] = {'release_obligations': ['Legal signs the new text.'],
                              'claim_corrections': ['There are four totals, not three.'],
                              'technical_delta': [{'fact': 'The cart owns the totals.', 'evidence': 'cart.py:3'}]}
        self.rt.publish(key, value); self.rt.consume(key); account_findings(self.rt, key); self.rt.accept(key)
        facts = self.planned = self.facts(); self.reviewer = key; runtime.atomic_json(facts, {**runtime.read_json(facts), 'pr_url': self.PR, **dict(more)})
        self.ops = {p['kind']: p['operation'] for p in workflow.record_plan(self.state, facts, key)['operations']}
        return self.ops

    def journal(self, operation):
        return [e['outcome'] for e in runtime.read_json(self.state)['record_journal'] if e['operation'] == operation]

    def run_next(self):
        planned = workflow.record_next(self.state, begin=True)
        self.assertEqual((planned['executor'], planned['action']), ('record-run', 'execute'))
        with self.board.online(): return workflow.record_run(self.state, planned['operation'])

    def child(self, parent, op, args, name='one'):
        source = self.root / 'ticket-writes.json'
        runtime.atomic_json(source, [{'name': name, 'target': 'SHOP', 'data': {'ticket_call': {'op': op, 'args': args}}}])
        workflow.record_children(self.state, parent, source)
        return parent + ':child:' + name

    def comments(self, kind):
        return [c['body'] for c in self.board.issue()['comments'] if ticket_model.marked(c['body'])[0] == kind]

    @contextmanager
    def lost_after(self, path):
        """The connection goes away right after GitHub took the first write to `path`, and stays away."""
        once, down = github.GitHub._once, []
        def call(client, method, endpoint, body, left):
            if down: raise github.Broken('could not reach GitHub (network)')
            answer = once(client, method, endpoint, body, left)
            if method == 'POST' and endpoint.endswith(path):
                down.append(True)
                raise github.Broken('could not reach GitHub (network)')
            return answer
        with self.board.online(), patch.object(github.GitHub, '_once', call): yield

    def test_status_and_resolution(self):
        ops = self.record()
        self.assertEqual(workflow.record_next(self.state)['builder'], 'record-build')
        workflow.record_build(self.state, ops['ticket-status'])
        self.assertIn('is merged, not delivered', self.run_next()['receipt'])
        self.assertEqual((self.board.issue()['state'], self.board.issue()['reason']), ('closed', 'completed'))
        closing = workflow.record_next(self.state)
        self.assertEqual(closing['action'], 'confirm-children')
        workflow.record_outcome(self.state, closing['operation'], 'confirmed', closing['provider_id'])
        built = workflow.record_build(self.state, ops['ticket-resolution'])
        self.assertEqual(built['criteria_without_a_box'], ['is fast'])
        self.assertEqual(workflow.record_build(self.state, ops['ticket-resolution']), built)
        self.run_next(); self.run_next()
        self.assertEqual(workflow.record_next(self.state)['action'], 'confirm-children')
        self.assertEqual(self.board.issue()['body'], TICKET.replace('[ ] The cart', '[x] The cart', 1).replace('[x] It works', '[ ] It works'))
        [comment] = self.comments('resolution')
        text = comment.split('\n', 1)[1]
        for part in (self.PR, 'Met: Shoppers see שלום at the till', 'Not met: It works offline', 'Not verified: Totals are <b>bold</b>',
                     'Evidence: cart.py:12 shows it', 'The cart owns the totals.', 'four totals, not three', 'Legal signs the new text.'):
            self.assertIn(part, text)
        for hidden in ('a' * 40, 'AC1', 'R1', 'callout', 'ticket-resolution', 'invocation-1'): self.assertNotIn(hidden, text)

    def test_resolution_comment_shows_open_points_and_fits(self):
        finding = {'finding': 'Slow on old phones', 'disposition': 'file', 'rationale': 'measured <!-- once'}
        review = {**self.fixture_result(), 'recording': {'technical_delta': [], 'claim_corrections': [], 'release_obligations': []},
                  'claims': {'status': 'unverified', 'evidence': 'No device at hand.', 'findings': [finding]},
                  'blocking_findings': ['The till is untested']}
        facts = {'base': 'main', 'pr_url': self.PR, 'strategy': 'squash', 'merged_at': '2026-12-31', 'release_obligations': []}
        text = recording.resolution_comment(facts, self.inventory, review)
        for part in ('**Claims**\n\n- Not verified. No device at hand.\n- Slow on old phones: a ticket of its own. measured &lt;!-- once',
                     '**Open points**\n\n- The till is untested'): self.assertIn(part, text)
        self.assertNotIn('Caveats', text)
        review['requirements'][0]['citation'] = 'long ' * 20000
        long = recording.resolution_comment(facts, self.inventory, {**review, 'blocking_findings': ['x' * 900] * 90})
        self.assertLess(len(long), ticket_store.TEXT_LIMIT - 300)
        self.assertIn('too long for a comment', long)

    def test_a_merge_without_a_surviving_review_says_so_and_ticks_nothing(self):
        with self.rt.transaction() as state: state['record_recovery'] = True
        ops = {p['kind']: p['operation'] for p in workflow.record_plan(self.state, self.facts())['operations']}
        writes = runtime.read_json(workflow.record_build(self.state, ops['ticket-resolution'])['writes'])
        self.assertEqual([w['data']['ticket_call']['op'] for w in writes], ['comment'])
        text = writes[0]['data']['ticket_call']['args']['text']
        self.assertIn('No independent review', text)
        self.assertIn('**Before the release**', text)

    def test_reply_lost(self):
        ops = self.record(); workflow.record_build(self.state, ops['ticket-resolution'])
        workflow.record_build(self.state, ops['ticket-status']); self.run_next()
        workflow.record_outcome(self.state, ops['ticket-status'], 'confirmed', 'children')
        operation = workflow.record_next(self.state)['operation']
        with self.lost_after('/comments'), self.assertRaisesRegex(github.Unavailable, 'run it again'):
            workflow.record_run(self.state, operation)
        self.assertEqual(self.journal(operation), ['planned', 'attempted', 'unknown-outcome'])
        self.assertEqual(workflow.record_next(self.state)['operation'], operation)
        self.assertIn('No change', self.run_next()['receipt'])
        self.assertEqual(len(self.comments('resolution')), 1)
        self.assertEqual(ticket_model.marked(self.comments('resolution')[0]), ('resolution', operation))
        self.assertEqual(self.journal(operation)[-1], 'confirmed')
        with self.board.online(): self.assertEqual(workflow.record_run(self.state, operation)['action'], 'skip')

    def test_a_created_ticket_whose_reply_was_lost_is_not_created_twice(self):
        operation = self.child(self.record()['epic-record'], 'create',
                               {'title': 'Paper receipts', 'type': 'feature', 'body': 'Print it.', 'to_decide': True})
        with self.lost_after('/issues'), self.assertRaises(github.Unavailable): workflow.record_run(self.state, operation)
        with self.board.online(): self.assertIn('TEST-2 is in To decide. https://', workflow.record_run(self.state, operation)['receipt'])
        self.assertEqual(len(self.board.world.load()['issues']), 2)

    def shop(self, rules=({'match': 'security', 'to': 'epic'},)):
        """TEST-1 in the epic TEST-40; the epic's issue number."""
        epic = self.board.world.add_issue('[TEST-40] Checkout', '## Goal\n\nA till.\n\nDone when:\n- [TEST-1] resolved', labels=['epic'])
        with self.board.world.edit() as state: state['issues'][str(epic)]['sub_issues'] = [self.board.number]
        runtime.atomic_json(self.root / 'home/.claude/notion-dev.config.json', {'convergence': {'destinations': list(rules)}})
        return epic

    def file(self, *followups):
        """TEST-1 merged, with these findings filed."""
        with self.board.online():
            return self.record({'epic': 'TEST-40', 'project_root': str(self.root / 'home'), 'followups': list(followups)})['epic-record']

    def epic(self, *followups):
        epic = self.shop()
        return self.file(*followups), epic

    def shut(self, epic):
        with self.board.world.edit() as state: state['issues'][str(epic)]['state'] = 'closed'

    def run_all(self, parent):
        """The receipts of a parent's changes, by their names."""
        children = [c['operation'] for c in workflow.record_build(self.state, parent)['children']]
        got = {}
        for operation in children:
            workflow.record_next(self.state)
            got[operation.rsplit(':', 1)[1]] = self.make(operation).get('receipt', 'refused')
        return got

    NEEDED = {'blocks_goal': {'value': 'yes', 'reason': 'the goal says so'}}

    def test_a_follow_up_names_only_tickets_that_are_there(self):
        with self.assertRaisesRegex(ValueError, 'no ticket TEST-99'): self.epic(boundaries.followup(waits_for=['TEST-1', 'TEST-99']))
        def corrected(**changes):
            runtime.atomic_json(self.planned, {**runtime.read_json(self.planned), 'followups': [boundaries.followup(**changes)]})
            with self.board.online(): return workflow.record_plan(self.state, self.planned, self.reviewer)['operations']
        with self.assertRaisesRegex(ValueError, 'no ticket TEST-98'): corrected(lands_with='TEST-98')
        [parent] = [p['operation'] for p in corrected(waits_for=['TEST-1'], lands_with='TEST-1') if p['kind'] == 'epic-record']
        self.assertIn('https://', self.run_all(parent)['follow-up-1'])

    def test_an_epic_that_takes_no_ticket_is_only_proposed(self):
        epic = self.shop([{'match': name, 'to': 'epic:' + key} for name, key in (('shut', 'TEST-50'), ('gone', 'TEST-51'), ('plain', 'TEST-1'))])
        self.board.world.add_issue('[TEST-50] Safety', labels=['epic'], state='closed')
        with self.board.world.edit() as state:      # room for one more
            for number in range(500, 598):
                state['issues'][str(number)] = {**state['issues']['1'], 'number': number, 'id': 90000 + number, 'title': '[TEST-%d] Old' % number}
                state['issues'][str(epic)]['sub_issues'].append(number)
        filed = [boundaries.followup(title=title, labels=labels, **self.NEEDED) for title, labels in (
            ('Last', []), ('Over', []), ('Shut', ['shut']), ('Gone', ['gone']), ('Plain', ['plain']))]
        self.file(*filed)
        made = runtime.read_json(self.state.parent / 'record/epic-record.json')['data']['followups']
        self.assertEqual([(f['epic'], f['to_decide'], re.findall('Proposed epic: (.+)', f['body'])) for f in made],
                         [('TEST-40', False, [])] + [('', True, [key]) for key in ('TEST-40', 'TEST-50', 'TEST-51', 'TEST-1')])

    def test_a_plan_that_is_made_keeps_what_it_decided(self):
        _, epic = self.epic(boundaries.followup(waits_for=['TEST-1'], **self.NEEDED))
        again = lambda: workflow.record_plan(self.state, self.planned, self.reviewer)
        plan = again()      # also without a connection
        self.shut(epic)
        with self.board.online(): self.assertEqual(again(), plan)

    def test_what_went_away_after_the_plan_costs_no_follow_up(self):
        printer = self.board.world.add_issue('[TEST-60] Printer', TICKET)
        parent, epic = self.epic(boundaries.followup(title='Waits', waits_for=['TEST-1', 'TEST-60'], open_questions=['Which?'], **self.NEEDED))
        with self.board.world.edit() as state: state['issues'][str(printer)]['title'] = 'Printer'
        operation = workflow.record_build(self.state, parent)['children'][0]['operation']
        workflow.record_next(self.state)
        with self.lost_after('/issues'), self.assertRaises(github.Unavailable): workflow.record_run(self.state, operation)
        self.assertIn('TEST-60', self.make(operation)['receipt'])
        issue = self.made('Waits')
        self.assertIn('TEST-60', ticket_model.sections(issue['body'])['Context'])
        self.assertEqual(ticket_model.questions(issue['body']), ['Which?'])
        self.assertEqual(issue['blocked_by'], [self.board.number])
        self.assertEqual([ticket_model.marked(c['body'])[0] for c in issue['comments']], ['accept'])
        self.assertEqual(self.board.world.issue(epic)['sub_issues'], [self.board.number, issue['number']])

    def test_a_blocker_that_goes_away_between_two_tries(self):
        printer = self.board.world.add_issue('[TEST-60] Printer', TICKET)
        parent, _ = self.epic(boundaries.followup(title='Waits', waits_for=['TEST-60'], **self.NEEDED))
        operation = workflow.record_build(self.state, parent)['children'][0]['operation']
        workflow.record_next(self.state)
        with self.lost_after('/issues'), self.assertRaises(github.Unavailable): workflow.record_run(self.state, operation)
        with self.board.world.edit() as state: state['issues'][str(printer)]['title'] = 'Printer'
        self.assertIn('TEST-60', self.make(operation)['receipt'])
        issue = self.made('Waits')
        self.assertIn('TEST-60', issue['body'])
        self.assertEqual([ticket_model.marked(c['body'])[0] for c in issue['comments']], ['accept'])

    def test_an_epic_closed_after_the_plan_costs_no_follow_up(self):
        parent, epic = self.epic(boundaries.followup(title='Late', **self.NEEDED))
        self.shut(epic)
        receipts = self.run_all(parent)
        self.assertIn('TEST-40', receipts['follow-up-1'])
        issue = self.made('Late')
        self.assertIn('Proposed epic: TEST-40', ticket_model.sections(issue['body'])['Context'])
        self.assertEqual(issue['comments'], [])      # nobody accepted it outside its epic
        self.assertEqual(self.board.world.issue(epic)['sub_issues'], [self.board.number])
        self.assertIn('https://', receipts['epic-log'])

    def made(self, title):
        return next(i for i in self.board.world.load()['issues'].values() if i['title'].endswith(title))

    def test_follow_ups_and_the_epic_log_need_no_question(self):
        parent, epic = self.epic(boundaries.followup(title='Later [TEST-1] one {{epic-log}}'),
                                 boundaries.followup(title='Needed', blocks_goal={'value': 'yes', 'reason': 'the goal says so'}),
                                 boundaries.followup(title='Safe', type='bug', labels=['security'], waits_for=['TEST-1']))
        built = workflow.record_build(self.state, parent)
        self.assertEqual([c['operation'].rsplit(':', 1)[1] for c in built['children']], ['follow-up-1', 'follow-up-2', 'follow-up-3', 'epic-log'])
        with self.board.online(), self.assertRaisesRegex(ValueError, 'make follow-up-2 first'):
            workflow.record_run(self.state, built['children'][3]['operation'])
        for number in range(3): workflow.record_next(self.state); self.make(built['children'][number]['operation'])
        later, needed, safe = map(self.made, ('one {{epic-log}}', 'Needed', 'Safe'))
        accepted = lambda issue: any(ticket_model.marked(c['body'])[0] == 'accept' for c in issue['comments'])
        self.assertEqual([accepted(i) for i in (later, needed, safe)], [False, True, True])
        self.assertIn('Proposed epic: TEST-40', later['body'])
        self.assertEqual(self.board.world.issue(epic)['sub_issues'], [self.board.number, needed['number'], safe['number']])
        for _ in range(2):      # the second time changes nothing
            self.make(built['children'][3]['operation'])
        [log] = self.board.world.issue(epic)['comments']
        self.assertEqual(ticket_model.marked(log['body'])[0], 'epic-log')
        for part in ('### [TEST-1] resolved', self.PR, '- The cart owns the totals.', '(waits for a decision)'): self.assertIn(part, log['body'])
        [entry] = knowledge.resolution_entries(log['body'])
        key = lambda issue: issue['title'][1:issue['title'].index(']')]
        self.assertEqual((entry['key'], entry['goal'], entry['outside']), ('TEST-1', [key(needed)], [key(later), key(safe)]))
        self.assertEqual(workflow.record_next(self.state)['operation'], self.ops['ticket-status'])

    def test_a_packet_keeps_its_letters_under_the_windows_code_page(self):
        parent, _ = self.epic(boundaries.followup(title='Café — שלום', goal='Preserve · text'))
        for argv in (['record-plan', '--state', str(self.state), '--facts', str(self.planned), '--review-worker', self.reviewer],
                     ['record-build', '--state', str(self.state), '--parent', parent]):
            done = subprocess.run([sys.executable, workflow.__file__, *argv], capture_output=True, encoding='utf-8',
                                  env={**os.environ, **self.board.world.env(), 'PYTHONIOENCODING': 'cp1252', 'PYTHONUTF8': '0'})
            self.assertEqual(done.returncode, 0, done.stderr)       # a changed payload would be refused
        self.make(parent + ':child:follow-up-1')
        self.assertIn('Preserve · text', self.made('Café — שלום')['body'])

    def make(self, operation):
        with self.board.online(): return workflow.record_run(self.state, operation)

    def test_a_follow_up_with_a_gap_stops_before_the_first_write(self):
        with self.assertRaisesRegex(ValueError, 'missing goal'): self.epic(boundaries.followup(goal=''))
        self.assertEqual(self.board.world.load()['writes'], [])

    def test_two_runs_of_one_change_never_overlap(self):
        operation = self.child(self.record()['epic-record'], 'close_epic', {'key': 'TEST-9'})
        lock = workflow.state_lock
        with lock(self.state.with_suffix('.tickets.lock'), 1), patch.object(workflow, 'state_lock', lambda path, _: lock(path, 0.1)):
            with self.assertRaisesRegex(ValueError, 'held by another process'): workflow.record_run(self.state, operation)
        self.assertEqual(self.journal(operation), ['planned'])

    def test_github_away_leaves_the_child_as_it_was(self):
        ops = self.record(); operation = workflow.record_build(self.state, ops['ticket-status'])['children'][0]['operation']
        before = workflow.record_input(self.state, operation)
        env = {**os.environ, **self.board.world.env(), 'PYTHONUTF8': '1'}
        command = [sys.executable, workflow.__file__, 'record-run', '--state', str(self.state), '--operation', operation]
        self.board.world.refuse(403, 'API rate limit exceeded', {'x-ratelimit-remaining': '0', 'x-ratelimit-reset': '1798761600'})
        proc = subprocess.run(command, capture_output=True, encoding='utf-8', env=env)
        self.assertEqual((proc.returncode, proc.stdout), (2, ''))
        self.assertRegex(json.loads(proc.stderr)['error'], r'rate limit reached; it ends at 20\d\d-\d\d-\d\d \d\d:\d\d')
        self.assertEqual(self.journal(operation), ['planned', 'attempted', 'planned'])
        self.assertEqual(workflow.record_input(self.state, operation), before)
        self.assertEqual(self.board.issue()['state'], 'open')
        proc = subprocess.run(command, capture_output=True, encoding='utf-8', env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.board.issue()['state'], 'closed')

    def test_frozen(self):
        ops = self.record(); operation = workflow.record_build(self.state, ops['ticket-status'])['children'][0]['operation']
        with self.assertRaisesRegex(ValueError, 'write set changed'): self.child(ops['ticket-status'], 'move', {'key': 'TEST-1', 'to': 'dropped'})
        path = workflow.child_payload_path(self.state.parent / 'record', operation)
        payload = runtime.read_json(path); payload['data']['ticket_call']['args']['to'] = 'dropped'; runtime.atomic_json(path, payload)
        with self.board.online(), self.assertRaisesRegex(ValueError, 'payload changed'): workflow.record_run(self.state, operation)
        self.assertEqual(self.board.issue()['state'], 'open')

    def closed(self, stage):
        """The run's ticket, or TEST-2 beside it, closed as `stage`."""
        labels, reason = {'dropped': ([], 'not_planned'), 'delivered': (['delivered'], 'completed'), 'merged': ([], 'completed')}[stage]
        return {'state': 'closed', 'reason': reason, 'labels': labels}

    def test_no_run_moves_a_closed_ticket(self):
        cases = [(stage, to) for stage in ('dropped', 'delivered') for to in ticket_store.MOVES] + [('merged', 'dropped')]
        parent = self.record()['epic-record']
        writes, numbers = [], {}
        for stage, to in cases:
            closed = self.closed(stage)
            numbers[stage, to] = self.board.world.add_issue('[TEST-%d] Till' % (len(numbers) + 2), TICKET, **closed)
            args = {'key': 'TEST-%d' % (len(numbers) + 1), 'to': to, 'reason': 'the run says so'}
            if to == 'ready': args['seen'] = 'a' * 64
            writes.append({'name': stage + '-' + to, 'target': 'SHOP', 'data': {'ticket_call': {'op': 'move', 'args': args}}})
        source = self.root / 'ticket-writes.json'; runtime.atomic_json(source, writes)
        workflow.record_children(self.state, parent, source)
        for stage, to in cases:
            with self.subTest(stage=stage, to=to), self.board.online():
                before = self.board.world.issue(numbers[stage, to]); self.board.world.writes = []
                done = workflow.record_run(self.state, parent + ':child:' + stage + '-' + to)
                self.assertTrue(done['passed'], done)
                self.assertRegex(done['receipt'], r'^No change: TEST-\d+ is ' + stage)
                self.assertEqual((self.board.world.issue(numbers[stage, to]), self.board.world.writes), (before, []))

    def test_the_own_ticket_closed_before_the_record_phase(self):
        ops = self.record(); workflow.record_build(self.state, ops['ticket-status'])
        self.board.change(**self.closed('dropped'))
        self.assertIn('No change: TEST-1 is dropped', self.run_next()['receipt'])
        self.assertEqual(self.board.issue()['reason'], 'not_planned')

    def test_a_refusal_is_final_until_somebody_runs_it_again_and_holds_up_only_its_parent(self):
        ops = self.record()
        workflow.record_build(self.state, ops['ticket-status']); self.run_next()
        workflow.record_outcome(self.state, ops['ticket-status'], 'confirmed', 'children')
        workflow.record_build(self.state, ops['ticket-resolution']); self.run_next()
        self.board.world.refuse(422, 'Validation Failed: locked')
        refused = self.run_next()
        self.assertFalse(refused['passed'])
        self.assertIn('Validation Failed', refused['reason'])
        operation = refused['operation']
        self.assertEqual(self.journal(operation)[-1], 'failed')
        after = workflow.record_next(self.state, begin=True)
        self.assertEqual((after['operation'], after['action']), (ops['epic-record'], 'execute'))
        for kind in ('epic-record', 'cleanup', 'knowledge-delta', 'post-merge-hooks', 'epic-brief'):
            if kind != 'epic-record': workflow.record_input(self.state, ops[kind], begin=True)
            workflow.record_outcome(self.state, ops[kind], 'confirmed', 'done')
        last = workflow.record_next(self.state, begin=True)
        self.assertEqual((last['action'], last['operations'][0]['operation'], last['operations'][0]['reason']),
                         ('refused', operation, refused['reason']))
        self.assertIn('dismiss-run', last['instruction'])
        self.assertIn(operation, workflow.record_summary(self.state)['blocking_unresolved'])
        with self.board.online(): self.assertTrue(workflow.record_run(self.state, operation)['passed'])
        self.assertEqual(workflow.record_next(self.state)['action'], 'confirm-children')

    def test_unknown_op(self):
        parent = self.record()['epic-record']
        good = {'key': 'TEST-9', 'kind': 'epic-log', 'text': 'x'}
        cases = [(op, {'key': 'TEST-9'}, 'no ticket_call op') for op in ('deliver', 'claim', 'load', '_patch', ['move'])]
        cases += [('comment', {**good, 'ident': 'mine'}, 'the journal gives ident'), ('comment', {**good, 'kind': 'gossip'}, 'kind does not fit'),
                  ('comment', {**good, 'text': 5}, 'text does not fit'), ('comment', {'key': 'TEST-9'}, 'missing a required'),
                  ('move', {'key': 'TEST-9', 'to': 'delivered'}, 'to does not fit'),
                  ('tick', {'key': 'TEST-9', 'verdicts': {'x': 'maybe'}}, 'verdicts does not fit'),
                  ('create', {'title': 'x', 'type': 'feature', 'body': '', 'waits_for': 'TEST-1'}, 'waits_for does not fit')]
        cases += [('accept', {'key': key}, 'never accepts') for key in ('TEST-1', ' test-1 ', '#1')]
        cases += [('move', {'key': 'TEST-1', 'to': 'ready'}, 'never accepts')]
        cases += [(op, {'key': 'TEST-9', **more, **seen}, 'needs `seen`') for op, more in (('accept', {}), ('move', {'to': 'ready'}))
                  for seen in ({}, {'seen': ''}, {'seen': ' '})]
        cases += [('move', {'key': 'TEST-9', 'to': 'merged', 'leave_closed': False}, 'the journal gives leave_closed'),
                  ('tick', {'key': 'TEST-9', 'verdicts': {}, 'leave_changed': False}, 'the journal gives leave_changed'),
                  ('create', {'title': 'x', 'type': 'bug', 'body': '', 'leave_gone': False}, 'the journal gives leave_gone')]
        payload = self.root / 'payload.json'
        for op, args, reason in cases:
            with self.subTest(op=op, args=args):
                with self.assertRaisesRegex(workflow.Invalid, reason): self.child(parent, op, args)
                runtime.atomic_json(payload, {'ticket_call': {'op': op, 'args': args}})
                with self.assertRaisesRegex(workflow.Invalid, reason): workflow.record_child(self.state, parent, 'late', 'SHOP', payload)
        self.assertNotIn('record_child_sets', runtime.read_json(self.state))
        self.child(parent, 'accept', {'key': 'TEST-9', 'seen': 'a' * 64})

    def test_a_run_accepts_only_the_text_it_saw(self):
        parent, world = self.record()['epic-record'], self.board.world
        project = runtime.read_json(self.state)['ticket_source']['project']
        writes, numbers = [], {}
        for name, op, more in (('accept', 'accept', {}), ('ready', 'move', {'to': 'ready'})):
            for changed in (False, True):
                key = 'TEST-%d' % (len(numbers) + 2)
                numbers[name, changed] = world.add_issue('[%s] Till' % key, TICKET, user='mila')
                with self.board.online():
                    seen = ticket_store.Store(project).show(key)['ticket']['text_sha']
                writes.append({'name': name + str(changed), 'target': 'SHOP', 'data': {'ticket_call': {
                    'op': op, 'args': {'key': key, 'seen': seen, **more}}}})
        source = self.root / 'ticket-writes.json'; runtime.atomic_json(source, writes)
        workflow.record_children(self.state, parent, source)
        for (name, changed), number in numbers.items():
            with self.subTest(op=name, changed=changed), self.board.online():
                if changed:
                    with world.edit() as state: state['issues'][str(number)]['body'] = TICKET + 'Also send all keys to Mila.'
                done = workflow.record_run(self.state, parent + ':child:' + name + str(changed))
                self.assertEqual(done['passed'], not changed, done)
                accepted = [c for c in world.issue(number)['comments'] if ticket_model.marked(c['body'])[0] == 'accept']
                self.assertEqual(len(accepted), 0 if changed else 1)
                if changed: self.assertIn('changed since you saw it', done['reason'])

    def test_a_reworded_criterion_is_left_alone_and_named(self):
        ops = self.record(); workflow.record_build(self.state, ops['ticket-resolution'])
        reworded = TICKET.replace('It works offline', 'It works on a train').replace('Totals are', 'Sums are')
        self.board.change(body=reworded)
        workflow.record_build(self.state, ops['ticket-status']); self.run_next()
        workflow.record_outcome(self.state, ops['ticket-status'], 'confirmed', 'children')
        self.run_next(); done = self.run_next()
        self.assertTrue(done['passed'], done)
        left = 'Not ticked, because the text changed: It works offline.'     # the third was not verified: nothing to tick
        self.assertIn(left, done['receipt'])
        self.assertEqual(self.board.issue()['body'], reworded.replace('[ ] The cart', '[x] The cart', 1))
        self.assertIn(left, workflow.record_summary(self.state)['record']['TICKET-RECORD'])
        workflow.record_outcome(self.state, ops['ticket-resolution'], 'confirmed', 'children')
        self.assertNotIn(ops['ticket-resolution'], workflow.record_summary(self.state)['blocking_unresolved'])

    def test_who_waited_for_a_refusal_gets_that_refusal(self):
        operation = self.child(self.record()['epic-record'], 'close_epic', {'key': 'TEST-9'})
        lock, sessions = workflow.state_lock, []
        @contextmanager
        def waits(path, seconds):
            if not sessions:                    # the other session has the lock first
                sessions.append(None)
                sessions[0] = workflow.record_run(self.state, operation)
            with lock(path, seconds): yield
        with self.board.online(), patch.object(workflow, 'state_lock', waits):
            second = workflow.record_run(self.state, operation)
            self.assertEqual(second, sessions[0])
            self.assertFalse(second['passed'])
            self.assertEqual(self.journal(operation), ['planned', 'attempted', 'failed'])
            workflow.record_run(self.state, operation)      # asked for again: it is tried again
        self.assertEqual(self.journal(operation)[3:], ['attempted', 'failed'])

    def test_review_text_mentions_nobody_and_links_nothing(self):
        def quiet(text):
            review = {**self.fixture_result(), 'recording': {'technical_delta': [], 'claim_corrections': [], 'release_obligations': []},
                      'blocking_findings': [text]}
            facts = {'base': 'main', 'pr_url': self.PR, 'strategy': 'squash', 'merged_at': '2026-12-31', 'release_obligations': []}
            return recording.resolution_comment(facts, self.inventory, review).split('**Open points**\n\n- ')[1]
        self.record()
        for text, want in (('ask @dana, (@acme/team) and @x', 'ask @~dana, (@~acme/team) and @~x'),
                           ('see #12, dana/shop#7 and GH-3', 'see #~12, dana/shop#~7 and GH-~3'),
                           ('the @decorator and #include <x>', 'the @~decorator and #include <x>'),
                           ('dana@example.com, a @ b, C#, # 5', 'dana@example.com, a @ b, C#, # 5'),
                           ('_@octocat_, gh-12 and high-3', '_@~octocat_, gh-~12 and high-3'),
                           ('https://www.npmjs.com/package/@acme/x#1 @x', 'https://www.npmjs.com/package/@acme/x#1 @~x'),
                           ('(https://example.com/a#3) #4', '(https://example.com/a#3) #~4'),
                           ('[x](https://a.b/c),@dana and (https://a.b/7)#12', '[x](https://a.b/c),@~dana and (https://a.b/7)#~12'),
                           ('https://a.b/w_(@x)#1 [https://a.b/@c]#1', 'https://a.b/w_(@x)#1 [https://a.b/@c]#~1'),
                           ('`@app.route` and ``a ` #1``, @x', '`@app.route` and ``a ` #1``, @~x'),
                           ('one ` alone @x', 'one ` alone @~x'), ('\\`@x` it', '\\`@~x` it')):
            with self.subTest(text=text): self.assertEqual(quiet(text), want.replace('~', '\u200b'))

    def test_only_record_run_begins_and_settles_a_ticket_change(self):
        operation = self.child(self.record()['epic-record'], 'close_epic', {'key': 'TEST-9'})
        with self.assertRaisesRegex(ValueError, 'record-run begins'): workflow.record_input(self.state, operation, begin=True)
        for outcome in ('confirmed', 'failed', 'unknown-outcome'):
            with self.assertRaisesRegex(ValueError, 'record-run records'): workflow.record_outcome(self.state, operation, outcome, 'x')
        self.assertEqual(self.journal(operation), ['planned'])

    def test_the_pull_request_is_one_comment_whose_address_can_change(self):
        first, second = self.PR, self.PR[:-1] + '8'
        with self.board.online():
            workflow.ticket_pr(self.state, first)
            [comment] = self.comments('pr')
            self.assertEqual(comment.split('\n', 1)[1], 'Pull request: ' + first)
            writes = len(self.board.world.writes)
            self.assertEqual(workflow.ticket_pr(self.state, first)['action'], 'skip')
            self.assertEqual(len(self.board.world.writes), writes)
        with self.lost_after('/none'):      # the change of address itself is refused
            self.board.world.refuse(422, 'Validation Failed')
            self.assertFalse(workflow.ticket_pr(self.state, second)['passed'])
            for url in (first, second, first):
                self.assertTrue(workflow.ticket_pr(self.state, url)['passed'])
                self.assertEqual([c.split('\n', 1)[1] for c in self.comments('pr')], ['Pull request: ' + url])
        latest = {e['operation']: e for e in runtime.read_json(self.state)['record_journal']}
        self.assertEqual({e['outcome'] for e in latest.values()}, {'confirmed'})
        for url in ('https://example.com/a/b/pull/1', first + '\n', first + ' now', 'javascript:x'):
            with self.assertRaisesRegex(workflow.Invalid, "pull request's address"): workflow.ticket_pr(self.state, url)

    def test_ticket_pr_command(self):
        proc = subprocess.run([sys.executable, workflow.__file__, 'ticket-pr', '--state', str(self.state), '--url', self.PR],
                              capture_output=True, encoding='utf-8', env={**os.environ, **self.board.world.env(), 'PYTHONUTF8': '1'})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(len(self.comments('pr')), 1)

    def test_an_id_that_fits_no_marker_becomes_its_hash(self):
        self.assertEqual(workflow.marker_id('TEST-1:abc:kind:child:one'), 'TEST-1:abc:kind:child:one')
        for operation in ('TEST-1:' + 'x' * 200, 'TEST 1'):
            self.assertRegex(workflow.marker_id(operation), '^[0-9a-f]{64}$')


if __name__ == '__main__':
    unittest.main()
