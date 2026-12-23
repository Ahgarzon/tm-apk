"""Pictures of the TourMaps app for its App Store page, on free GitHub Macs.

.github/workflows/ios-store-pictures.yml calls prepare once and leg many times.
A Mac with an Apple chip is hard to get, so the same one is used until the
pictures are good: prepare installs the tools and the private app, and every leg
walks on one phone with the newest commit of the branch. With nothing new to do
a leg waits for a push, so improving a picture never goes back to the queue.

builder/ios_store_walk is the walk: the real app and the real public service. It
is not the walk of builder/ios_simulators.py, which imitates the service; from
that program only the tools are used here.

The source is private and those logs are public: they show only fixed names and
numbers. Pictures leave encrypted for ios_simulators_recipient.pem.

builder/requests/ios-store-pictures.json says what to do:
  source_commit  the commit of the app, only read by prepare
  phones         for each Mac, the phones in the order they walk
  screens        steps of the walk to do again; all of them if it is empty
  questions      for each Mac, how many real questions Boro may get. What he
                 answered is kept in that Mac and used again for the next phone
  wait           minutes that a leg waits for another commit
  finish         true frees the Mac
"""
import json
import os
from pathlib import Path
import plistlib
import re
import subprocess
import sys
import time

import ios_simulators as base

BRANCH = 'claude/boro-publico-tienda-iphone-puente'
WALK = 'integration_test/store_walk_test.dart'
RUNNER = 'build/ios/iphonesimulator/Runner.app'
STATE = base.WORK / 'store.json'
ANSWERS = base.WORK / 'answers'
# The first that the Mac has: 1320x2868 and 2064x2752, the sizes that the App Store asks for.
MODELS = {'iphone': ('iPhone 17 Pro Max', 'iPhone 18 Pro Max', 'iPhone 16 Pro Max'),
          'ipad': ('iPad Pro 13-inch (M5)', 'iPad Pro 13-inch (M4)')}
SYSTEMS = {'macos-15': '26.2', 'macos-26': '26.5', 'xcode-27': '27.2', 'macos-26-intel': '26.5'}
HERE = ('2.4419', '-76.6063')  # Parque Caldas, Popayán
MOST_QUESTIONS = 5  # in one run, whatever the request says
# The configuration of the store archive (builder/build_ios_archive.sh). The live
# events need a private file that this build does not have: their address leads nowhere.
DEFINES = [f'--dart-define={x}' for x in (
    'ENABLE_TOURMAPS_JARVIS=true', 'TOURMAPS_INTERNAL_EVALUATION=false', 'TOURMAPS_TOURIST_EVENT_V2=true',
    f'TOURMAPS_API_BASE_URL={base.API}', f'TOURMAPS_JARVIS_URL={base.API}/api/v1/tourist/chat',
    'TOURMAPS_FIREBASE_DATABASE_URL=https://nothing-here.example.invalid')]


def request():
    return json.loads((base.BUILDER / 'requests/ios-store-pictures.json').read_text(encoding='utf-8'))


def git(*args):
    return subprocess.run(['git', '-C', base.BUILDER.parent, *args], capture_output=True, text=True, timeout=120)


def newest():
    """Opens the newest commit of the branch. Whether it was another one."""
    before = git('rev-parse', 'HEAD').stdout
    if git('fetch', '--quiet', '--depth=1', 'origin', BRANCH).returncode == 0:
        git('checkout', '--quiet', '--force', '--detach', 'FETCH_HEAD')
    return git('rev-parse', 'HEAD').stdout != before


def again():
    """This program may have changed with that commit."""
    sys.stdout.flush()
    os.execv(sys.executable, [sys.executable, *sys.argv])


def same_walk():
    """Whether the app that is compiled already has this walk: a change of this program alone needs no compiler."""
    ours, theirs = ({x.name: x.read_bytes() for x in folder.glob('*.dart')}
                    for folder in (base.BUILDER / 'ios_store_walk', base.APP / 'integration_test'))
    return ours == theirs


def put_walk():
    target = base.APP / 'integration_test'
    target.mkdir(exist_ok=True)
    for file in (base.BUILDER / 'ios_store_walk').glob('*.dart'):
        (target / file.name).write_bytes(file.read_bytes())


def prepare():
    os.umask(0o077)
    base.quiet('mac', 'sudo', '-n', 'mdutil', '-a', '-i', 'off')
    base.source(request()['source_commit'])
    env = base.tools()
    (base.WORK / 'env.json').write_text(json.dumps(env))
    put_walk()
    options = dict(cwd=base.APP, env=env)
    base.must('The locked packages could not be installed', 'packages', 'flutter', 'pub', 'get', '--enforce-lockfile', **options)
    base.must('The Xcode project could not be prepared', 'xcode-project', 'flutter', 'build', 'ios', '--config-only', '--debug',
              '--no-codesign', '--no-pub', '-t', WALK, *DEFINES, **options)
    base.must('The locked pods could not be installed', 'pods', 'pod', 'install', '--deployment', cwd=base.APP / 'ios', env=env)


def leg(number):
    os.umask(0o077)
    if newest():
        again()
    asked, mac, revision = request(), os.environ['MAC'], git('rev-parse', 'HEAD').stdout.strip()
    state = json.loads(STATE.read_text()) if STATE.exists() else {'phones': {}, 'questions': 0}
    if state.get('revision') != revision:
        state.update(revision=revision, done=[], built=state.get('built', False) and same_walk())
    todo = [x for x in asked['phones'].get(mac, []) if x not in state['done']]
    if asked.get('finish'):
        print('Nothing more is asked')
        return 0
    if not todo:
        print('Waiting for another commit')
        until = time.monotonic() + 60 * asked.get('wait', 20)
        while time.monotonic() < until:
            time.sleep(10)
            if newest():
                again()
        print('No other commit came')
        return 0
    print('Builder', revision[:7], '| phone:', todo[0])
    try:
        if not state['built']:
            put_walk()
            state['done'] = list(asked['phones'][mac])  # if it does not compile there is nothing to walk with
            STATE.write_text(json.dumps(state))
            env = json.loads((base.WORK / 'env.json').read_text())
            for known in state['phones'].values():  # with a phone on, Xcode has no room and does not even answer
                base.quiet('simctl', 'xcrun', 'simctl', 'shutdown', known, limit=120)
            base.must('The app did not compile', 'compile', 'flutter', 'build', 'ios', '--simulator', '--debug', '--no-pub',
                      '-t', WALK, *DEFINES, cwd=base.APP, env=env, limit=45 * 60)
            state.update(built=True, done=[])
        state['done'].append(todo[0])
        STATE.write_text(json.dumps(state))
        return walk_on(todo[0], mac, asked, state)
    finally:
        STATE.write_text(json.dumps(state))
        base.seal()
        (base.SEALED / number).mkdir()
        (base.SEALED / 'walk.cms').rename(base.SEALED / number / 'store.cms')
        base.PRIVATE.rename(base.WORK / f'private-{number}')


class Handset(base.Phone):
    """One phone for all the legs of its Mac. It speaks Spanish and its status bar is the one of Apple's pictures."""

    def __init__(self, name, system, state):
        self.private = base.PRIVATE / name
        self.private.mkdir(parents=True)
        for other, known in state['phones'].items():  # two at once do not fit in the memory of this Mac
            if other != name:
                base.quiet('simctl', 'xcrun', 'simctl', 'shutdown', known, limit=120)
        fresh = name not in state['phones']
        if fresh:
            state['phones'][name] = self.create(name, system)
        self.id = state['phones'][name]
        self.home = Path.home() / 'Library/Developer/CoreSimulator/Devices' / self.id / 'data'
        if fresh:
            self.speak_spanish()
        self.start()
        if fresh and not self.speaks_spanish():
            for setting in (('AppleLanguages', '-array', 'es-CO'), ('AppleLocale', 'es_CO')):
                base.simctl('spawn', self.id, 'defaults', 'write', '-g', *setting)
            base.simctl('shutdown', self.id)
            self.start()
            print('The phone was started again to speak Spanish')
        base.simctl('ui', self.id, 'appearance', 'light')
        base.simctl('ui', self.id, 'content_size', 'large')  # the size a phone comes with
        base.simctl('status_bar', self.id, 'override', '--time', '9:41', '--dataNetwork', 'wifi', '--wifiMode', 'active', '--wifiBars', 3,
                    '--cellularMode', 'active', '--cellularBars', 4, '--batteryState', 'charged', '--batteryLevel', 100)

    def create(self, name, system):
        started = time.monotonic()
        while True:  # a Mac that has just started knows the system before it knows its models
            listed = json.loads(base.simctl('list', 'runtimes', '--json'))['runtimes']
            for runtime in listed:  # Xcode 27 has two with the same number, and one is only for the iPhone that folds
                if not runtime['isAvailable'] or not runtime['version'].startswith(system) or 'iOS' not in runtime['name']:
                    continue
                known = {x['name']: x['identifier'] for x in runtime.get('supportedDeviceTypes', [])}
                if model := next((x for x in MODELS[name] if x in known), None):
                    print(f'{model}, iOS {runtime["version"]}')
                    return base.simctl('create', name, known[model], runtime['identifier']).strip()
            if time.monotonic() - started > 60:
                (base.PRIVATE / 'runtimes.log').write_text(json.dumps(listed, indent=1))
                raise RuntimeError(f'iOS {system} has no {MODELS[name][0]}')
            time.sleep(5)

    def speak_spanish(self):
        settings = self.home / 'Library/Preferences/.GlobalPreferences.plist'
        settings.parent.mkdir(parents=True, exist_ok=True)
        with settings.open('wb') as file:
            plistlib.dump({'AppleLanguages': ['es-CO'], 'AppleLocale': 'es_CO'}, file)

    def speaks_spanish(self):
        try:
            return 'es' in base.simctl('spawn', self.id, 'defaults', 'read', '-g', 'AppleLanguages')
        except RuntimeError:
            return False

    def start(self):
        base.quiet('simctl', 'xcrun', 'simctl', 'boot', self.id, limit=300)  # it may be on already
        base.must('The phone did not start', 'start', 'xcrun', 'simctl', 'bootstatus', self.id, '-b', limit=15 * 60)
        base.calm()

    def install(self, app):
        base.quiet('simctl', 'xcrun', 'simctl', 'uninstall', self.id, base.BUNDLE, limit=120)
        super().install(app)
        # Two steps to one side and back, for the reason written in the other program.
        base.simctl('location', self.id, 'set', ','.join(HERE))
        base.quiet('simctl', 'xcrun', 'simctl', 'location', self.id, 'start', '--speed=0.05', '--interval=1',
                   *[','.join(HERE), f'2.44192,{HERE[1]}'] * 25, limit=60)

    def do(self, what, name):
        if what == 'picture' and re.fullmatch('[a-z0-9-]+', name):
            base.simctl('io', self.id, 'screenshot', '--type=png', self.private / f'{name}.png')
            return True
        return super().do(what, name)


def walk_on(name, mac, asked, state):
    phone, problem, report = None, None, None
    try:
        phone = Handset(name, SYSTEMS[mac], state)
        phone.install(base.APP / RUNNER)
        left = max(0, min(asked.get('questions', {}).get(mac, 0), MOST_QUESTIONS - state['questions']))
        (phone.folder / 'asked.json').write_text(json.dumps({'screens': asked.get('screens', []), 'questions': left}))
        kept = phone.folder / 'answers'
        kept.mkdir()
        ANSWERS.mkdir(exist_ok=True)
        for file in ANSWERS.iterdir():
            (kept / file.name).write_bytes(file.read_bytes())
        try:
            problem = phone.walk(asked.get('minutes', 25) * 60)
        finally:
            for file in kept.iterdir():
                (ANSWERS / file.name).write_bytes(file.read_bytes())
            count = phone.folder / 'questions.txt'
            state['questions'] += len(count.read_text().splitlines()) if count.exists() else 0
            print('Real questions in this run:', state['questions'])
        report = json.loads((phone.folder / 'report.json').read_text(encoding='utf-8'))
    except (RuntimeError, OSError, subprocess.SubprocessError, StopIteration, ValueError) as error:
        # Only our own words may reach a public log.
        problem = problem or (str(error) if type(error) is RuntimeError else type(error).__name__)
    if phone and getattr(phone, 'folder', None):
        for part in ('report.json', 'questions.txt'):
            if (phone.folder / part).exists():
                (phone.private / part).write_bytes((phone.folder / part).read_bytes())
        (phone.private / 'answers').mkdir(exist_ok=True)
        for file in ANSWERS.iterdir():
            (phone.private / 'answers' / file.name).write_bytes(file.read_bytes())
    if problem == base.CLOSED and phone:
        base.crash_report(phone.process, phone.private, limit=60)
    for step in (report or {}).get('steps', []):
        print(f'{"ok " if step["ok"] else "BAD"} {step["name"]:<20} {step["seconds"]:6.1f} s, {step["pictures"]} pictures')
    print('NOT WELL: ' + problem if problem else 'The walk finished')
    return 0


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace', line_buffering=True)
    try:
        command, *arguments = sys.argv[1:] or ['help']
        actions = {'prepare': prepare, 'leg': leg}
        if command not in actions:
            raise SystemExit(__doc__)
        raise SystemExit(actions[command](*arguments))
    except Exception as error:
        print('STOP:', str(error) if type(error) is RuntimeError else type(error).__name__, file=sys.stderr)
        raise SystemExit(2)
