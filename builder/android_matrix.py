"""TourMaps on many Androids at once, on free runners: what to test, the APKs and the table.

  plan   checks the request and says which phones run
  build  one APK of an exact commit of the app, and the public version it has to update
  table  the result of every phone in the summary of the run
  read   on the owner's computer: pictures and private logs of a run

It publishes nothing: no release, no store, no messages.
"""
import argparse
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import zipfile

OWNER_ID = '114458437'
REQUEST = Path(__file__).with_name('requests') / 'android-matrix.json'


def phone(api, width, height, density, question, memory=4096, letters=1.0, dark=False, accept=True, language='es-CO',
          buttons=True):
    """width and height are the ones the app sees (dp). accept: what is answered to every permission.
    buttons: it has Back, Home and Recents at the bottom, or gestures."""
    return dict(api=api, width=width, height=height, density=density, memory=memory, letters=letters, dark=dark,
                accept=accept, language=language, buttons=buttons, question=question)


# One question each, without accents because a cable types them. The emulator draws with the processor: with much more
# than a million dots it has no time left for the microphone, so the phones that have to hear his name have fewer. The
# ones of 15 and 16 only give an error, so the visitor who refuses the microphone and speaks French has one of them.
DEVICES = {
    'android-7-pequeno': phone(24, 320, 568, 320, 'Cuentame de la Torre del Reloj', memory=2048, accept=False),
    'android-8-2gb': phone(26, 360, 640, 320, 'Donde venden empanadas de pipian', memory=2048),
    'android-9-ingles': phone(28, 360, 720, 320, 'What can I visit near here', language='en-US'),
    'android-11-pequeno-letra-grande': phone(30, 320, 640, 320, 'Que museos hay en el centro', letters=1.3),
    'android-12-tableta': phone(31, 800, 1280, 160, 'Como llego al Puente del Humilladero'),
    'android-13-oscuro': phone(33, 360, 800, 320, 'Recomiendame un cafe tranquilo', dark=True, buttons=False),
    'android-14-grande': phone(34, 448, 998, 240, 'Quien fue Francisco Jose de Caldas'),
    'android-15-frances-letra-muy-grande': phone(35, 411, 914, 420, 'Que visiter dans le centre', letters=1.5, dark=True,
                                                 accept=False, language='fr-FR'),
    'android-16-normal': phone(36, 412, 915, 420, 'Marcame una ruta cerca de mi'),
}
LAST_WITH_JARVIS = 95  # the versions after it have Boro


# ---- The request ----

def check_request(environ, asked):
    """Who asks and what for, before anything runs. Returns the plan without secrets."""
    if environ.get('GITHUB_ACTOR_ID') != OWNER_ID or environ.get('GITHUB_REPOSITORY') != 'Ahgarzon/tm-apk':
        raise ValueError('Only the owner of the builder may start the matrix')
    if set(asked) - {'source_commit', 'guide', 'question', 'devices', 'update_from', 'apk_run',
                     'published_candidate', 'published_public'}:
        raise ValueError('Unknown field in the request')
    text = {name: str(asked.get(name) or '').strip() for name in ('source_commit', 'apk_run', 'published_candidate',
                                                                  'published_public', 'devices')}
    guide, number = asked.get('guide') or 'Boro', str(asked.get('update_from') or '98')
    if guide not in ('Boro', 'Jarvis') or not re.fullmatch(r'[1-9]\d{1,4}', number):
        raise ValueError('Unknown guide or number')
    ways = [bool(text['source_commit']), bool(text['apk_run']), bool(text['published_candidate'])]
    if ways.count(True) != 1 or bool(text['published_candidate']) != bool(text['published_public']):
        raise ValueError('Exactly one is needed: a commit, an earlier run, or two published tags')
    for name, pattern in (('source_commit', r'[0-9a-f]{40}'), ('apk_run', r'\d{6,15}'),
                          ('published_candidate', r'[\w.+-]{3,80}'), ('published_public', r'[\w.+-]{3,80}')):
        if text[name] and not re.fullmatch(pattern, text[name]):
            raise ValueError(f'Invalid {name}')
    names = [name for name in re.split(r'[\s,]+', text['devices']) if name] or list(DEVICES)
    if set(names) - set(DEVICES):
        raise ValueError('Unknown phone; there are: '+', '.join(DEVICES))
    former = re.search(r'\d+$', text['published_public'] or number)  # every public tag ends with its number
    if not former:
        raise ValueError('The tag of the earlier public APK has to end with its number')
    return {'guide': guide, 'guide_before': 'Jarvis' if int(former[0]) <= LAST_WITH_JARVIS else 'Boro',
            'question': asked.get('question') not in (False, 'false'), 'devices': names, 'update_from': int(number),
            **{name: text[name] for name in text if name != 'devices'}}


def published(tag, token):
    """The only APK of a public release, with the hash that GitHub computed."""
    import build as b
    release = b.request(f'https://api.github.com/repos/{b.CHANNEL}/releases/tags/{tag}', token=token)
    files = [asset for asset in release['assets'] if asset['name'].endswith('.apk')]
    if release['draft'] or len(files) != 1 or not (files[0].get('digest') or '').startswith('sha256:'):
        raise ValueError('That release does not have exactly one verified APK')
    return {'url': files[0]['browser_download_url'], 'sha256': files[0]['digest'].partition(':')[2], 'tag': tag}


def plan():
    asked = (json.loads(REQUEST.read_text(encoding='utf-8')) if os.environ['GITHUB_EVENT_NAME'] == 'push'
             else json.loads(os.environ['ASKED']))
    made = check_request(os.environ, asked)
    if made['published_candidate']:
        for name in ('candidate', 'public'):
            made[name] = published(made['published_'+name], os.environ['GH_TOKEN'])
    made['apk_run'] = made['apk_run'] or os.environ['GITHUB_RUN_ID']
    with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as out:
        out.write(f"plan={json.dumps(made)}\ndevices={json.dumps(made['devices'])}\n"
                  f"build={str(bool(made['source_commit'])).lower()}\nsealed={str('candidate' not in made).lower()}\n"
                  f"apk_run={made['apk_run']}\n")
    print(f"Matrix of {len(made['devices'])} phones; the guide has to be {made['guide']}.")


# ---- The APKs ----

def sealing_key(secret, run):
    """The files that travel between jobs of a public repository can be downloaded by anybody."""
    if not secret or not re.fullmatch(r'\d+', str(run)):
        raise ValueError('No key for the APKs')
    return hmac.new(secret.encode(), f'android-matrix {run}'.encode(), hashlib.sha256).hexdigest()


def _cipher(way, source, destination, key):
    done = subprocess.run(['openssl', 'enc', way, '-aes-256-cbc', '-pbkdf2', '-in', str(source), '-out', str(destination),
                           '-pass', 'env:MATRIX_KEY'], env={**os.environ, 'MATRIX_KEY': key}, capture_output=True)
    if done.returncode:
        raise ValueError('The APKs of that run cannot be opened')


def seal(source, destination, key):
    _cipher('-e', source, destination, key)


def open_sealed(source, destination, key):
    _cipher('-d', source, destination, key)


def public_apk(b, number, env, folder):
    """The bundle that Google Play received, as an APK with the test signature: the same code and the same data."""
    java = Path(env['JAVA_HOME']) / 'bin/java'
    row = next((row for row in b.list_releases(b.CHANNEL)
                if re.fullmatch(rf'v[0-9.]+-tourmaps-store{number}', row['tag_name'])), None)
    if not row:
        raise ValueError(f'There is no bundle of the public version {number}')
    bundle = next(asset for asset in row['assets'] if asset['name'].endswith('.aab'))
    b.run('public-download', ['gh', 'release', 'download', row['tag_name'], '--repo', b.CHANNEL, '--pattern',
                              bundle['name'], '--dir', folder], timeout=600)
    file = folder / bundle['name']
    if 'sha256:'+hashlib.sha256(file.read_bytes()).hexdigest() != bundle['digest']:
        raise ValueError('The bundle of the public version is damaged')
    from build_store_bundle import BUNDLETOOL_SHA256, BUNDLETOOL_VERSION
    tool = folder / 'bundletool.jar'
    b.download(f'https://github.com/google/bundletool/releases/download/{BUNDLETOOL_VERSION}/bundletool-all-'
               f'{BUNDLETOOL_VERSION}.jar', tool, BUNDLETOOL_SHA256)
    b.run('public-apk', [java, '-jar', tool, 'build-apks', f'--bundle={file}', f"--output={folder / 'public.apks'}",
                         '--mode=universal', f"--ks={Path(env['ANDROID_USER_HOME']) / 'debug.keystore'}",
                         '--ks-key-alias=androiddebugkey', '--ks-pass=pass:android', '--key-pass=pass:android'], env=env)
    with zipfile.ZipFile(folder / 'public.apks') as archive:
        archive.extract('universal.apk', folder)
    return folder / 'universal.apk'


def build():
    import build as b
    made = json.loads(os.environ['PLAN'])
    os.environ['TOURMAPS_GUIDE'] = made['guide']
    b.SOURCE_ENV = {**os.environ, **b.key('TOURMAPS_SOURCE_SSH_KEY')}
    env = b.prepare_source(made['source_commit'], for_release=False)
    number = made['update_from']+1
    version = b.version_name((b.SOURCE_DIR / 'pubspec.yaml').read_text(encoding='utf-8'), number)
    print(f'Compiling {version} ({number}) with {made["guide"]} for the emulators.', flush=True)
    realtime = b.android_realtime_defines(json.loads((b.SOURCE_DIR / 'android/app/google-services.json').read_text()))
    b.run('matrix-apk-build', [b.ROOT / 'flutter/bin/flutter', 'build', 'apk', '--release', '--no-pub',
                               '--target-platform=android-x64', '--build-name='+version, '--build-number='+str(number),
                               *b.app_defines(), *realtime], b.SOURCE_DIR, env)
    folder = b.ROOT / 'public'
    folder.mkdir()
    out = Path(os.environ['SEALED'])
    out.mkdir(parents=True)
    key = sealing_key(os.environ['TOURMAPS_PILOT_KEYSTORE_B64'], os.environ['GITHUB_RUN_ID'])
    seal(b.SOURCE_DIR / 'build/app/outputs/flutter-apk/app-release.apk', out / 'candidate.sealed', key)
    seal(public_apk(b, made['update_from'], env, folder), out / 'public.sealed', key)
    print('Both APKs are ready and sealed for the phones.')


# ---- The table ----

COLUMNS = {
    'instala': 'Instala', 'abre': 'Abre', 'respeta-un-no': 'Respeta un no', 'en-el-mapa': 'En el mapa',
    'controles-libres': 'Controles libres', 'botones': 'Botones del teléfono a la vista',
    'escucha-al-instalar': 'Escucha al instalar', 'abre-el-chat': 'Abre el chat',
    'responde': 'Responde', 'habla': 'Habla',
    'gira': 'Gira', 'sale-y-vuelve': 'Sale y vuelve', 'cierra-el-chat': 'Cierra', 'oye-boro': 'Oye «Boro»',
    'en-otra-pantalla': 'También en Ciudades', 'actualiza': 'Actualiza', 'recuerda': 'Recuerda',
    'un-solo-nombre': 'Un solo nombre', 'sin-cierres': 'Sin cierres', 'sin-bloqueos': 'Sin bloqueos',
    'sin-errores': 'Sin errores',
}
# What may be left without checking where the emulator has no sound, no question was wanted, no microphone was given or
# the phone has gestures.
OPTIONAL = {'botones', 'escucha-al-instalar', 'responde', 'habla', 'oye-boro', 'en-otra-pantalla', 'recuerda'}


def verdict(result):
    """The checks of one phone that failed or that nobody made."""
    checks = result.get('checks', {})
    return [name for name in COLUMNS if (checks.get(name) or {}).get('good') is not True
            and not (name in OPTIONAL and name in checks and checks[name]['good'] is None)]


def heard(made, results, check):
    """How he answered to his name there. A phone where nobody could check it is not one that heard."""
    rows = [results.get(name, {}) for name in made['devices']]
    good = [row.get('checks', {}).get(check, {}).get('good') for row in rows]
    calls = [row['calls'][check] for row in rows if check in row.get('calls', {})]
    answered, said, cut = (sum(call[part] for call in calls if part < len(call)) for part in range(3))
    return (f'{answered} de {said} veces'+(f' (en {cut} el emulador cortó la palabra)' if cut else '')
            + f', y bien en {good.count(True)} de {len(good)} teléfonos ({good.count(False)} mal, {good.count(None)} sin comprobar)')


def table_text(made, results):
    def cell(check):
        return {True: 'sí', False: '**NO**', None: '–'}[check['good']] if check else '**falta**'
    lines = [f"### TourMaps en {len(made['devices'])} Android, con {made['guide']}", '',
             '| Teléfono | Pantalla | Permisos | '+' | '.join(COLUMNS.values())+' | Memoria: la pública · mapa → chat |',
             '|---'*(len(COLUMNS)+4)+'|']
    notes, bad = [], 0
    for name in made['devices']:
        result = results.get(name, {})
        device = result.get('device') or DEVICES[name]  # a run is read days later, when this list may be another
        checks, wrong = result.get('checks', {}), verdict(result)
        bad += bool(wrong)
        looks = f"{device['width']}×{device['height']}" + (f", letra {device['letters']}" if device['letters'] != 1 else '') + (
            ', oscuro' if device['dark'] else '')+(', 2 GB' if device['memory'] == 2048 else '')
        lines.append(f"| {name} | {looks} | {'acepta' if device['accept'] else 'rechaza'} | "
                     + ' | '.join(cell(checks.get(column)) for column in COLUMNS)
                     + ' | {} · {} → {} MB |'.format(*(result.get('memory_'+when) or '–' for when in ('public', 'map', 'chat'))))
        told = [f"{COLUMNS[column]}: {checks[column]['detail']}" for column in COLUMNS
                if checks.get(column, {}).get('detail')]
        notes.append(f"- **{name}** ({result.get('renderer', 'sin datos')}, mapa de Google {result.get('maps_key', '–')}). "
                     + '. '.join(told + result.get('asides', []))
                     + (f"\n  - «{made_one_line(result['answer'])}»" if result.get('answer') else ''))
    lines += ['', f'**{bad} teléfonos con algo por revisar.**' if bad else '**Todos los teléfonos pasaron.**', '',
              f"Al decir «Boro» en voz alta respondió en el mapa {heard(made, results, 'oye-boro')}; en Ciudades "
              f"{heard(made, results, 'en-otra-pantalla')}.", '', *notes, '',
              'Las capturas están en los archivos de esta ejecución durante 3 días.']
    return '\n'.join(lines), bad


def made_one_line(text):
    return re.sub(r'[\s|<>`]+', ' ', text)[:220]


def load(folder):
    return {data['name']: data for file in Path(folder).rglob('result.json')
            for data in [json.loads(file.read_text(encoding='utf-8'))]}


def table():
    text, bad = table_text(json.loads(os.environ['PLAN']), load(os.environ['RESULTS']))
    with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as out:
        out.write(text+'\n')
    print(text)
    return bad


def read(run, folder, key):
    """Pictures, results and private logs of a run, on this computer."""
    folder = Path(folder)
    if folder.exists():
        raise ValueError('Choose a folder that does not exist yet')
    subprocess.run(['gh', 'run', 'download', run, '--repo', 'Ahgarzon/tm-apk', '--pattern', 'android-*', '--dir', str(folder)],
                   check=True)
    for sealed in folder.rglob('private-log.cms'):
        where = sealed.parent / 'log'
        where.mkdir()
        subprocess.run(['openssl', 'cms', '-decrypt', '-binary', '-inform', 'DER', '-in', str(sealed), '-inkey', key,
                        '-out', str(where / 'log.tar.gz')], check=True)
        shutil.unpack_archive(where / 'log.tar.gz', where)
    print(table_text({'guide': '?', 'devices': sorted(load(folder))}, load(folder))[0])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('action', choices=['plan', 'build', 'table', 'read'])
    parser.add_argument('run', nargs='?')
    parser.add_argument('--folder')
    parser.add_argument('--key')
    asked = parser.parse_args()
    if asked.action == 'read':
        return read(asked.run, asked.folder, asked.key)
    return {'plan': plan, 'build': build, 'table': table}[asked.action]()


if __name__ == '__main__':
    try:
        raise SystemExit(1 if main() else 0)
    except Exception as error:
        print('STOP: '+(str(error) if isinstance(error, (RuntimeError, ValueError)) else type(error).__name__),
              file=sys.stderr)
        raise SystemExit(1)
