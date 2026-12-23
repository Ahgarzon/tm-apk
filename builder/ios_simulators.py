"""The private TourMaps app on iPhone and iPad simulators, on free GitHub Macs.

.github/workflows/ios-simulators.yml calls check, build, walk and seal. Each Mac
of MACS compiles one exact commit with the walk of builder/ios_walk, which goes
through the whole app with a pretend assistant, and does it on its own phones
while this program takes the pictures from outside.

With store_checks one more Mac runs what the store archive checks before it
signs: all the tests of the app and the native ones. Better to know it here.
With hearing another one, without the app, writes down what the recognizer
inside the device understands when every voice of the Mac calls Boro.
Two phones tell whether the guide of a place goes on sounding while Boro waits
for his name: listener has only that part of the app, and guide the whole app.

The source is private and those logs are public: they show only fixed names and
numbers. Pictures, videos, reports and logs leave encrypted for
ios_simulators_recipient.pem and are kept three days.

To walk through another commit, write its full SHA in
builder/requests/ios-simulators.json and push a claude/boro-publico-* branch or,
once this workflow is in main, start it by hand with the SHA. GitHub drops a job
that finds no free Mac in 15 minutes: gh run rerun RUN_ID --failed asks again.
On the PC with the private key (its file is named by IOS_SIMULATORS_KEY):
    python builder/ios_simulators.py read RUN_ID [FOLDER]
"""
import array
import hashlib
import json
import math
import operator
import os
from pathlib import Path
import platform
import plistlib
import random
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
import wave
import zipfile

REPOSITORY = 'Ahgarzon/tm-apk'
SOURCE = 'git@github.com:Ahgarzon/tourmaps-mobile-ios.git'
BUNDLE = 'com.tourmapsgo.app'
API = 'https://tourmaps-api-62-171-153-218.sslip.io'
FLUTTER = {  # 3.47.5, the version of the store archive
    'arm64': ('flutter_macos_arm64_3.47.5-stable.zip', 'd4dd908b5f8f65515831b6d68ae33307a813f2b68947dded7a1994ee5ea7cead'),
    'x86_64': ('flutter_macos_3.47.5-stable.zip', 'a7893bb0feecd8bd066f4f7e850356f896a6fc3b862e6c506d21c76691a66b72'),
}
FLUTTER_URL = 'https://storage.googleapis.com/flutter_infra_release/releases/stable/macos/'

# Free Macs, the Xcode each one uses and the phones that walk there: (model, iOS). The app
# asks for iOS 15.6 and the oldest system that Apple still gives for a simulator is iOS 16.
MACS = {
    'macos-15': ('26.3', {
        'listener': ('iPhone 17 Pro Max', '26.2'), 'guide': ('iPhone 17 Pro Max', '26.2'),
        'small': ('iPhone SE (3rd generation)', '26.2'), 'tablet': ('iPad Pro 13-inch (M5)', '26.2'),
        'large': ('iPhone 17 Pro Max', '26.2'), 'oldest': ('iPhone SE (3rd generation)', '16.4')}),
    'macos-26': ('26.6', {  # the Mac and Xcode of the store archive
        'listener': ('iPhone 17 Pro Max', '26.5'), 'guide': ('iPhone 17 Pro Max', '26.5'),
        'small': ('iPhone SE (3rd generation)', '26.5'), 'tablet': ('iPad Pro 13-inch (M5)', '26.5'),
        'large': ('iPhone 17 Pro Max', '26.5'), 'oldest': ('iPhone SE (3rd generation)', '16.4')}),
    'xcode-27': ('27.2', {
        'listener': ('iPhone 18 Pro Max', '27.2'), 'guide': ('iPhone 18 Pro Max', '27.2'),
        'large': ('iPhone 18 Pro Max', '27.2'), 'tablet': ('iPad Pro 13-inch (M5)', '27.2')}),
}
# Free when the others are all taken, but slow: its iPad is the one with fewer points. Its graphics
# memory loses blocks of 32 rows of a picture until the app opens it again (seen on 2 of 3 phones, never
# on an Apple chip): what it says about the app is good, how Boro is drawn is judged on the others. Its
# sound arrives in pieces, and with the microphone open it stops answering and closes the whole app.
LISTENER = 'listener'
GUIDE = 'guide'
MACS['macos-26-intel'] = ('26.6', {**{k: v for k, v in MACS['macos-26'][1].items() if k != GUIDE},
                                   'tablet': ('iPad mini (A17 Pro)', '26.5')})
STORE = 'store-checks'
HEARING = 'hearing'
CALLS = {  # the language that the app asks for, and how a visitor calls him
    'es-CO': ('Boro', 'Oye Boro', 'Boro, ¿qué tengo cerca?', 'Boro, llévame al Parque Caldas'),
    'en-US': ('Boro', 'Hey Boro', 'Boro, what can I see near me?', 'Boro, take me to the clock tower'),
    'fr-FR': ('Boro', 'Salut Boro', "Boro, qu'est-ce qu'il y a près d'ici ?", 'Boro, où est-ce que je peux manger ?'),
}
NOT_PEOPLE = {'Albert', 'Bad News', 'Bahh', 'Bells', 'Boing', 'Bubbles', 'Cellos', 'Good News', 'Jester', 'Organ', 'Superstar',
              'Trinoids', 'Whisper', 'Wobble', 'Zarvox'}
CLOSED = 'THE APP CLOSED BY ITSELF'
BLIND = 'THIS MAC NO LONGER SEES THE PHONE (the simulator failed, not the app): walk it again on another'
# An Intel Mac needs a minute or more for each picture, and a video never ends there.
SLOW = platform.machine() == 'x86_64'
# For each phone; the job allows more, so a stuck walk still leaves its pictures.
WALK_LIMIT = (115 if SLOW else 20) * 60

BUILDER = Path(__file__).resolve().parent
WORK = Path(os.environ.get('RUNNER_TEMP') or tempfile.gettempdir()) / 'ios-simulators'
APP = WORK / 'source'
PRIVATE = WORK / 'private'
SEALED = WORK / 'sealed'
OPENSSL = next((x for x in ('/opt/homebrew/opt/openssl@3/bin/openssl', '/usr/local/opt/openssl@3/bin/openssl') if Path(x).exists()), 'openssl')
LOCKS = ('pubspec.lock', 'ios/Podfile.lock', 'ios/Runner.xcworkspace/xcshareddata/swiftpm/Package.resolved')


# --- Small tools -------------------------------------------------------------

def quiet(label, *args, cwd=None, env=None, limit=600):
    """Exit code of a command whose output stays private. None: it ran out of time."""
    PRIVATE.mkdir(parents=True, exist_ok=True)
    with (PRIVATE / (label + '.log')).open('ab') as log:
        process = subprocess.Popen([str(x) for x in args], cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                   stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            return process.wait(limit)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
            log.write(b'\nSTOP: out of time\n')
            return None


def must(reason, label, *args, **options):
    started = time.monotonic()
    if quiet(label, *args, **options) != 0:
        raise RuntimeError(reason)
    print(f'{label}: {time.monotonic() - started:.0f} s')


def output(**values):
    with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as file:
        file.writelines(f'{name}={value}\n' for name, value in values.items())


def simctl(*args, limit=400):
    try:
        done = subprocess.run(['xcrun', 'simctl', *map(str, args)], capture_output=True, text=True, timeout=limit)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f'simctl {args[0]} did not answer') from None
    if done.returncode:
        with (PRIVATE / 'simctl.log').open('a') as log:
            log.write(f'{args[:3]}: {done.stderr}\n')
        raise RuntimeError(f'simctl {args[0]} failed')
    return done.stdout


def sha256(file):
    with Path(file).open('rb') as opened:
        return hashlib.file_digest(opened, 'sha256').hexdigest()


# --- What was asked ----------------------------------------------------------

def check():
    """The commit, the Macs and the phones, asked by hand or written in the pushed request."""
    if os.environ['GITHUB_EVENT_NAME'] == 'workflow_dispatch':
        asked = {'source_commit': os.environ['REQUESTED_COMMIT'], 'macs': os.environ['REQUESTED_MACS'].split(),
                 'store_checks': os.environ['REQUESTED_STORE_CHECKS'] == 'true'}
    else:
        asked = json.loads((BUILDER / 'requests/ios-simulators.json').read_text(encoding='utf-8'))
    commit, macs, phones = asked['source_commit'], asked.get('macs', ['macos-26', 'xcode-27']), asked.get('phones') or []
    if not isinstance(commit, str) or not re.fullmatch('[0-9a-f]{40}', commit):
        raise RuntimeError('source_commit must be the full SHA of a commit of the app')
    rows = []
    for mac in macs:
        if mac not in MACS:
            raise RuntimeError('macs must be names of builder/ios_simulators.py: ' + ' '.join(MACS))
        xcode, own = MACS[mac]
        chosen = [x for x in own if not phones or x in phones]
        if mac.endswith('-intel'):  # too slow for more than one phone
            rows += [{'result': f'{mac}-{x}', 'mac': mac, 'xcode': xcode, 'phones': x} for x in chosen]
        elif chosen:
            rows.append({'result': mac, 'mac': mac, 'xcode': xcode, 'phones': ' '.join(chosen)})
    if asked.get('store_checks') in (True, 'macos-26-intel'):  # the Mac and Xcode of the store archive
        mac = 'macos-26' if asked['store_checks'] is True else asked['store_checks']
        rows.append({'result': 'store', 'mac': mac, 'xcode': MACS[mac][0], 'phones': STORE})
    if asked.get('hearing') is True:  # Apple gives that recognizer to macOS 26, and not to an Intel Mac
        rows.append({'result': HEARING, 'mac': 'macos-26', 'xcode': MACS['macos-26'][0], 'phones': HEARING})
    if not rows or not set(phones) <= {x for mac in macs for x in MACS[mac][1]}:
        raise RuntimeError('phones must be names of builder/ios_simulators.py')
    print('App commit:', commit, *(f'| {x["mac"]}: {x["phones"]}' for x in rows))
    output(commit=commit, macs=json.dumps(rows))


# --- The Mac compiles the app -------------------------------------------------

def build():
    os.umask(0o077)
    quiet('mac', 'sudo', '-n', 'mdutil', '-a', '-i', 'off')  # nobody will search this Mac
    if os.environ['PHONES'] == HEARING:
        return hear()
    source(os.environ['SOURCE_COMMIT'])
    if os.environ['PHONES'] == LISTENER:
        return 0  # it is one file of the app, and waits() compiles it
    env = tools()
    if os.environ['PHONES'] == STORE:
        return rehearse(env)
    # The walk is not part of the app: it goes in here and never leaves.
    shutil.copytree(BUILDER / 'ios_walk', APP / 'integration_test')
    walk = 'integration_test/boro_device_test.dart'
    locks = {name: sha256(APP / name) for name in LOCKS}
    # The public configuration of the store, plus a map of live events that does not exist.
    defines = [f'--dart-define={x}' for x in (
        'ENABLE_TOURMAPS_JARVIS=true', 'TOURMAPS_INTERNAL_EVALUATION=false', 'TOURMAPS_TOURIST_EVENT_V2=true',
        f'TOURMAPS_API_BASE_URL={API}', f'TOURMAPS_JARVIS_URL={API}/api/v1/tourist/chat',
        'TOURMAPS_FIREBASE_DATABASE_URL=https://nothing-here.example.invalid')]
    options = dict(cwd=APP, env=env)
    must('The locked packages could not be installed', 'packages', 'flutter', 'pub', 'get', '--enforce-lockfile', **options)
    # It fetches the Swift packages, Firebase among them: on a slow network ten minutes were not enough.
    must('The Xcode project could not be prepared', 'xcode-project', 'flutter', 'build', 'ios', '--config-only', '--debug',
         '--no-codesign', '--no-pub', '-t', walk, *defines, limit=30 * 60, **options)
    must('The locked pods could not be installed', 'pods', 'pod', 'install', '--deployment', cwd=APP / 'ios', env=env)
    must('The app did not compile', 'compile', 'flutter', 'build', 'ios', '--simulator', '--debug', '--no-pub', '-t', walk,
         *defines, limit=45 * 60, **options)
    if changed := [name for name in LOCKS if locks[name] != sha256(APP / name)]:
        # The store archive has its own guard. Here it only says that this walk is not with the same packages.
        print('NOTE: compiling changed', *changed)
        quiet('locks', 'git', '-C', APP, 'diff', '--', *LOCKS)


def rehearse(env):
    """The checks of the store archive that need no key, all of them even if one fails."""
    recipe, plain = 'tourmaps-ci/ios', ('--no-codesign', '--no-pub', '-t', 'lib/main.dart')
    phone = next(x['udid'] for system in json.loads(simctl('list', 'devices', 'available', '--json'))['devices'].values()
                 for x in system if x['name'].startswith('iPhone'))
    node, python = (sorted(Path(os.environ['RUNNER_TOOL_CACHE']).glob(x))[-1] for x in ('node/22.*/*/bin', 'Python/3.13.*/*/bin/python3'))
    env = {k: v for k, v in env.items() if not k.startswith('FLUTTER_XCODE_')}  # the archive is for a real iPhone
    env, locks, bad = {**env, 'PATH': f'{node}:{env["PATH"]}'}, {name: sha256(APP / name) for name in LOCKS}, 0
    for label, count, *command in (
            ('signing-tools', None, 'bash', '-c', '"$0" -m venv "$1" && "$1/bin/pip" install --quiet '
             '--disable-pip-version-check codemagic-cli-tools==0.73.3 && "$1/bin/xcode-project" --help', python, WORK / 'venv'),
            ('node-tests', r'pass (\d+)', 'node', '--test',
             *sorted(x.relative_to(APP) for x in (APP / recipe).glob('*.test.mjs'))),
            ('guard-tests', r'Ran (\d+)', 'python3', f'{recipe}/full_release_guard_test.py'),
            ('signing-tests', r'Ran (\d+)', 'python3', f'{recipe}/manual_signing_test.py'),
            ('upload-audit', None, 'node', f'{recipe}/source-upload-audit.mjs', '.'),
            ('packages', None, 'flutter', 'pub', 'get', '--enforce-lockfile'),
            ('flutter-tests', r'(\d+) tests? passed', 'flutter', 'test', '--no-pub',
             '--dart-define=TOURMAPS_API_BASE_URL=https://api.example.invalid/api'),
            ('analysis', None, 'flutter', 'analyze', '--no-pub', '--no-fatal-infos', '--no-fatal-warnings'),
            ('project', None, 'flutter', 'build', 'ios', '--config-only', '--debug', *plain),
            ('pods', None, 'pod', 'install', '--deployment'),
            ('swift-packages', None, 'xcodebuild', '-resolvePackageDependencies', '-workspace', 'ios/Runner.xcworkspace',
             '-scheme', 'Runner', '-onlyUsePackageVersionsFromResolvedFile'),
            ('native-tests', r'Executed (\d+) test', 'xcodebuild', 'test', '-parallel-testing-enabled', 'NO',
             '-workspace', 'ios/Runner.xcworkspace', '-scheme', 'Runner', '-configuration', 'Debug',
             '-destination', f'id={phone}', 'CODE_SIGNING_ALLOWED=NO', 'FLUTTER_TARGET=lib/main.dart'),
            ('release', None, 'flutter', 'build', 'ios', '--release', *plain)):
        started, folder = time.monotonic(), APP / 'ios' if label == 'pods' else APP
        good = quiet(label, *command, cwd=folder, env=env, limit=60 * 60) == 0
        said = re.findall(count, (PRIVATE / f'{label}.log').read_text(encoding='utf-8', errors='replace')) if count else []
        print(f'{"ok " if good else "BAD"} {label:<14} {time.monotonic() - started:5.0f} s',
              *([f'{max(map(int, said))} passed or ran'] if said else []))
        bad += not good
    if changed := [name for name in LOCKS if locks[name] != sha256(APP / name)]:
        print('BAD the store archive refuses a changed lock file:', *changed)
        quiet('locks', 'git', '-C', APP, 'diff', '--', *LOCKS)
    return 1 if bad or changed else 0


def hear():
    """Every voice of this Mac calls him, in a quiet place and in a noisy one."""
    program, folder = WORK / 'hearing', PRIVATE / 'voices'
    folder.mkdir(parents=True)
    must('The hearing program did not compile', 'hearing', 'xcrun', '--sdk', 'macosx', 'swiftc', '-O', '-parse-as-library',
         BUILDER / 'ios_hearing.swift', '-o', program)
    people, bad = voices(subprocess.run(['say', '-v', '?'], capture_output=True, text=True, check=True).stdout), 0
    for language, calls in CALLS.items():
        files = []
        for voice in (x for x, region in people if region[:2] == language[:2]):
            for number, call in enumerate(calls):
                name = f'{re.sub("[^A-Za-z]+", "-", voice)}{number}'
                if quiet('say', 'say', '-v', voice, '-o', folder / 'said.wav', '--file-format=WAVE',
                         '--data-format=LEI16@16000', call, limit=60) == 0:
                    files += [around(folder / 'said.wav', folder / f'{language}-{name}-{place}.wav', noise)
                              for place, noise in (('quiet', 0), ('noisy', .3))]
        code = quiet(f'hearing-{language}', program, language, *files, limit=30 * 60)
        texts = [json.loads(x)['text'] for x in (PRIVATE / f'hearing-{language}.log').read_text(encoding='utf-8').splitlines()
                 if x.startswith('{')]
        print(f'{"ok " if code == 0 else "BAD"} {language}: {sum("boro" in x.lower() for x in texts)} of {len(texts)} calls '
              f'written with his name, {len(files)} said')
        bad += code != 0
    return 1 if bad else 0


def voices(listed):
    """Name and region of the voices that sound like somebody."""
    return [x for x in re.findall(r'^(.+?)\s+([a-z]{2}_[A-Z]{2})\s+#', listed, re.M) if x[0] not in NOT_PEOPLE]


def around(voice, target, noise):
    """The same voice with half a second before and after, and that share of noise all along."""
    with wave.open(str(voice)) as file:
        rate, said = file.getframerate(), array.array('h', file.readframes(file.getnframes()))
    pause, loud = array.array('h', bytes(rate)), (sum(x * x for x in said) / max(1, len(said))) ** .5
    heard = array.array('h', (max(-32768, min(32767, round(random.gauss(x, loud * noise)))) for x in pause + said + pause))
    with wave.open(str(target), 'wb') as file:
        file.setparams((1, 2, rate, 0, 'NONE', ''))
        file.writeframes(heard.tobytes())
    return target


def source(commit):
    """Exactly that commit. The key exists only while Git uses it."""
    WORK.mkdir(parents=True, exist_ok=True)
    key = WORK / 'source-key'
    try:
        with open(os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as file:
            file.write(os.environ['TOURMAPS_SOURCE_SSH_KEY'].replace('\r', '').rstrip() + '\n')
        env = {**os.environ, 'GIT_SSH_COMMAND': f'ssh -i {key} -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes '
                                                f'-o UserKnownHostsFile={BUILDER / "github_known_hosts"}'}
        must('Git could not start', 'source', 'git', 'init', '--quiet', APP)
        must('Git could not start', 'source', 'git', '-C', APP, 'remote', 'add', 'origin', SOURCE)
        must('The app commit could not be fetched', 'source', 'git', '-C', APP, 'fetch', '--quiet', '--depth=1',
             'origin', commit, env=env, limit=300)
    finally:
        key.unlink(missing_ok=True)
    must('The app commit could not be opened', 'source', 'git', '-C', APP, 'checkout', '--quiet', '--detach', commit)


def tools():
    """The Flutter and CocoaPods of the store archive."""
    archive, chip = WORK / 'flutter.zip', platform.machine()
    name, digest = FLUTTER[chip]
    with urllib.request.urlopen(FLUTTER_URL + name, timeout=180) as response, archive.open('wb') as file:
        shutil.copyfileobj(response, file, 1024 * 1024)
    if sha256(archive) != digest:
        raise RuntimeError('The downloaded Flutter is not the reviewed one')
    must('Flutter could not be unpacked', 'flutter', 'unzip', '-q', archive, '-d', WORK)
    archive.unlink()
    gems = WORK / 'gems'
    clean = {k: v for k, v in os.environ.items() if not k.startswith('TOURMAPS_')}
    env = {**clean, 'GEM_HOME': str(gems), 'GEM_PATH': str(gems), 'PUB_CACHE': str(WORK / 'pub'),
           'PATH': f'{gems / "bin"}:{WORK / "flutter/bin"}:{clean["PATH"]}', 'LANG': 'en_US.UTF-8',
           'COCOAPODS_DISABLE_STATS': 'true', 'FLUTTER_SUPPRESS_ANALYTICS': 'true',
           'FLUTTER_XCODE_ARCHS': chip, 'FLUTTER_XCODE_ONLY_ACTIVE_ARCH': 'YES'}
    must('CocoaPods could not be installed', 'cocoapods', 'gem', 'install', 'cocoapods', '-v', '1.16.2', '--no-document', env=env)
    return env


# --- And holds the phones -----------------------------------------------------

def calm(limit=120):
    """A phone that starts for the first time keeps the whole Mac busy, and then nothing answers."""
    started = time.monotonic()
    while os.getloadavg()[0] > 3 * os.cpu_count() and time.monotonic() - started < limit:
        time.sleep(5)
    print(f'calm: {time.monotonic() - started:.0f} s')


def crash_report(process, folder, limit=240):
    """Why that process closed. macOS writes it when it has time."""
    started = time.monotonic()
    while time.monotonic() - started < limit:
        for file in (Path.home() / 'Library/Logs/DiagnosticReports').rglob('*.ips'):
            if re.search(rf'"pid"\s*:\s*{process}\b', file.read_text(encoding='utf-8', errors='replace')):
                shutil.copy(file, folder / 'crash.ips')
                return True
        time.sleep(3)
    return False


class Phone:
    def __init__(self, name, kind, system):
        self.private = PRIVATE / name
        self.private.mkdir(parents=True)
        self.log = self.private / 'app.log'
        installed = lambda: next((x for x in json.loads(simctl('list', 'runtimes', '--json'))['runtimes']
                                  if x['isAvailable'] and x['version'].startswith(system) and 'iOS' in x['name']), None)
        if not installed():
            must(f'iOS {system} could not be installed', 'system', 'xcodebuild', '-downloadPlatform', 'iOS',
                 '-buildVersion', system, limit=20 * 60)
        # Two models may have the same name: only one is for this system. A Mac
        # that has just started knows the system before it knows its models.
        started, model = time.monotonic(), None
        while not model:
            runtime = installed() or {}
            model = next((x['identifier'] for x in runtime.get('supportedDeviceTypes', []) if x['name'] == kind), None)
            if not model and time.monotonic() - started > 180:
                raise RuntimeError(f'iOS {system} has no {kind}')
            time.sleep(0 if model else 5)
        self.id = simctl('create', name, model, runtime['identifier']).strip()
        # The keyboard of the phone, not the one of the computer.
        subprocess.run(['defaults', 'write', 'com.apple.iphonesimulator', 'ConnectHardwareKeyboard', '-bool', 'false'])
        simctl('boot', self.id)
        must('The phone did not start', 'start', 'xcrun', 'simctl', 'bootstatus', self.id, '-b', limit=15 * 60)
        calm()
        self.home = Path.home() / 'Library/Developer/CoreSimulator/Devices' / self.id / 'data'
        if kind.startswith('iPad'):  # only its window can be turned
            windows = Path(os.environ['DEVELOPER_DIR']) / 'Contents/Developer/Applications'
            quiet('simctl', 'ls', windows)  # Xcode 27 answered that it has no Simulator
            subprocess.run(['open', windows / 'Simulator.app', '--args', '-CurrentDeviceUDID', self.id])

    def install(self, app):
        simctl('install', self.id, app)
        for permission in ('location', 'microphone'):
            simctl('privacy', self.id, 'grant', permission, BUNDLE)
        # simctl has no word for speech: its row is the one of the microphone.
        with sqlite3.connect(self.home / 'Library/TCC/TCC.db', timeout=20) as access:
            columns = [row[1] for row in access.execute('pragma table_info(access)')]
            access.execute(
                f'insert or replace into access ({",".join(columns)}) select '
                + ','.join("'kTCCServiceSpeechRecognition'" if x == 'service' else x for x in columns)
                + " from access where service = 'kTCCServiceMicrophone' and client = ?", (BUNDLE,))
        # Parque Caldas, Popayán. Two steps to one side and back, slowly and for
        # longer than the walk: iOS 26 gives a position that stays still only
        # once, and a minute later it is old for the app.
        simctl('location', self.id, 'set', '2.4418,-76.6063')
        if quiet('simctl', 'xcrun', 'simctl', 'location', self.id, 'start', '--speed=0.05', '--interval=1',
                 *['2.4418,-76.6063', '2.44182,-76.6063'] * 25, limit=60) != 0:
            print('NOTE: the position of this phone stays still')
        self.folder = Path(simctl('get_app_container', self.id, BUNDLE, 'data').strip()) / 'Documents/walk'
        self.folder.mkdir(parents=True)
        (self.folder / 'outside').write_text('slow' if SLOW else '')

    def launch(self):
        """Opens the app, or brings it back if it was open."""
        said = simctl('launch', f'--stdout={self.log}', f'--stderr={self.log}', self.id, BUNDLE,
                      '-AppleLanguages', '(es-CO)', '-AppleLocale', 'es_CO')
        return int(said.split(':')[1])

    def do(self, what, name):
        """What the walk asks for. Whether it was done."""
        if not re.fullmatch('[a-z0-9-]*', name):
            return False
        if what == 'picture':
            simctl('io', self.id, 'screenshot', '--type=jpeg', self.private / f'{name}.jpg')
        elif what == 'record':
            if SLOW:
                return False
            self.recording = subprocess.Popen(
                ['xcrun', 'simctl', 'io', self.id, 'recordVideo', '--codec=h264', '--force', str(self.private / f'{name}.mov')],
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, start_new_session=True)
            return 'started' in self.recording.stderr.readline().lower()
        elif what == 'stop':
            # The one that records is a child of the one we started: told alone,
            # the parent leaves and the child goes on until the phone is off.
            os.killpg(self.recording.pid, signal.SIGINT)
            try:
                self.recording.wait(30)
            except subprocess.TimeoutExpired:
                os.killpg(self.recording.pid, signal.SIGKILL)
                return False
        elif what == 'leave':
            simctl('launch', self.id, 'com.apple.Preferences')
            time.sleep(4)
            return self.launch() == self.process
        elif what == 'letters':
            simctl('ui', self.id, 'content_size', name)
        elif what in ('rotate', 'rotate-back'):
            side = 'Left' if what == 'rotate' else 'Right'
            return subprocess.run(['osascript', '-e', 'tell application "Simulator" to activate', '-e', 'delay 1', '-e',
                                   'tell application "System Events" to tell process "Simulator" to click menu item '
                                   f'"Rotate {side}" of menu "Device" of menu bar 1'],
                                  stdout=subprocess.DEVNULL, stderr=(PRIVATE / 'simctl.log').open('a'), timeout=40).returncode == 0
        return what != 'finish'

    def walk(self, limit=WALK_LIMIT):
        """Serves the walk until it says that it finished. Why it did not, if so."""
        started, self.process, unseen = time.monotonic(), self.launch(), 0
        while time.monotonic() - started < limit:
            for ask in sorted(self.folder.glob('*.ask')):
                wants = json.loads(ask.read_text(encoding='utf-8'))
                try:
                    done = self.do(wants['do'], wants['name'])
                except (RuntimeError, OSError, subprocess.SubprocessError):
                    done = False
                ask.with_suffix('.done').write_text('yes' if done else 'no')
                ask.unlink()
                if wants['do'] == 'finish':
                    return None
                if wants['do'] == 'picture':  # the simulator takes it, not the app
                    unseen = 0 if done else unseen + 1
                    if unseen == 4:
                        return BLIND
            if not self.open():
                return CLOSED
            time.sleep(.04)
        return 'OUT OF TIME'

    def open(self):
        try:
            os.kill(self.process, 0)
            return True
        except ProcessLookupError:
            return False


def walk(names):
    if names in (STORE, HEARING):
        return 0
    mac, chosen = os.environ['MAC'], names.split()
    codes = [walk_on(name, *MACS[mac][1][name]) for name in chosen]
    return max(codes)


def walk_on(name, kind, system):
    print(f'\n{name}: {kind}, iOS {system}')
    if name == LISTENER:
        return waits(kind, system)
    problem = report = phone = ear = None
    try:
        phone = Phone(name, kind, system)
        phone.install(APP / 'build/ios/iphonesimulator/Runner.app')
        ear = listen(phone.private)
        problem = guide(phone) if name == GUIDE else phone.walk()
        report = json.loads((phone.folder / 'report.json').read_text(encoding='utf-8'))
        for step in report['steps']:
            if step.get('mouth'):
                step['heard'] = heard(phone.private, step['mouth'][0][0] / 1000, step['mouth'][-1][0] / 1000)
            if step.get('sounds'):
                under(step, phone)
        (phone.private / 'report.json').write_text(json.dumps(report, ensure_ascii=False), encoding='utf-8')
    except (RuntimeError, OSError, subprocess.SubprocessError, StopIteration) as error:
        # The next phone has its own walk. Only our own words may reach a public log.
        problem = problem or (str(error) if type(error) is RuntimeError else type(error).__name__)
    if ear:
        ear.send_signal(signal.SIGINT)
        ear.wait(30)
    if problem == CLOSED and not crash_report(phone.process, phone.private):
        print('NOTE: this Mac wrote no report of the closing')
    if phone:
        quiet(f'{name}/system', 'xcrun', 'simctl', 'spawn', phone.id, 'log', 'show', '--last', f'{WALK_LIMIT // 60 + 10}m',
              '--style', 'compact', '--predicate', 'process == "Runner"', limit=300)
        quiet('simctl', 'xcrun', 'simctl', 'shutdown', phone.id, limit=120)
    lines, code = summary(report, problem)
    print(*lines, sep='\n')
    if SLOW:
        print('NOTE: this Mac may lose strips of a picture: judge the drawing on an Apple chip')
    return code


def guide(phone):
    """The walk before a place whose guide sounds by itself, on a phone where Boro does wait for his name."""
    folder, library = WORK / 'ear', WORK / 'ear/ear.dylib'
    folder.mkdir(exist_ok=True)
    target = ('-target', f'{platform.machine()}-apple-ios15.6-simulator')
    must('The ear did not compile', 'ear', 'xcrun', '--sdk', 'iphonesimulator', 'clang', *target, '-c',
         BUILDER / 'ios_listener/ear.c', '-o', folder / 'ear.o')
    must('The ear did not compile', 'ear', 'xcrun', '--sdk', 'iphonesimulator', 'swiftc', *target, '-parse-as-library', '-module-name',
         'Ear', '-emit-library', BUILDER / 'ios_listener/ear.swift', folder / 'ear.o', '-o', library)
    (phone.folder / 'outside').write_text(GUIDE)
    os.environ['SIMCTL_CHILD_DYLD_INSERT_LIBRARIES'] = str(library)
    try:
        return phone.walk()
    finally:
        del os.environ['SIMCTL_CHILD_DYLD_INSERT_LIBRARIES']


def under(step, phone):
    """How the guide was heard once his ear had opened again, and whether he closed the sound of the app under it."""
    since, again, until = (x / 1000 for x in step['sounds'])
    step['heard'] = heard(phone.private, again, until)
    closed = sum(x['what'] == 'session' and not x['open'] and since <= x['at'] <= until for x in told(phone.log))
    if closed and step['ok']:
        step.update(ok=False, problem=f'he closed the sound of the app {closed} times under the guide')


def told(log):
    """What builder/ios_listener writes among the words of the app."""
    return [json.loads(x) for x in log.read_text(encoding='utf-8', errors='replace').splitlines() if x.startswith('{"at":')]


VARIANTS = {'new': '[.defaultToSpeaker, .allowBluetoothA2DP, .mixWithOthers]', 'none': '[.defaultToSpeaker, .allowBluetoothA2DP, .mixWithOthers]'}


def waits(kind, system):
    # An experiment: with which options is the guide heard while the listener is open?
    folder = WORK / LISTENER
    compiler = ('xcrun', '--sdk', 'iphonesimulator', 'swiftc', '-parse-as-library', '-I', folder, '-L', folder,
                '-target', f'{platform.machine()}-apple-ios15.6-simulator')
    folder.mkdir(parents=True)
    must('The pretended Flutter did not compile', LISTENER, *compiler, '-module-name', 'Flutter', '-emit-module',
         '-emit-library', '-static', BUILDER / 'ios_listener/flutter.swift', '-o', folder / 'libFlutter.a')
    real = (APP / 'ios/Runner/TourmapsLocalVoice.swift').read_text(encoding='utf-8')
    hum(folder / 'guide.wav', 60)
    for name, options in VARIANTS.items():
        app = folder / f'{name}.app'
        app.mkdir()
        changed, times = re.subn(r'options: \[\.defaultToSpeaker, [^\]]*\]', 'options: ' + options, real)
        if times != 1:
            raise RuntimeError('The options are not where they were')
        (folder / f'{name}.swift').write_text(changed, encoding='utf-8')
        must('The listener did not compile', LISTENER, *compiler, '-module-name', 'Listener', BUILDER / 'ios_listener/probe.swift',
             BUILDER / 'ios_listener/ear.swift', folder / f'{name}.swift', '-lFlutter', '-o', app / 'Listener')
        shutil.copy(folder / 'guide.wav', app / 'guide.wav')
        (app / 'Info.plist').write_bytes(plistlib.dumps({
            'CFBundleIdentifier': f'com.tourmapsgo.{name}', 'CFBundleExecutable': 'Listener', 'CFBundleName': 'Listener', 'CFBundleVersion': '1',
            'CFBundleShortVersionString': '1', 'CFBundlePackageType': 'APPL', 'MinimumOSVersion': '15.6', 'UIDeviceFamily': [1],
            'UILaunchScreen': {}, 'NSMicrophoneUsageDescription': 'x', 'NSSpeechRecognitionUsageDescription': 'x'}))
        must('The listener could not be signed', LISTENER, 'codesign', '--force', '--sign', '-', app)
    phone = Phone(LISTENER, kind, system)
    for name in VARIANTS:
        simctl('install', phone.id, folder / f'{name}.app')
        simctl('privacy', phone.id, 'grant', 'microphone', f'com.tourmapsgo.{name}')
    quiet('devices', 'system_profiler', 'SPAudioDataType')
    ear = listen(phone.private)
    time.sleep(3)
    for turn in range(4):
        for name in random.sample(list(VARIANTS), len(VARIANTS)):
            log = phone.private / f'{name}-{turn}.log'
            started = time.monotonic()
            simctl('launch', f'--stdout={log}', f'--stderr={log}', phone.id, f'com.tourmapsgo.{name}')
            second, words = None, ''
            while '"leave"' not in words and time.monotonic() - started < 120:
                words = log.read_text(encoding='utf-8', errors='replace')
                if not second and '"event":"open"' in words:
                    (phone.private / f'second-{name}-{turn}').mkdir()
                    second = listen(phone.private / f'second-{name}-{turn}')
                time.sleep(.2)
            if second:
                second.send_signal(signal.SIGINT)
                second.wait(30)
            simctl('terminate', phone.id, f'com.tourmapsgo.{name}')
            time.sleep(1)
    ear.send_signal(signal.SIGINT)
    ear.wait(30)
    quiet('listener/system', 'xcrun', 'simctl', 'spawn', phone.id, 'log', 'show', '--last', '16m', '--style', 'compact',
          '--predicate', 'subsystem == "com.apple.coreaudio" or subsystem == "com.apple.avfaudio" or subsystem == "com.apple.coremedia"', limit=300)
    for name in VARIANTS:
        for turn in range(4):
            app, when = told(phone.private / f'{name}-{turn}.log'), {}
            for x in app:
                when.setdefault(x.get('event'), {})[x['what']] = x
            other = phone.private / f'second-{name}-{turn}'
            if not when.get('open', {}).get('after') or not (other / 'sound.txt').is_file():
                print(f'{name:<8} {turn} not seen')
                continue
            since, until = max(when['open']['during']['at'], float((other / 'sound.txt').read_text()) + .3), when['open']['after']['at']
            print(f'{name:<8} {turn} open for {until - since:.1f} s: the first recorder silent {silence(phone.private, since, until):.2f} s, '
                  f'the second {silence(other, since, until):.2f} s')
    return 0


def waits_before(kind, system):
    """The part of the app that waits for the name of Boro, while the guide of a place sounds."""
    folder, app, bundle = WORK / LISTENER, WORK / LISTENER / 'Listener.app', 'com.tourmapsgo.listener'
    phone = ear = problem = None
    compiler = ('xcrun', '--sdk', 'iphonesimulator', 'swiftc', '-parse-as-library', '-I', folder, '-L', folder,
                '-target', f'{platform.machine()}-apple-ios15.6-simulator')
    try:
        app.mkdir(parents=True)
        must('The pretended Flutter did not compile', LISTENER, *compiler, '-module-name', 'Flutter', '-emit-module',
             '-emit-library', '-static', BUILDER / 'ios_listener/flutter.swift', '-o', folder / 'libFlutter.a')
        must('The listener did not compile', LISTENER, *compiler, '-module-name', 'Listener', BUILDER / 'ios_listener/probe.swift',
             BUILDER / 'ios_listener/ear.swift', APP / 'ios/Runner/TourmapsLocalVoice.swift', '-lFlutter', '-o', app / 'Listener')
        hum(app / 'guide.wav', 60)
        (app / 'Info.plist').write_bytes(plistlib.dumps({
            'CFBundleIdentifier': bundle, 'CFBundleExecutable': 'Listener', 'CFBundleName': 'Listener', 'CFBundleVersion': '1',
            'CFBundleShortVersionString': '1', 'CFBundlePackageType': 'APPL', 'MinimumOSVersion': '15.6', 'UIDeviceFamily': [1],
            'UILaunchScreen': {}, 'NSMicrophoneUsageDescription': 'x', 'NSSpeechRecognitionUsageDescription': 'x'}))
        must('The listener could not be signed', LISTENER, 'codesign', '--force', '--sign', '-', app)
        phone = Phone(LISTENER, kind, system)
        simctl('install', phone.id, app)
        simctl('privacy', phone.id, 'grant', 'microphone', bundle)
        ear, log, started = listen(phone.private), phone.private / 'app.log', time.monotonic()
        simctl('launch', f'--stdout={log}', f'--stderr={log}', phone.id, bundle)
        while '"leave"' not in log.read_text(encoding='utf-8', errors='replace'):
            if time.monotonic() - started > 5 * 60:
                raise RuntimeError('The listener did not finish')
            time.sleep(1)
        simctl('launch', phone.id, 'com.apple.Preferences')
        time.sleep(5)
    except (RuntimeError, OSError, subprocess.SubprocessError) as error:
        problem = str(error) if type(error) is RuntimeError else type(error).__name__
    if ear:
        ear.send_signal(signal.SIGINT)
        ear.wait(30)
    if phone:
        quiet('simctl', 'xcrun', 'simctl', 'shutdown', phone.id, limit=120)
    lines, code = waited(PRIVATE / LISTENER, problem)
    print(*lines, sep='\n')
    return code


def waited(folder, problem=None):
    """What to print of the listener, and the exit code.

    A simulator only cuts the sound for a moment when its session closes: an iPhone stops for good all that
    sounds in the app (Apple's reference of setActive). So each closing counts, and not only what was heard.
    """
    lines, bad = [], [problem] if problem else []
    app = told(folder / 'app.log') if (folder / 'app.log').is_file() else []
    session, when = [x for x in app if x['what'] == 'session'], {x.get('event', x['what']): {} for x in app}
    for line in app:
        when[line.get('event', line['what'])][line['what']] = line

    def tell(good, name, what, reason):
        lines.append(f'{"ok " if good else "BAD"} {name:<8} {what}')
        bad.extend([] if good else [reason])

    for event, meaning in {'turn': 'one of its turns ends', 'error': 'the recognizer fails', 'covered': 'the notifications cover the app',
                           'place': 'a place takes the microphone', 'leave': 'the app leaves the screen'}.items():
        since, until = (when.get(event, {}).get(x) for x in ('leave' if event == 'leave' else 'during', 'after'))
        # In the first three it also has to open again.
        again = event in ('place', 'leave') or since and until and any(
            x.get('type') == 'ready' and since['at'] <= x['at'] <= until['at'] for x in app)
        if not since or not until and event != 'leave' or not again:
            tell(False, event, 'not seen', f'nobody saw what happens when {meaning}')
            continue
        closed = sum(not x['open'] and since['at'] <= x['at'] <= (until['at'] if until else math.inf) for x in session)
        if event in ('place', 'leave'):
            tell(closed, event, f'{meaning}: its sound session {"closes" if closed else "stays open"}', f'it keeps the sound when {meaning}')
            continue
        quiet_for, lost = silence(folder, since['at'], until['at']), until['at'] - since['at'] - until['guide'] + since['guide']
        tell(not closed and lost < .5 and (quiet_for or 0) < .5, event,
             f'{meaning}: its sound session closed {closed} times under the guide, which was '
             + ('not recorded' if quiet_for is None else f'silent {quiet_for:.2f} s') + f' and lost {max(0, lost):.2f} s',
             f'it cuts the guide of a place when {meaning}')
    options = [x['options'] for x in session if x['open']]
    tell(options and all(x & 1 for x in options), 'music', 'it leaves the music of other apps alone' if options and all(x & 1 for x in options)
         else 'it stops the music of other apps', 'it stops the music of other apps')
    tell(options and not any(x & 4 for x in options), 'headset', 'wireless headphones keep their quality'
         if options and not any(x & 4 for x in options) else 'wireless headphones sound like a call', 'wireless headphones sound like a call')
    return [*lines, 'NOT WELL: ' + ', '.join(bad) if bad else 'ALL WELL'], 1 if bad else 0


def hum(file, seconds):
    """A steady note of 1000 Hz, 16 bits at 16 kHz."""
    note = array.array('h', (round(6000 * math.sin(math.pi * i / 8)) for i in range(16000)))
    with wave.open(str(file), 'wb') as opened:
        opened.setparams((1, 2, 16000, 0, 'NONE', ''))
        opened.writeframes(note.tobytes() * seconds)


def silence(folder, since, until):
    """Seconds without that note, in pieces of 20 ms. None: it was not recorded."""
    try:
        start, samples = float((folder / 'sound.txt').read_text()), array.array('h', (folder / 'sound.pcm').read_bytes())
    except (OSError, ValueError):
        return None
    waves = [[turn(math.pi * i / 8) for i in range(320)] for turn in (math.sin, math.cos)]
    pieces = (samples[i * 320:(i + 1) * 320] for i in range(max(0, int((since - start) * 50)), max(0, int((until - start) * 50))))
    return sum(math.hypot(*(sum(map(operator.mul, x, y)) for y in waves)) < 300 * 160 for x in pieces) / 50


def listen(folder):
    """Records what the phone plays. The walk goes on without it if this Mac does not allow it."""
    program = WORK / 'sound'
    if not program.exists() and quiet('sound', 'xcrun', '--sdk', 'macosx', 'swiftc', '-O',
                                      BUILDER / 'ios_simulators_sound.swift', '-o', program, limit=240) != 0:
        return None
    return subprocess.Popen([program, folder], stdin=subprocess.DEVNULL,
                            stdout=(PRIVATE / 'sound.log').open('a'), stderr=subprocess.STDOUT)


def heard(folder, since, until):
    """Share of that moment, in tenths of a second, in which something sounded. None: it was not recorded."""
    try:
        start = float((folder / 'sound.txt').read_text())
        with (folder / 'sound.pcm').open('rb') as file:
            file.seek(max(0, int((since - start) * 16000)) * 2)
            samples = array.array('h', file.read(int((until - since) * 16000) * 2))
    except (OSError, ValueError):
        return None
    pieces = [samples[i:i + 1600] for i in range(0, len(samples), 1600)]
    return sum(max(map(abs, x)) > 300 for x in pieces) / len(pieces) if pieces else None


def summary(report, problem=None, private=False):
    """The lines to print and the exit code. Only [private] ones say what went wrong."""
    lines, bad = [], [problem] if problem else []
    if report is None:
        return ['THE WALK LEFT NO REPORT', *bad], 1
    for step in report['steps']:
        lines.append(f'{"ok " if step["ok"] else "BAD"} {step["name"]:<16} {step["seconds"]:6.1f} s  {step["memory"]:4d} MB  '
                     f'{step["frames"]:4d} frames, 9 of 10 under {step["build90"] + step["raster90"]} ms, slowest {step["worst"]} ms'
                     + ('' if step.get('heard') is None else f', heard {step["heard"]:.0%} of the time'))
        if step.get('heard') is not None and step['heard'] < .5:
            bad.append(f'{step["name"]} was not heard')
        if not step['ok']:
            bad.append(step['name'])
            if private:
                lines.append('      ' + step['problem'])
    lines.append(f'{sum(x["taken"] for x in report["pictures"])} of {len(report["pictures"])} pictures')
    if any('heard' in step and step['heard'] is None for step in report['steps']):
        lines.append('NOTE: this Mac did not record the sound of this phone: nobody has heard it')
    if report.get('collisions'):
        bad.append(f'the app opens the microphone twice at once ({report["collisions"]} times); without this walk it would close by itself')
    for error in report['errors']:
        bad.append('an error')
        lines.append(f'ERROR x{error["times"]}' + (f' in {error["step"]}: {error["error"]}\n{error["stack"]}' if private else ''))
    if not report['finished']:
        bad.append('it did not finish')
    return [*lines, 'NOT WELL: ' + ', '.join(bad) if bad else 'ALL WELL'], 1 if bad else 0


def seal():
    PRIVATE.mkdir(parents=True, exist_ok=True)
    SEALED.mkdir(parents=True, exist_ok=True)
    plain = WORK / 'result.zip'
    with zipfile.ZipFile(plain, 'w', zipfile.ZIP_DEFLATED) as archive:
        for file in sorted(x for x in PRIVATE.rglob('*') if x.is_file()):
            archive.write(file, file.relative_to(PRIVATE))
    subprocess.run([OPENSSL, 'cms', '-encrypt', '-binary', '-stream', '-aes-256-cbc', '-outform', 'DER', '-in', str(plain),
                    '-out', str(SEALED / 'walk.cms'), str(BUILDER / 'ios_simulators_recipient.pem')], check=True)


# --- On the PC ---------------------------------------------------------------

def read(run_id, folder=None):
    key = Path(os.environ.get('IOS_SIMULATORS_KEY', ''))
    if not key.is_file():
        raise RuntimeError('Set IOS_SIMULATORS_KEY to the private key of builder/ios_simulators_recipient.pem')
    folder, code = Path(folder or key.parent) / f'run-{run_id}', 0
    env = {k: v for k, v in os.environ.items() if k not in ('GH_TOKEN', 'GITHUB_TOKEN', 'GITHUB_PAT')}
    with tempfile.TemporaryDirectory() as temporary:
        subprocess.run(['gh', 'run', 'download', run_id, '--repo', REPOSITORY, '--pattern', 'walk-*', '--dir', temporary],
                       check=True, env=env)
        for file in sorted(Path(temporary).rglob('*.cms')):
            plain, target = file.with_suffix('.zip'), folder / file.parent.name.removeprefix('walk-')
            subprocess.run([OPENSSL, 'cms', '-decrypt', '-binary', '-inform', 'DER', '-in', str(file), '-inkey', str(key),
                            '-out', str(plain)], check=True)
            with zipfile.ZipFile(plain) as archive:
                archive.extractall(target)
            print(f'\n== {target.as_posix()}')
            for phone in sorted(x for x in target.iterdir() if x.is_dir()):
                report = phone / 'report.json'
                lines, bad = waited(phone) if phone.name == LISTENER else summary(
                    json.loads(report.read_text(encoding='utf-8')) if report.is_file() else None, private=True)
                print(f'\n{phone.name}', *lines, sep='\n')
                code = max(code, bad)
            for log in sorted(target.glob('*-tests.log')):
                failed = re.findall(r'^.*(?:\[E\]|^not ok|✖|^FAIL:|^ERROR:|error: -\[).*$', log.read_text(encoding='utf-8', errors='replace'), re.M)
                print(log.stem, *(dict.fromkeys(failed) or ['no failures']), sep='\n  ')
    return code


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace', line_buffering=True)
    try:
        command, *arguments = sys.argv[1:] or ['help']
        actions = {'check': check, 'build': build, 'walk': walk, 'seal': seal, 'read': read}
        if command not in actions:
            raise SystemExit(__doc__)
        raise SystemExit(actions[command](*arguments))
    except Exception as error:
        # Only our own words may reach a public log.
        reason = str(error) if type(error) is RuntimeError else type(error).__name__
        print('STOP:', reason, file=sys.stderr)
        raise SystemExit(2)
