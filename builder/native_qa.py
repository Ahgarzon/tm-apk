"""Bounded ADB probes; public errors are fixed labels, never private output."""
from collections import namedtuple
import json
from pathlib import Path
import queue
import subprocess
import threading
import time
import re

from diagnostics import failure_category

PACKAGE = 'com.gopluss.tourmapsgo'


def crash_labels(private_output):
    """Return only fixed vocabulary; never an exception/stack/log fragment."""
    value = private_output.lower()
    patterns = [
        ('fatal exception', 'java-fatal'), ('fatal signal 11', 'native-sigsegv'),
        ('fatal signal 6', 'native-sigabrt'), ('unsatisfiedlinkerror', 'native-link-error'),
        ('classnotfoundexception', 'class-not-found'),
        ('noclassdeffounderror', 'class-definition-missing'),
        ('securityexception', 'android-security-exception'),
        ('foregroundservicestartnotallowedexception', 'foreground-service-denied'),
        ('missingforegroundservicetypeexception', 'foreground-service-type-missing'),
        ('api key not found', 'maps-key-missing'),
        ('firebaseapp is not initialized', 'firebase-not-initialized'),
        ('dlopen failed', 'native-library-load-failed'),
        ('libjnidispatch', 'jna-library'), ('libvosk', 'vosk-library'),
        ('libflutter.so', 'flutter-engine'), ('impeller', 'impeller-renderer'),
        ('vulkan', 'vulkan-renderer'), ('outofmemoryerror', 'java-memory'),
        ('stackoverflowerror', 'java-stack-overflow'),
        ('could not create root isolate', 'dart-root-isolate-failed'),
        ('unhandled exception', 'dart-unhandled-exception'),
        ('failed to load dynamic library', 'dart-library-load-failed'),
        ('check failed:', 'native-failed-assertion'),
        ('failed to create', 'initialization-failed'),
        ('is not compatible', 'runtime-incompatible'),
        ('permission denial', 'android-permission-denied'),
        ('killing ', 'android-process-kill-observed'),
        ('force stopping', 'android-force-stop-observed'),
        ('anr in ', 'android-anr-observed'),
        ('failed to initialize vulkan', 'vulkan-init-failed'),
        ('error running isolate', 'dart-isolate-error'),
        ('geolocatorforegroundservice', 'geolocator-foreground-service'),
        ('com.pravera.flutter_foreground_task', 'flutter-foreground-service'),
        ('starting fgs with type location', 'location-foreground-service-start'),
        ('foreground_service_location', 'location-foreground-permission'),
        ('while-in-use', 'while-in-use-permission'),
        ('com.google.android.gms.maps', 'maps-sdk'),
        ('com.google.firebase', 'firebase-sdk'),
        ('illegalstateexception', 'java-illegal-state'),
        ('illegalargumentexception', 'java-illegal-argument'),
        ('foregroundservicedidnotstartintimeexception', 'foreground-service-timeout'),
    ]
    return [label for needle, label in patterns if needle in value]


def target_crash_output(private_output):
    """Crash buffer only: retain blocks belonging to this fixed application."""
    blocks = re.split(r'(?=\S+\s+\S+\s+\d+\s+\d+\s+\S\s+AndroidRuntime: FATAL EXCEPTION)', private_output)
    # The last form is how Android 11 and older name the process of a native crash.
    return '\n'.join(x for x in blocks if re.search(
        r'(?:Process:|Cmdline:|>>>)\s+com\.gopluss\.tourmapsgo(?:,|\s|$)', x))


def assert_no_target_crash(adb, env):
    value = native_output([*adb, 'logcat', '-d', '-b', 'crash'], env, 'crash-check')
    target = target_crash_output(value)
    if target:
        print('Target application fatal fixed labels: '+','.join(crash_labels(target) or ['unclassified']), flush=True)
        raise RuntimeError('Target application crashed; no publication')


def diagnose_crash(adb, env, channel='pilot'):
    try:
        result = subprocess.run([str(x) for x in [*adb, 'logcat', '-d', '-b', 'all']],
                                env=env, capture_output=True, text=True, timeout=30)
        labels = crash_labels(result.stdout) if result.returncode == 0 else ['diagnostic-unavailable']
    except subprocess.TimeoutExpired:
        labels = ['diagnostic-timeout']
    print('Native diagnostic fixed labels: '+','.join(labels or ['unclassified']), flush=True)
    crashes = subprocess.run([str(x) for x in [*adb, 'logcat', '-d', '-b', 'crash']],
                             env=env, capture_output=True, text=True, timeout=30)
    target = target_crash_output(crashes.stdout) if crashes.returncode == 0 else ''
    print('Target application fatal fixed labels: '+','.join(
        crash_labels(target) if target else ['none-observed']), flush=True)
    # Detailed target-only diagnostics go via a restricted forced-command key
    # to private VPS storage, never Actions logs/artifacts or public Git.
    if target:
        try:
            import build
            import json
            import os
            build.key('TOURMAPS_DIAGNOSTIC_SSH_KEY')
            payload = json.dumps({'run_id': os.environ['GITHUB_RUN_ID'],
                                  'channel': channel, 'target_crash': target[:180000]})
            received = subprocess.run(['ssh', '-T', '-i', str(build.ROOT / 'TOURMAPS_DIAGNOSTIC_SSH_KEY'),
                '-o', 'IdentitiesOnly=yes', '-o', 'StrictHostKeyChecking=yes', '-o', 'BatchMode=yes',
                '-o', 'ConnectTimeout=15', '-o', 'UserKnownHostsFile='+str(build.TOOLS / 'vps_known_hosts'),
                'aios@62.171.166.79', 'receive-only'], input=payload, capture_output=True,
                text=True, timeout=45)
            print('Private target diagnostic received='+str(received.returncode == 0), flush=True)
        except Exception:
            print('Private diagnostic transport unavailable; no public fallback.', flush=True)
    try:
        result = subprocess.run([str(x) for x in [*adb, 'shell', 'dumpsys', 'activity',
            'exit-info', 'com.gopluss.tourmapsgo']], env=env, capture_output=True, text=True, timeout=30)
        reasons = sorted(set(re.findall(r'reason=(\d+)\s*\(', result.stdout)))
        print('Native diagnostic Android numeric exit reasons: '+','.join(
            x for x in reasons if x.isdecimal() and len(x) <= 2), flush=True)
    except subprocess.TimeoutExpired:
        print('Native exit diagnostic timed out.', flush=True)


PHASES = {'previous-install-state', 'updated-install-state', 'launch',
          'application-process', 'crash-check'}


def native_output(args, env, phase):
    if phase not in PHASES:
        raise ValueError('Unknown native verification phase')
    try:
        result = subprocess.run([str(x) for x in args], env=env,
                                capture_output=True, text=True, timeout=90)
    except subprocess.TimeoutExpired:
        raise RuntimeError('Native '+phase+' failed [adb-command-timeout]') from None
    if result.returncode:
        category = failure_category(result.stdout+'\n'+result.stderr)
        if phase == 'application-process' and category == 'subprocess-rejected':
            category = 'android-app-process-missing'
        raise RuntimeError('Native '+phase+' failed ['+category+']')
    return result.stdout.strip()


def wait_until_booted(adb, env, emulator, timeout=240):
    """ADB transport can be online before Android boots; tolerate bounded probes.

    Only exit0 AND sys.boot_completed=1 pass. No install/update/launch is retried
    or treated as successful here. Failure to boot still prevents publication.
    """
    until = time.monotonic()+timeout
    category = 'android-not-booted'
    while time.monotonic() < until:
        if emulator.poll() is not None:
            raise RuntimeError('Native boot failed [emulator-exited]')
        remaining = until-time.monotonic()
        if remaining <= 0:
            break
        try:
            result = subprocess.run([str(x) for x in [*adb, 'shell', 'getprop', 'sys.boot_completed']],
                                    env=env, capture_output=True, text=True,
                                    timeout=min(10, remaining))
            if result.returncode == 0 and result.stdout.strip() == '1':
                return
            category = (failure_category(result.stdout+'\n'+result.stderr)
                        if result.returncode else 'android-not-booted')
        except subprocess.TimeoutExpired:
            category = 'adb-command-timeout'
        time.sleep(min(2, max(0, until-time.monotonic())))
    raise RuntimeError('Native boot failed ['+category+']; no untested publication')


def wait_until_calm(adb, env, limit=300, busy=5):
    """A phone that was just created updates itself for minutes, and any app looks frozen meanwhile.
    Seconds that it took, whether it got calm or not."""
    begun, calm = time.monotonic(), 0
    while time.monotonic() < begun+limit:
        try:
            said = subprocess.run([str(x) for x in [*adb, 'shell', 'cat', '/proc/loadavg']], env=env,
                                  capture_output=True, text=True, timeout=20).stdout
            calm = calm+1 if float(said.split()[0]) < busy else 0
        except (subprocess.TimeoutExpired, ValueError, IndexError):
            calm = 0
        if calm == 3:
            break
        time.sleep(10)
    return round(time.monotonic()-begun)


# ---- The guide, as a visitor finds him ----

class Node(namedtuple('Node', 'window kind package id text about hint tip enabled checked touch box')):
    """Something on the screen that can be read or touched."""
    __slots__ = ()

    @property
    def label(self):
        # Before Android 9 Flutter adds the tip of a button under its name, even when it has no name.
        return (self.about or self.text or self.tip or self.hint).strip()

    @property
    def x(self):
        return (self.box[0]+self.box[2])//2

    @property
    def y(self):
        return (self.box[1]+self.box[3])//2


ALLOW = ('permission_allow_foreground_only_button', 'permission_allow_button', 'permission_allow_one_time_button')
REFUSE = ('permission_deny_button', 'permission_deny_and_dont_ask_again_button',
          'permission_no_upgrade_button', 'permission_no_upgrade_and_dont_ask_again_button')
NEVER_AGAIN = ':id/do_not_ask_checkbox'  # up to Android 10 a visitor has to tick it, or he may be asked for ever
FIRST_RUN = {'ACEPTAR Y CONTINUAR': 'privacy-accepted', 'ENTENDIDO': 'zone-notice-closed'}
SEND = ('Enviar', 'Send', 'Envoyer')  # the button beside the writing field, only in the chat
SYSTEM = {'android:id/aerr_wait': 'not-responding-dialog', 'android:id/aerr_close': 'crash-dialog'}


def asked(nodes, accept=True):
    """What stands in front of the map and what a visitor presses, with a fixed word for it."""
    for wanted in ALLOW if accept else REFUSE:
        for node in nodes:
            if node.id.endswith(':id/'+wanted):
                return 'permission-'+('accepted' if accept else 'refused'), node
    for node in nodes:
        if node.id in SYSTEM:
            return SYSTEM[node.id], node
        if node.package == 'com.google.android.gms' and node.id == ('android:id/button1' if accept else 'android:id/button2'):
            return 'google-location-'+('accepted' if accept else 'refused'), node
    ours = [node for node in nodes if node.package == PACKAGE]
    for node in ours:
        if node.enabled and node.label in FIRST_RUN:
            return FIRST_RUN[node.label], node
    for node in ours:
        if node.enabled and node.kind == 'CheckBox' and not node.checked:
            return 'privacy-read', node
    for node in ours:
        if node.label in FIRST_RUN:  # on a small screen the box that enables it is further down
            return 'privacy-box-out-of-sight', node
    return None


def on_map(nodes, guide):
    """His ways in: the portrait over the map, which only Boro has, and his place in the bottom bar."""
    ours = [node for node in nodes if node.package == PACKAGE]
    return ([node for node in ours if node.label.startswith(guide+'. ')],
            [node for node in ours if node.label.startswith(guide+' · ')])


def writing_field(nodes):
    """Where the visitor writes to the guide. Other screens have a field to search, but nothing to send."""
    ours = [node for node in nodes if node.package == PACKAGE]
    if not any(node.label.split('\n')[0] in SEND for node in ours):
        return None
    return next((node for node in ours if node.kind == 'EditText'), None)


def other_name(nodes, guide):
    """Texts of the app that still call him Jarvis."""
    return [node.label for node in nodes if node.package == PACKAGE and guide != 'Jarvis'
            and 'jarvis' in ' '.join((node.about, node.text, node.tip, node.hint)).lower()]


def screen_reader(env, folder):
    """The small program that reads a screen in movement, compiled for the emulator."""
    sdk, java = Path(env['ANDROID_HOME']), Path(env['JAVA_HOME']) / 'bin'
    library, jar = sdk / 'platforms/android-36/android.jar', Path(folder) / 'look.jar'
    for args in ([java / 'javac', '-nowarn', '-source', '8', '-target', '8', '-cp', library, '-d', folder,
                  Path(__file__).with_name('android_matrix_look.java')],
                 [sdk / 'build-tools/36.0.0/d8', '--lib', library, '--min-api', '24', '--output', jar,
                  Path(folder) / 'Look.class']):
        if subprocess.run([str(x) for x in args], env=env, capture_output=True, timeout=120).returncode:
            raise RuntimeError('Screen reader could not be compiled')
    return jar


class Phone:
    """The disposable emulator. What it shows and logs is read in memory and never printed."""
    READER = 'CLASSPATH=/data/local/tmp/look.jar:/system/framework/uiautomator.jar app_process /system/bin Look'

    def __init__(self, adb, env, reader, accept=True):
        self.adb, self.env, self.eyes, self.lines = [str(x) for x in adb], env, None, None
        self.accept = accept  # what is answered to every permission
        self.ask('push', str(reader), '/data/local/tmp/look.jar')

    def ask(self, *args, timeout=60):
        """Its answer, or nothing: a slow emulator is not a broken app."""
        try:
            return subprocess.run([*self.adb, *args], env=self.env, capture_output=True, timeout=timeout).stdout
        except subprocess.TimeoutExpired:
            return b''

    def shell(self, command, timeout=60):
        return self.ask('shell', command, timeout=timeout).decode('utf-8', 'replace').strip()

    def stand_in_popayan(self):
        self.ask('emu', 'geo', 'fix', '-76.6064', '2.4419')  # longitude first

    def _open_eyes(self):
        self.close()
        self.eyes = subprocess.Popen([*self.adb, 'shell', self.READER], env=self.env, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.lines = queue.Queue()

        def listen(stream, lines):
            for line in stream:
                if line.startswith(b'['):
                    lines.put(line)
            lines.put(b'')
        threading.Thread(target=listen, args=(self.eyes.stdout, self.lines), daemon=True).start()

    def close(self):
        if self.eyes and self.eyes.poll() is None:
            self.eyes.kill()
        self.eyes = None

    def look(self):
        """What can be read and touched now, the window in front first. Nothing if it cannot be read."""
        for _ in range(2):
            if not self.eyes or self.eyes.poll() is not None:
                self._open_eyes()
            try:
                self.eyes.stdin.write(b'\n')
                self.eyes.stdin.flush()
                rows = json.loads(self.lines.get(timeout=25))
                return [Node(**{**row, 'box': tuple(row['box'])}) for row in rows]
            except (OSError, ValueError, queue.Empty):
                self.close()
        return []

    def until(self, test, seconds, pause=1.0):
        """The first useful answer of a test about the screen, or nothing. A permission in front is answered first."""
        limit = time.monotonic()+seconds
        while True:
            nodes = self.look()
            question = asked(nodes, self.accept)
            if question and question[0].startswith(('permission-', 'google-location-')):
                self.press(question[1])
            elif found := test(nodes):
                return found
            if time.monotonic() >= limit:
                return None
            time.sleep(pause)

    def tap(self, node):
        self.ask('shell', 'input', 'tap', str(node.x), str(node.y))

    def press(self, node):
        """The button of a question that closes: a second tap would land on what is behind, and there it opens the chat.
        On a slow phone it is still there for seconds, further down, and a screen that could not be read tells nothing."""
        self.tap(node)
        for _ in range(5):
            time.sleep(1)
            nodes = self.look()
            if nodes and all(seen._replace(box=node.box) != node for seen in nodes):
                return

    def picture(self):
        """The screen as PNG, or nothing when it did not arrive whole."""
        image = self.ask('exec-out', 'screencap', '-p')
        return image if image.startswith(b'\x89PNG\r\n\x1a\n') and image.endswith(b'IEND\xaeB`\x82') else b''


def reach_map(phone, guide, fresh=True, limit=240, calm=10, reopen=None):
    """Answers what a visitor is asked until only the map and the guide are left. Returns fixed words for it all.
    With `reopen`, whoever ends at the home screen of Android opens the app again, as any visitor would: its window of
    permissions may freeze, or outlive an app that was closed."""
    met, refused, begun = [], [], time.monotonic()
    quiet = begun
    away = 0
    while (now := time.monotonic()) < begun+limit:
        phone.stand_in_popayan()
        nodes = phone.look()
        question = asked(nodes, phone.accept)
        away = 0 if question or any(node.package == PACKAGE for node in nodes) else away+1
        if question:
            word, node = question
            met.append(word)
            if word == 'permission-refused':
                refused.append([found.text for found in nodes if found.id.endswith(':id/permission_message')])
                never = next((found for found in nodes if found.id.endswith(NEVER_AGAIN) and not found.checked), None)
                if refused.count(refused[-1]) > 2 and never:
                    met.append('permission-asked-too-much')
                    phone.tap(never)
                    time.sleep(1)
            if word == 'privacy-box-out-of-sight':
                phone.ask('shell', 'input', 'swipe', *map(str, (node.x, node.box[1]-150, node.x, node.box[1]-400, 400)))
            else:
                phone.press(node)
            quiet = now
        elif writing_field(nodes):
            met.append('chat-closed')
            phone.ask('shell', 'input', 'keyevent', 'KEYCODE_BACK')
            quiet = now
        elif away == 4:  # an old reader may not see the window in front: first a new one
            phone.close()
        elif away >= 8:  # a page of the settings or the browser in front of the app
            if reopen and 'another-app-closed' in met:
                met.append('opened-again')
                reopen()
            elif nodes:
                met.append('another-app-closed')
                phone.ask('shell', 'input', 'keyevent', 'KEYCODE_BACK')
            away, quiet = 0, now
        elif not any(on_map(nodes, guide)):
            quiet = now
        # The privacy notice of a new visitor arrives late, on top of a map that already looks ready.
        elif now-quiet >= calm and (not fresh or 'privacy-accepted' in met or now-begun >= 90):
            return met
        time.sleep(1.5)
    raise RuntimeError('The guide is not on the map')


def meet_guide(phone, guide):
    """The least that every published build proves: he is on the map, opens, and only has one name."""
    met = reach_map(phone, guide)
    nodes = phone.look()
    portrait, bar = on_map(nodes, guide)
    if not (portrait if guide == 'Boro' else bar):
        raise RuntimeError('The guide is not on the map')
    wrong = other_name(nodes, guide)
    phone.tap((portrait or bar)[0])
    if not phone.until(writing_field, 45):
        raise RuntimeError('The chat of the guide did not open')
    time.sleep(3)
    nodes = phone.look()
    if wrong or other_name(nodes, guide):
        raise RuntimeError('The app still calls its guide Jarvis')
    return met
