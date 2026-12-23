"""One phone of the matrix: TourMaps installed, used and updated on one emulator as a visitor would.

Nothing is published. The public log only gets fixed words. Pictures and the
result go to an artifact; the complete private log travels encrypted.
"""
import array
import contextlib
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
from xml.etree import ElementTree

import build as b
from android_matrix import DEVICES, open_sealed, sealing_key
from native_qa import (PACKAGE, SEND, Phone, asked, crash_labels, on_map, other_name, reach_map, screen_reader,
                       target_crash_output, wait_until_booted, wait_until_calm, writing_field)

ACTIVITY = PACKAGE + '/com.gopluss.tourmapsgo.MainActivity'
OUT = Path(os.environ.get('RUNNER_TEMP', '/tmp')) / 'android-matrix'  # the only folder that is uploaded
VOICES = sorted(Path(__file__).parent.glob('android_matrix_boro*.wav'))  # four synthetic voices that call him by his name
PREFERENCES = f'/data/data/{PACKAGE}/shared_prefs/FlutterSharedPreferences.xml'
LIST = 'VGhpcyBpcyB0aGUgcHJlZml4IGZvciBhIGxpc3Qu!'  # how the app's storage marks a list
HISTORY = 'flutter.tourmaps.guest.history.v1'
SPEAKING = re.compile('está hablando|is speaking|parle')
BACK = ('Volver', 'Back', 'Retour')
OLDER = ('Ver lo que hablamos antes', 'See our earlier conversation', 'Voir notre conversation précédente')
ROUTE = ('Tu ruta en TourMaps', 'Your TourMaps route', 'Ton parcours TourMaps')  # the walk that he draws
# What a busy emulator writes when it puts silence into what the microphone hears, and when it only gives an error.
CUT = re.compile('late delivering frames|pcm_readi failed')
PHONE_VOICE = re.compile('TTS dispatch|Synthesis request|NetworkSynthesizer')  # how Google's voices tell that they speak
PLAYER = re.compile(r'NuPlayerDriver.*(?:created, clientPid\((\d+)|, \(1, 0, 0\), loop)')  # and Android, that an app plays a file
LISTENING = ('Escuchando', 'Listening', 'Écoute')
# The buttons of the phone itself. From Android 15 on, the launcher of the emulator draws them.
BUTTONS = re.compile(r'com\.(android\.systemui|google\.android\.apps\.nexuslauncher):id/(back|home|home_button|recent_apps)$')
PROBLEM = re.compile(  # the texts of the app for a question without an answer
    'no está disponible|Se perdió la conexión|tardó más de lo normal|Hay muchas consultas|límite de consultas|cupo '
    'semanal|no quedó confirmada|no llegó completo|llegó incompleta|is not available|connection to .* dropped|took '
    'longer than usual|many questions right now|question limit|weekly allowance|could not be confirmed|did not arrive '
    'complete|arrived incomplete|n’est pas disponible|connexion avec .* perdue|plus de temps que prévu|beaucoup de '
    'demandes|limite de questions|quota hebdomadaire|n’a pas été confirmé|n’est pas arrivé en entier|arrivée incomplète')


# ---- The emulator ----

def create(device, env):
    """A phone with the screen, memory and Android of its row."""
    sdk, image = Path(env['ANDROID_HOME']), f"system-images;android-{device['api']};google_apis;x86_64"
    manager = sdk / 'cmdline-tools/latest/bin'
    b.run('emulator-sdk', [manager / 'sdkmanager', 'emulator', 'platform-tools', 'platforms;android-36',
                           'build-tools;36.0.0', image], env=env)
    home = b.ROOT / 'avd'
    home.mkdir(mode=0o700, exist_ok=True)
    env = {**env, 'ANDROID_AVD_HOME': str(home)}
    b.run('create-avd', [manager / 'avdmanager', 'create', 'avd', '--name', 'matrix', '--package', image],
          env=env, data='no\n')
    pixels = [round(device[side]*device['density']/160) for side in ('width', 'height')]
    settings = {'hw.lcd.width': pixels[0], 'hw.lcd.height': pixels[1], 'hw.lcd.density': device['density'],
                'hw.ramSize': device['memory'], 'disk.dataPartition.size': 6 << 30, 'hw.keyboard': 'no',
                'hw.mainKeys': 'no', 'hw.gps': 'yes', 'hw.audioInput': 'yes', 'hw.audioOutput': 'yes',
                'skin.name': f'{pixels[0]}x{pixels[1]}', 'skin.path': '_no_skin', 'showDeviceFrame': 'no'}
    file = home / 'matrix.avd/config.ini'
    kept = [line for line in file.read_text().splitlines() if line.partition('=')[0].strip() not in settings]
    file.write_text('\n'.join([*kept, *(f'{name}={value}' for name, value in settings.items())])+'\n')
    return env


def turn_on(device, env):
    # Other steps of the runner take this permission away again, so it goes right before the emulator.
    b.run('ephemeral-kvm-permission', ['sudo', '-n', 'chmod', 'a+rw', '/dev/kvm'])
    emulator = subprocess.Popen(
        [str(Path(env['ANDROID_HOME']) / 'emulator/emulator'), '-avd', 'matrix', '-port', '5584', '-grpc', '8554',
         '-no-window', '-no-audio', '-no-boot-anim', '-no-snapshot', '-wipe-data', '-gpu', 'swiftshader_indirect',
         '-memory', str(device['memory']), '-cores', '2' if device['memory'] == 2048 else '4', '-accel', 'on'],
        env=env, stdout=(b.LOG / 'emulator.log').open('ab'), stderr=subprocess.STDOUT)
    adb = [str(Path(env['ANDROID_HOME']) / 'platform-tools/adb'), '-s', 'emulator-5584']
    b.run('adb-wait', [*adb, 'wait-for-device'], env=env, timeout=240)
    wait_until_booted(adb, env, emulator, timeout=480)
    return emulator, adb


def turn_off(emulator, adb, env):
    with contextlib.suppress(Exception):
        subprocess.run([*adb, 'emu', 'kill'], env=env, capture_output=True, timeout=15)
    with contextlib.suppress(Exception):
        emulator.wait(timeout=20)
    if emulator.poll() is None:
        emulator.kill()
        emulator.wait()


class Sound:
    """What the visitor says into the phone and what the phone plays."""

    def __init__(self, env):
        self.file = b.ROOT / 'speaker.raw'
        b.run('sound-packages', [sys.executable, '-m', 'pip', 'install', '--quiet', '--no-deps', '--only-binary', ':all:',
                                 '--require-hashes', '--target', b.ROOT / 'sound',
                                 '-r', Path(__file__).with_name('android_matrix_sound.txt')], env=env, timeout=120)
        self.process = subprocess.Popen(
            [sys.executable, str(Path(__file__).with_name('android_matrix_sound.py')), str(self.file)],
            env={**env, 'PYTHONPATH': str(b.ROOT / 'sound')}, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=(b.LOG / 'sound.log').open('ab'))

    def say(self, recording):
        """How many seconds the phone took to hear it, or why it did not."""
        try:
            self.process.stdin.write(f'{recording}\n'.encode())
            self.process.stdin.flush()
            return self.process.stdout.readline().decode().strip()
        except OSError:
            return ''

    def mark(self):
        return self.file.stat().st_size if self.file.exists() else 0

    def loud_since(self, mark):
        return loud(self.file.read_bytes()[mark:]) if self.file.exists() else 0


def dress(phone, device, emulator):
    """Language, letters and light of its row. The language needs Android to start again."""
    phone.ask('root')
    phone.ask('wait-for-device', timeout=60)
    for _ in range(20):
        if phone.shell('id -u') == '0':
            break
        time.sleep(1)
    else:
        raise RuntimeError('This emulator does not let its storage be read')
    for command in (f"setprop persist.sys.locale {device['language']}",
                    # The emulator comes with gestures from Android 13 on, and many visitors never leave the three buttons.
                    # Told before the restart: a launcher that was already up goes on with a bar of the other height.
                    'cmd overlay enable-exclusive --category com.android.internal.systemui.navbar.'
                    + ('threebutton' if device['buttons'] else 'gestural'),
                    'setprop sys.boot_completed 0', 'stop'):
        phone.shell(command)
    time.sleep(3)
    phone.shell('start')
    wait_until_booted(phone.adb, phone.env, emulator, timeout=300)
    for command in ('logcat -G 16M', 'svc power stayon true', 'settings put system screen_off_timeout 1800000',
                    'wm dismiss-keyguard', 'settings put global hide_error_dialogs 1',
                    'settings put secure location_mode 3', 'settings put secure location_providers_allowed +gps',
                    'cmd location set-location-enabled true', f"settings put system font_scale {device['letters']}",
                    'cmd uimode night '+('yes' if device['dark'] else 'no'), 'settings put system accelerometer_rotation 0',
                    'settings put system user_rotation 0'):
        phone.shell(command)
    threading.Thread(target=stand_still, args=(phone,), daemon=True).start()
    print(f'Matrix: phone calm after {wait_until_calm(phone.adb, phone.env)} s.', flush=True)
    phone.shell('logcat -c')


def stand_still(phone):
    """Old emulators only tell a position when it arrives, and a real GPS never stops telling it."""
    while True:
        phone.stand_in_popayan()
        time.sleep(3)


# ---- What is looked at ----

class Visit:
    """The checks of one phone. One that fails is told and the rest goes on."""

    def __init__(self, phone, name, device, plan, *asides):
        self.phone, self.device, self.plan, self.sound = phone, device, plan, None
        self.guide, self.questions_before, self.launcher_draws = plan['guide'], 0, False
        self.result = {'name': name, 'device': device, 'checks': {}, 'notes': [], 'asides': [*asides], 'pictures': [],
                       'buttons': {}, 'calls': {}}

    def told(self, check, good, detail=''):
        """good: True, False, or None when it could not be checked."""
        self.result['checks'][check] = {'good': good, 'detail': detail}
        print(f"Matrix: {check} = {'ok' if good else 'NOT CHECKED' if good is None else 'FAILED'}", flush=True)
        return good

    @contextlib.contextmanager
    def step(self, check):
        """A check that is wrong unless its steps say how it went."""
        try:
            yield
        except (RuntimeError, subprocess.TimeoutExpired) as error:
            self.picture('fallo-'+check)
            self.phone.shell(f'kill -3 $(pidof {PACKAGE})')  # it writes down what each of its threads is doing
            self.told(check, False, str(error) if isinstance(error, RuntimeError) else 'timeout')
        else:
            if check not in self.result['checks']:
                self.told(check, True)

    def picture(self, name):
        image, nodes = self.phone.picture(), self.phone.look()
        file = f"{len(self.result['pictures'])+1:02}-{name}"
        if image:
            (OUT / (file+'.png')).write_bytes(image)
            self.result['pictures'].append(file+'.png')
        (b.LOG / (file+'.txt')).write_text('\n'.join(map(str, nodes)), encoding='utf-8')
        # Whatever the screen was, it must not call him by the old name nor hide the buttons of the phone.
        for label in other_name(nodes, self.guide):
            self.result['notes'].append(f'«{label[:160]}» en {name}')
        buttons = [node for node in nodes if BUTTONS.match(node.id)]
        self.launcher_draws |= any('launcher' in node.id for node in buttons)
        boxes = {node.box for node in buttons}
        for _ in range(2 if boxes else 0):  # the first time the bar may be changing its colour
            screen = self.phone.ask('exec-out', 'screencap')
            seen = [contrast(screen, box) for box in boxes]
            if None not in seen:
                self.result['buttons'][file] = max(min(seen), self.result['buttons'].get(file, 0))
            if self.result['buttons'].get(file, 0) >= 3:
                break
            time.sleep(1)

    def launch(self):
        said = self.phone.shell(f'am start -W -a android.intent.action.MAIN -c android.intent.category.LAUNCHER -n {ACTIVITY}',
                                timeout=120)
        if 'Error' in said or 'Status:' not in said:
            raise RuntimeError('The app does not start')

    def pid(self):
        return self.phone.shell(f'pidof {PACKAGE}')

    def memory(self):
        """Megabytes that the app holds, or nothing."""
        found = re.search(r'^\s*TOTAL(?: PSS)?:?\s+(\d+)', self.phone.shell(f'dumpsys meminfo {PACKAGE}'), re.M)
        return round(int(found[1])/1024) if found else None

    def chat(self, nodes):
        return writing_field(nodes)

    def map(self, nodes):
        return any(on_map(nodes, self.guide))

    def open_chat(self):
        portrait, bar = on_map(self.phone.until(lambda nodes: nodes if self.map(nodes) else None, 30) or [], self.guide)
        if not portrait and not bar:
            raise RuntimeError('The guide is not on the map')
        self.phone.tap((portrait or bar)[0])
        if not self.phone.until(self.chat, 45):
            raise RuntimeError('The chat did not open')

    def back_to_map(self):
        """Closes whatever is open, as many times as needed."""
        for _ in range(4):
            if self.phone.until(self.map, 6):
                return
            self.phone.ask('shell', 'input', 'keyevent', 'KEYCODE_BACK')
        self.launch()
        if not self.phone.until(self.map, 30):
            raise RuntimeError('The map did not come back')


def covered(nodes, guide, width):
    """Controls of the map that his portrait stands on. Containers as wide as the screen are not controls."""
    portrait = on_map(nodes, guide)[0]
    if not portrait:
        return []
    left, top, right, bottom = portrait[0].box
    found = []
    for node in nodes:
        a, c, d, e = node.box
        if (not node.touch or node.box == portrait[0].box or d-a > width*.9 or node.window != portrait[0].window
                or a <= left and c <= top and d >= right and e >= bottom):
            continue
        shared = max(0, min(right, d)-max(left, a)) * max(0, min(bottom, e)-max(top, c))
        if shared > .1*(d-a)*(e-c):
            found.append(f"{(node.label or node.kind).split(chr(10))[0][:40]} {round(100*shared/((d-a)*(e-c)))} %")
    return found


def outside(nodes, width, height):
    """What can be touched but has its centre off the screen."""
    return [node.label.split('\n')[0][:40] for node in nodes if node.package == PACKAGE and node.touch
            and not (0 <= node.x <= width and 0 <= node.y <= height)]


def install(visit, apk, label, update=False):
    # Android 7 sometimes never answers when the file arrives while it is being installed.
    b.run(label, [*visit.phone.adb, 'install', '--no-streaming', *(['-r'] if update else []), str(apk)],
          env=visit.phone.env, timeout=420)


def installed(visit):
    text = visit.phone.shell(f'dumpsys package {PACKAGE}')
    found = [re.search(pattern, text) for pattern in (r'\bversionCode=(\d+)', r'\bfirstInstallTime=(.+)')]
    if not all(found):
        raise RuntimeError('The installed app cannot be read')
    return [match[1].strip() for match in found]


def loud(recording):
    """Seconds with sound in a recording of 16000 samples per second."""
    samples = array.array('h', recording[:len(recording)//2*2])
    blocks = [samples[i:i+1600] for i in range(0, len(samples), 1600)]
    return round(sum(max(map(abs, block), default=0) > 500 for block in blocks)/10, 1)


def write(visit, question):
    """Letter by letter, as fingers do: a slow emulator loses some of a whole sentence."""
    phone = visit.phone
    for pause in (.1, .6):
        for letter in question:
            phone.ask('shell', 'input', 'text', letter.replace(' ', '%s'))
            time.sleep(pause)
        time.sleep(2)
        visit.picture('escrito')
        if not visit.chat(phone.look()):  # a keyboard that was never used shows its advice over the field
            phone.ask('shell', 'input', 'keyevent', 'KEYCODE_BACK')
        field = phone.until(visit.chat, 10)
        if field and question in field.text:
            return
        phone.shell('input keyevent KEYCODE_MOVE_END'+' KEYCODE_DEL'*len(question))
    raise RuntimeError('What is typed does not arrive')


def black(raw):
    """How much of a picture of the screen, as screencap gives it, is plain black: a map still to be drawn is."""
    width, height = (int.from_bytes(raw[at:at+4], 'little') for at in (0, 4))
    dots = [raw[at:at+3] for at in range(len(raw)-4*width*height, len(raw), 4*997)] if width and height else []
    return dots.count(bytes(3))/len(dots) if dots else 1


def contrast(raw, box):
    """How much the lightest and the darkest dot of a piece of that picture differ, as WCAG counts it: from 1, all the
    same, to 21. What has to be seen on a screen needs 3. Nothing if the piece is not in the picture."""
    width, height = (int.from_bytes(raw[at:at+4], 'little') for at in (0, 4))
    left, top, right, bottom = box
    if not (0 <= left < right <= width and 0 <= top < bottom <= height):
        return None
    begin = len(raw)-4*width*height
    dots = {raw[at:at+3] for row in range(top, bottom)
            for at in range(begin+4*(row*width+left), begin+4*(row*width+right), 4)}
    parts = [[part/3294.6 if part <= 10 else ((part/255+.055)/1.055)**2.4 for part in dot] for dot in dots]
    light = [.2126*red+.7152*green+.0722*blue for red, green, blue in parts]
    return round((max(light)+.05)/(min(light)+.05), 1)


def answer(nodes, before, question):
    """What he says in the chat, or beside the walk that he draws. Nothing while he still thinks."""
    ready = any(node.label in ROUTE or node.enabled and node.label.split('\n')[0] in SEND for node in nodes)
    said = [node.label for node in nodes if node.package == PACKAGE and node.label not in before
            and question not in node.label and len(node.label) >= 25]
    return max(said, key=len) if ready and said else None


def whose_voice(visit, heard, log, seen):
    """Good, and in words, what sounded after the question. The answer was seen at that time of the phone."""
    if not visit.sound:
        return None, 'sin medir el sonido'
    # While he looks for the answer he says so with a recording of his own: that is not yet the answer.
    since = datetime.strptime('2000-'+seen, '%Y-%m-%d %H:%M:%S.%f') - timedelta(seconds=4)
    played = [PLAYER.search(line) for line in log.splitlines() if line[:14] >= f'{since:%m-%d %H:%M:%S}']
    own = any(sound and sound[1] in (None, visit.pid()) for sound in played)  # Android also makes its noises
    other = PHONE_VOICE.search(log)  # it goes on when the server does not have the next piece of his in time
    whose = {(True, True): 'su propia voz y también la del teléfono', (True, False): 'su propia voz',
             (False, True): 'la voz del teléfono'}.get((own, bool(other)))
    if whose and heard <= 1 and log.count('pcm_writei failed') > 5:
        return None, f'el altavoz de este emulador falla; hablaba con {whose}'
    return bool(whose) and heard > 1, f'{heard} s, con {whose}' if whose else 'no leyó la respuesta'


def ask_guide(visit):
    """One real question, typed and sent, and what he says."""
    phone, question = visit.phone, visit.device['question']
    field = phone.until(visit.chat, 20)
    if not field:
        raise RuntimeError('There is nowhere to write')
    phone.tap(field)
    time.sleep(3)
    visit.picture('teclado')
    write(visit, question)
    nodes = phone.look()
    before = {node.label for node in nodes}
    button = next((node for node in nodes if node.label.split('\n')[0] in SEND), None)
    if not button:
        raise RuntimeError('There is no button to send')
    if not visit.plan['question']:
        for check in ('responde', 'habla'):  # one that nobody tells counts as missing, and the run could never pass
            visit.told(check, None, 'sin pregunta en esta prueba')
        return
    mark, clock = visit.sound.mark() if visit.sound else 0, phone.shell("date '+%m-%d %H:%M:%S.000'")
    phone.tap(button)
    begun = time.monotonic()
    time.sleep(2)
    said = phone.until(lambda nodes: answer(nodes, before, question), 150)
    seen = phone.shell("date '+%m-%d %H:%M:%S.000'")
    seconds = round(time.monotonic()-begun)
    visit.picture('respuesta')
    if not said:
        raise RuntimeError('No answer in 150 seconds')
    visit.result['answer'], visit.result['seconds'] = said[:300], seconds
    problem, words = PROBLEM.search(said), f'{seconds} s'
    drawn = any(node.label in ROUTE for node in phone.look())  # he reads the walk out loud on its own map
    if drawn:
        while (hidden := black(phone.ask('exec-out', 'screencap')) > .2) and time.monotonic()-begun < seconds+45:
            time.sleep(1)
        after = round(time.monotonic()-begun)-seconds
        words += f', y el mapa de la caminata {after} s después' if not hidden else ', pero el mapa de la caminata sigue negro'
        visit.picture('caminata')
        problem = problem or hidden
    visit.told('responde', not problem, 'aviso: '+said[:120] if PROBLEM.search(said) else words)
    if drawn:
        time.sleep(max(0, 8-after))
    elif phone.until(lambda nodes: any(SPEAKING.search(node.label) for node in nodes), 20):
        visit.picture('hablando')
        time.sleep(8)
    heard = visit.sound.loud_since(mark) if visit.sound else 0
    if heard:  # his voice, for whoever has the key of the private log: 16 kHz, one channel, 16 bits
        (b.LOG / 'voz.raw').write_bytes(visit.sound.file.read_bytes()[mark:])
    good, words = whose_voice(visit, heard, phone.shell(f"logcat -d -b main -T '{clock}'", timeout=120), seen)
    visit.told('habla', good if good or not problem else None, words)
    if drawn:
        visit.result['asides'].append('respondió con la caminata dibujada en el mapa')
        phone.ask('shell', 'input', 'keyevent', 'KEYCODE_BACK')
        if not phone.until(visit.chat, 15):
            raise RuntimeError('The walk did not lead back to the chat')
        visit.picture('chat-tras-la-caminata')


def listens(visit):
    """The bar says that he hears. The app does not listen while it tells the story of the place in front."""
    def ready(nodes):
        return any(word in node.label for node in on_map(nodes, visit.guide)[1] for word in LISTENING)
    if visit.phone.until(ready, 20):
        return True
    story = next((node for node in visit.phone.look() if node.label == 'Cerrar audio guía'), None)
    if story:
        visit.phone.tap(story)
        if 'solo escuchó al cerrar la audioguía' not in visit.result['asides']:
            visit.result['asides'].append('solo escuchó al cerrar la audioguía')
    return bool(visit.phone.until(ready, 45))


def on_the_map(visit):
    visit.back_to_map()
    if not listens(visit):
        raise RuntimeError('He never got to listen')


def in_the_cities(visit):
    visit.back_to_map()
    cities = visit.phone.until(lambda nodes: next((node for node in nodes if node.label.startswith('Ciudades')), None), 10)
    if not cities:
        raise RuntimeError('The cities are not in the bar')
    visit.phone.tap(cities)
    time.sleep(8)
    if 'ciudades' not in ' '.join(visit.result['pictures']):
        visit.picture('ciudades')


def answers_to_his_name(visit, check, go):
    """«Boro», said out loud once by each synthetic voice, always from the same screen. No question goes to the public
    assistant. A miss counts against the app when the emulator wrote no line of CUT, and proves nothing when it did. Of
    88 calls whose sound was read inside the app, he answered to all the 41 words that arrived whole and to 26 of the 47
    with silence in the middle. One piece of 15 ms is enough at times. If every miss was cut, they are said again: with a
    microphone that works he heard some of them on 62 of 62 screens, so to hear none is a failure too."""
    took, heard, cut, dead = [], 0, 0, False
    for voice in (*VOICES, *VOICES):
        if len(took) >= len(VOICES) and cut < len(took):
            break
        go(visit)
        # Up to Android 11 the log writes once a line that repeats, until somebody writes another: 1138 cuts looked like none.
        since = visit.phone.shell("log -t Matrix call; date '+%m-%d %H:%M:%S.000'")
        took.append(visit.sound.say(voice) or 'nada')
        lines = CUT.findall(visit.phone.shell(f"logcat -d -b main -T '{since}'", timeout=120))
        silent = 'pcm_readi failed' in lines or not re.match(r'\d', took[-1])  # as in Android 16: nothing to hear
        dead |= silent
        if visit.phone.until(visit.chat, 12):
            heard += 1
            if heard == 1:
                visit.picture(check)
        elif lines or silent:
            cut += 1
    print(f'Matrix: he answered {heard} of {len(took)} times, and the emulator had cut {cut} of the others; seconds that '
          'the phone took to hear each voice: '+', '.join(took), flush=True)
    visit.result['calls'][check] = [heard, len(took), cut]
    # The app only promises it in Spanish, because that is the language of the ear that Android has.
    missed = False if visit.device['language'].startswith('es') else None
    return visit.told(check, True if heard and heard+cut == len(took) else None if dead and cut == len(took) else missed,
                      f'{heard} de {len(took)} veces'
                      + (f'; en {cut} el emulador cortó la palabra' if cut else ''))


def call_by_name(visit):
    """On the map and on another screen."""
    places = {'oye-boro': on_the_map, 'en-otra-pantalla': in_the_cities}
    if not visit.sound or not visit.device['accept'] or visit.guide != 'Boro':
        for check in places:
            visit.told(check, None, 'sin micrófono en esta prueba')
        return
    for check, go in places.items():
        with visit.step(check):
            answers_to_his_name(visit, check, go)


def turn(visit, sideways):
    for command in ('settings put system user_rotation', 'wm user-rotation lock'):  # Android 14 may ignore the first
        visit.phone.shell(f'{command} {int(sideways)}')
        for _ in range(8):
            time.sleep(1)
            width, height = (int.from_bytes(visit.phone.picture()[at:at+4], 'big') for at in (16, 20))
            if width != height and (width > height) == sideways:
                return time.sleep(3)
    (b.LOG / 'did-not-turn.txt').write_text(visit.phone.shell('dumpsys window displays'), encoding='utf-8')
    raise RuntimeError('The phone did not turn')


def turn_while_writing(visit):
    """The keyboard leaves no height for the map behind the chat of a small phone. In 3 of 43 visits one turn like that
    broke the map, and the app closed on the way back from another one: ten times here, so that it is not luck."""
    field = visit.phone.until(visit.chat, 15)
    if not field:
        raise RuntimeError('The chat did not come back')
    visit.phone.tap(field)
    for sideways in (1, 0) * 10:
        time.sleep(2)
        visit.phone.shell(f'settings put system user_rotation {sideways}')


def questions(phone):
    """How many times Android asked about a permission."""
    return sum('REQUEST_PERMISSIONS' in line and 'START u0' in line
               for line in phone.shell('logcat -d -b system', timeout=120).splitlines())


def opened_again(met):
    """It is told, because an app that goes away by itself looks the same. A crash of the app fails on its own."""
    return ', y hubo que volver a abrirla' if 'opened-again' in met else ''


def first_visit(visit, apk):
    """A new visitor, from the installation to the last goodbye."""
    phone, device = visit.phone, visit.device
    with visit.step('instala'):
        install(visit, apk, 'install-candidate')
        visit.told('instala', True, installed(visit)[0])
    with visit.step('abre'):
        visit.launch()
        time.sleep(4)
        visit.picture('primera-pantalla')
        met = reach_map(phone, visit.guide, reopen=visit.launch)
        visit.result['met'] = met
        visit.told('abre', 'privacy-accepted' in met,
                   f"{sum(word.startswith('permission-') for word in met)} permisos"+opened_again(met))
    width, height = [round(device[side]*device['density']/160) for side in ('width', 'height')]
    with visit.step('en-el-mapa'):
        time.sleep(5)
        nodes = phone.until(lambda nodes: visit.map(nodes) and nodes, 20) or []
        visit.picture('mapa')
        portrait, bar = on_map(nodes, visit.guide)
        small = device['height'] < 600  # there he gives his place on the map to the other buttons
        if not (portrait if visit.guide == 'Boro' and not small else bar):
            raise RuntimeError('The guide is not on the map')
        visit.told('en-el-mapa', True, '' if portrait or visit.guide != 'Boro' else 'solo en la barra: en este mapa no cabe')
        under = covered(nodes, visit.guide, width)
        visit.told('controles-libres', not under, ', '.join(under))
    visit.result['memory_map'] = visit.memory()
    with visit.step('escucha-al-instalar'):
        if not device['accept'] or visit.guide != 'Boro':
            visit.told('escucha-al-instalar', None, 'sin micrófono en esta prueba')
        else:  # the bar says so, before anybody opens the chat
            visit.told('escucha-al-instalar', listens(visit) and ('chat-closed' not in visit.result.get('met', ()) or None))
            visit.picture('escucha-al-instalar')
    with visit.step('abre-el-chat'):
        visit.open_chat()
        for number in range(1, 4):
            visit.picture(f'saludo-{number}')
    with visit.step('responde'):
        ask_guide(visit)
    visit.result['memory_chat'] = visit.memory()
    with visit.step('gira'):
        turn(visit, True)
        nodes = phone.look()
        visit.picture('chat-de-lado')
        if not visit.chat(nodes):
            raise RuntimeError('The chat is not there sideways')
        lost = outside(nodes, height, width)
        turn(visit, False)
        turn_while_writing(visit)
        if not phone.until(visit.chat, 15):
            raise RuntimeError('The chat did not come back')
        visit.told('gira', not lost, ', '.join(lost))
    with visit.step('sale-y-vuelve'):
        before = visit.pid()
        phone.ask('shell', 'input', 'keyevent', 'KEYCODE_HOME')
        time.sleep(8)
        visit.launch()
        if not phone.until(visit.chat, 30):
            raise RuntimeError('The chat was lost')
        visit.picture('de-vuelta')
        visit.told('sale-y-vuelve', visit.pid() == before, '' if visit.pid() == before else 'empezó de nuevo')
    with visit.step('cierra-el-chat'):
        button = phone.until(lambda nodes: next((node for node in nodes if node.label.split('\n')[0] in BACK), None), 10)
        if button:
            phone.tap(button)
        else:
            phone.ask('shell', 'input', 'keyevent', 'KEYCODE_BACK')
        if not phone.until(visit.map, 20):
            raise RuntimeError('The map did not come back')
        time.sleep(3)
        visit.picture('mapa-otra-vez')
        turn(visit, True)
        nodes = phone.look()
        visit.picture('mapa-de-lado')
        under = covered(nodes, visit.guide, height)
        turn(visit, False)
        if under:
            visit.told('controles-libres', False, 'de lado: '+', '.join(under))
    call_by_name(visit)
    visit.result['answered'] = 'answer' in visit.result


# ---- The update ----

def storage(visit):
    """The file where the app keeps its things. A slow emulator does not always send it whole."""
    for _ in range(4):
        with contextlib.suppress(ElementTree.ParseError):
            return ElementTree.fromstring(visit.phone.shell('cat '+PREFERENCES))
        time.sleep(3)
    raise RuntimeError('The storage of the app cannot be read')


def stored(visit):
    """What the app keeps, by name. Its values stay in memory."""
    return {row.get('name'): row.text if row.tag == 'string' else row.get('value') for row in storage(visit)}


def write_conversation(visit):
    """Yesterday's talk with Jarvis, as the public version writes it. The app is stopped."""
    yesterday = int((time.time()-86400)*1000)
    talk = [json.dumps({'role': role, 'text': text, 'at': yesterday}, ensure_ascii=False) for role, text in (
        ('user', 'Jarvis, qué puedo visitar en Popayán'),
        ('assistant', 'Soy Jarvis. Te recomiendo el Puente del Humilladero y la Torre del Reloj.'))]
    tree = storage(visit)
    for row in [row for row in tree if row.get('name') == HISTORY]:
        tree.remove(row)
    ElementTree.SubElement(tree, 'string', name=HISTORY).text = LIST+json.dumps(talk, ensure_ascii=False)
    file = b.ROOT / 'preferences.xml'
    file.write_bytes(ElementTree.tostring(tree, encoding='utf-8', xml_declaration=True))
    for _ in range(3):
        visit.phone.ask('push', str(file), '/data/local/tmp/preferences.xml')
        # Written into the same file, so that its owner and its permissions stay.
        visit.phone.shell(f'cat /data/local/tmp/preferences.xml > {PREFERENCES}')
        if visit.phone.shell(f'cat {PREFERENCES} | wc -c') == str(file.stat().st_size):
            return
    raise RuntimeError('The storage of the app cannot be written')


def update(visit, before, apk):
    """Somebody who already had the public version."""
    phone = visit.phone
    with visit.step('actualiza'):
        ours = questions(phone)
        phone.ask('uninstall', PACKAGE, timeout=120)
        install(visit, before, 'install-public')
        visit.launch()
        reach_map(phone, visit.plan['guide_before'], reopen=visit.launch)
        time.sleep(5)
        visit.result['memory_public'] = visit.memory()
        phone.ask('shell', 'input', 'keyevent', 'KEYCODE_HOME')
        time.sleep(3)
        phone.shell(f'am force-stop {PACKAGE}')
        write_conversation(visit)
        kept, (old, first) = stored(visit), installed(visit)
        install(visit, apk, 'update-public', update=True)
        new, again = installed(visit)
        if first != again or int(new) <= int(old):
            raise RuntimeError('It was not an update')
        visit.questions_before = questions(phone)-ours
        visit.launch()
        met = reach_map(phone, visit.guide, fresh=False, reopen=visit.launch)
        if 'privacy-accepted' in met:
            raise RuntimeError('It asked for the privacy notice again')
        time.sleep(4)
        visit.picture('mapa-actualizado')
        now = stored(visit)
        lost = sorted(name for name in kept if name.startswith('flutter.') and now.get(name) != kept[name])
        visit.told('actualiza', not lost, f'{old} a {new}, {len(kept)} datos'+opened_again(met) if not lost
                   else 'cambió: '+', '.join(name.partition('.')[2] for name in lost))
    with visit.step('recuerda'):
        visit.open_chat()
        if visit.guide != 'Boro':
            visit.told('recuerda', None, 'solo se mira con Boro')
            return
        for _ in range(3):  # it moves down while the notices above it come and go
            older = phone.until(lambda nodes: next((node for node in nodes if node.label in OLDER), None), 15)
            if not older:
                raise RuntimeError('The earlier conversation is missing')
            phone.tap(older)
            talk = phone.until(lambda nodes: [node.label for node in nodes if 'Humilladero' in node.label], 6) or []
            if talk:
                break
        time.sleep(2)  # a slow phone draws the square first and Boro after it
        visit.picture('lo-de-antes')
        visit.told('recuerda', any(label.startswith('Soy Boro') for label in talk), '' if talk else 'no se ve')


# ---- The log ----

def buttons_in_sight(visit):
    """Back, Home and Recents, in every picture of the visit."""
    if not visit.device['buttons']:
        return visit.told('botones', None, 'se maneja con gestos')
    seen = visit.result['buttons']
    lost = [name for name in seen if seen[name] < 3]
    # A launcher puts them on a strip of its own and picks their colour by the theme of the phone, whatever the app asks
    # for (NavbarButtonsViewController.java): it is told, and it does not count against the app.
    return visit.told('botones', None if lost and visit.launcher_draws else bool(seen) and not lost,
                      'no aparecieron' if not seen else '' if not lost else
                      f'no se distinguen en {len(lost)} de {len(seen)} capturas, desde {lost[0]} ({seen[lost[0]]} a 1)'
                      + ('. Los pinta el lanzador del teléfono, no la app' if visit.launcher_draws else ''))


def health(visit):
    """Crashes, freezes and errors of the app in the whole visit, as fixed words."""
    phone = visit.phone
    time.sleep(20)  # Android wrote «ANR in» up to 15 s after the freeze: read earlier, one passed for no freeze at all
    log = phone.ask('logcat', '-d', '-b', 'main', '-b', 'system', '-b', 'crash', timeout=120).decode('utf-8', 'replace')
    (b.LOG / 'phone.log').write_text(log, encoding='utf-8')
    for number, file in enumerate(phone.shell('ls /data/anr').split()):
        (b.LOG / f'threads-{number}.txt').write_bytes(phone.ask('exec-out', 'cat', '/data/anr/'+file))
    if PACKAGE not in log:
        raise RuntimeError('The log of this phone cannot be read')
    target = target_crash_output(phone.ask('logcat', '-d', '-b', 'crash').decode('utf-8', 'replace'))
    freezes = len(re.findall(r'ANR in '+re.escape(PACKAGE), log))
    visit.told('sin-cierres', not target, ', '.join(crash_labels(target)) if target else '')
    visit.told('sin-bloqueos', not freezes, f'{freezes} veces' if freezes else '')
    # Three permissions, asked again after the update. An app that does not take a no asks hundreds of times.
    times = questions(phone)-visit.questions_before
    visit.told('respeta-un-no', times < 12, f'pidió permisos {times} veces')
    errors = flutter_errors(log)
    visit.told('sin-errores', not errors, ', '.join(f'{kind} ×{count}' for kind, count in sorted(errors.items())))
    renderer = re.search(r'Using the Impeller rendering backend \((\w+)\)', log)
    visit.result['renderer'] = renderer[1] if renderer else 'Skia o sin decir'
    maps = [line.lower() for line in log.splitlines() if 'Google Android Maps SDK' in line or 'Google Maps Android API' in line]
    visit.result['maps_key'] = ('rejected' if any('authorization failure' in line for line in maps)
                                else 'accepted' if maps else 'unknown')


def flutter_errors(log):
    """How many times the app itself says that something broke, by kind. Never its words."""
    kinds = {}
    for line in log.splitlines():
        if not re.search(r'\sflutter\s*:', line):
            continue
        found = re.search(r'Unhandled Exception: (?:Instance of )?\W?(\w+)|(Another exception was thrown)|: (#0 )', line)
        if found:
            kind = found[1] or ('otro' if found[2] else 'pila')
            kinds[kind] = kinds.get(kind, 0)+1
    return kinds


def seal_log():
    """The private log, readable only with the key of the owner's computer."""
    tar = b.ROOT / 'private-log.tar.gz'
    subprocess.run(['tar', '-czf', str(tar), '-C', str(b.LOG), '.'], check=True, capture_output=True)
    subprocess.run(['openssl', 'cms', '-encrypt', '-binary', '-stream', '-aes-256-cbc', '-outform', 'DER', '-in', str(tar),
                    '-out', str(OUT / 'private-log.cms'), str(Path(__file__).with_name('android_matrix_recipient.pem'))],
                   check=True, capture_output=True)


def get_apks(plan):
    """The candidate and the public version, whole, from the build of this matrix or already published."""
    files = {}
    for name in ('candidate', 'public'):
        files[name] = b.ROOT / (name+'.apk')
        if 'url' in plan.get(name, {}):
            b.download(plan[name]['url'], files[name], plan[name]['sha256'])
        else:
            open_sealed(Path(os.environ['SEALED']) / (name+'.sealed'), files[name],
                        sealing_key(os.environ['TOURMAPS_PILOT_KEYSTORE_B64'], plan['apk_run']))
    return files


def whole_visit(name, device, plan, env, apks, *asides):
    """Everything, on a phone that was never used."""
    emulator, adb = turn_on(device, env)
    phone = Phone(adb, env, screen_reader(env, b.ROOT), device['accept'])
    visit = Visit(phone, name, device, plan, *asides)
    try:
        dress(phone, device, emulator)
        with contextlib.suppress(RuntimeError):
            visit.sound = Sound(env)
        print('Matrix: phone ready.', flush=True)
        first_visit(visit, apks['candidate'])
        update(visit, apks['public'], apks['candidate'])
    finally:
        with contextlib.suppress(RuntimeError, subprocess.TimeoutExpired):
            health(visit)
        visit.told('un-solo-nombre', not visit.result['notes'], '; '.join(sorted(set(visit.result['notes'])))[:400])
        buttons_in_sight(visit)
        (OUT / 'result.json').write_text(json.dumps(visit.result, ensure_ascii=False, indent=1), encoding='utf-8')
        phone.close()
        if visit.sound:
            visit.sound.process.kill()
        turn_off(emulator, adb, env)


def android_froze():
    """The watchdog of Android says that its own services stopped. No app does that: the GPS of the newest emulators does."""
    texts = [file.read_text('utf-8', 'replace') for file in b.LOG.glob('threads-*.txt')]
    return any(re.search('^Subject: Blocked in ', text, re.M) and 'Cmd line: system_server' in text for text in texts)


def put_aside():
    """What is left of a visit that Android spoiled goes to the private log."""
    (b.LOG / 'antes').mkdir()
    for file in [*OUT.glob('*.png'), *b.LOG.glob('*.txt'), b.LOG / 'phone.log']:
        shutil.move(str(file), b.LOG / 'antes')


def main():
    name, plan = os.environ['DEVICE'], json.loads(os.environ['PLAN'])
    device = DEVICES[name]
    OUT.mkdir()
    apks = get_apks(plan)
    env = {key: value for key, value in os.environ.items() if not key.startswith('TOURMAPS_')
           and key not in {'GH_TOKEN', 'GITHUB_TOKEN', 'GITHUB_PAT', 'PLAN'}}
    env.update(JAVA_HOME=os.environ['JAVA_HOME_17_X64'], ANDROID_USER_HOME=str(b.ROOT / '.android'))
    env['PATH'] = env['JAVA_HOME']+'/bin:'+env['PATH']
    env = create(device, env)
    whole_visit(name, device, plan, env, apks)
    if android_froze():
        print('Matrix: Android itself froze, not the app. Everything again on a new phone.', flush=True)
        put_aside()
        whole_visit(name, device, plan, env, apks, 'visita repetida: en la primera se bloqueó el propio Android del emulador')


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        # Only our own words: the output of the tools stays in the private log.
        print('STOP: '+(str(error) if isinstance(error, (RuntimeError, ValueError)) else type(error).__name__),
              file=sys.stderr)
        raise SystemExit(1)
    finally:
        with contextlib.suppress(Exception):
            seal_log()
