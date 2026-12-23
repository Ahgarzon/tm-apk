"""Reviewed TourMaps Android pilot builder. Public orchestration, private source/config.

No production/store deployment or messages. Public logs contain milestones only;
private source/test/build output never leaves the ephemeral runner. The VPS
delivery worker verifies the published artifact independently before WhatsApp.
"""
import base64
import contextlib
import glob
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import urllib.parse
import urllib.request
import zipfile
from diagnostics import failure_category
from native_qa import (native_output, wait_until_booted, wait_until_calm, diagnose_crash, assert_no_target_crash,
                       Phone, meet_guide, screen_reader)
from team_requests import check_environment
from channels import CHANNELS, next_number, version_name, identity, verified_pair
from source_gate import verify_dedicated_api_source
from realtime_config import android_realtime_defines
from release_notes import notification_summary
from lease_renewal import renew_owned

CHANNEL = 'Ahgarzon/tm-apk'
SOURCE = 'git@github.com:Ahgarzon/tourmaps-mobile-ios.git'
BRANCH = 'codex/ios-map-transfer-integrity-mac-20261027'
CERT = '79f0e7b026ef0634ad7b8b7f37fc07f40aac874897efa1ea0e0593bc05a8b8d5'
PACKAGE = 'com.gopluss.tourmapsgo'
FLUTTER = '3.47.5'
ROOT = Path(os.environ.get('RUNNER_TEMP', '/tmp')) / 'tourmaps-builder'
ROOT.mkdir(mode=0o700, exist_ok=True)
SOURCE_DIR = ROOT / 'source'
LOG = ROOT / 'private-logs'
LOG.mkdir(mode=0o700, exist_ok=True)
TOOLS = Path(__file__).resolve().parent
LOCK = threading.Lock()
STOP = threading.Event()
FAILED_RENEWAL = threading.Event()
QA_OWNED = False


def request(url, data=None, token=None, accept='application/vnd.github+json'):
    headers = {'User-Agent': 'TourMaps-central-builder', 'Accept': accept}
    if token:
        headers['Authorization'] = 'Bearer ' + token
    if data is not None:
        headers['Content-Type'] = 'application/json'
        data = json.dumps(data).encode()
    with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers), timeout=45) as r:
        return json.load(r)


def run(label, args, cwd=None, env=None, timeout=1800, data=None):
    file = LOG / (label + '.log')
    try:
        with file.open('ab') as log:
            r = subprocess.run([str(x) for x in args], cwd=cwd, env=env,
                               stdout=log, stderr=subprocess.STDOUT, timeout=timeout,
                               input=data, text=data is not None)
    except subprocess.TimeoutExpired:
        raise RuntimeError(label+' timeout; no private arguments/output exposure') from None
    if r.returncode:
        with file.open('rb') as log:
            log.seek(max(0, file.stat().st_size-1024*1024))
            category = failure_category(log.read().decode('utf-8', errors='replace'))
        raise RuntimeError(label+' failed ['+category+']; no APK promotion or private log exposure')


def output(args, cwd=None, env=None):
    r = subprocess.run([str(x) for x in args], cwd=cwd, env=env, capture_output=True,
                       text=True, timeout=90)
    if r.returncode:
        text = r.stderr.lower()
        categories = {'error in libcrypto': 'SSH private key encoding rejected',
                      'invalid format': 'SSH private key format rejected',
                      'permission denied': 'scoped SSH permission denied',
                      'host key verification failed': 'SSH host verification failed',
                      'connection timed out': 'SSH/network timeout',
                      'connection refused': 'SSH connection refused',
                      'could not resolve hostname': 'SSH hostname resolution failed',
                      'not a git repository': 'Git directory not initialized',
                      'repository not found': 'scoped source repository not accessible'}
        category = next((value for needle, value in categories.items() if needle in text), 'verification subprocess failed')
        raise RuntimeError(category + ' (command '+Path(str(args[0])).name+'); no private output exposure')
    return r.stdout.strip()


def download(url, destination, expected=None):
    h = hashlib.sha256()
    with urllib.request.urlopen(url, timeout=180) as response, destination.open('wb') as stream:
        while block := response.read(1024 * 1024):
            stream.write(block)
            h.update(block)
    if expected and h.hexdigest().lower() != expected.lower():
        raise RuntimeError('Tool/resource download hash mismatch')
    return h.hexdigest()


def key(name):
    file = ROOT / name
    value = os.environ[name].replace('\r\n', '\n')
    if not value.startswith('-----BEGIN OPENSSH PRIVATE KEY-----'):
        raise ValueError('Required scoped source/coordination capability absent')
    file.write_text(value.rstrip()+'\n')
    file.chmod(0o600)
    output(['ssh-keygen', '-y', '-f', file])
    return {'GIT_SSH_COMMAND': f'ssh -i {file} -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile={TOOLS / "github_known_hosts"}'}


def lease(action, domain='release-android'):
    with LOCK:
        env = {**os.environ, **COORD_ENV}
        text = output([sys.executable, TOOLS / 'coordination.py', action,
                       '--repo', ROOT / 'coordination.git', '--domain', domain,
                       '--lease-file', ROOT / ('lease-'+domain+'.json')], env=env)
        return json.loads(text)


def renew():
    renew_owned(STOP, FAILED_RENEWAL, lease, lambda: QA_OWNED)


def latest_source():
    value = output(['git', 'ls-remote', SOURCE, 'refs/heads/' + BRANCH], env=SOURCE_ENV)
    sha = value.split()[0]
    if not re.fullmatch(r'[0-9a-f]{40}', sha):
        raise ValueError('Integrated source unavailable')
    return sha


def guide():
    """Who the tourist talks to in this build. TOURMAPS_GUIDE=Jarvis brings the previous one back."""
    name = os.environ.get('TOURMAPS_GUIDE') or 'Boro'
    if name not in ('Boro', 'Jarvis'):
        raise ValueError('Unknown guide')
    return name


def app_defines():
    """What every published Android build tells the app, besides its Firebase project."""
    return ['--dart-define=ENABLE_TOURMAPS_JARVIS=true', '--dart-define=TOURMAPS_BORO='+str(guide() == 'Boro').lower(),
            '--dart-define=TOURMAPS_API_BASE_URL=https://tourmaps-api-62-171-153-218.sslip.io',
            '--dart-define=TOURMAPS_JARVIS_URL=https://tourmaps-api-62-171-153-218.sslip.io/api/v1/tourist/chat']


def resources():
    wrapper = SOURCE_DIR / 'android/gradle/wrapper/gradle-wrapper.jar'
    download('https://raw.githubusercontent.com/gradle/gradle/v8.14.0/gradle/wrapper/gradle-wrapper.jar',
             wrapper, '7d3a4ac4de1c32b59bc6a4eb8ecb8e612ccd0cf1ae1e99f66902da64df296172')
    archive = ROOT / 'vosk.zip'
    download('https://alphacephei.com/vosk/models/vosk-model-small-es-0.42.zip', archive,
             '09b239888f633ef2f0b4e09736e3d9936acfd810bc65d53fad45261762c6511f')
    with zipfile.ZipFile(archive) as z:
        for item in z.infolist():
            path = Path(item.filename)
            if path.is_absolute() or '..' in path.parts or path.parts[0] != 'vosk-model-small-es-0.42' or (item.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError('Unsafe model archive')
        z.extractall(ROOT / 'model')
    shutil.move(ROOT / 'model/vosk-model-small-es-0.42',
                SOURCE_DIR / 'android/app/src/main/assets/nadia-model')
    (SOURCE_DIR / 'android/gradlew').chmod(0o755)


def prepare_tools(pilot_signing=True):
    print('Preparing pinned cloud tools; free runner disk GiB='+str(round(shutil.disk_usage(ROOT).free/1024**3, 1)), flush=True)
    metadata = request('https://storage.googleapis.com/flutter_infra_release/releases/releases_linux.json')
    matches = [x for x in metadata['releases'] if x['version'] == FLUTTER and x['channel'] == 'stable']
    if len(matches) != 1 or not re.fullmatch(r'[a-f0-9]{64}', matches[0]['sha256']):
        raise ValueError('Pinned official Flutter not available')
    archive = ROOT / 'flutter.tar.xz'
    download(metadata['base_url'] + '/' + matches[0]['archive'], archive, matches[0]['sha256'])
    with tarfile.open(archive) as tar:
        tar.extractall(ROOT, filter='data')
    sdk = Path(os.environ['ANDROID_HOME'])
    manager = sdk / 'cmdline-tools/latest/bin/sdkmanager'
    env = {k: v for k, v in os.environ.items() if not k.startswith('TOURMAPS_') and k not in {'GH_TOKEN', 'GITHUB_TOKEN', 'GITHUB_PAT', 'GIT_SSH_COMMAND'}}
    env.update({'JAVA_HOME': os.environ['JAVA_HOME_17_X64'],
                'ANDROID_USER_HOME': str(ROOT / '.android'), 'PUB_CACHE': str(ROOT / 'pub-cache'),
                'GRADLE_USER_HOME': str(ROOT / 'gradle'), 'FLUTTER_SUPPRESS_ANALYTICS': 'true',
                'CI': 'true'})
    env['PATH'] = str(ROOT / 'flutter/bin') + ':' + env['JAVA_HOME'] + '/bin:' + env['PATH']
    run('sdk', [manager, 'platforms;android-36', 'build-tools;36.0.0', 'ndk;28.2.13676358'], env=env)
    env['ORG_GRADLE_PROJECT_TOURMAPS_MAPS_API_KEY'] = os.environ['TOURMAPS_MAPS_ANDROID_KEY']
    env['ORG_GRADLE_PROJECT_TOURMAPS_PILOT_SIGNING'] = 'true' if pilot_signing else 'false'
    return env


def prepare_source(source, pilot_signing=True, for_release=True):
    """Everything to compile that commit. A release is the head of the reviewed branch and passes every test;
    the matrix of emulators only needs to compile a commit of any branch."""
    if for_release:
        run('clone', ['git', 'clone', '--quiet', '--depth=1', '--single-branch', '--branch', BRANCH, SOURCE, SOURCE_DIR], env=SOURCE_ENV)
    else:
        SOURCE_DIR.mkdir()
        for args in (['init', '--quiet'], ['fetch', '--quiet', '--depth=1', SOURCE, source],
                     ['checkout', '--quiet', '--detach', 'FETCH_HEAD']):
            run('clone', ['git', *args], SOURCE_DIR, SOURCE_ENV)
    if output(['git', 'rev-parse', 'HEAD'], cwd=SOURCE_DIR) != source:
        raise ValueError('Source changed during checkout; retry a fresh cycle')
    verify_dedicated_api_source(SOURCE_DIR)
    if guide() == 'Boro' and not (SOURCE_DIR / 'lib/boro/boro_identity.dart').is_file():
        raise ValueError('Boro is not in this source yet')
    resources()
    run('linux-filemode', ['git', 'config', 'core.fileMode', 'false'], SOURCE_DIR)
    env = prepare_tools(pilot_signing=pilot_signing)
    android = ROOT / '.android'
    android.mkdir(mode=0o700, exist_ok=True)
    if pilot_signing:
        (android / 'debug.keystore').write_bytes(base64.b64decode(os.environ['TOURMAPS_PILOT_KEYSTORE_B64'], validate=True))
        (android / 'debug.keystore').chmod(0o600)
        cert = output([Path(env['JAVA_HOME']) / 'bin/keytool', '-J-Duser.language=en', '-list', '-v',
                       '-keystore', android / 'debug.keystore', '-storepass', 'android', '-alias', 'androiddebugkey'], env=env)
        digest = re.search(r'SHA256:\s*([A-Fa-f0-9:]+)', cert)
        if not digest or digest[1].replace(':', '').lower() != CERT:
            raise ValueError('Existing pilot certificate differs; no replacement key generated')
    firebase = json.loads(os.environ['TOURMAPS_FIREBASE_ANDROID_JSON'])
    if PACKAGE not in [x.get('client_info', {}).get('android_client_info', {}).get('package_name') for x in firebase.get('client', [])]:
        raise ValueError('Wrong Android Firebase client')
    (SOURCE_DIR / 'android/app/google-services.json').write_text(json.dumps(firebase))
    flutter = ROOT / 'flutter/bin/flutter'
    run('dependencies', [flutter, 'pub', 'get', '--enforce-lockfile'], SOURCE_DIR, env)
    if not for_release:
        return env
    # Widget tests exercise iOS too. Its transport gate rejects the Android-only
    # HTTP default before the mocked request runs, so supply the dedicated HTTPS
    # API only to the test compiler. The APK's own build settings are unchanged.
    run('flutter-tests', [flutter, 'test', '--no-pub',
                          '--dart-define=TOURMAPS_API_BASE_URL=https://tourmaps-api-62-171-153-218.sslip.io'],
        SOURCE_DIR, env)
    run('node-tests', ['node', '--test', *sorted(glob.glob(str(SOURCE_DIR / 'tourmaps-ci/ios/*.test.mjs')))], SOURCE_DIR, env)
    native_tests = ROOT / 'permission-unit-tests'
    native_tests.mkdir(mode=0o700, exist_ok=True)
    run('microphone-policy-compile', [Path(env['JAVA_HOME']) / 'bin/javac', '-d', native_tests,
        SOURCE_DIR / 'android/app/src/main/java/com/gopluss/tourmapsgo/TourmapsMicrophonePermissionGate.java',
        SOURCE_DIR / 'tourmaps-ci/android/TourmapsMicrophonePermissionGateTest.java'], env=env)
    run('microphone-policy-tests', [Path(env['JAVA_HOME']) / 'bin/java', '-cp', native_tests,
        'com.gopluss.tourmapsgo.TourmapsMicrophonePermissionGateTest'], env=env)
    run('analysis', [flutter, 'analyze', '--no-pub', '--no-fatal-infos', '--no-fatal-warnings'], SOURCE_DIR, env)
    if output(['git', 'status', '--porcelain'], cwd=SOURCE_DIR):
        raise ValueError('Source mutated during preparation')
    return env


def guide_present(adb, env, activity, channel):
    """Nothing is published if the tourist cannot find and open the guide, or if he has two names."""
    phone = Phone(adb, env, screen_reader(env, ROOT))
    try:
        for attempt in (1, 2):
            try:
                met = meet_guide(phone, guide())
                break
            except RuntimeError as problem:
                print(f'Native QA: attempt {attempt}: {problem}.', flush=True)
                if attempt == 2:
                    raise RuntimeError(str(problem)+'; no publication') from None
                # A slow emulator gets one more chance, from the beginning and with what it already answered.
                phone.shell('am force-stop '+PACKAGE)
                native_output([*adb, 'shell', 'am', 'start', '-W', '-n', PACKAGE+'/'+activity], env, 'launch')
        assert_no_target_crash(adb, env)
    except RuntimeError:
        diagnose_crash(adb, env, channel)
        raise
    finally:
        phone.close()
    print('Native QA: '+guide()+' is on the map and his chat opens. First run: '+', '.join(met)+'.', flush=True)


def native_smoke(apk, env, activity, channel='pilot'):
    """Dedicated ephemeral VM/AVD only; update the old pilot without uninstall."""
    lease('check', 'qa-isolated')
    print('APK identity/signature passed; preparing isolated native update/launch QA. Free disk GiB='+str(round(shutil.disk_usage(ROOT).free/1024**3, 1)), flush=True)
    sdk = Path(env['ANDROID_HOME'])
    image = 'system-images;android-35;google_apis;x86_64'
    run('emulator-sdk', [sdk / 'cmdline-tools/latest/bin/sdkmanager', 'emulator', image], env=env)
    if not Path('/dev/kvm').exists():
        raise RuntimeError('Cloud native QA needs KVM; no untested publication')
    run('ephemeral-kvm-permission', ['sudo', '-n', 'chmod', 'a+rw', '/dev/kvm'])
    env = {**env, 'ANDROID_AVD_HOME': str(ROOT / 'avd')}
    Path(env['ANDROID_AVD_HOME']).mkdir(mode=0o700, exist_ok=True)
    baseline = CHANNELS[channel]
    avd = 'TourMaps_Cloud_'+channel
    run('create-isolated-avd-'+channel, [sdk / 'cmdline-tools/latest/bin/avdmanager', 'create', 'avd',
        '--name', avd, '--package', image, '--device', 'pixel_6'], env=env, data='no\n')
    log = (LOG / 'emulator.log').open('ab')
    process = subprocess.Popen([str(sdk / 'emulator/emulator'), '-avd', avd,
        '-port', '5584', '-no-window', '-no-audio', '-no-boot-anim', '-no-snapshot',
        '-gpu', 'swiftshader_indirect', '-memory', '2048', '-cores', '2', '-accel', 'on'],
        env=env, stdout=log, stderr=subprocess.STDOUT)
    adb = [sdk / 'platform-tools/adb', '-s', 'emulator-5584']
    try:
        run('adb-wait', [*adb, 'wait-for-device'], env=env, timeout=180)
        wait_until_booted(adb, env, process)
        print(f'Native QA: isolated emulator fully booted; calm after {wait_until_calm(adb, env)} s.', flush=True)
        previous = ROOT / ('previous-'+channel+'.apk')
        download(baseline['url'], previous, baseline['sha256'])
        run('install-previous-'+channel, [*adb, 'install', str(previous)], env=env, timeout=120)
        print('Native QA: previous '+channel+' installed.', flush=True)
        old = native_output([*adb, 'shell', 'dumpsys', 'package', PACKAGE], env, 'previous-install-state')
        first = re.search(r'firstInstallTime=(.+)', old)
        run('update-without-uninstall', [*adb, 'install', '-r', str(apk)], env=env, timeout=120)
        current = native_output([*adb, 'shell', 'dumpsys', 'package', PACKAGE], env, 'updated-install-state')
        next_first = re.search(r'firstInstallTime=(.+)', current)
        if not first or not next_first or first[1] != next_first[1]:
            raise RuntimeError('Native update identity changed; no publication')
        print('Native QA: update without uninstall or data clear passed.', flush=True)
        run('clear-own-avd-log', [*adb, 'logcat', '-c'], env=env)
        launch = native_output([*adb, 'shell', 'am', 'start', '-W', '-n', PACKAGE + '/' + activity], env, 'launch')
        if 'Status: ok' not in launch or 'Error:' in launch:
            raise RuntimeError('Native launch failed; no publication')
        time.sleep(20)
        try:
            pid = native_output([*adb, 'shell', 'pidof', PACKAGE], env, 'application-process')
        except RuntimeError:
            diagnose_crash(adb, env, channel)
            raise
        if not re.fullmatch(r'\d+', pid):
            raise RuntimeError('Native app did not remain alive')
        try:
            assert_no_target_crash(adb, env)
        except RuntimeError:
            diagnose_crash(adb, env, channel)
            raise
        print('Native QA: app launched and remained alive without fatal crash.', flush=True)
        guide_present(adb, env, activity, channel)
        lease('check', 'qa-isolated')
        return {'native_runtime_smoke': True, 'guide': guide(), 'guide_opens_from_map': True,
                'update_from': baseline['baseline'],
                'without_uninstall_or_data_clear': True, 'android_api': 35,
                'physical_device': False, 'gps_voice_real_acceptance': False}
    finally:
        with contextlib.suppress(Exception):
            subprocess.run([str(x) for x in [*adb, 'emu', 'kill']], env=env, capture_output=True, timeout=10)
        with contextlib.suppress(Exception):
            process.wait(timeout=15)
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=10)
        log.close()


def list_releases(repo):
    rows = []
    for page in range(1, 21):
        batch = request(f'https://api.github.com/repos/{repo}/releases?per_page=100&page={page}',
                        token=os.environ['GH_TOKEN'])
        rows.extend(batch)
        if len(batch) < 100:
            return rows
    raise ValueError('Incomplete release history. Reconcile before publishing.')


def already_built(releases, source):
    def read(asset):
        return request(asset['url'], token=os.environ['GH_TOKEN'], accept='application/octet-stream')
    if verified_pair(releases, source, read):
        print('Current source already has both verified signing channels; no rebuild.')
        return True
    return False


def main():
    global SOURCE_ENV, COORD_ENV, QA_OWNED
    check_environment()
    SOURCE_ENV = {**os.environ, **key('TOURMAPS_SOURCE_SSH_KEY')}
    COORD_ENV = key('TOURMAPS_COORDINATION_SSH_KEY')
    source = latest_source()
    expected = os.environ.get('REQUESTED_SOURCE', '')
    if expected and expected != source:
        raise ValueError('Requested source is no longer current; no stale build')
    releases = list_releases(CHANNEL)
    if already_built(releases, source):
        return
    if os.environ.get('PREFLIGHT_ONLY', '').lower() == 'true':
        prepare_source(source)
        android_realtime_defines(json.loads((SOURCE_DIR / 'android/app/google-services.json').read_text()))
        print('Cloud toolchains, existing pilot certificate and source tests passed. PREFLIGHT ONLY: no APK built, published or sent.')
        return
    receipt = lease('acquire')
    if receipt.get('busy'):
        print('Another authorized Android release owns the central lease; queued for a later cycle.')
        return
    thread = threading.Thread(target=renew, daemon=True)
    thread.start()
    try:
        # The prior owner may have finished between the initial read and the lease.
        releases = list_releases(CHANNEL)
        if already_built(releases, source):
            return
        other = list_releases('jamesvidaltourmaps/tourmaps-apk')
        qa_receipt = lease('acquire', 'qa-isolated')
        if qa_receipt.get('busy'):
            print('Another authorized native QA owns its reservation; no duplicate build or publication.')
            return
        QA_OWNED = True
        # The existing scoped coordination key can read this same brain repo.
        # Only bounded JSON text is consumed; no retrieved program is executed.
        notes_repo = ROOT / 'coordination.git'
        notes_env = {**os.environ, **COORD_ENV}
        output(['git', 'fetch', '--quiet', '--depth=1', 'origin',
                'refs/heads/main:refs/remotes/origin/release-notes'], cwd=notes_repo, env=notes_env)
        notes_commit = output(['git', 'rev-parse', 'refs/remotes/origin/release-notes'], cwd=notes_repo)
        changes = notification_summary(output(['git', 'show',
            notes_commit + ':releases/change-notes.json'], cwd=notes_repo), source)
        number = next_number(releases+other)
        env = prepare_source(source)
        realtime_defines = android_realtime_defines(
            json.loads((SOURCE_DIR / 'android/app/google-services.json').read_text()))
        version = version_name((SOURCE_DIR / 'pubspec.yaml').read_text(), number)
        flutter = ROOT / 'flutter/bin/flutter'
        print('Source tests and error-level analysis passed; compiling compatible Android pilot. Free disk GiB='+str(round(shutil.disk_usage(ROOT).free/1024**3, 1)), flush=True)
        lease('check')
        run('apk-build', [flutter, 'build', 'apk', '--release', '--no-pub', '--build-name='+version,
            '--build-number='+str(number), *app_defines(), *realtime_defines], SOURCE_DIR, env)
        apk = SOURCE_DIR / 'build/app/outputs/flutter-apk/app-release.apk'
        build_tools = Path(env['ANDROID_HOME']) / 'build-tools/36.0.0'
        bundle = json.loads(os.environ['TOURMAPS_ORIGINAL_SIGNING_JSON'])
        original_key = ROOT / 'existing-original.jks'
        original_key.write_bytes(base64.b64decode(bundle['keystore_b64'], validate=True))
        original_key.chmod(0o600)
        signing_env = {**env, 'TM_ORIGINAL_STOREPASS': bundle['storePassword'],
                       'TM_ORIGINAL_KEYPASS': bundle['keyPassword']}
        original_cert = subprocess.run([str(Path(env['JAVA_HOME']) / 'bin/keytool'), '-exportcert',
            '-keystore', str(original_key), '-storepass:env', 'TM_ORIGINAL_STOREPASS',
            '-alias', bundle['keyAlias']], env=signing_env, capture_output=True, timeout=30)
        if original_cert.returncode or hashlib.sha256(original_cert.stdout).hexdigest() != CHANNELS['original']['cert']:
            raise ValueError('Original certificate differs; no new signing key created')
        original_apk = ROOT / 'original-candidate.apk'
        run('sign-existing-original', [build_tools / 'apksigner', 'sign', '--ks', original_key,
            '--ks-key-alias', bundle['keyAlias'], '--ks-pass', 'env:TM_ORIGINAL_STOREPASS',
            '--key-pass', 'env:TM_ORIGINAL_KEYPASS', '--out', original_apk, apk], env=signing_env)
        candidates = []
        for channel, candidate in [('pilot', apk), ('original', original_apk)]:
            cert = CHANNELS[channel]['cert']
            signed = output([build_tools / 'apksigner', 'verify', '--print-certs', candidate], env=env)
            if cert not in signed.lower():
                raise ValueError('APK channel certificate mismatch')
            badging_all = output([build_tools / 'aapt', 'dump', 'badging', candidate], env=env)
            if not all(x in badging_all.splitlines()[0] for x in [f"name='{PACKAGE}'", f"versionCode='{number}'", f"versionName='{version}'"]):
                raise ValueError('APK identity mismatch')
            activity = re.search(r"launchable-activity: name='([^']+)'", badging_all)
            if not activity:
                raise ValueError('APK launch activity missing')
            qa = native_smoke(candidate, env, activity[1], channel)
            tag, filename = identity(channel, version, number)
            asset = ROOT / filename
            shutil.copyfile(candidate, asset)
            sha = hashlib.file_digest(asset.open('rb'), 'sha256').hexdigest()
            manifest = {'application': 'TourMaps GO+', 'platform': 'android', 'version': version,
                'build_number': number, 'package': PACKAGE, 'source_commit': source,
                'clean_tree_at_build': True, 'channel': channel+'-not-Play-Store',
                'realtime_authority': 'v2',
                'builder_run': os.environ['GITHUB_RUN_URL'],
                'notification_summary': changes, 'notification_notes_commit': notes_commit,
                'signing': {'signature_verified': True, 'certificate_sha256': cert,
                            'compatible_with': CHANNELS[channel]['compatible_with']},
                'qa': {'flutter_tests': 'passed', 'node_tests': 'passed',
                       'native_permission_policy': 'passed', 'analysis_errors': 0, **qa},
                'artifact': {'filename': filename, 'bytes': asset.stat().st_size, 'sha256': sha,
                    'url': f'https://github.com/{CHANNEL}/releases/download/{tag}/'+urllib.parse.quote(filename, safe='')}}
            manifest_file = ROOT / channel / 'tourmaps-release.json'
            manifest_file.parent.mkdir(mode=0o700, exist_ok=True)
            manifest_file.write_text(json.dumps(manifest, indent=2))
            candidates.append((tag, asset, manifest_file, manifest))
        # Linux execute-bit normalization is local Git configuration, not a source edit.
        if output(['git', 'status', '--porcelain'], cwd=SOURCE_DIR):
            raise ValueError('Source mutated during build')
        if FAILED_RENEWAL.is_set() or latest_source() != source:
            raise ValueError('Lease/source changed; late artifact must not replace current work')
        lease('check')
        for tag, asset, manifest_file, manifest in candidates:
            channel = manifest['channel'].split('-')[0]
            run('release-draft-'+channel, ['gh', 'release', 'create', tag, '--repo', CHANNEL, '--draft', '--prerelease',
             '--target', os.environ['GITHUB_SHA'], '--title', f'TourMaps {version}+{number} — {channel} Android',
             '--notes', f'Fuente revisada: {source}. Canal {channel}, firma existente. Actualización nativa sin borrar datos aprobada; validación física pendiente. No es Google Play.'], timeout=90)
            run('release-upload-'+channel, ['gh', 'release', 'upload', tag, asset, manifest_file, '--repo', CHANNEL], timeout=240)
        for tag, asset, manifest_file, manifest in candidates:
            if FAILED_RENEWAL.is_set() or latest_source() != source:
                raise ValueError('Source moved before promotion; preserve draft only')
            lease('check')
            run('release-publish', ['gh', 'release', 'edit', tag, '--repo', CHANNEL, '--draft=false'], timeout=90)
            downloaded = ROOT / 'anonymous-check.apk'
            if download(manifest['artifact']['url'], downloaded) != manifest['artifact']['sha256'] or downloaded.stat().st_size != asset.stat().st_size:
                raise ValueError('Public full download verification failed; no delivery approval')
            print(json.dumps({'published': True, 'version': f'{version}+{number}', 'channel': manifest['channel'], 'source': source,
                              'sha256': manifest['artifact']['sha256'], 'download': manifest['artifact']['url'], 'physical_qa': False}))
    finally:
        STOP.set()
        thread.join(timeout=30)
        if QA_OWNED:
            with contextlib.suppress(Exception):
                lease('release', 'qa-isolated')
        with contextlib.suppress(Exception):
            lease('release')


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        # Exception text is ours; private subprocess output is never included.
        print('STOP: '+str(error), file=sys.stderr)
        raise SystemExit(1)
