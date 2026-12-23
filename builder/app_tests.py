"""Every test of the private TourMaps app, in parallel, on free GitHub runners.

In the cloud, .github/workflows/app-tests.yml calls check, source, tools, run and
seal. The source is private and those logs are public, so they show only counts
and the names of failed tests. The complete output leaves the runner encrypted
for app_tests_recipient.pem and is kept three days.

On the PC that has the private key:
    python builder/app_tests.py ask COMMIT     starts a run, waits for it and reads it (2 or 3 minutes)
    python builder/app_tests.py read RUN_ID    only waits and reads
Both say what failed and why. They end with 0 when everything passed, 1 when
something failed and 2 when the run is not complete. COMMIT is a full SHA that is
already in GitHub, in any branch of the app; the workflow is the one of the branch
of this folder, as it is in GitHub. The key is the file named by APP_TESTS_KEY or,
without it, by tmp/app-tests-key.txt (ignored by Git).
"""
import datetime as dt
import hashlib
import itertools
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

REPOSITORY = 'Ahgarzon/tm-apk'
APP_REPOSITORY = 'Ahgarzon/tourmaps-mobile-ios'
SOURCE = f'git@github.com:{APP_REPOSITORY}.git'
API = 'https://tourmaps-api-62-171-153-218.sslip.io'
FLUTTER = '3.47.5'  # the version build.py compiles with
FLUTTER_SHA256 = '2132e990f236f8d22e7c6314b29a191a95b10d7cbcfec9b4e2e303d996652cbb'
FLUTTER_URL = ('https://storage.googleapis.com/flutter_infra_release/releases/stable/linux/'
               f'flutter_linux_{FLUTTER}-stable.tar.xz')
PARTS = 6
CHECKS = 'checks'  # the analyzer and the Node, Python and Java tests
LIMIT = 15 * 60  # seconds for one command; the job allows more, so a stuck part still seals its output

BUILDER = Path(__file__).resolve().parent
WORK = Path(os.environ.get('RUNNER_TEMP') or tempfile.gettempdir()) / 'app-tests'
APP = WORK / 'source'
PRIVATE = WORK / 'private'
SEALED = WORK / 'sealed'
TOOLS = Path.home() / 'app-tests-tools'  # cached in a public repository: only public tools and packages


# --- In the cloud -----------------------------------------------------------

def quiet(label, *args, cwd=None, env=None, limit=LIMIT):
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
    if quiet(label, *args, **options) != 0:
        raise RuntimeError(reason)


def output(**values):
    with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as file:
        file.writelines(f'{name}={value}\n' for name, value in values.items())


def full_sha(commit):
    if not isinstance(commit, str) or not re.fullmatch('[0-9a-f]{40}', commit):
        raise RuntimeError('source_commit must be the full SHA of a commit of the app')
    return commit


def check():
    """The commit asked by hand, or written in the pushed request file."""
    if os.environ['GITHUB_EVENT_NAME'] == 'workflow_dispatch':
        commit = os.environ['REQUESTED_COMMIT']
    else:
        commit = json.loads((BUILDER / 'requests/app-tests.json').read_text(encoding='utf-8'))['source_commit']
    print('App commit to test:', full_sha(commit))
    output(commit=commit)


def source():
    """Exactly that commit. The key exists only while Git uses it."""
    commit = os.environ['SOURCE_COMMIT']
    WORK.mkdir(parents=True, exist_ok=True)
    key = WORK / 'source-key'
    try:
        with open(os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as file:
            file.write(os.environ.pop('TOURMAPS_SOURCE_SSH_KEY').replace('\r', '').rstrip() + '\n')
        env = {**os.environ, 'GIT_SSH_COMMAND': f'ssh -i {key} -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes '
                                                f'-o UserKnownHostsFile={BUILDER / "github_known_hosts"}'}
        must('Git could not start', 'source', 'git', 'init', '--quiet', APP)
        must('The app commit could not be fetched', 'source', 'git', '-C', APP, 'fetch', '--quiet', '--depth=1',
             SOURCE, commit, env=env, limit=300)
    finally:
        key.unlink(missing_ok=True)
    must('The app commit could not be opened', 'source', 'git', '-C', APP, 'checkout', '--quiet', '--detach', commit)
    lock = hashlib.sha256((APP / 'pubspec.lock').read_bytes()).hexdigest()
    output(flutter=f'app-tests-tools-{FLUTTER}-', tools=f'app-tests-tools-{FLUTTER}-{lock[:16]}')


def app_env():
    env = {k: v for k, v in os.environ.items() if not k.startswith('TOURMAPS_')}
    return {**env, 'PUB_CACHE': str(TOOLS / 'pub-cache'), 'FLUTTER_SUPPRESS_ANALYTICS': 'true', 'CI': 'true',
            'PATH': f'{TOOLS / "flutter/bin"}:{env["PATH"]}'}


def tools():
    """Flutter and the locked packages: whatever the cache did not bring."""
    if not (TOOLS / 'flutter/bin/flutter').is_file():
        TOOLS.mkdir(exist_ok=True)
        archive = WORK / 'flutter.tar.xz'
        with urllib.request.urlopen(FLUTTER_URL, timeout=180) as response, archive.open('wb') as file:
            shutil.copyfileobj(response, file, 1024 * 1024)
        with archive.open('rb') as file:
            if hashlib.file_digest(file, 'sha256').hexdigest() != FLUTTER_SHA256:
                raise RuntimeError('The downloaded Flutter is not the reviewed one')
        # Tests never run on Android, a Linux window or the web; without those engines the cache is much smaller.
        unused = ('artifacts/engine/android-*', 'artifacts/engine/linux-x64-*', 'flutter_web_sdk')
        must('Flutter could not be unpacked', 'tools', 'tar', '--use-compress-program=xz -dT0', '-xf', archive, '-C', TOOLS,
             *(f'--exclude=flutter/bin/cache/{folder}' for folder in unused))
        archive.unlink()
    must('The locked packages could not be installed', 'tools', 'flutter', 'pub', 'get', '--enforce-lockfile',
         cwd=APP, env=app_env(), limit=600)


def part_files(app, part):
    """Whole files, the big ones spread first; each file belongs to one part.

    flutter test --total-shards takes a slice of every file instead, so each part
    would compile them all, and compiling is most of the time.
    """
    files = sorted(app.glob('test/**/*_test.dart'), key=lambda file: (-file.stat().st_size, file.as_posix()))
    return [file.relative_to(app).as_posix() for file in files[part - 1::PARTS]], len(files)


def flutter_report(lines, root=''):
    """What the JSON reporter of the test runner says, one event on each line."""
    report = {'name': 'flutter', 'passed': 0, 'failed': 0, 'skipped': 0, 'complete': False, 'failures': []}
    files, tests, said, passed = {}, {}, {}, set()

    def fail(number):
        test, (printed, errors) = tests[number], said[number]
        report['failed'] += 1
        report['failures'].append({
            'name': test['name'].replace(root, ''), 'file': files.get(test['suiteID'], '').replace(root, ''),
            'line': test.get('root_line') or test.get('line'), 'printed': '\n'.join(printed), 'why': '\n'.join(errors)})

    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue  # the runner was stopped in the middle of a line
        kind, number = event.get('type'), event.get('testID')
        if kind == 'suite':
            files[event['suite']['id']] = event['suite']['path'] or ''
        elif kind == 'testStart':
            tests[event['test']['id']] = event['test']
            said[event['test']['id']] = ([], [])
        elif kind == 'print':
            said[number][0].append(event['message'])
        elif kind == 'error':
            said[number][1].extend([event['error'], event['stackTrace']])
            if number in passed:  # it broke after it had already ended well
                passed.remove(number)
                report['passed'] -= 1
                fail(number)
        elif kind == 'testDone':
            if event['result'] != 'success':
                fail(number)
            elif event['skipped']:
                report['skipped'] += 1
            elif not event['hidden']:
                report['passed'] += 1
                passed.add(number)
        elif kind == 'done':
            report['complete'] = event['success'] is not None
    report['files'] = len(set(files.values()))
    return report


def flutter_tests(part):
    files, every = part_files(APP, part)
    events = PRIVATE / 'flutter.jsonl'
    code = quiet('flutter', 'flutter', 'test', '--no-pub', '--concurrency=4', '--reporter=expanded',
                 f'--file-reporter=json:{events}', f'--dart-define=TOURMAPS_API_BASE_URL={API}', *files,
                 # The tests of Boro also keep a picture of each screen.
                 cwd=APP, env={**app_env(), 'BORO_RENDER': str(PRIVATE)})
    lines = events.read_text(encoding='utf-8').splitlines() if events.is_file() else []
    report = flutter_report(lines, APP.as_posix() + '/')
    report['every_file'] = every
    if report['files'] != len(files) or code != (1 if report['failed'] else 0):
        report['complete'] = False
    return [report]


def node_report(text, code):
    counts = {name: int(value) for name, value in re.findall(r'^# (pass|fail|cancelled|skipped|tests) (\d+)$', text, re.M)}
    failures = [{'name': name, 'why': why} for name, why in
                re.findall(r'^ *not ok \d+ - (.*)\n((?: +.*\n)*)', text, re.M) if "'subtestsFailed'" not in why]
    failed = counts.get('fail', 0) + counts.get('cancelled', 0)
    return {'name': 'node', 'passed': counts.get('pass', 0), 'failed': failed, 'skipped': counts.get('skipped', 0),
            'complete': counts.get('tests', 0) > 0 and code == (1 if failed else 0), 'failures': failures}


def python_report(text, code):
    ran, ended = re.search(r'^Ran (\d+) tests? in ', text, re.M), re.search(r'^(?:OK|FAILED)(?: \(.*\))?$', text, re.M)
    counts = {name: int(value) for name, value in re.findall(r'(failures|errors|skipped)=(\d+)', ended[0] if ended else '')}
    failures = [{'name': name, 'why': why} for name, why in
                re.findall(r'^(?:FAIL|ERROR): (.*)\n([\s\S]*?)(?=^={70}$|^Ran |\Z)', text, re.M)]
    failed, skipped = counts.get('failures', 0) + counts.get('errors', 0), counts.get('skipped', 0)
    total = int(ran[1]) if ran else 0
    return {'name': 'python', 'passed': max(0, total - failed - skipped), 'failed': failed, 'skipped': skipped,
            'complete': total > 0 and code == (1 if failed else 0), 'failures': failures}


def single_report(name, text, code, label=None):
    """A program that only passes or fails."""
    failures = [] if code == 0 else [{'name': label or name, 'why': text}]
    return {'name': name, 'passed': int(code == 0), 'failed': int(code != 0), 'skipped': 0,
            'complete': code is not None, 'failures': failures}


def analyzer_report(text, code):
    errors = re.findall(r'^ *error • .*', text, re.M)
    label = f'{len(errors)} errors' if errors else 'the analyzer did not finish'
    report = single_report('analyzer', '\n'.join(errors) or text, code, label)
    return {**report, 'complete': code == 0 or bool(errors)}


def other_checks():
    def ran(label, *args, env=None):
        code = quiet(label, *args, cwd=APP, env=env or app_env())
        return (PRIVATE / (label + '.log')).read_text(encoding='utf-8', errors='replace'), code

    reports = [analyzer_report(*ran('analyzer', 'flutter', 'analyze', '--no-pub', '--no-fatal-infos', '--no-fatal-warnings')),
               node_report(*ran('node', 'node', '--test', '--test-reporter=tap',
                                *sorted(APP.glob('tourmaps-ci/ios/*.test.mjs')))),
               python_report(*ran('python', 'python3', '-m', 'unittest', 'discover', '-s', 'tourmaps-ci/ios', '-p', '*_test.py'))]
    java, classes, gate = Path(os.environ['JAVA_HOME_17_X64']) / 'bin', WORK / 'classes', 'TourmapsMicrophonePermissionGate'
    classes.mkdir(exist_ok=True)
    text, code = ran('java', java / 'javac', '-d', classes, f'android/app/src/main/java/com/gopluss/tourmapsgo/{gate}.java',
                     f'tourmaps-ci/android/{gate}Test.java')
    if code == 0:
        text, code = ran('java', java / 'java', '-cp', classes, f'com.gopluss.tourmapsgo.{gate}Test')
    return [*reports, single_report('java', text, code, gate + 'Test')]


def public(name):
    """One short line that cannot be taken for a command of the runner."""
    return ' '.join(name.replace('##[', '# [').split())[:200]


def run(part):
    started = time.monotonic()
    reports = other_checks() if part == CHECKS else flutter_tests(int(part))
    result = {'part': part, 'commit': os.environ['SOURCE_COMMIT'], 'seconds': round(time.monotonic() - started),
              'reports': reports}
    (PRIVATE / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding='utf-8')
    for report in reports:
        files = f' in {report["files"]} files' if 'files' in report else ''
        print(f'{report["name"]}: {report["passed"]} passed, {report["failed"]} failed, {report["skipped"]} skipped{files}'
              + ('' if report['complete'] else '. IT DID NOT FINISH'))
        for failure in report['failures']:
            print('  FAILED', public(failure['name']))
    print(f'{result["seconds"] / 60:.1f} minutes')
    return 0 if all(x['complete'] and not x['failed'] for x in reports) else 1


def seal(part, folder=None, sealed=None, certificate=BUILDER / 'app_tests_recipient.pem'):
    folder, sealed = folder or PRIVATE, sealed or SEALED
    sealed.mkdir(parents=True, exist_ok=True)
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temporary:
        plain = Path(temporary) / 'part.zip'
        with zipfile.ZipFile(plain, 'w', zipfile.ZIP_DEFLATED) as archive:
            for file in sorted(folder.iterdir()):
                archive.write(file, file.name)
        subprocess.run(['openssl', 'cms', '-encrypt', '-binary', '-aes-256-cbc', '-outform', 'DER', '-in', str(plain),
                        '-out', str(sealed / f'{part}.cms'), str(certificate)], check=True)


# --- On the PC ---------------------------------------------------------------

def private_key():
    pointer = BUILDER.parent / 'tmp/app-tests-key.txt'
    named = os.environ.get('APP_TESTS_KEY') or (pointer.read_text(encoding='utf-8').strip() if pointer.is_file() else '')
    if not named or not Path(named).is_file():
        raise RuntimeError('Set APP_TESTS_KEY to the private key of builder/app_tests_recipient.pem')
    return Path(named)


def unseal(file, key, folder):
    with tempfile.TemporaryDirectory() as temporary:
        plain = Path(temporary) / 'part.zip'
        opened = subprocess.run(['openssl', 'cms', '-decrypt', '-binary', '-inform', 'DER', '-in', str(file),
                                 '-inkey', str(key), '-out', str(plain)], capture_output=True)
        if opened.returncode:
            raise RuntimeError(f'{key} does not open {file.name}')
        with zipfile.ZipFile(plain) as archive:
            archive.extractall(folder)


# What Flutter always says around a failure, and the frames that are not ours.
NOISE = re.compile(
    r'═|When the exception was thrown, this was the stack|The following \w+ was thrown running a test:$'
    r'|This was caught by the test expectation|file://\S+ line \d+$|The test description was:'
    r'|(?:#\d+ .*\()?(?:dart:|package:(?:flutter|flutter_test|test_api|stack_trace|matcher|fake_async)\b)'
    r'|\(elided |<asynchronous suspension>|=+ asynchronous gap')


def explanation(failure, most=12):
    """Only the cause and our own lines; everything else is in the complete output."""
    blocks = re.findall(r'^══╡.*\n([\s\S]*?)(?=^═{9}|\Z)', failure.get('printed', ''), re.M)
    lines = [line.rstrip() for line in (blocks[0] if blocks else failure['why']).splitlines()]
    lines = [re.sub(r'(?:file://)?/\S*/app-tests/source/', '', line)[:200] for line in lines if line.strip()
             and not NOISE.match(line.strip()) and not failure['name'].endswith(line.strip())]
    return [*lines[:most], *([f'... {len(lines) - most} more lines'] if len(lines) > most else []),
            *([f'(and {len(blocks) - 1} more exceptions)'] if len(blocks) > 1 else [])]


def tally(reports):
    passed, failed, skipped = (sum(report[name] for report in reports) for name in ('passed', 'failed', 'skipped'))
    return f'{passed} passed, {failed} failed, {skipped} skipped'


def summary(results, jobs=(), asked=None):
    """The lines to print and the exit code."""
    lines, wrong = [], []
    minutes = {job['name'].split()[-1]: job['minutes'] for job in jobs}
    parts, files, every = {result['part']: result for result in results}, 0, 0
    for part in [*map(str, range(1, PARTS + 1)), CHECKS]:
        if part not in parts:
            wrong.append(f'part {part} left no result')
            continue
        said = []
        for report in parts[part]['reports']:
            said.append(report['name'] + ' ' + tally([report]))
            files, every = files + report.get('files', 0), max(every, report.get('every_file', 0))
            if not report['complete']:
                wrong.append(f'{report["name"]} of part {part} did not finish')
        lines.append(f'part {part:<6} {minutes.get(part, 0):4.1f} min  tests {parts[part]["seconds"] / 60:4.1f} min  ' + '; '.join(said))
    if files != every:
        wrong.append(f'{files} of {every} test files ran')
    if len({result['commit'] for result in results} | ({asked} if asked else set())) > 1:
        wrong.append('not every part tested the same commit that was asked')
    reports = [report for result in results for report in result['reports']]
    flutter, others = ([x for x in reports if (x['name'] == 'flutter') is wanted] for wanted in (True, False))
    lines += [f'FLUTTER {tally(flutter)}, {files} of {every} test files', f'THE REST {tally(others)}']
    failures = sorted(((failure.get('file') or report['name'], failure.get('line') or 0, failure)
                       for report in reports for failure in report['failures']), key=lambda row: row[:2])
    for place, group in itertools.groupby(failures, key=lambda row: row[0]):
        lines += ['', place]
        for _, line, failure in group:
            lines += [f'  FAILED {failure["name"]}' + (f' (line {line})' if line else ''), *('      ' + x for x in explanation(failure))]
    lines += ['NOT COMPLETE: ' + reason for reason in wrong]
    return lines, 2 if wrong else 1 if any(report['failed'] for report in reports) else 0


def local(*args):
    """What a command of this PC answers. Git and gh use the account of gh, never a token of the environment."""
    env = {k: v for k, v in os.environ.items() if k not in ('GH_TOKEN', 'GITHUB_TOKEN', 'GITHUB_PAT')}
    done = subprocess.run(args, cwd=BUILDER.parent, env=env, capture_output=True, text=True, encoding='utf-8', errors='replace')
    if done.returncode:
        raise RuntimeError(f'{args[0]}: {done.stderr.strip()}')
    return done.stdout.strip()


def gh(*args):
    return local('gh', *args, '--repo', REPOSITORY)


def ask(commit):
    """Start a run by hand and read it. Nothing changes in this folder."""
    full_sha(commit)
    private_key()
    try:
        local('gh', 'api', f'repos/{APP_REPOSITORY}/commits/{commit}', '--jq', '.sha')
    except RuntimeError as error:
        raise RuntimeError(f'{commit} is not in the GitHub of the app; push its branch first ({error})') from None
    said = gh('workflow', 'run', 'app-tests.yml', '--ref', local('git', 'branch', '--show-current'), '-f', 'source_commit=' + commit)
    run_id = re.search(r'/actions/runs/(\d+)', said)
    if not run_id:
        raise RuntimeError('The run started, but this gh does not say which one: read it with its number')
    time.sleep(10)
    return read(run_id[1], commit)


def read(run_id, asked=None):
    key = private_key()
    print(f'https://github.com/{REPOSITORY}/actions/runs/{run_id}')
    for _ in range(120):
        view = json.loads(gh('run', 'view', run_id, '--json', 'status,conclusion,jobs,startedAt,updatedAt'))
        if view['status'] == 'completed':
            break
        time.sleep(20)
    else:
        raise RuntimeError('The run has not ended; read it again later')
    when = lambda text: dt.datetime.fromisoformat(text.replace('Z', '+00:00'))
    span = lambda first, last: (when(last) - when(first)).total_seconds() / 60
    jobs = [{'name': job['name'], 'minutes': span(job['startedAt'], job['completedAt'])}
            for job in view['jobs'] if job['conclusion'] != 'skipped']
    folder = key.parent / f'run-{run_id}'
    shutil.rmtree(folder, ignore_errors=True)
    with tempfile.TemporaryDirectory() as temporary:
        gh('run', 'download', run_id, '--dir', temporary)
        for file in sorted(Path(temporary).rglob('*.cms')):
            unseal(file, key, folder / file.stem)
    results = [json.loads(file.read_text(encoding='utf-8')) for file in sorted(folder.glob('*/result.json'))]
    lines, code = summary(results, jobs, asked)
    print(f'{view["conclusion"]} in {span(view["startedAt"], view["updatedAt"]):.1f} minutes, app commit '
          + (results[0]['commit'] if results else 'unknown'))
    print(*lines, sep='\n')
    for part in sorted(folder.iterdir()):
        if not (part / 'result.json').is_file():
            print(f'part {part.name}:', *last_words(part), sep='\n   ')
            break
    print('\nComplete output:', folder.as_posix())
    return code


def last_words(part):
    """Why a part ended before its tests."""
    logs = [part / name for name in ('tools.log', 'source.log') if (part / name).is_file()]
    return logs[0].read_text(encoding='utf-8', errors='replace').splitlines()[-5:] if logs else ['no output']


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace', line_buffering=True)
    try:
        command, *arguments = sys.argv[1:] or ['help']
        actions = {'check': check, 'source': source, 'tools': tools, 'run': run, 'seal': seal, 'ask': ask, 'read': read}
        if command not in actions:
            raise SystemExit(__doc__)
        raise SystemExit(actions[command](*arguments))
    except Exception as error:
        # Only our own words may reach a public log.
        reason = str(error) if type(error) is RuntimeError else type(error).__name__
        print('STOP:', reason, file=sys.stderr)
        raise SystemExit(2)
