import array
import json
import os
from pathlib import Path
import re
import tempfile
import types
import unittest
from unittest.mock import patch
import wave

import android_matrix as matrix
import android_matrix_phone as driver
import android_matrix_sound as sound
import native_qa
from native_qa import Node, PACKAGE

HERE = Path(__file__).parent
WORKFLOW = (HERE.parent / '.github/workflows/android-matrix.yml').read_text(encoding='utf-8')
OWNER = {'GITHUB_ACTOR_ID': matrix.OWNER_ID, 'GITHUB_REPOSITORY': 'Ahgarzon/tm-apk'}
COMMIT = {'source_commit': 'a'*40}


def node(label='', box=(0, 0, 100, 100), kind='View', package=PACKAGE, id='', text='', tip='', hint='',
         enabled=True, checked=False, touch=True, window=1):
    return Node(window, kind, package, id, text, label, hint, tip, enabled, checked, touch, box)


PORTRAIT = node('Boro. Toca a Boro y pregúntale lo que quieras', (590, 1000, 798, 1224))
BAR = node('Boro · Escuchando\nBoro\nEscuchando', (300, 1700, 400, 1800))
MAP = [node('Taxi', (10, 1500, 110, 1600)), PORTRAIT, BAR]
CHAT = [node('Volver', (10, 50, 110, 150)), node(kind='EditText', hint='Pregúntale a Boro', box=(100, 1700, 600, 1790)),
        node(tip='Enviar', box=(620, 1700, 716, 1790))]
PRIVACY = [node(kind='CheckBox', box=(50, 900, 100, 950)), node('ACEPTAR Y CONTINUAR', enabled=False)]
ACCEPTED = [node(kind='CheckBox', checked=True), node('ACEPTAR Y CONTINUAR')]


def dialog(name, package='com.google.android.permissioncontroller'):
    return node(name, package=package, id='com.android.permissioncontroller:id/'+name, kind='Button')


class FakePhone:
    """Shows one screen after another; the last one stays until something is touched. Its clock runs only when
    somebody looks or waits."""

    def __init__(self, *screens, touched=None):
        self.screens, self.after, self.touched, self.now = list(screens), touched, [], 0
        self.accept = True

    def look(self):
        self.now += 1
        return self.screens.pop(0) if len(self.screens) > 1 else self.screens[0]

    until = native_qa.Phone.until

    def tap(self, node):
        self.touched.append(node.label or node.kind)
        self.screens = [self.after] if self.after else self.screens

    def press(self, node):
        self.tap(node)

    def close(self):
        self.touched.append('new reader')

    def ask(self, *args, **_):
        self.touched.append(args[-1])
        return b''

    def stand_in_popayan(self):
        pass

    def __enter__(self):
        self.clock = patch.multiple(native_qa.time, monotonic=lambda: self.now, sleep=self.wait)
        self.clock.start()
        return self

    def wait(self, seconds):
        self.now += seconds

    def __exit__(self, *_):
        self.clock.stop()


class Request(unittest.TestCase):
    def test_only_the_owner_asks_and_for_one_thing(self):
        plan = matrix.check_request(OWNER, COMMIT)
        self.assertEqual((plan['guide'], plan['question'], plan['update_from'], plan['devices']),
                         ('Boro', True, 98, list(matrix.DEVICES)))
        for environ in ({**OWNER, 'GITHUB_ACTOR_ID': '1'}, {**OWNER, 'GITHUB_REPOSITORY': 'other/tm-apk'}, {}):
            with self.subTest(environ=environ), self.assertRaises(ValueError):
                matrix.check_request(environ, COMMIT)
        for asked in ({}, {'source_commit': 'a'*39}, {**COMMIT, 'apk_run': '123456'}, {'apk_run': '12; rm'},
                      {'published_candidate': 'descarga-android-96'}, {**COMMIT, 'guide': 'Nadia'},
                      {**COMMIT, 'devices': 'android-5'}, {**COMMIT, 'update_from': '../1'}, {**COMMIT, 'other': 1},
                      {'published_candidate': 'a/../../b', 'published_public': 'descarga-android-94'},
                      {'published_candidate': 'descarga-android-99', 'published_public': 'descarga-android'}):
            with self.subTest(asked=asked), self.assertRaises(ValueError):
                matrix.check_request(OWNER, asked)

    def test_the_earlier_version_is_waited_for_with_the_guide_it_had(self):
        for asked, guide in (({**COMMIT, 'update_from': '95'}, 'Jarvis'), ({**COMMIT, 'update_from': '98'}, 'Boro'),
                             ({'apk_run': '51315661779'}, 'Boro'),
                             ({'published_candidate': 'descarga-android-98', 'published_public': 'descarga-android-94'}, 'Jarvis'),
                             ({'published_candidate': 'descarga-android-99', 'published_public': 'descarga-android-98'}, 'Boro')):
            with self.subTest(asked=asked):
                self.assertEqual(matrix.check_request(OWNER, asked)['guide_before'], guide)

    def test_the_request_kept_in_the_repository_is_valid(self):
        matrix.check_request(OWNER, json.loads(matrix.REQUEST.read_text(encoding='utf-8')))

    def test_the_phones_cover_what_was_asked(self):
        phones = matrix.DEVICES.values()
        self.assertEqual({row['api'] for row in phones}, {24, 26, 28, 30, 31, 33, 34, 35, 36})
        self.assertIn(320, {row['width'] for row in phones})
        self.assertTrue(any(row['width'] >= 600 for row in phones))
        for name, values in (('accept', {True, False}), ('dark', {True, False}), ('language', {'es-CO', 'en-US', 'fr-FR'}),
                             ('buttons', {True, False})):
            self.assertEqual({row[name] for row in phones}, values)
        # From Android 15 on the bar of the three buttons is painted by Android, and by day and by night in another colour.
        self.assertEqual({row['dark'] for row in phones if row['buttons'] and row['api'] >= 35}, {True, False})
        self.assertGreaterEqual(sum(row['accept'] and row['language'] == 'es-CO' for row in phones), 5)  # they call him
        self.assertTrue(any(row['memory'] == 2048 for row in phones) and any(row['letters'] > 1 for row in phones))
        for row in phones:
            self.assertRegex(row['question'], r'^[A-Za-z ]+$')  # what `input text` can type

    def test_the_workflow_is_free_bounded_and_keeps_its_secrets(self):
        self.assertIn('max-parallel: 8', WORKFLOW)
        self.assertEqual(set(re.findall(r'runs-on: (\S+)', WORKFLOW)), {'ubuntu-24.04'})
        self.assertIn("github.actor_id == '"+matrix.OWNER_ID+"'", WORKFLOW)
        self.assertEqual(set(re.findall(r'retention-days: (\d+)', WORKFLOW)), {'3'})
        for action in re.findall(r'uses: (\S+)', WORKFLOW):
            self.assertRegex(action, r'@[0-9a-f]{40}$')
        self.assertNotIn('ORIGINAL_SIGNING', WORKFLOW)
        self.assertNotIn('secrets.', WORKFLOW[WORKFLOW.index('\n  table:'):])
        self.assertNotIn('${{ inputs.', WORKFLOW)  # what somebody writes never becomes a command


class Sealing(unittest.TestCase):
    def test_another_run_has_another_key(self):
        self.assertNotEqual(matrix.sealing_key('secret', '1'), matrix.sealing_key('secret', '2'))
        for secret, run in (('', '1'), ('secret', '1; ls')):
            with self.assertRaises(ValueError):
                matrix.sealing_key(secret, run)

    def test_the_apk_comes_back_whole_and_only_with_its_key(self):
        with tempfile.TemporaryDirectory() as folder:
            plain, sealed, back = (Path(folder) / name for name in ('a', 'b', 'c'))
            plain.write_bytes(os.urandom(5000))
            matrix.seal(plain, sealed, 'one')
            matrix.open_sealed(sealed, back, 'one')
            self.assertEqual(plain.read_bytes(), back.read_bytes())
            self.assertNotIn(plain.read_bytes()[:64], sealed.read_bytes())
            try:
                matrix.open_sealed(sealed, back, 'two')
            except ValueError:
                pass
            else:  # one wrong key in 256 ends well for openssl, with other bytes
                self.assertNotEqual(plain.read_bytes(), back.read_bytes())


class Screens(unittest.TestCase):
    def test_every_permission_is_answered_as_that_phone_says(self):
        both = [dialog('permission_deny_button'), dialog('permission_allow_foreground_only_button'),
                dialog('permission_allow_one_time_button')]
        self.assertEqual(native_qa.asked(both, True), ('permission-accepted', both[1]))
        self.assertEqual(native_qa.asked(both, False), ('permission-refused', both[0]))
        google = node('OK', package='com.google.android.gms', id='android:id/button1')
        self.assertEqual(native_qa.asked([google], True)[0], 'google-location-accepted')
        self.assertIsNone(native_qa.asked([google], False))
        self.assertEqual(native_qa.asked(PRIVACY)[0], 'privacy-read')
        self.assertEqual(native_qa.asked(ACCEPTED)[0], 'privacy-accepted')
        self.assertEqual(native_qa.asked(PRIVACY[1:])[0], 'privacy-box-out-of-sight')
        self.assertIsNone(native_qa.asked(MAP))

    def test_the_map_and_the_chat_are_told_apart(self):
        search = node(kind='EditText', hint='Buscar', box=(50, 100, 700, 180))
        self.assertEqual(native_qa.on_map(MAP, 'Boro'), ([PORTRAIT], [BAR]))
        self.assertEqual(native_qa.writing_field(CHAT).hint, 'Pregúntale a Boro')
        for other in ([search, *MAP], [node('Volver'), search], [node('Boro. Toca para hablar'), search, node('Enviar', package='com.other')]):
            self.assertIsNone(native_qa.writing_field(other))  # the list of cities has a field to search too
        self.assertEqual(native_qa.on_map([node('Barrio Boro'), node('Boro. x', package='com.other')], 'Boro'), ([], []))

    def test_a_button_that_only_has_a_tip_has_a_name_on_every_android(self):
        self.assertEqual([node(tip='Enviar').label, node('\nEnviar').label], ['Enviar']*2)

    def test_the_old_name_is_found_wherever_it_is(self):
        for old in (node('Habla con Jarvis'), node(tip='JARVIS'), node(kind='EditText', hint='Pregunta a Jarvis')):
            self.assertEqual(len(native_qa.other_name([*MAP, old], 'Boro')), 1)
            self.assertEqual(native_qa.other_name([old], 'Jarvis'), [])
        self.assertEqual(native_qa.other_name([node('Jarvis', package='com.other')], 'Boro'), [])

    def test_a_late_privacy_notice_is_still_answered(self):
        allow = [dialog('permission_allow_button')]
        with FakePhone(MAP, MAP, allow, PRIVACY, ACCEPTED, MAP) as phone:
            self.assertEqual(native_qa.reach_map(phone, 'Boro'),
                             ['permission-accepted', 'privacy-read', 'privacy-accepted'])

    def test_a_small_screen_scrolls_to_the_box_of_the_privacy_notice(self):
        with FakePhone(PRIVACY[1:], PRIVACY, ACCEPTED, MAP) as phone:
            self.assertEqual(native_qa.reach_map(phone, 'Boro'),
                             ['privacy-box-out-of-sight', 'privacy-read', 'privacy-accepted'])
            self.assertEqual(phone.touched, ['400', 'CheckBox', 'ACEPTAR Y CONTINUAR'])

    def test_an_app_that_never_takes_a_no_is_told_and_silenced(self):
        refuse = dialog('permission_deny_button')
        ask = [node(text='Location?', id='com.android.packageinstaller:id/permission_message'), refuse]
        again = [*ask, node(id='com.android.packageinstaller:id/do_not_ask_checkbox', kind='CheckBox')]
        other = [node(text='Microphone?', id='com.android.packageinstaller:id/permission_message'), refuse]
        with FakePhone(ask, other, again, MAP) as phone:
            phone.accept = False
            self.assertEqual(native_qa.reach_map(phone, 'Boro', fresh=False), ['permission-refused']*3)
        with FakePhone(ask, again, again, again, MAP) as phone:
            phone.accept = False
            self.assertEqual(native_qa.reach_map(phone, 'Boro', fresh=False).count('permission-asked-too-much'), 2)

    def test_a_map_without_the_guide_is_never_good(self):
        for screen in ([node('Taxi')], [], [node('Jarvis · Escuchando')]):
            with FakePhone(screen) as phone, self.assertRaisesRegex(RuntimeError, 'not on the map'):
                native_qa.reach_map(phone, 'Boro')

    def test_a_page_of_the_settings_is_closed(self):
        with FakePhone(*[[node('Ajustes', package='com.android.settings')]]*8, MAP) as phone:
            self.assertIn('another-app-closed', native_qa.reach_map(phone, 'Boro', fresh=False))
            self.assertEqual(phone.touched, ['new reader', 'KEYCODE_BACK'])

    def test_somebody_left_at_the_home_screen_opens_the_app_again(self):
        # What Android 15 and 16 did: their window of permissions froze, or stayed when the app had been closed.
        home = [node('Gmail', package='com.google.android.apps.nexuslauncher')]
        with FakePhone(home) as phone:
            self.assertEqual(native_qa.reach_map(phone, 'Boro', fresh=False, reopen=lambda: phone.tap(home[0])
                                                 or phone.screens.__setitem__(slice(None), [MAP])),
                             ['another-app-closed', 'opened-again'])
            self.assertEqual(phone.touched, ['new reader', 'KEYCODE_BACK', 'new reader', 'Gmail'])
            self.assertLess(phone.now, 60)
        with FakePhone(home) as phone, self.assertRaisesRegex(RuntimeError, 'not on the map'):
            native_qa.reach_map(phone, 'Boro', fresh=False)  # a release does not get a second chance
        self.assertEqual([driver.opened_again(met) for met in (['opened-again'], ['another-app-closed'])],
                         [', y hubo que volver a abrirla', ''])

    def test_a_question_that_takes_to_close_is_touched_once(self):
        allow = [dialog('permission_allow_button')]
        with FakePhone(allow, allow, allow, MAP, CHAT) as phone:
            native_qa.Phone.press(phone, allow[0])
            self.assertEqual((phone.touched, phone.look()), (['permission_allow_button'], CHAT))
        # Android 11: the notice was still going down, and a second tap opened the passport that was behind.
        lower = [allow[0]._replace(box=(0, 900, 100, 950))]
        with FakePhone(allow, lower, [], lower, MAP, CHAT) as phone:
            native_qa.Phone.press(phone, allow[0])
            self.assertEqual((phone.touched, phone.look()), (['permission_allow_button'], CHAT))

    def test_a_chat_opened_by_mistake_is_closed(self):
        with FakePhone(CHAT, MAP) as phone:
            self.assertEqual(native_qa.reach_map(phone, 'Boro', fresh=False), ['chat-closed'])
            self.assertEqual(phone.touched, ['KEYCODE_BACK'])

    def test_a_release_needs_his_portrait_his_chat_and_one_name(self):
        with FakePhone(MAP, touched=CHAT) as phone:
            native_qa.meet_guide(phone, 'Boro')
            self.assertEqual(phone.touched, [PORTRAIT.label])
        with FakePhone([node('Taxi'), BAR]) as phone, self.assertRaisesRegex(RuntimeError, 'not on the map'):
            native_qa.meet_guide(phone, 'Boro')
        with FakePhone(MAP) as phone, self.assertRaisesRegex(RuntimeError, 'did not open'):
            native_qa.meet_guide(phone, 'Boro')
        with FakePhone(MAP, touched=[*CHAT, dialog('permission_allow_foreground_only_button')]) as phone:
            with self.assertRaisesRegex(RuntimeError, 'did not open'):  # it stays behind the question for ever
                native_qa.meet_guide(phone, 'Boro')
            self.assertGreater(phone.touched.count('permission_allow_foreground_only_button'), 10)
        for before, after in ((MAP, [*CHAT, node('Soy Jarvis')]), ([*MAP, node('Llama a Jarvis')], CHAT)):
            with FakePhone(before, touched=after) as phone, self.assertRaisesRegex(RuntimeError, 'still calls'):
                native_qa.meet_guide(phone, 'Boro')


class Checks(unittest.TestCase):
    def test_a_control_under_his_portrait_is_found(self):
        zoom = node('Acercar', (700, 1100, 780, 1180))
        screen = node('', (0, 0, 800, 1900))
        around = node('', (500, 900, 800, 1300))
        self.assertEqual(driver.covered([*MAP, screen, around], 'Boro', 800), [])
        self.assertEqual(driver.covered([*MAP, screen, zoom], 'Boro', 800), ['Acercar 100 %'])
        self.assertEqual(driver.covered([*MAP, node('Rótulo', (700, 1100, 780, 1180), touch=False)], 'Boro', 800), [])

    def test_what_cannot_be_reached_sideways_is_found(self):
        self.assertEqual(driver.outside(CHAT, 1800, 800), ['Pregúntale a Boro', 'Enviar'])
        self.assertEqual(driver.outside(CHAT, 800, 1800), [])

    def test_the_phone_is_turned_many_times_with_the_keyboard_open(self):
        # Turned once in each visit, the app that closed was seen in 3 of 43.
        with FakePhone(CHAT) as phone:
            phone.shell = phone.touched.append
            driver.turn_while_writing(types.SimpleNamespace(phone=phone, chat=lambda nodes: nodes[1]))
        field, *turns = phone.touched
        self.assertEqual(field, CHAT[1].label)
        self.assertEqual([turn[-1] for turn in turns], ['1', '0']*10)

    def test_a_freeze_of_android_itself_is_told_from_one_of_the_app(self):
        app = 'Subject: Input dispatching timed out (com.gopluss.tourmapsgo)\nCmd line: com.gopluss.tourmapsgo\n'
        android = 'Subject: Blocked in handler on foreground thread (android.fg) for 15s\n\nCmd line: system_server\n'
        with tempfile.TemporaryDirectory() as folder, patch.object(driver.b, 'LOG', Path(folder)), \
                patch.object(driver, 'OUT', Path(folder) / 'out'):
            driver.OUT.mkdir()
            (Path(folder) / 'phone.log').write_text('log')
            (Path(folder) / 'threads-0.txt').write_text(app)
            self.assertFalse(driver.android_froze())
            (Path(folder) / 'threads-1.txt').write_text(android)
            (driver.OUT / '01-mapa.png').write_bytes(b'x')
            self.assertTrue(driver.android_froze())
            driver.put_aside()
            self.assertFalse(driver.android_froze())
            self.assertEqual(sorted(file.name for file in (Path(folder) / 'antes').iterdir()),
                             ['01-mapa.png', 'phone.log', 'threads-0.txt', 'threads-1.txt'])

    def test_a_run_without_a_question_can_pass(self):
        with FakePhone(CHAT) as phone, patch.object(driver, 'write'):
            visit = driver.Visit(phone, 'x', {'question': 'Que visitar'}, {'guide': 'Boro', 'question': False})
            visit.picture = lambda _: None
            driver.ask_guide(visit)
        checks = {**{name: {'good': True} for name in matrix.COLUMNS if name not in ('responde', 'habla')}, **visit.result['checks']}
        self.assertEqual(matrix.verdict({'checks': checks}), [])
        self.assertNotIn('Enviar', phone.touched)

    def test_a_freeze_that_android_is_still_writing_down_counts(self):
        # Android 14: the log was read while Android was taking the threads of the app, before the line that says so.
        with tempfile.TemporaryDirectory() as folder, patch.object(driver.b, 'LOG', Path(folder)), FakePhone([]) as phone:
            phone.shell = lambda *_, **__: ''
            phone.ask = lambda *_, **__: f"ActivityManager: {'ANR in ' if phone.now >= 15.4 else ''}{PACKAGE}\n".encode()
            visit = driver.Visit(phone, 'x', {}, {'guide': 'Boro'})
            driver.health(visit)
        self.assertIs(visit.result['checks']['sin-bloqueos']['good'], False)

    def test_sound_is_told_from_silence(self):
        self.assertEqual(driver.loud(array.array('h', [0]*16000+[3000, -3000]*8000).tobytes()+b'\0'), 1.0)
        self.assertEqual(driver.loud(b''), 0)

    def test_the_messages_for_the_emulator_are_the_ones_of_its_door(self):
        self.assertEqual(sound.FORMAT, b'\x08\x80\x7d\x18\x01')
        packet = sound.field(1, sound.FORMAT) + sound.field(2, 1766466000000000) + sound.field(3, b'ab'*200)
        self.assertEqual(sound.samples(packet), b'ab'*200)
        self.assertEqual(sound.samples(sound.field(1, sound.FORMAT)), b'')

    def test_a_recording_is_said_whole_between_two_silences(self):
        self.assertEqual(len(driver.VOICES), 4)
        for voice in driver.VOICES:
            with wave.open(str(voice)) as file:
                self.assertEqual((file.getframerate(), file.getnchannels(), file.getsampwidth()), (sound.RATE, 1, 2))
                whole = file.readframes(file.getnframes())
            self.assertGreater(driver.loud(whole), .2)
            said = b''.join(map(sound.samples, sound.speech(str(voice))))
            self.assertEqual(said, bytes(sound.RATE)+whole+bytes(2*sound.RATE))

    def test_an_answer_is_in_the_chat_or_beside_the_walk_that_he_draws(self):
        send, question = node('Enviar'), 'Como llego al Puente del Humilladero'
        said = node('El Puente del Humilladero queda a 4 minutos a pie')
        busy = node('Enviar', enabled=False)
        self.assertEqual(driver.answer([send, node(question), said], {send.label}, question), said.label)
        self.assertEqual(driver.answer([node('Tu ruta en TourMaps'), said], {send.label}, question), said.label)
        for early in ([busy, said], [send, node(question)], [said], [send, node(said.label, package='com.other')]):
            self.assertIsNone(driver.answer(early, {send.label}, question))
        self.assertIsNone(driver.answer([send, said], {said.label}, question))

    def test_a_map_still_to_be_drawn_is_black(self):
        size = (40).to_bytes(4, 'little')+(3000).to_bytes(4, 'little')
        dark, light = b'\0\0\0\xff'*60000, b'\xf0\xf0\xf0\xff'*60000
        for head in (size+bytes(4), size+bytes(8)):  # Android 9 added one more number
            self.assertAlmostEqual(driver.black(head+dark+light), .5, places=1)
            self.assertEqual(driver.black(head+light+light), 0)
        self.assertEqual(driver.black(b''), 1)

    def test_the_voice_of_the_phone_is_not_his_own(self):
        visit, seen = types.SimpleNamespace(sound=True, pid=lambda: '6544'), '12-23 09:30:49.000'
        waiting = '12-23 09:30:09.979   622  2609 D NuPlayerDriver: NuPlayerDriver(0x7b62) created, clientPid(6544)\n'
        for log in ('I GoogleTTSServiceImpl: TTS dispatch: es-us', 'I TTS     : Synthesis request for locale spa-USA',
                    'I NetworkSynthesizer: Changing network TTS locale'):
            self.assertEqual(driver.whose_voice(visit, 4.5, waiting+log, seen), (True, '4.5 s, con la voz del teléfono'))
        for own in ('12-23 09:30:46.064   622  2609 D NuPlayerDriver: NuPlayerDriver(0x7b63) created, clientPid(6544)',
                    '12-23 09:30:52.106  1395  6256 D NuPlayerDriver: notifyListener_l(0xf0a2), (1, 0, 0), loop setting(0, 0)'):
            self.assertEqual(driver.whose_voice(visit, 4.5, waiting+own, seen), (True, '4.5 s, con su propia voz'))
            self.assertEqual(driver.whose_voice(visit, 4.5, waiting+own+'\nTTS dispatch', seen),
                             (True, '4.5 s, con su propia voz y también la del teléfono'))
            self.assertIsNone(driver.whose_voice(visit, .4, waiting+own+' pcm_writei failed'*9, seen)[0])
            self.assertFalse(driver.whose_voice(visit, .4, waiting+own, seen)[0])
        for log in (waiting, '12-23 09:30:50.788   461   960 D NuPlayerDriver: NuPlayerDriver(0xedc8) created, clientPid(3223)'):
            self.assertEqual(driver.whose_voice(visit, 1.5, log, seen), (False, 'no leyó la respuesta'))
        self.assertIsNone(driver.whose_voice(types.SimpleNamespace(sound=None), 0, '', seen)[0])

    def test_the_apologies_of_the_app_are_not_answers(self):
        for text in ('Boro no está disponible en este momento. Inténtalo en unos minutos',
                     'The connection to Boro dropped. Check your internet and ask me again.',
                     'La réponse a pris plus de temps que prévu et n’est pas arrivée.'):
            self.assertTrue(driver.PROBLEM.search(text), text)
        self.assertIsNone(driver.PROBLEM.search('La Torre del Reloj se terminó en 1682 y es el símbolo de Popayán.'))

    def test_what_the_app_says_that_broke_is_counted_without_its_words(self):
        head = '12-22 10:00:00.000  99  99 '
        log = '\n'.join([head+'E flutter : [ERROR:flutter/runtime/dart_vm_initializer.cc(40)] Unhandled Exception: '
                         'StateError: private words', head+'I flutter : #0      State.build (package:x/main.dart:1)',
                         head+'I flutter : #1      other', head+'I flutter : Another exception was thrown: private',
                         head+'I flutter : 439 lugares cargados', head+'E OtherApp: Unhandled Exception: Boom'])
        self.assertEqual(driver.flutter_errors(log), {'StateError': 1, 'pila': 1, 'otro': 1})

    def test_a_native_crash_of_an_old_android_counts(self):
        text = '12-22 10:00:00.000 9 9 F DEBUG   : pid: 9, tid: 9, name: 1.ui  >>> com.gopluss.tourmapsgo <<<'
        self.assertTrue(native_qa.target_crash_output(text))
        self.assertFalse(native_qa.target_crash_output(text.replace('tourmapsgo', 'other')))


def screen(width, height, *pieces, more=0):
    """What screencap gives of a white screen with some boxes painted. Android 9 added one more number to its start."""
    dots = [[b'\xff'*4]*width for _ in range(height)]
    for (left, top, right, bottom), colour in pieces:
        for row in dots[top:bottom]:
            row[left:right] = [bytes((*colour, 255))]*(right-left)
    return b''.join(number.to_bytes(4, 'little') for number in (width, height, 1, *[0]*more))+b''.join(map(b''.join, dots))


class PhoneButtons(unittest.TestCase):
    BAR, BACK, HOME = (0, 60, 90, 80), (10, 60, 30, 80), (40, 60, 60, 80)

    def test_android_starts_with_the_buttons_of_that_phone(self):
        # Android 16 kept a bar of half the height, with the buttons cut, when it was told with the launcher already up.
        for buttons, mode in ((True, 'threebutton'), (False, 'gestural')):
            said = []
            phone = types.SimpleNamespace(ask=lambda *_, **__: b'', adb='', env={},
                                          shell=lambda command, said=said: said.append(command) or '0')
            with patch.multiple(driver, wait_until_booted=lambda *_, **__: None, wait_until_calm=lambda *_: 0), \
                    patch.object(driver.time, 'sleep'), patch.object(driver.threading, 'Thread'):
                driver.dress(phone, matrix.phone(36, 412, 915, 420, 'x', buttons=buttons), None)
            told = [command for command in said if 'navbar.' in command]
            self.assertEqual([command.rpartition('.')[2] for command in told], [mode])
            self.assertLess(said.index(told[0]), said.index('stop'))

    def look(self, bar, drawing, pictures=1, buttons=True, drawn_by='com.android.systemui'):
        """How a visit with that bar ends. The drawing of each button is smaller than what can be touched."""
        nodes = [node(package=drawn_by, id=drawn_by+':id/'+name, box=box)
                 for name, box in (('back', self.BACK), ('home', self.HOME), ('home_button', self.HOME))] if bar else [BAR]
        raw = screen(90, 80, (self.BAR, bar or (0, 0, 0)), *(((left+6, top+6, left+14, top+14), drawing)
                                                             for left, top, *_ in (self.BACK, self.HOME)))
        phone = types.SimpleNamespace(picture=lambda: b'', look=lambda: nodes, ask=lambda *_: raw)
        visit = driver.Visit(phone, 'x', {'buttons': buttons}, {'guide': 'Boro'})
        with tempfile.TemporaryDirectory() as folder, patch.object(driver.b, 'LOG', Path(folder)), \
                patch.object(driver.time, 'sleep'):
            for number in range(pictures):
                visit.picture(f'saludo-{number}')
        driver.buttons_in_sight(visit)
        return visit.result['checks']['botones']

    def test_the_difference_is_the_one_of_wcag(self):
        for more in (0, 1):
            raw = screen(30, 10, ((0, 0, 10, 10), (0, 0, 0)), ((10, 0, 20, 10), (119, 119, 119)), more=more)
            self.assertEqual([driver.contrast(raw, box) for box in ((5, 0, 25, 10), (15, 0, 25, 10), (20, 0, 30, 10))],
                             [21.0, 4.5, 1.0])
            self.assertIsNone(driver.contrast(raw, (25, 0, 35, 10)))
        self.assertIsNone(driver.contrast(b'', (0, 0, 10, 10)))

    def test_white_buttons_on_a_white_bar_fail(self):
        # What Android 98 did to Android 8, 11 and 12 once the chat had been opened, with the thin edge that Android draws.
        lost = self.look((255, 255, 255), (214, 214, 214), pictures=3)
        self.assertEqual(lost, {'good': False,
                                'detail': 'no se distinguen en 3 de 3 capturas, desde 01-saludo-0 (1.5 a 1)'})
        self.assertFalse(self.look((30, 30, 30), (0, 0, 0))['good'])  # dark ones on a dark bar

    def test_buttons_that_can_be_seen_pass_and_the_ones_that_never_came_do_not(self):
        for bar, drawing in (((0, 0, 0), (255, 255, 255)), ((250, 250, 250), (90, 90, 90))):
            self.assertEqual(self.look(bar, drawing), {'good': True, 'detail': ''})
        self.assertEqual(self.look(None, (0, 0, 0)), {'good': False, 'detail': 'no aparecieron'})
        self.assertIsNone(self.look(None, (0, 0, 0), buttons=False)['good'])

    def test_the_ones_that_the_launcher_draws_on_android_15_are_told_and_do_not_count(self):
        # Its colours by night, over the white of the app. Asking for dark ones did not move a point of the picture.
        launcher = 'com.google.android.apps.nexuslauncher'
        self.assertEqual(self.look((140, 141, 145), (197, 198, 208), drawn_by=launcher), {
            'good': None, 'detail': 'no se distinguen en 1 de 1 capturas, desde 01-saludo-0 (2.0 a 1). '
                                    'Los pinta el lanzador del teléfono, no la app'})
        self.assertEqual(self.look((0, 0, 0), (255, 255, 255), drawn_by=launcher), {'good': True, 'detail': ''})


class PhoneWithEars(FakePhone):
    """It opens the chat as many times as it is told, by screen, when somebody calls him there. The log is that of a call."""

    def __init__(self, hears, log=''):
        super().__init__([])
        self.hears, self.log, self.marked = dict(hears), log, False
        self.ask()

    def ask(self, *_, **__):  # the button to go back
        self.place, self.screens = 'mapa', [[*MAP, node('Ciudades')]]

    def tap(self, node):
        self.place, self.screens = node.label, [[node]]

    def say(self, _):
        if self.hears.get(self.place, 0) > 0:
            self.hears[self.place] -= 1
            self.screens = [CHAT]
        return '3.1'

    def shell(self, command, **_):
        # As Android 11 does: a line that repeats is not written again until somebody else writes one.
        marked, self.marked = self.marked, command.startswith('log -t ')
        return self.log if command.startswith('logcat') and marked else ''


class HisName(unittest.TestCase):
    # Lines of real phones: of Android 13, of Android 14, that writes it in another way, and of Android 16.
    LATE = ('W android.hardware.audio@7.1-impl.ranchu: TinyalsaSource::read:143 pcm_read was late delivering frames, inserting '
            '15000 us of silence\n')
    LATE_14 = LATE.replace('W android', 'D android').replace('pcm_read ', 'pcm_readi ').replace('15000', '16000')
    BROKEN = ("W android.hardware.audio@7.1-impl.ranchu: pcmRead:221 pcm_readi failed with 'cannot read/write stream data: I/O "
              "error' (-1)\n")

    def called(self, on_the_map, in_the_cities, log='', language='es-CO'):
        with PhoneWithEars({'mapa': on_the_map, 'Ciudades': in_the_cities}, log) as phone:
            visit = driver.Visit(phone, 'x', {'language': language, 'accept': True}, {'guide': 'Boro'})
            visit.sound, visit.picture = phone, lambda name: visit.result['pictures'].append(name)
            driver.call_by_name(visit)
        self.assertEqual(visit.result['pictures'].count('ciudades'), 1)
        return [(visit.result['checks'][check]['good'], visit.result['calls'].get(check))
                for check in ('oye-boro', 'en-otra-pantalla')]

    def test_every_call_is_counted_on_both_screens(self):
        self.assertEqual(self.called(4, 4), [(True, [4, 4, 0]), (True, [4, 4, 0])])

    def test_a_word_that_arrived_whole_and_was_not_answered_fails(self):
        for log in ('', 'W AudioFlinger: RecordThread: buffer overflow\n'*500):  # there it is the app that is late
            self.assertEqual(self.called(0, 0, log), [(False, [0, 4, 0]), (False, [0, 4, 0])])
            self.assertEqual(self.called(3, 4, log), [(False, [3, 4, 0]), (True, [4, 4, 0])])
        self.assertEqual(self.called(0, 4, language='en-US'), [(None, [0, 4, 0]), (True, [4, 4, 0])])  # not promised

    def test_a_word_cut_by_the_emulator_proves_nothing_against_the_app(self):
        for log, never in ((self.LATE, False), (self.LATE_14*26, False), (self.BROKEN*90, None), (self.LATE+self.BROKEN, None)):
            self.assertEqual(self.called(1, 4, log), [(True, [1, 4, 3]), (True, [4, 4, 0])])
            # Said again and never heard: he is deaf, unless the microphone of that emulator gives nothing at all.
            self.assertEqual(self.called(0, 0, log), [(never, [0, 8, 8])]*2)
            self.assertEqual(self.called(0, 0, log, language='en-US'), [(None, [0, 8, 8])]*2)


class Table(unittest.TestCase):
    def result(self, **changed):
        checks = {name: {'good': True, 'detail': ''} for name in matrix.COLUMNS}
        checks.update({name.replace('_', '-'): value for name, value in changed.items()})
        return {'name': 'android-16-normal', 'checks': {k: v for k, v in checks.items() if v}, 'memory_map': 300,
                'memory_public': 120, 'memory_chat': 380, 'answer': 'Hola | <b>'}

    def told(self, result):
        return matrix.table_text({'guide': 'Boro', 'devices': ['android-16-normal']}, {result['name']: result} if result else {})

    def test_only_a_complete_phone_passes(self):
        text, bad = self.told(self.result())
        self.assertEqual(bad, 0)
        self.assertIn('120 · 300 → 380 MB', text)
        self.assertIn('«Hola b »', text.replace('  ', ' '))
        self.assertEqual(self.told(self.result(oye_boro={'good': None, 'detail': 'sin micrófono'}))[1], 0)
        for broken in (self.result(gira={'good': False, 'detail': 'x'}), self.result(gira={'good': None, 'detail': ''}),
                       self.result(sin_cierres=None), self.result(habla=None)):
            self.assertEqual(self.told(broken)[1], 1)

    def test_a_phone_that_never_reported_is_not_forgotten(self):
        text, bad = self.told(None)
        self.assertEqual(bad, 1)
        self.assertIn('**falta**', text)

    def test_a_phone_that_is_no_longer_in_the_list_can_still_be_read(self):
        old = {**self.result(), 'name': 'android-14-grande-frances', 'device': matrix.phone(34, 448, 998, 320, 'Que visiter')}
        text, bad = matrix.table_text({'guide': '?', 'devices': [old['name']]}, {old['name']: old})
        self.assertEqual(bad, 0)
        self.assertIn('| android-14-grande-frances | 448×998 | acepta |', text)

    def test_it_says_on_how_many_phones_he_heard_his_name(self):
        phones = {name: {**self.result(oye_boro={'good': good, 'detail': ''}), 'calls': {'oye-boro': calls} if calls else {}}
                  for name, good, calls in zip(matrix.DEVICES, (True, True, False, None), ([4, 4], [3, 4, 1], [1, 4, 0], [0, 8, 8]))}
        text, bad = matrix.table_text({'guide': 'Boro', 'devices': [*phones, 'android-16-normal']}, phones)
        self.assertEqual(bad, 2)  # the one that did not hear and the one that never reported
        self.assertIn('en el mapa 8 de 20 veces (en 9 el emulador cortó la palabra), y bien en 2 de 5 teléfonos (1 mal, 2 sin '
                      'comprobar); en Ciudades 0 de 0 veces, y bien en 4 de 5 teléfonos (0 mal, 1 sin comprobar)', text)


if __name__ == '__main__':
    unittest.main()
