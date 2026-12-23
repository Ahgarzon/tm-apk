import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import app_tests

ROOT = Path(__file__).resolve().parents[1]
FLOW = (ROOT / '.github/workflows/app-tests.yml').read_text(encoding='utf-8')
COMMIT = 'a' * 40


def events(*rows):
    return [json.dumps(row) for row in rows]


def suite(number, path):
    return {'type': 'suite', 'suite': {'id': number, 'path': path}}


def started(number, name, of=0):
    return {'type': 'testStart', 'test': {'id': number, 'name': name, 'suiteID': of, 'line': 12}}


def ended(number, result='success', hidden=False, skipped=False):
    return {'type': 'testDone', 'testID': number, 'result': result, 'hidden': hidden, 'skipped': skipped}


class Workflow(unittest.TestCase):
    def test_only_ahgarzon_starts_it_and_every_part_waits_for_that_check(self):
        # 114458437 is the id GitHub gives for github.com/Ahgarzon.
        self.assertIn("if: github.actor_id == '114458437' && github.triggering_actor == github.actor\n", FLOW)
        self.assertEqual(re.findall(r'^  (\w+):\n', FLOW.split('\njobs:\n')[1], re.M), ['check', 'test'])
        self.assertIn('  test:\n    needs: check\n', FLOW)
        triggers = FLOW.split('\npermissions:')[0]
        for other in ('pull_request', 'schedule:', 'issue_comment', 'workflow_run'):
            self.assertNotIn(other, triggers)
        self.assertIn("branches: ['claude/boro-publico-*']\n    paths: ['builder/requests/app-tests.json']", triggers)

    def test_least_permissions_and_the_source_key_in_one_step(self):
        self.assertIn('permissions:\n  contents: read\njobs:', FLOW)
        self.assertEqual(FLOW.count('permissions:'), 1)
        self.assertEqual(re.findall(r'secrets\.(\w+)', FLOW), ['TOURMAPS_SOURCE_SSH_KEY'])
        step = FLOW[FLOW.index('- id: source'):FLOW.index('- id: cache')]
        self.assertIn('secrets.TOURMAPS_SOURCE_SSH_KEY', step)
        self.assertNotIn('github.token', FLOW)

    def test_inputs_reach_the_shell_only_as_environment(self):
        for block in re.findall(r'run: (?:\|\n(?:          .*\n)+|.*)', FLOW):
            self.assertNotIn('${{', block)

    def test_free_runner_pinned_actions_and_only_sealed_files_leave(self):
        self.assertEqual(set(re.findall(r'runs-on: (.*)', FLOW)), {'ubuntu-24.04'})
        for used in re.findall(r'uses: (.*)', FLOW):
            self.assertRegex(used, r'^actions/[\w/-]+@[0-9a-f]{40} # v\d')
        self.assertIn('path: ${{ runner.temp }}/app-tests/sealed/*.cms\n', FLOW)
        self.assertIn('retention-days: 3\n', FLOW)
        self.assertEqual(set(re.findall(r'path: (~.*)', FLOW)), {'~/app-tests-tools'})

    def test_the_matrix_is_the_one_the_script_splits_for(self):
        parts = re.search(r'part: \[(.*)\]', FLOW)[1].replace("'", '').split(', ')
        self.assertEqual(parts, [*map(str, range(1, app_tests.PARTS + 1)), app_tests.CHECKS])
        self.assertLess(app_tests.LIMIT / 60 + 10, int(re.findall(r'timeout-minutes: (\d+)', FLOW)[1]))

    def test_the_tests_use_the_flutter_that_builds_the_app(self):
        build = (ROOT / 'builder/build.py').read_text(encoding='utf-8')
        self.assertIn(f"FLUTTER = '{app_tests.FLUTTER}'\n", build)

    def test_only_the_certificate_is_public(self):
        certificate = (ROOT / 'builder/app_tests_recipient.pem').read_text()
        self.assertIn('BEGIN CERTIFICATE', certificate)
        self.assertNotIn('PRIVATE KEY', certificate)


class Request(unittest.TestCase):
    def check(self, commit, event='workflow_dispatch'):
        with tempfile.TemporaryDirectory() as folder:
            request = Path(folder) / 'requests/app-tests.json'
            request.parent.mkdir()
            request.write_text(json.dumps({'source_commit': commit}))
            answer = Path(folder) / 'output'
            environment = {'GITHUB_EVENT_NAME': event, 'GITHUB_OUTPUT': str(answer),
                           'REQUESTED_COMMIT': commit if event == 'workflow_dispatch' and isinstance(commit, str) else ''}
            with mock.patch.dict(os.environ, environment), mock.patch.object(app_tests, 'BUILDER', Path(folder)), \
                    contextlib.redirect_stdout(io.StringIO()):
                app_tests.check()
            return answer.read_text()

    def test_a_full_sha_is_accepted_by_hand_or_by_push(self):
        for event in ('workflow_dispatch', 'push'):
            self.assertEqual(self.check(COMMIT, event), f'commit={COMMIT}\n')

    def test_anything_else_is_refused(self):
        for wrong in ('', 'main', 'A' * 40, 'a' * 39, COMMIT + '\n', COMMIT + ' --upload-pack=x', None, [COMMIT]):
            for event in ('workflow_dispatch', 'push'):
                with self.subTest(wrong=wrong, event=event), self.assertRaises(RuntimeError):
                    self.check(wrong, event)

    def test_the_request_in_the_repository_is_valid(self):
        request = json.loads((ROOT / 'builder/requests/app-tests.json').read_text())
        self.assertRegex(request['source_commit'], r'^[0-9a-f]{40}$')


class Parts(unittest.TestCase):
    def test_every_file_runs_once_and_no_part_is_left_empty(self):
        with tempfile.TemporaryDirectory() as folder:
            app = Path(folder)
            for number in range(103):
                file = app / ('test' if number % 3 else 'test/deep') / f'case_{number}_test.dart'
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text('x' * (number % 7))
            (app / 'test/kit.dart').write_text('not a test')
            parts = [app_tests.part_files(app, part) for part in range(1, app_tests.PARTS + 1)]
        files = [file for part, _ in parts for file in part]
        self.assertEqual((len(files), len(set(files)), {every for _, every in parts}), (103, 103, {103}))
        self.assertLessEqual(max(len(part) for part, _ in parts) - min(len(part) for part, _ in parts), 1)
        self.assertNotIn('test/kit.dart', files)


class Reports(unittest.TestCase):
    def test_flutter_counts_hides_loading_and_keeps_why_it_failed(self):
        report = app_tests.flutter_report(events(
            suite(0, '/w/test/a_test.dart'), started(1, 'loading /w/test/a_test.dart'), ended(1, hidden=True),
            started(2, 'works'), ended(2), started(3, 'later'), ended(3, skipped=True), started(4, 'breaks'),
            {'type': 'print', 'testID': 4, 'message': 'noise\n══╡ EXCEPTION ╞══\nExpected: 1\nat file:///w/test/a_test.dart:9'},
            {'type': 'error', 'testID': 4, 'error': 'Test failed. See exception logs above.', 'stackTrace': ''},
            ended(4, 'error'), {'type': 'done', 'success': False}), '/w/')
        self.assertEqual((report['passed'], report['failed'], report['skipped'], report['files'], report['complete']),
                         (1, 1, 1, 1, True))
        failure = report['failures'][0]
        self.assertEqual((failure['name'], failure['file'], failure['line']), ('breaks', 'test/a_test.dart', 12))
        self.assertEqual(app_tests.explanation(failure), ['══╡ EXCEPTION ╞══', 'Expected: 1', 'at test/a_test.dart:9'])

    def test_the_explanation_keeps_the_line_of_the_test_and_drops_the_framework(self):
        failure = {'printed': """app noise
══╡ EXCEPTION CAUGHT BY FLUTTER TEST FRAMEWORK ╞══
The following StateError was thrown running a test:
Bad state: No element

#0      Iterable.single (dart:core/iterable.dart:694:25)
#1      WidgetController.element (package:flutter_test/src/controller.dart:888:30)
#3      main.<anonymous closure> (test/map_test.dart:245:18)
<asynchronous suspension>
(elided one frame from package:stack_trace)""", 'why': 'Test failed. See exception logs above.'}
        self.assertEqual(app_tests.explanation(failure)[1:], [
            'The following StateError was thrown running a test:', 'Bad state: No element',
            '#3      main.<anonymous closure> (test/map_test.dart:245:18)'])
        plain = {'why': 'Expected: <2>\n  Actual: <1>\npackage:matcher  expect\ntest/a_test.dart 9:5  main.<fn>\n'
                        '===== asynchronous gap ====\ndart:async  _run\n' + 'more\n' * 40}
        self.assertEqual(app_tests.explanation(plain)[:3], ['Expected: <2>', '  Actual: <1>', 'test/a_test.dart 9:5  main.<fn>'])
        self.assertEqual(app_tests.explanation(plain)[-1], '... 13 more lines')

    def test_a_file_that_does_not_compile_and_a_late_error_are_failures(self):
        report = app_tests.flutter_report(events(
            suite(0, '/w/test/a_test.dart'), started(1, 'loading /w/test/a_test.dart'),
            {'type': 'error', 'testID': 1, 'error': 'Failed to load', 'stackTrace': ''}, ended(1, 'error'),
            suite(1, '/w/test/b_test.dart'), started(2, 'ends well', 1), ended(2),
            {'type': 'error', 'testID': 2, 'error': 'after the end', 'stackTrace': 'at b'},
            {'type': 'done', 'success': False}), '/w/')
        self.assertEqual((report['passed'], report['failed'], report['files']), (0, 2, 2))
        self.assertEqual([x['name'] for x in report['failures']], ['loading test/a_test.dart', 'ends well'])

    def test_a_run_cut_in_the_middle_is_not_complete(self):
        report = app_tests.flutter_report([*events(suite(0, 'a'), started(1, 'x'), ended(1)), '{"type":"testSt'])
        self.assertFalse(report['complete'])

    def test_node_python_java_and_analyzer(self):
        node = app_tests.node_report('# Subtest: file\n    # Subtest: leaf\n    not ok 1 - leaf\n      ---\n      error: "boom"\n      ...\n'
                                     'not ok 1 - file\n  ---\n  failureType: \'subtestsFailed\'\n  ...\nok 2 - fine\n1..2\n'
                                     '# tests 3\n# pass 1\n# fail 1\n# cancelled 0\n# skipped 1\n', 1)
        self.assertEqual((node['passed'], node['failed'], node['skipped'], node['complete']), (1, 1, 1, True))
        self.assertEqual([x['name'] for x in node['failures']], ['leaf'])
        self.assertIn('boom', node['failures'][0]['why'])
        line, dash = '=' * 70, '-' * 70
        python = app_tests.python_report(f'.F.s\n{line}\nFAIL: test_x (m.C.test_x)\n{dash}\nAssertionError: 1 != 2\n\n{dash}\n'
                                         'Ran 4 tests in 0.1s\n\nFAILED (failures=1, skipped=1)\nprinted late\n', 1)
        self.assertEqual((python['passed'], python['failed'], python['skipped'], python['complete']), (2, 1, 1, True))
        self.assertEqual(python['failures'][0]['name'], 'test_x (m.C.test_x)')
        self.assertIn('1 != 2', python['failures'][0]['why'])
        analyzer = app_tests.analyzer_report('  info • fine • lib/a.dart:1:1 • x\n  error • Secret name • lib/b.dart:2:2 • y\n', 1)
        self.assertEqual((analyzer['failed'], analyzer['failures'][0]['name']), (1, '1 errors'))
        for name in ('node', 'python'):
            nothing = getattr(app_tests, name + '_report')('could not start', 1)
            self.assertFalse(nothing['complete'])
        self.assertFalse(app_tests.analyzer_report('crashed', 1)['complete'])


class Public(unittest.TestCase):
    def test_the_public_log_has_counts_and_names_but_never_the_output(self):
        failure = {'name': 'a name\n::set-output name=x::y ##[command]z', 'file': 'test/a_test.dart', 'line': 3,
                   'printed': 'PRIVATE print', 'why': 'PRIVATE why'}
        report = {'name': 'flutter', 'passed': 5, 'failed': 1, 'skipped': 0, 'files': 2, 'complete': True, 'failures': [failure]}
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(app_tests, 'PRIVATE', Path(folder)), \
                mock.patch.object(app_tests, 'flutter_tests', lambda part: [report]), \
                mock.patch.dict(os.environ, {'SOURCE_COMMIT': COMMIT}), contextlib.redirect_stdout(io.StringIO()) as log:
            code = app_tests.run('2')
            kept = json.loads((Path(folder) / 'result.json').read_text(encoding='utf-8'))
        self.assertEqual(code, 1)
        self.assertEqual(kept['reports'][0]['failures'][0]['why'], 'PRIVATE why')
        text = log.getvalue()
        self.assertIn('flutter: 5 passed, 1 failed, 0 skipped in 2 files\n  FAILED a name ::set-output', text)
        for hidden in ('PRIVATE', 'test/a_test.dart', '##[', '\n::'):
            self.assertNotIn(hidden, text)

    def test_unfinished_is_never_success(self):
        report = {'name': 'flutter', 'passed': 5, 'failed': 0, 'skipped': 0, 'complete': False, 'failures': []}
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(app_tests, 'PRIVATE', Path(folder)), \
                mock.patch.object(app_tests, 'flutter_tests', lambda part: [report]), \
                mock.patch.dict(os.environ, {'SOURCE_COMMIT': COMMIT}), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(app_tests.run('1'), 1)


class Summary(unittest.TestCase):
    def results(self, **change):
        flutter = lambda part: [{'name': 'flutter', 'passed': 10, 'failed': 0, 'skipped': 0, 'files': 2, 'every_file': 12,
                                 'complete': True, 'failures': []}]
        rows = [{'part': str(part), 'commit': COMMIT, 'seconds': 60, 'reports': flutter(part)} for part in range(1, 7)]
        rows.append({'part': 'checks', 'commit': COMMIT, 'seconds': 60,
                     'reports': [{'name': 'node', 'passed': 3, 'failed': 0, 'skipped': 0, 'complete': True, 'failures': []}]})
        rows[0]['reports'][0].update(change)
        return rows

    def test_all_good_failed_and_incomplete(self):
        lines, code = app_tests.summary(self.results())
        self.assertEqual(code, 0)
        self.assertIn('FLUTTER 60 passed, 0 failed, 0 skipped, 12 of 12 test files', lines)
        self.assertIn('THE REST 3 passed, 0 failed, 0 skipped', lines)
        self.assertEqual(app_tests.summary(self.results(), asked=COMMIT)[1], 0)
        self.assertEqual(app_tests.summary(self.results(), asked='b' * 40)[1], 2)
        failure = {'name': 'breaks', 'file': 'test/a_test.dart', 'line': 7, 'printed': '', 'why': 'Expected: 1'}
        lines, code = app_tests.summary(self.results(failed=1, failures=[failure]))
        self.assertEqual(code, 1)
        self.assertIn('1) test/a_test.dart:7  breaks  (part 1)', lines)
        self.assertEqual(app_tests.summary(self.results()[1:])[1], 2)
        self.assertEqual(app_tests.summary(self.results(files=1))[1], 2)
        self.assertEqual(app_tests.summary(self.results(complete=False))[1], 2)
        mixed = self.results()
        mixed[3]['commit'] = 'b' * 40
        self.assertEqual(app_tests.summary(mixed)[1], 2)


class Ask(unittest.TestCase):
    def ask(self, commit=COMMIT, in_main=True, branch='claude/boro-publico-1'):
        """What it ran on this PC, with GitHub and Git replaced."""
        ran, runs = [], [7]

        def local(*args):
            ran.append(' '.join(args))
            if args[:2] == ('gh', 'api'):
                return 'android-pilot.yml\napp-tests.yml' if in_main else 'android-pilot.yml'
            if args[:3] == ('gh', 'run', 'list'):
                return json.dumps([{'databaseId': number} for number in runs])
            if args[:3] == ('gh', 'workflow', 'run') or 'push' in args:
                runs.append(8)
            return {'branch': branch, 'rev-parse': 'c' * 40}.get(args[1], '')

        with tempfile.TemporaryDirectory() as folder, mock.patch.object(app_tests, 'local', local), \
                mock.patch.object(app_tests, 'BUILDER', Path(folder) / 'builder'), mock.patch.object(app_tests.time, 'sleep'), \
                mock.patch.object(app_tests, 'private_key'), mock.patch.object(app_tests, 'read', lambda *args: args):
            (Path(folder) / 'builder/requests').mkdir(parents=True)
            answer = app_tests.ask(commit)
            request = Path(folder) / 'builder/requests/app-tests.json'
            return answer, ran, json.loads(request.read_text()) if request.exists() else None

    def test_by_hand_when_the_workflow_is_in_main(self):
        answer, ran, request = self.ask()
        self.assertEqual((answer, request), (('8', COMMIT), None))
        self.assertIn(f'gh workflow run app-tests.yml --ref main -f source_commit={COMMIT} --repo Ahgarzon/tm-apk', ran)
        self.assertFalse([line for line in ran if line.startswith('git')])

    def test_by_push_before_that_with_only_the_request(self):
        answer, ran, request = self.ask(in_main=False)
        self.assertEqual((answer, request['source_commit']), (('8', COMMIT), COMMIT))
        self.assertTrue([line for line in ran if line.startswith('git commit') and line.endswith(' -- builder/requests/app-tests.json')])
        self.assertTrue([line for line in ran if line.endswith(f'push --quiet origin {"c" * 40}:refs/heads/claude/boro-publico-1')])

    def test_never_from_another_branch_nor_with_a_doubtful_commit(self):
        for wrong in ({'in_main': False, 'branch': 'main'}, {'commit': 'main'}, {'commit': 'a' * 39}):
            with self.subTest(**wrong), self.assertRaises(RuntimeError):
                self.ask(**wrong)


@unittest.skipUnless(shutil.which('openssl'), 'needs openssl')
class Sealed(unittest.TestCase):
    def test_only_the_private_key_opens_the_output(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ('mine', 'other'):
                subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1', '-subj', '/CN=test',
                                '-keyout', str(root / (name + '.key')), '-out', str(root / (name + '.pem'))],
                               check=True, capture_output=True, env={**os.environ, 'MSYS_NO_PATHCONV': '1'})
            (root / 'private').mkdir()
            (root / 'private/flutter.log').write_bytes('línea privada\n'.encode())
            app_tests.seal('3', root / 'private', root / 'sealed', root / 'mine.pem')
            sealed = root / 'sealed/3.cms'
            self.assertNotIn(b'privada', sealed.read_bytes())
            app_tests.unseal(sealed, root / 'mine.key', root / 'open')
            self.assertEqual((root / 'open/flutter.log').read_bytes(), 'línea privada\n'.encode())
            with self.assertRaises(RuntimeError):
                app_tests.unseal(sealed, root / 'other.key', root / 'closed')
            app_tests.seal('4', root / 'never-made', root / 'sealed', root / 'mine.pem')
            self.assertTrue((root / 'sealed/4.cms').is_file())


if __name__ == '__main__':
    unittest.main()
