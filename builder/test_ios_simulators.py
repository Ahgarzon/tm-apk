import array
import contextlib
import io
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time
import unittest
from unittest import mock
import wave

import ios_simulators as simulators

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = (ROOT / '.github/workflows/ios-simulators.yml').read_text(encoding='utf-8')
STEP = {'name': 'map', 'ok': True, 'problem': None, 'seconds': 9.5, 'memory': 310, 'frames': 400, 'build90': 6, 'raster90': 5,
        'worst': 80, 'late': 1, 'frozen': 0}
REPORT = {'finished': True, 'steps': [STEP], 'pictures': [{'name': 'map', 'taken': True}], 'errors': []}


class Workflow(unittest.TestCase):
    def test_only_the_owner_starts_it_and_it_only_reads(self):
        self.assertIn("if: github.actor_id == '114458437' && github.triggering_actor == github.actor", WORKFLOW)
        self.assertIn('permissions:\n  contents: read\n', WORKFLOW)
        self.assertNotIn('pull_request', WORKFLOW)
        self.assertIn('walk:\n    needs: check\n', WORKFLOW)

    def test_one_secret_that_no_script_writes_in_the_workflow(self):
        self.assertEqual(set(re.findall(r'secrets\.(\w+)', WORKFLOW)), {'TOURMAPS_SOURCE_SSH_KEY'})
        for block in re.findall(r'run: \|\n((?:          .*\n|\n)+)', WORKFLOW) + re.findall(r'run: ([^|\n].*)', WORKFLOW):
            self.assertNotIn('${{', block)

    def test_actions_are_pinned_and_macs_are_the_free_ones(self):
        for action in re.findall(r'uses: (\S+)', WORKFLOW):
            self.assertRegex(action, r'^actions/[a-z-]+@[0-9a-f]{40}$')
        # GitHub charges for the names that end in -large and -xlarge.
        self.assertLessEqual(set(simulators.MACS), {'macos-15', 'macos-26', 'xcode-27', 'macos-26-intel'})


class Asked(unittest.TestCase):
    def check(self, request):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'requests').mkdir()
            (Path(folder) / 'requests/ios-simulators.json').write_text(json.dumps(request))
            said = Path(folder) / 'output'
            with mock.patch.object(simulators, 'BUILDER', Path(folder)), contextlib.redirect_stdout(io.StringIO()), \
                    mock.patch.dict(os.environ, {'GITHUB_EVENT_NAME': 'push', 'GITHUB_OUTPUT': str(said)}):
                simulators.check()
            return dict(line.split('=', 1) for line in said.read_text().splitlines())

    def test_every_phone_of_a_mac_unless_some_are_named(self):
        said = self.check({'source_commit': 'a' * 40})
        self.assertEqual([x['mac'] for x in json.loads(said['macs'])], ['macos-26', 'xcode-27'])
        self.assertEqual(json.loads(said['macs'])[0]['phones'].split(), list(simulators.MACS['macos-26'][1]))
        said = self.check({'source_commit': 'a' * 40, 'macs': ['macos-15', 'xcode-27'], 'phones': ['small']})
        self.assertEqual(json.loads(said['macs']), [
            {'result': 'macos-15', 'mac': 'macos-15', 'xcode': '26.3', 'phones': 'small'}])
        said = self.check({'source_commit': 'a' * 40, 'macs': ['macos-26-intel'], 'phones': ['small', 'large']})
        self.assertEqual([(x['result'], x['mac'], x['phones']) for x in json.loads(said['macs'])], [
            ('macos-26-intel-small', 'macos-26-intel', 'small'), ('macos-26-intel-large', 'macos-26-intel', 'large')])
        said = self.check({'source_commit': 'a' * 40, 'macs': [], 'store_checks': True})
        self.assertEqual(json.loads(said['macs']), [
            {'result': 'store', 'mac': 'macos-26', 'xcode': '26.6', 'phones': 'store-checks'}])
        said = self.check({'source_commit': 'a' * 40, 'macs': [], 'store_checks': 'macos-26-intel'})
        self.assertEqual([(x['mac'], x['phones']) for x in json.loads(said['macs'])], [('macos-26-intel', 'store-checks')])
        said = self.check({'source_commit': 'a' * 40, 'macs': [], 'hearing': True})
        self.assertEqual([(x['mac'], x['phones']) for x in json.loads(said['macs'])], [('macos-26', 'hearing')])

    def test_nothing_but_a_full_commit_and_known_names(self):
        good = {'source_commit': 'a' * 40}
        for request in ({'source_commit': 'main'}, {'source_commit': 'a' * 39}, {'source_commit': None},
                        {**good, 'macs': ['macos-26-xlarge']}, {**good, 'phones': ['$(id)']},
                        {**good, 'macs': ['xcode-27'], 'phones': ['small']}, {**good, 'macs': []}):
            with self.assertRaises(RuntimeError):
                self.check(request)


class Pretended(simulators.Phone):
    """A phone without a simulator."""
    def __init__(self, folder, lives=True):
        self.folder, self.lives, self.did = folder, lives, []

    def launch(self):
        return 1

    def open(self):
        return self.lives

    def do(self, what, name):
        self.did.append((what, name))
        if what == 'broken':
            raise RuntimeError('simctl io failed')
        return name != 'dark'


class Outside(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)

    def ask(self, number, what, name=''):
        (self.folder / f'{number:03}.part').write_text(json.dumps({'do': what, 'name': name}))
        (self.folder / f'{number:03}.part').rename(self.folder / f'{number:03}.ask')

    def test_does_what_the_walk_asks_in_order_until_it_finishes(self):
        phone = Pretended(self.folder)
        self.ask(1, 'picture', 'map')
        self.ask(2, 'broken')

        def later():
            time.sleep(.2)
            self.ask(3, 'finish')

        waiting = threading.Thread(target=later)
        waiting.start()
        self.assertIsNone(phone.walk(limit=20))
        waiting.join()
        self.assertEqual(phone.did, [('picture', 'map'), ('broken', ''), ('finish', '')])
        self.assertEqual([(self.folder / f'{n:03}.done').read_text() for n in (1, 2, 3)], ['yes', 'no', 'yes'])

    def test_says_when_the_app_closes_or_never_ends(self):
        self.assertEqual(Pretended(self.folder, lives=False).walk(limit=5), 'THE APP CLOSED BY ITSELF')
        self.assertEqual(Pretended(self.folder).walk(limit=.1), 'OUT OF TIME')

    def test_stops_when_the_mac_no_longer_sees_the_phone(self):
        phone = Pretended(self.folder)
        for number, name in enumerate(['dark'] * 3 + ['map'] + ['dark'] * 5):
            self.ask(number, 'picture', name)
        self.assertEqual(phone.walk(limit=20), simulators.BLIND)
        self.assertEqual(len(phone.did), 8)

    def test_a_name_never_leaves_the_folder(self):
        phone = simulators.Phone.__new__(simulators.Phone)
        with mock.patch.object(simulators, 'simctl') as simctl:
            self.assertFalse(phone.do('picture', '../../other'))
        simctl.assert_not_called()


class Hearing(unittest.TestCase):
    def test_only_the_voices_of_people(self):
        self.assertEqual(simulators.voices(
            'Bells               en_US    # Hello! My name is Bells.\n'
            'Eddy (Spanish (Mexico)) es_MX    # ¡Hola! Me llamo Eddy.\n'
            'Mónica              es_ES    # ¡Hola! Me llamo Mónica.\n'),
            [('Eddy (Spanish (Mexico))', 'es_MX'), ('Mónica', 'es_ES')])

    def test_the_voice_stays_the_same_among_pauses_and_noise(self):
        with tempfile.TemporaryDirectory() as folder:
            voice, copy = Path(folder) / 'voice.wav', Path(folder) / 'copy.wav'
            spoken = array.array('h', [8000, -8000] * 4000)
            with wave.open(str(voice), 'wb') as file:
                file.setparams((1, 2, 16000, 0, 'NONE', ''))
                file.writeframes(spoken.tobytes())
            for noise in (0, .3):
                with wave.open(str(simulators.around(voice, copy, noise))) as file:
                    heard = array.array('h', file.readframes(file.getnframes()))
                self.assertEqual(len(heard), 24000)
                far = [abs(a - b) for a, b in zip(heard, array.array('h', bytes(16000)) + spoken + array.array('h', bytes(16000)))]
                self.assertAlmostEqual((sum(x * x for x in far) / len(far)) ** .5, 8000 * noise, delta=100)


class Listener(unittest.TestCase):
    """What the phone wrote down while the guide of a place sounded, from second 1000 on."""
    def judged(self, closes=('place', 'leave'), options=0x29, silent=(), deaf=(), missed=''):
        app, now, sound = [{'what': 'session', 'open': True, 'options': options, 'at': 1000}], 1000, ['before' not in silent]
        for event in ('turn', 'error', 'covered', 'place', 'leave'):
            app.append({'what': 'leave' if event == 'leave' else 'during', 'at': now, 'guide': now - 1000,
                        **({} if event == 'leave' else {'event': event})})
            if event in closes:
                app.append({'what': 'session', 'open': False, 'options': options, 'at': now + .5})
            if event not in deaf:
                app.append({'what': 'listener', 'type': 'ready', 'at': now + 1})
            now += 2
            if event != 'leave':
                app.append({'what': 'after', 'event': event, 'at': now, 'guide': now - 1000})
            sound += [event not in silent]
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            (folder / 'app.log').write_text('\n'.join(
                ['not one of its lines', *(json.dumps(x, sort_keys=True) for x in app)]))
            simulators.hum(folder / 'guide.wav', 2)
            with wave.open(str(folder / 'guide.wav')) as file:
                note = file.readframes(file.getnframes())
            (folder / 'sound.txt').write_text('998.0\n')
            (folder / 'deaf.txt').write_text(missed)
            (folder / 'sound.pcm').write_bytes(b''.join(note if x else bytes(len(note)) for x in sound))
            lines, code = simulators.waited(folder)
            (folder / 'sound.txt').unlink()
            self.assertEqual(sum('was not recorded' in x for x in simulators.waited(folder)[0]), 3 - len(deaf))
            return lines, code

    def test_well_when_nothing_else_loses_its_sound(self):
        lines, code = self.judged()
        self.assertEqual((code, lines[-1], sum(x.startswith('ok ') for x in lines)), (0, 'ALL WELL', 7), lines)
        self.assertEqual(sum('closed 0 times under the guide, which was silent 0.00 s' in x for x in lines), 3, lines)

    def test_a_mac_that_was_not_recording_says_nothing_about_the_guide(self):
        lines, code = self.judged(silent=('before', 'turn', 'error'))
        self.assertEqual((code, sum('was not recorded' in x for x in lines)), (0, 2), lines)
        self.assertEqual(self.judged(silent=('before', 'turn'), closes=('turn', 'place', 'leave'))[1], 1)

    def test_a_mac_that_goes_deaf_for_a_moment_only_answers_for_the_rest(self):
        silent = {'silent': ('turn', 'error')}  # from 1000 to 1004
        lines, code = self.judged(**silent, missed='900.0 901.0\n1000.0 1004.0\n')
        self.assertEqual((code, sum('was not recorded' in x for x in lines)), (0, 2), lines)
        lines, code = self.judged(**silent, missed='1000.0 1003.0\n')
        self.assertEqual((code, [x.split()[1] for x in lines if x.startswith('BAD')]), (1, ['error']), lines)
        self.assertIn('was silent 1.00 s', lines[1])

    def test_not_well_when_somebody_does(self):
        for wrong, name in (({'closes': ('turn', 'place', 'leave')}, 'turn'), ({'closes': ('error', 'place', 'leave')}, 'error'),
                            ({'silent': ('covered',)}, 'covered'), ({'closes': ('leave',)}, 'place'), ({'closes': ('place',)}, 'leave'),
                            ({'deaf': ('turn',)}, 'turn'), ({'options': 0x28}, 'music'), ({'options': 0x2d}, 'headset')):
            lines, code = self.judged(**wrong)
            self.assertEqual((code, [x.split()[1] for x in lines if x.startswith('BAD')]), (1, [name]), lines)

    def test_in_the_whole_app_his_ear_never_closes_the_sound_under_a_guide(self):
        for closes, code in (([], 0), ([990, 1100], 0), ([1020], 1)):  # before it, after it and under it
            with tempfile.TemporaryDirectory() as name, mock.patch.object(simulators, 'WORK', Path(name)), \
                    mock.patch.object(simulators, 'must'):
                phone = Pretended(Path(name))
                phone.private, phone.log = Path(name), Path(name) / 'app.log'

                def walk():
                    self.assertIn('guide', (phone.folder / 'outside').read_text())
                    self.assertTrue(os.environ['SIMCTL_CHILD_DYLD_INSERT_LIBRARIES'].endswith('ear.dylib'))
                    phone.log.write_text('\n'.join(['words of the app'] + [
                        json.dumps({'at': at, 'open': False, 'what': 'session'}) for at in closes]))

                phone.walk, step = walk, {**STEP, 'name': 'guide', 'sounds': [1000000, 1045000, 1051000]}
                self.assertIsNone(simulators.guide(phone))
                simulators.under(step, phone)
            self.assertNotIn('SIMCTL_CHILD_DYLD_INSERT_LIBRARIES', os.environ)
            self.assertEqual(simulators.summary({**REPORT, 'steps': [step]})[1], code, closes)

    def test_in_the_whole_app_only_a_mac_that_was_recording_misses_the_guide(self):
        for first, before, after, code in ((9000, 9000, 9000, 0), (9000, 9000, 0, 1), (0, 0, 0, 0), (9000, 0, 0, 0)):
            with tempfile.TemporaryDirectory() as name:
                phone, step = mock.Mock(private=Path(name), log=Path(name) / 'app.log'), {**STEP, 'sounds': [1000000, 1004000, 1006000]}
                phone.log.write_text('')
                (phone.private / 'sound.txt').write_text('1000.0\n')
                (phone.private / 'sound.pcm').write_bytes(array.array('h', [first] * 32000 + [before] * 32000 + [after] * 32000).tobytes())
                simulators.under(step, phone)
            self.assertEqual(simulators.summary({**REPORT, 'steps': [step]})[1], code, (first, before, after))

    def test_not_well_when_nobody_saw_it(self):
        with tempfile.TemporaryDirectory() as folder:
            lines, code = simulators.waited(Path(folder), 'The phone did not start')
        self.assertEqual((code, sum(x.startswith('BAD') for x in lines)), (1, 7), lines)
        self.assertIn('The phone did not start', lines[-1])


class Result(unittest.TestCase):
    def test_well_only_when_everything_was(self):
        self.assertEqual(simulators.summary(REPORT)[1], 0)
        for wrong in ({**REPORT, 'finished': False}, {**REPORT, 'steps': [{**STEP, 'ok': False, 'problem': 'x'}]},
                      {**REPORT, 'errors': [{'error': 'x', 'times': 2, 'step': 'map', 'stack': ''}]}, None):
            self.assertEqual(simulators.summary(wrong)[1], 1)
        self.assertEqual(simulators.summary(REPORT, 'OUT OF TIME')[1], 1)
        self.assertEqual([simulators.summary({**REPORT, 'collisions': n})[1] for n in (0, 2)], [0, 1])

    def test_finds_the_report_of_the_app_that_closed_and_not_another(self):
        with tempfile.TemporaryDirectory() as name, mock.patch.object(Path, 'home', return_value=Path(name)):
            folder = Path(name) / 'Library/Logs/DiagnosticReports/Retired'
            folder.mkdir(parents=True)
            (folder / 'Runner-1.ips').write_text('{"name":"Runner"}\n{ "pid" : 77123 }')
            self.assertFalse(simulators.crash_report(77, Path(name), limit=.1))
            self.assertTrue(simulators.crash_report(77123, Path(name), limit=5))
            self.assertIn('77123', (Path(name) / 'crash.ips').read_text())

    def test_a_mouth_that_moves_in_silence_is_not_well(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            self.assertIsNone(simulators.heard(folder, 1001, 1002))
            (folder / 'sound.txt').write_text('1000.0\n')
            (folder / 'sound.pcm').write_bytes(array.array('h', [0] * 16000 + [9000, -9000] * 8000 + [0] * 16000).tobytes())
            loud, half, quiet = (simulators.heard(folder, *x) for x in ((1001, 1002), (1000.5, 1001.5), (1002, 1003)))
            (folder / 'deaf.txt').write_text('1000.0 1001.0\n1002.0 1003.0\n')  # then this Mac was not hearing
            missed = [simulators.heard(folder, *x) for x in ((1000.5, 1001.5), (1002, 1003))]
        self.assertEqual((loud, half, quiet, missed), (1, .5, 0, [1, None]))
        for share, code, note in ((loud, 0, 0), (quiet, 1, 0), (None, 0, 1)):
            lines, result = simulators.summary({**REPORT, 'steps': [{**STEP, 'heard': share}]})
            self.assertEqual((result, sum('did not record the sound' in x for x in lines)), (code, note))

    def test_the_public_log_has_no_words_of_the_app(self):
        report = {**REPORT, 'steps': [{**STEP, 'ok': False, 'problem': 'private words'}],
                  'errors': [{'error': 'private words', 'times': 1, 'step': 'map', 'stack': 'private words'}]}
        self.assertNotIn('private words', '\n'.join(simulators.summary(report)[0]))
        self.assertIn('private words', '\n'.join(simulators.summary(report, private=True)[0]))


if __name__ == '__main__':
    unittest.main()
