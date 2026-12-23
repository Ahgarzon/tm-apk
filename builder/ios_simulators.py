"""The private TourMaps app on iPhone and iPad simulators, on free GitHub Macs.

.github/workflows/ios-simulators.yml calls check, build, walk and seal. One Mac
compiles one exact commit with the walk of builder/ios_walk, which goes through
the whole app with a pretend assistant. Then each phone of PHONES does the walk
on its own Mac while this program takes the pictures from outside.

The source is private and those logs are public: they show only fixed names and
numbers. The app travels encrypted between the Macs; pictures, videos, reports
and logs leave encrypted for ios_simulators_recipient.pem, for three days.

To walk through another commit, write its full SHA in
builder/requests/ios-simulators.json and push a claude/boro-publico-* branch or,
once this workflow is in main, start it by hand with the SHA. On the PC with the
private key (its file is named by IOS_SIMULATORS_KEY):
    python builder/ios_simulators.py read RUN_ID [FOLDER]
"""
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

REPOSITORY = 'Ahgarzon/tm-apk'
SOURCE = 'git@github.com:Ahgarzon/tourmaps-mobile-ios.git'
BUNDLE = 'com.tourmapsgo.app'
API = 'https://tourmaps-api-62-171-153-218.sslip.io'
FLUTTER_URL = ('https://storage.googleapis.com/flutter_infra_release/releases/stable/macos/'
               'flutter_macos_arm64_3.47.5-stable.zip')
FLUTTER_SHA256 = 'd4dd908b5f8f65515831b6d68ae33307a813f2b68947dded7a1994ee5ea7cead'  # as build_ios_archive.sh

# The app asks for iOS 15.6; the oldest simulator Apple still gives is iOS 16.
PHONES = {
    'oldest': ('macos-15', 'iPhone SE (3rd generation)', '16.4'),
    'small': ('macos-15', 'iPhone SE (3rd generation)', '26.2'),
    'large': ('macos-15', 'iPhone 17 Pro Max', '26.2'),
    'tablet': ('macos-15', 'iPad Pro 13-inch (M5)', '26.2'),
    'newest': ('xcode-27', 'iPhone 18 Pro Max', '27.2'),
}
WALK_LIMIT = 25 * 60  # the job allows more, so a stuck walk still leaves its pictures

BUILDER = Path(__file__).resolve().parent
WORK = Path(os.environ.get('RUNNER_TEMP') or tempfile.gettempdir()) / 'ios-simulators'
APP = WORK / 'source'
PRIVATE = WORK / 'private'
SEALED = WORK / 'sealed'
PACKED = WORK / 'packed/app.enc'
OPENSSL = next((x for x in ('/opt/homebrew/opt/openssl@3/bin/openssl',) if Path(x).exists()), 'openssl')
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


def simctl(*args, limit=120):
    done = subprocess.run(['xcrun', 'simctl', *map(str, args)], capture_output=True, text=True, timeout=limit)
    if done.returncode:
        with (PRIVATE / 'simctl.log').open('a') as log:
            log.write(f'{args[:3]}: {done.stderr}\n')
        raise RuntimeError(f'simctl {args[0]} failed')
    return done.stdout


def sha256(file):
    with Path(file).open('rb') as opened:
        return hashlib.file_digest(opened, 'sha256').hexdigest()


def secret():
    """The password of the app between the Macs of this run. Nobody writes it down."""
    return hmac.new(os.environ['TOURMAPS_SOURCE_SSH_KEY'].encode(),
                    b'ios-simulators ' + os.environ['GITHUB_RUN_ID'].encode(), 'sha256').hexdigest()


def crypt(direction, source, target):
    subprocess.run([OPENSSL, 'enc', direction, '-aes-256-cbc', '-pbkdf2', '-pass', 'env:APP_PASS', '-in', str(source),
                    '-out', str(target)], check=True, env={**os.environ, 'APP_PASS': secret()})


# --- What was asked ----------------------------------------------------------

def check():
    """The commit and the phones, asked by hand or written in the pushed request."""
    if os.environ['GITHUB_EVENT_NAME'] == 'workflow_dispatch':
        asked = {'source_commit': os.environ['REQUESTED_COMMIT'], 'phones': os.environ['REQUESTED_PHONES'].split()}
    else:
        asked = json.loads((BUILDER / 'requests/ios-simulators.json').read_text(encoding='utf-8'))
    commit, phones = asked['source_commit'], asked.get('phones') or list(PHONES)
    if not isinstance(commit, str) or not re.fullmatch('[0-9a-f]{40}', commit):
        raise RuntimeError('source_commit must be the full SHA of a commit of the app')
    if not set(phones) <= set(PHONES):
        raise RuntimeError('phones must be names of builder/ios_simulators.py: ' + ' '.join(PHONES))
    print('App commit:', commit, '| phones:', *phones)
    output(commit=commit, phones=json.dumps([{'phone': name, 'mac': PHONES[name][0]} for name in phones]))


# --- One Mac compiles the app ------------------------------------------------

def build():
    os.umask(0o077)
    source(os.environ['SOURCE_COMMIT'])
    env = tools()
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
    must('The Xcode project could not be prepared', 'xcode-project', 'flutter', 'build', 'ios', '--config-only', '--debug',
         '--no-codesign', '--no-pub', '-t', walk, *defines, **options)
    must('The locked pods could not be installed', 'pods', 'pod', 'install', '--deployment', cwd=APP / 'ios', env=env)
    must('The app did not compile', 'compile', 'flutter', 'build', 'ios', '--simulator', '--debug', '--no-pub', '-t', walk,
         *defines, limit=45 * 60, **options)
    if locks != {name: sha256(APP / name) for name in LOCKS}:
        raise RuntimeError('Compiling changed a lock file of the app')
    PACKED.parent.mkdir()
    subprocess.run(['tar', '-czf', str(WORK / 'app.tar.gz'), '-C', str(APP / 'build/ios/iphonesimulator'), 'Runner.app'], check=True)
    crypt('-e', WORK / 'app.tar.gz', PACKED)
    print(f'app: {PACKED.stat().st_size / 1e6:.0f} MB')
    output(sha256=sha256(PACKED))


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
        must('The app commit could not be fetched', 'source', 'git', '-C', APP, 'fetch', '--quiet', '--depth=1',
             SOURCE, commit, env=env, limit=300)
    finally:
        key.unlink(missing_ok=True)
    must('The app commit could not be opened', 'source', 'git', '-C', APP, 'checkout', '--quiet', '--detach', commit)


def tools():
    """The Flutter and CocoaPods of the store archive."""
    archive = WORK / 'flutter.zip'
    with urllib.request.urlopen(FLUTTER_URL, timeout=180) as response, archive.open('wb') as file:
        shutil.copyfileobj(response, file, 1024 * 1024)
    if sha256(archive) != FLUTTER_SHA256:
        raise RuntimeError('The downloaded Flutter is not the reviewed one')
    must('Flutter could not be unpacked', 'flutter', 'unzip', '-q', archive, '-d', WORK)
    archive.unlink()
    gems = WORK / 'gems'
    clean = {k: v for k, v in os.environ.items() if not k.startswith('TOURMAPS_')}
    env = {**clean, 'GEM_HOME': str(gems), 'GEM_PATH': str(gems), 'PUB_CACHE': str(WORK / 'pub'),
           'PATH': f'{gems / "bin"}:{WORK / "flutter/bin"}:{clean["PATH"]}', 'LANG': 'en_US.UTF-8',
           'COCOAPODS_DISABLE_STATS': 'true', 'FLUTTER_SUPPRESS_ANALYTICS': 'true',
           'FLUTTER_XCODE_ARCHS': 'arm64', 'FLUTTER_XCODE_ONLY_ACTIVE_ARCH': 'YES'}
    must('CocoaPods could not be installed', 'cocoapods', 'gem', 'install', 'cocoapods', '-v', '1.16.2', '--no-document', env=env)
    return env


# --- Another Mac holds the phone ---------------------------------------------

class Phone:
    def __init__(self, kind, system):
        PRIVATE.mkdir(parents=True, exist_ok=True)
        self.recording = None
        rows = lambda: json.loads(simctl('list', '--json'))
        runtime = lambda: next((x['identifier'] for x in rows()['runtimes']
                                if x['isAvailable'] and x['version'].startswith(system) and 'iOS' in x['name']), None)
        if not runtime():
            must(f'iOS {system} could not be installed', 'system', 'xcodebuild', '-downloadPlatform', 'iOS',
                 '-buildVersion', system, limit=20 * 60)
        model = next(x['identifier'] for x in rows()['devicetypes'] if x['name'] == kind)
        self.id = simctl('create', 'walk', model, runtime()).strip()
        # The keyboard of the phone, not the one of the computer.
        subprocess.run(['defaults', 'write', 'com.apple.iphonesimulator', 'ConnectHardwareKeyboard', '-bool', 'false'])
        simctl('boot', self.id)
        must('The phone did not start', 'start', 'xcrun', 'simctl', 'bootstatus', self.id, '-b', limit=15 * 60)
        self.home = Path.home() / 'Library/Developer/CoreSimulator/Devices' / self.id / 'data'
        if kind.startswith('iPad'):  # only its window can be turned
            subprocess.run(['open', '-a', 'Simulator', '--args', '-CurrentDeviceUDID', self.id])

    def install(self, app):
        simctl('install', self.id, app, limit=600)
        for permission in ('location', 'microphone'):
            simctl('privacy', self.id, 'grant', permission, BUNDLE)
        # simctl has no word for speech: its row is the one of the microphone.
        with sqlite3.connect(self.home / 'Library/TCC/TCC.db', timeout=20) as access:
            columns = [row[1] for row in access.execute('pragma table_info(access)')]
            access.execute(
                f'insert or replace into access ({",".join(columns)}) select '
                + ','.join("'kTCCServiceSpeechRecognition'" if x == 'service' else x for x in columns)
                + " from access where service = 'kTCCServiceMicrophone' and client = ?", (BUNDLE,))
        simctl('location', self.id, 'set', '2.4418,-76.6063')  # Parque Caldas, Popayán
        self.folder = Path(simctl('get_app_container', self.id, BUNDLE, 'data').strip()) / 'Documents/walk'
        self.folder.mkdir(parents=True)
        (self.folder / 'outside').touch()

    def launch(self):
        """Opens the app, or brings it back if it was open."""
        said = simctl('launch', f'--stdout={PRIVATE / "app.log"}', f'--stderr={PRIVATE / "app.log"}', self.id, BUNDLE,
                      '-AppleLanguages', '(es-CO)', '-AppleLocale', 'es_CO')
        return int(said.split(':')[1])

    def do(self, what, name):
        """What the walk asks for. Whether it was done."""
        if not re.fullmatch('[a-z0-9-]*', name):
            return False
        if what == 'picture':
            simctl('io', self.id, 'screenshot', '--type=jpeg', PRIVATE / f'{name}.jpg')
        elif what == 'record':
            self.recording = subprocess.Popen(
                ['xcrun', 'simctl', 'io', self.id, 'recordVideo', '--codec=h264', '--force', str(PRIVATE / f'{name}.mov')],
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            return 'started' in self.recording.stderr.readline().lower()
        elif what == 'stop':
            self.recording.send_signal(signal.SIGINT)
            self.recording.wait(30)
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
        started, self.process = time.monotonic(), self.launch()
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
            if not self.open():
                return 'THE APP CLOSED BY ITSELF'
            time.sleep(.04)
        return 'OUT OF TIME'

    def open(self):
        try:
            os.kill(self.process, 0)
            return True
        except ProcessLookupError:
            return False


def walk(name):
    _, kind, system = PHONES[name]
    if sha256(PACKED) != os.environ['APP_SHA256']:
        raise RuntimeError('The packed app is not the one that was compiled')
    crypt('-d', PACKED, WORK / 'app.tar.gz')
    subprocess.run(['tar', '-xzf', str(WORK / 'app.tar.gz'), '-C', str(WORK)], check=True)
    began = time.time()
    phone = Phone(kind, system)
    phone.install(WORK / 'Runner.app')
    problem = phone.walk()
    report = phone.folder / 'report.json'
    if report.is_file():
        shutil.copy(report, PRIVATE)
    for crash in (Path.home() / 'Library/Logs/DiagnosticReports').glob('Runner*.ips'):
        if crash.stat().st_mtime > began:
            shutil.copy(crash, PRIVATE)
            problem = problem or 'THE APP CLOSED BY ITSELF'
    quiet('system', 'xcrun', 'simctl', 'spawn', phone.id, 'log', 'show', '--last', '30m', '--style', 'compact',
          '--predicate', 'process == "Runner"', limit=120)
    lines, code = summary(json.loads(report.read_text(encoding='utf-8')) if report.is_file() else None, problem)
    print(f'{kind}, iOS {system}', *lines, sep='\n')
    return code


def summary(report, problem=None, private=False):
    """The lines to print and the exit code. Only [private] ones say what went wrong."""
    lines, bad = [], [problem] if problem else []
    if report is None:
        return ['THE WALK LEFT NO REPORT', *bad], 1
    for step in report['steps']:
        lines.append(f'{"ok " if step["ok"] else "BAD"} {step["name"]:<16} {step["seconds"]:6.1f} s  {step["memory"]:4d} MB  '
                     f'{step["frames"]:4d} frames, 9 of 10 under {step["build90"] + step["raster90"]} ms, slowest {step["worst"]} ms')
        if not step['ok']:
            bad.append(step['name'])
            if private:
                lines.append('      ' + step['problem'])
    lines.append(f'{sum(x["taken"] for x in report["pictures"])} of {len(report["pictures"])} pictures')
    for error in report['errors']:
        bad.append('an error')
        lines.append(f'ERROR x{error["times"]}' + (f' in {error["step"]}: {error["error"]}\n{error["stack"]}' if private else ''))
    if not report['finished']:
        bad.append('it did not finish')
    return [*lines, 'NOT WELL: ' + ', '.join(bad) if bad else 'ALL WELL'], 1 if bad else 0


def seal(name):
    PRIVATE.mkdir(parents=True, exist_ok=True)
    SEALED.mkdir(parents=True, exist_ok=True)
    plain = WORK / 'result.zip'
    with zipfile.ZipFile(plain, 'w', zipfile.ZIP_DEFLATED) as archive:
        for file in sorted(PRIVATE.iterdir()):
            archive.write(file, file.name)
    subprocess.run([OPENSSL, 'cms', '-encrypt', '-binary', '-stream', '-aes-256-cbc', '-outform', 'DER', '-in', str(plain),
                    '-out', str(SEALED / f'{name}.cms'), str(BUILDER / 'ios_simulators_recipient.pem')], check=True)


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
            plain, target = file.with_suffix('.zip'), folder / file.stem
            subprocess.run([OPENSSL, 'cms', '-decrypt', '-binary', '-inform', 'DER', '-in', str(file), '-inkey', str(key),
                            '-out', str(plain)], check=True)
            with zipfile.ZipFile(plain) as archive:
                archive.extractall(target)
            report = target / 'report.json'
            print(f'\n== {file.stem}: {target.as_posix()}')
            if report.is_file() or file.stem in PHONES:
                lines, bad = summary(json.loads(report.read_text(encoding='utf-8')) if report.is_file() else None, private=True)
                print(*lines, sep='\n')
                code = max(code, bad)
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
