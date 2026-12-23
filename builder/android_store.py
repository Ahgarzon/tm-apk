"""Pictures of the public app for its page in Google Play: one phone and one tablet, screen by screen.

  plan   checks the request and says which visits run
  visit  one phone or tablet goes through one part of the app

It publishes nothing. The pictures, what could be read on each and the log travel
together and encrypted; the public log only gets fixed words.
"""
import base64
import contextlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from android_matrix import OWNER_ID, open_sealed, phone as row, sealing_key

REQUEST = Path(__file__).with_name('requests') / 'android-store.json'
DEVICES = {
    'telefono': row(34, 1080*160/420, 2400*160/420, 420, ''),  # the map of the emulator of Android 16 freezes
    'tableta': row(34, 800, 1280, 320, '', memory=6144),
}
MOST_QUESTIONS = {'telefono': 3, 'tableta': 2}  # in one run: he answers with one person's allowance
WALK, TOWER = 'Márcame una ruta cerca de mí', 'Cuéntame de la Torre del Reloj'
BRIDGE = '¿Qué es el Puente del Humilladero?'  # its photograph has no signature of another author
NAMED = 'Márcame una ruta por la Torre del Reloj, Santo Domingo y el Puente del Humilladero'
PLACES = {'torre': ('torre', 'Torre del Reloj'), 'humilladero': ('humilladero', 'Puente del Humilladero'),
          'ermita': ('ermita', 'Ermita de Jes')}
PARK, AWAY = ('-76.6064', '2.4419'), ('-76.6040', '2.4445')  # longitude first
DAYS = {'viernes': ('Viernes Santo', ('María Salomé', 'La Magdalena', 'La Piedad', 'El Traslado de Cristo al Sepulcro',
                                      'La Virgen de la Soledad')),
        'jueves': ('Jueves Santo', ())}
STATUS_BAR = (  # 9:41, everything full and nothing pending
    'settings put system time_12_24 12', 'settings put global sysui_demo_allowed 1',
    'cmd statusbar send-disable-flag notification-icons notification-peek',
    *('am broadcast -a com.android.systemui.demo -e command '+words for words in (
        'exit', 'enter',  # out and in again: a WiFi that connects during the demo leaves a second sign
        'clock -e hhmm 0941', 'battery -e level 100 -e plugged false',
        'network -e wifi show -e level 4 -e fully true', 'network -e mobile show -e datatype none -e level 4 -e fully true',
        'network -e airplane hide', 'notifications -e visible false',
        'status -e volume hide -e bluetooth hide -e location hide -e alarm hide -e sync hide -e tty hide -e eri hide '
        '-e mute hide -e speakerphone hide -e managed_profile hide -e zen hide -e cast hide')))


# ---- The request ----

def check_request(environ, asked):
    if environ.get('GITHUB_ACTOR_ID') != OWNER_ID or environ.get('GITHUB_REPOSITORY') != 'Ahgarzon/tm-apk':
        raise ValueError('Only the owner of the builder may start this')
    if set(asked) - {'apk_run', 'questions', 'visits', 'note'} or not re.fullmatch(r'\d{6,15}', str(asked.get('apk_run'))):
        raise ValueError('Unknown request')
    visits = []
    for visit in asked['visits']:
        device, part, steps = visit['device'], visit['part'], visit.get('steps') or []
        if device not in DEVICES or part not in PARTS or set(steps) - set(PARTS[part]):
            raise ValueError('Unknown phone, part or step')
        visits.append({'device': device, 'part': part, 'steps': ' '.join(steps)})
    if not visits or len({(visit['device'], visit['part']) for visit in visits}) != len(visits):
        raise ValueError('Every visit goes once')
    return {'apk_run': str(asked['apk_run']), 'questions': asked.get('questions') is True, 'visits': visits}


def plan():
    made = check_request(os.environ, json.loads(REQUEST.read_text(encoding='utf-8')))
    with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as out:
        out.write(f"visits={json.dumps(made['visits'])}\napk_run={made['apk_run']}\n"
                  f"questions={str(made['questions']).lower()}\n")
    print(f"Store pictures: {len(made['visits'])} visits.")


# ---- One visit ----

def store_visit(phone, name, device, questions, env):
    """The visit of the matrix with other habits: it keeps its pictures private and takes many of each screen."""
    import build as b
    from android_matrix_phone import PROBLEM, Visit, answer, black
    from native_qa import PACKAGE, SEND, on_map, reach_map, writing_field

    class Store(Visit):
        def __init__(self):
            super().__init__(phone, name, device, {'guide': 'Boro'})
            self.width, self.height = [round(device[side]*device['density']/160) for side in ('width', 'height')]
            self.dp, self.folder = device['density']/160, b.LOG / 'fotos'
            self.folder.mkdir()
            self.left, self.result['answers'] = questions, []
            self.begun, self.writer = time.monotonic(), None

        # What is kept

        def picture(self, name, read=True):
            image, file = phone.picture(), f"{len(self.result['pictures'])+1:03}-{name}"
            if image:
                (self.folder / (file+'.png')).write_bytes(image)
                self.result['pictures'].append({'file': file+'.png', 'second': round(time.monotonic()-self.begun)})
            if read:
                (self.folder / (file+'.txt')).write_text('\n'.join(map(str, phone.look())), encoding='utf-8')

        def burst(self, name, times=3, pause=2.0):
            for number in range(times):
                self.picture(name, read=number == times-1)
                if number < times-1:
                    time.sleep(pause)

        @contextlib.contextmanager
        def step(self, check):
            try:
                yield
            except (RuntimeError, subprocess.TimeoutExpired) as error:
                self.picture('fallo-'+check)
                self.told(check, False, str(error))
            else:
                self.told(check, True)

        # What a finger does

        def seen(self, wanted, exact=False, near=None):
            def test(nodes):
                for node in nodes:
                    if (node.package == PACKAGE and (near is None or abs(node.y-near) < 30*self.dp)
                            and (node.label == wanted or not exact and (node.label.startswith(wanted)
                                                                        or wanted in node.label.split('\n')))):
                        return node
            return test

        def find(self, wanted, seconds=15.0, **how):
            return phone.until(self.seen(wanted, **how), seconds)

        def press(self, wanted, seconds=15.0, wait=2.0, **how):
            node = self.find(wanted, seconds, **how)
            if not node:
                raise RuntimeError('Missing: '+wanted)
            phone.tap(node)
            time.sleep(wait)
            return node

        def drag(self, x, y, to_x, to_y, milliseconds=900):
            points = (x*self.width, y*self.height, to_x*self.width, to_y*self.height, milliseconds)
            phone.ask('shell', 'input', 'swipe', *(str(round(point)) for point in points))
            time.sleep(2)

        def reach(self, wanted, tries=14, low=.18, high=.82):
            """Moves the page until something is well inside the screen."""
            before = None
            for _ in range(tries):
                node = self.find(wanted, 0)
                if node and (low < node.y/self.height < high or before == node.box and .1 < node.y/self.height < .95):
                    return node  # at the end of a page it does not move any more
                before = node and node.box
                if node and node.y/self.height <= low:
                    self.drag(.5, .4, .5, .6)
                else:
                    self.drag(.5, .75, .5, .45)
            raise RuntimeError('Not reached: '+wanted)

        def zoom(self, closer=False):
            """The buttons of the map cannot be read; they are always at the same distance from TAXI."""
            taxi = self.find('TAXI', 10)
            if not taxi:
                raise RuntimeError('The map is not there')
            phone.ask('shell', 'input', 'tap', str(round(self.width-39*self.dp)),
                      str(round(taxi.y-(57 if closer else 19)*self.dp)))
            time.sleep(4)

        def drawn(self, seconds=60):
            """Waits for a map, which is black until it is drawn."""
            limit = time.monotonic()+seconds
            while black(phone.ask('exec-out', 'screencap')) > .05:
                if time.monotonic() > limit:
                    raise RuntimeError('The map stays black')
                time.sleep(2)

        def alive(self):
            """The map of a busy emulator may stay as it was first drawn. Then the app starts again."""
            for _ in range(3):
                self.back_to_map()
                self.find('LUGAR FRENTE A TI', 60)
                self.drawn(120)
                before = phone.ask('exec-out', 'screencap')
                self.zoom()
                if changed(before, phone.ask('exec-out', 'screencap')):
                    return self.zoom(closer=True)
                self.picture('mapa-congelado')
                phone.shell('am force-stop '+PACKAGE)
                time.sleep(3)
                self.launch()
                reach_map(phone, 'Boro', fresh=False)
            raise RuntimeError('The map stays frozen')

        def quiet(self):
            """Closes the story of the place in front, which would cover the map."""
            if story := self.find('Cerrar audio guía', 3):
                phone.tap(story)
                time.sleep(2)

        def stand(self, longitude, latitude):
            """Walks: the phone hears the same place more than once, as from a real GPS."""
            for _ in range(4):
                phone.ask('emu', 'geo', 'fix', longitude, latitude)
                time.sleep(2)

        def status_bar(self):
            for command in STATUS_BAR:
                phone.shell(command)

        def no_keyboard(self):
            if 'mInputShown=true' in phone.shell('dumpsys input_method'):
                phone.ask('shell', 'input', 'keyevent', 'KEYCODE_BACK')
                time.sleep(2)

        # Boro

        def greeting(self, name, times=10):
            """He waves for four seconds when his chat opens, so the pictures start with the touch."""
            self.back_to_map()
            portrait, bar = on_map(phone.until(lambda nodes: nodes if self.map(nodes) else None, 30) or [], 'Boro')
            if not portrait and not bar:
                raise RuntimeError('The guide is not on the map')
            phone.tap((portrait or bar)[0])
            self.burst(name, times, 0)
            if not phone.until(self.chat, 45):
                raise RuntimeError('The chat did not open')
            time.sleep(4)
            self.burst(name+'-quieto', 2, 3)

        def write(self, words):
            field = phone.until(writing_field, 20)
            if not field:
                raise RuntimeError('There is nowhere to write')
            phone.tap(field)
            time.sleep(4)
            self.writer = self.writer or compile_writer(phone, env)
            for _ in range(3):
                phone.close()  # Android lets only one program read the screen
                time.sleep(2)
                phone.shell(self.writer+' '+base64.b64encode(words.encode()).decode(), timeout=60)
                time.sleep(2)
                field = phone.until(writing_field, 10)
                if field and words in field.text:
                    return
            raise RuntimeError('What is written does not arrive')

        def ask(self, words, button=False):
            """One of the few real questions. Whatever happens it is sent only once."""
            if self.left < 1:
                raise RuntimeError('There are no questions left')
            if not button:
                self.write(words)
                self.picture('escrito')
            nodes = phone.look()
            before = {node.label for node in nodes}
            target = (self.seen(words)(nodes) if button
                      else next((node for node in nodes if node.label.split('\n')[0] in SEND), None))
            if not target:
                raise RuntimeError('The question cannot be sent')
            self.left -= 1
            begun = time.monotonic()
            phone.tap(target)
            time.sleep(2)
            said = phone.until(lambda nodes: answer(nodes, before, words), 150)
            self.result['answers'].append({'question': words, 'answer': said, 'seconds': round(time.monotonic()-begun)})
            self.no_keyboard()
            if not said or PROBLEM.search(said):
                self.picture('sin-respuesta')
                raise RuntimeError('No answer')
            return said

        def forget(self):
            """A clean chat."""
            self.press('Más opciones')
            self.press('Borrar conversación')
            self.press('Borrar', exact=True, wait=4)

    return Store()


def changed(before, after):
    """Whether the middle of two pictures of the screen, as screencap gives them, is another one."""
    width, height = (int.from_bytes(before[at:at+4], 'little') for at in (0, 4))
    if len(before) != len(after) or not width:
        return False
    start = len(before)-4*width*height
    dots = [start+4*(y*width+x) for y in range(height*35//100, height*60//100, 9) for x in range(width//20, width*7//10, 9)]
    return sum(before[at:at+3] != after[at:at+3] for at in dots) > .1*len(dots)


def compile_writer(phone, env):
    import build as b
    sdk, java, folder = Path(env['ANDROID_HOME']), Path(env['JAVA_HOME']) / 'bin', b.ROOT / 'writer'
    folder.mkdir()
    library = sdk / 'platforms/android-36/android.jar'
    for args in ([java / 'javac', '-nowarn', '-source', '8', '-target', '8', '-cp', library, '-d', folder,
                  Path(__file__).with_name('android_store_write.java')],
                 [sdk / 'build-tools/36.0.0/d8', '--lib', library, '--min-api', '24', '--output', folder / 'write.jar',
                  folder / 'Write.class']):
        if subprocess.run([str(x) for x in args], env=env, capture_output=True, timeout=120).returncode:
            raise RuntimeError('The writer could not be compiled')
    phone.ask('push', str(folder / 'write.jar'), '/data/local/tmp/write.jar')
    return 'CLASSPATH=/data/local/tmp/write.jar:/system/framework/uiautomator.jar app_process /system/bin Write'


# ---- The screens ----

def main_map(visit):
    """The logo of its bar never stands still: many pictures, to choose one with the whole name."""
    visit.back_to_map()
    visit.find('LUGAR FRENTE A TI', 60)
    visit.drawn(120)
    visit.burst('mapa', 10, .3)
    for number in (1, 2):
        visit.zoom()
        time.sleep(8)  # the streets arrive later than the places
        visit.burst(f'mapa-lejos-{number}', 16 if number == 1 else 10, .3)


def map_again(visit):
    """After the first chat the map no longer explains who Boro is."""
    visit.back_to_map()
    time.sleep(5)
    visit.burst('mapa-sin-aviso', 14, .3)
    visit.zoom()
    time.sleep(8)
    visit.burst('mapa-sin-aviso-lejos', 14, .3)


def map_with_story(visit):
    """The first page of the app with dark letters over its status bar is the one of Boro, and to open him stops the
    story of the place in front. It starts again by itself: some seconds later, or when the visitor walks away from
    the park and comes back. It lasts about two minutes and cannot be repeated, so the best map goes first."""
    visit.back_to_map()
    visit.open_chat()
    time.sleep(6)
    visit.back_to_map()
    if not visit.find('Pausar audio guía', 25):
        for _ in range(2):
            visit.stand(*AWAY)
            time.sleep(20)
            visit.stand(*PARK)
            if visit.find('Pausar audio guía', 60):
                break
        else:
            raise RuntimeError('The story does not start again')
    visit.press('Centrar en mi ubicación', wait=6)
    for number in (1, 2):
        visit.zoom()
        time.sleep(8)  # the streets arrive later than the places
        visit.burst(f'mapa-con-historia-{number}', 28 if number == 1 else 12, .3)  # the logo needs a minute to go round


def menu(visit):
    visit.back_to_map()
    visit.press('Menú', wait=3)
    visit.burst('menu', 14, .3)
    visit.press('Cerrar', exact=True)


def categories(visit):
    visit.back_to_map()
    visit.quiet()
    for name in ('Iglesias', 'Museos'):
        visit.press(name, wait=12)
        visit.burst('categoria-'+name.lower(), 14, .3)
    visit.press('Todos')


def report(visit):
    visit.back_to_map()
    visit.open_chat()
    time.sleep(3)
    visit.press('Más opciones', wait=3)
    visit.burst('opciones-de-boro', 2)
    visit.press('Mi WhatsApp e informes', wait=5)
    visit.no_keyboard()
    visit.burst('informe', 3)
    visit.phone.ask('shell', 'input', 'keyevent', 'KEYCODE_BACK')
    time.sleep(2)


def speaks(name, short):
    def screen(visit):
        visit.back_to_map()
        visit.press('Cambiar idioma', wait=3)
        visit.picture('idiomas')
        visit.press(name, wait=5)
        visit.greeting('boro-'+short)
        visit.back_to_map()
    return screen


def back_to_spanish(visit):
    visit.back_to_map()
    visit.press('Cambiar idioma', wait=3)
    visit.press('Español', wait=5)


def place(short):
    words, name = PLACES[short]

    def open_page(visit):
        from native_qa import PACKAGE
        phone = visit.phone
        visit.back_to_map()
        field = phone.until(lambda nodes: next((node for node in nodes if node.kind == 'EditText'
                                                and node.package == PACKAGE), None), 15)
        if not field:
            raise RuntimeError('There is nowhere to search')
        phone.tap(field)
        time.sleep(4)
        phone.ask('shell', 'input', 'text', words)
        found, before, limit = None, None, time.monotonic()+90
        while time.monotonic() < limit:  # the server answers later and moves the list
            time.sleep(7)
            before, found = found, phone.until(lambda nodes: next(
                (node for node in nodes if node.kind != 'EditText' and name in node.label and 'Popay' in node.label), None), 20)
            if found and before and found.box == before.box:
                break
        visit.picture('buscar-'+short)
        if not found:
            raise RuntimeError('The search does not find it')
        phone.tap(found)
        if not visit.find('IR AHORA', 30) or not visit.find(name, 10):
            raise RuntimeError('The page did not open')

    def screen(visit):
        phone = visit.phone
        for wait in (25, 25):  # the first time the cover is read before it is whole, and stays empty
            open_page(visit)
            time.sleep(wait)
        visit.burst(f'lugar-{short}', 2, 3)
        if play := visit.find('Reproducir', 4):
            phone.tap(play)
            time.sleep(8)
        visit.burst(f'lugar-{short}-audio', 3, 4)
        for number in (1, 2, 3):
            visit.drag(.5, .75, .5, .5 if number == 1 else .4)
            time.sleep(2)
            visit.burst(f'lugar-{short}-bajando-{number}', 2)
        phone.tap(visit.reach('AGREGAR A MI PLAN'))
        time.sleep(7)
        visit.picture(f'lugar-{short}-en-el-plan')
    return screen


def cities(visit):
    visit.back_to_map()
    visit.press('Ciudades', wait=25)
    visit.burst('ciudades-arriba', 8, 2)  # its cover changes
    for number in range(1, 5):
        visit.drag(.5, .8, .5, .5)
        time.sleep(12)
        visit.burst(f'ciudades-{number}', 3)


def popayan(visit):
    visit.back_to_map()
    visit.press('Ciudades', wait=6)
    visit.phone.tap(visit.reach('Popayán'))
    time.sleep(9)
    visit.burst('ciudad-popayan', 3)


def my_plan(visit):
    visit.back_to_map()
    visit.press('Ciudades', wait=6)
    visit.press('GESTIONAR MI PLAN DE VIAJE', wait=9)
    visit.burst('mi-plan', 3, 3)
    visit.drag(.5, .75, .5, .5)
    visit.burst('mi-plan-bajando', 2, 3)


def passport(visit):
    """Only looked at: its form would create a passport for a real person."""
    visit.back_to_map()
    visit.press('Pasaporte', wait=8)
    visit.burst('pasaporte', 2)
    visit.press('Consultar la guía del pasaporte', wait=14)
    visit.burst('pasaporte-guia', 3, 4)


def download(visit):
    visit.back_to_map()
    visit.press('Descargar', wait=9)
    visit.burst('descargar', 2)
    visit.press('DESCARGAR', wait=12, exact=True)  # it only opens the list of cities
    visit.burst('descargar-ciudades', 3, 4)
    visit.phone.ask('shell', 'input', 'keyevent', 'KEYCODE_BACK')
    time.sleep(4)
    visit.burst('descargar-pagina', 2)


def transport(visit):
    visit.back_to_map()
    visit.press('Rutas', wait=9, exact=True)
    visit.burst('rutas', 3, 4)


def hello(visit):
    visit.greeting('boro-saludo', 14)


def walk(visit):
    if not visit.phone.until(visit.chat, 3):
        visit.back_to_map()
        visit.open_chat()
    visit.ask(WALK, button=True)
    see_walk(visit, 'ruta')


def named_walk(visit):
    if not visit.phone.until(visit.chat, 3):
        visit.back_to_map()
        visit.open_chat()
    time.sleep(3)
    visit.forget()
    visit.ask(NAMED)
    see_walk(visit, 'ruta-con-nombres')


def see_walk(visit, short):
    if not visit.find('Ver recorrido completo', 60):  # he opens its own page by himself
        raise RuntimeError('The walk did not open')
    visit.drawn(60)
    time.sleep(8)
    visit.burst(short, 4, 4)
    visit.press('Ver recorrido completo', wait=6)
    visit.burst(short+'-completa', 3, 3)
    visit.drag(.5, .85, .5, .55)
    visit.burst(short+'-paradas', 2, 3)


def walk_on_map(visit):
    visit.back_to_map()
    if not visit.find('Quitar ruta', 20):
        raise RuntimeError('The walk is not on the map')
    visit.drawn(60)
    time.sleep(4)
    visit.burst('ruta-en-el-mapa', 10, .5)
    visit.quiet()
    visit.zoom()
    time.sleep(8)
    visit.burst('ruta-en-el-mapa-lejos', 12, .3)


def answers(words, short, button=False):
    def screen(visit):
        if not visit.phone.until(visit.chat, 3):
            visit.back_to_map()
            visit.open_chat()
        time.sleep(3)
        visit.forget()
        visit.ask(words, button)
        visit.burst(short, 4, .5)
        for number in (1, 2, 3):  # the first two while he still speaks
            visit.drag(.5, .84, .5, .62 if number == 1 else .7)
            visit.burst(f'{short}-subiendo-{number}', 4 if number < 3 else 2, .5)
    return screen


def open_day(visit, short):
    visit.back_to_map()
    visit.press('Menú', wait=3)
    visit.press('Semana Santa de Popayán', wait=7)
    first = visit.find('La Junta', 20)
    if not first:
        raise RuntimeError('Semana Santa did not open')
    if short:
        for _ in range(6):
            tab = visit.find(DAYS[short][0], 1, near=first.y)
            if tab and tab.x < visit.width*.95:
                visit.phone.tap(tab)
                time.sleep(9)
                return
            visit.drag(.8, first.y/visit.height, .35, first.y/visit.height)
        raise RuntimeError('That day has no tab')


def junta(visit):
    open_day(visit, None)
    visit.burst('semana-santa-junta', 2, 3)
    visit.drag(.5, .75, .5, .45)
    visit.burst('semana-santa-junta-bajando', 2, 3)


def day(short):
    def screen(visit):
        open_day(visit, short)
        visit.burst(f'dia-{short}', 3, 3)
        for number in range(1, 8):
            visit.drag(.5, .78, .5, .42)
            time.sleep(3)
            visit.burst(f'dia-{short}-bajando-{number}', 2)
    return screen


def steps_of(short):
    def screen(visit):
        for name in DAYS[short][1]:
            open_day(visit, short)
            visit.phone.tap(visit.reach(name, tries=20))
            time.sleep(9)
            short_name = 'paso-'+name.lower().replace(' ', '-').replace('í', 'i').replace('é', 'e')
            visit.burst(short_name, 2, 3)
            visit.press('Ampliar fotografía', wait=6)
            visit.burst(short_name+'-ampliado', 2)
    return screen


def procession(short):
    def screen(visit):
        open_day(visit, short)
        visit.phone.tap(visit.reach('Ver recorrido de 2026'))
        time.sleep(8)
        visit.drawn(60)
        visit.burst(f'recorrido-{short}', 3, 4)
        visit.phone.tap(visit.reach('Mostrar este recorrido en el mapa principal'))
        time.sleep(9)
        visit.drawn(60)
        visit.burst(f'semana-santa-mapa-{short}', 14, .3)
        visit.quiet()
        visit.burst(f'semana-santa-mapa-{short}-sin-audio', 14, .3)
        visit.zoom()
        time.sleep(8)
        visit.burst(f'semana-santa-mapa-{short}-lejos', 12, .3)
        visit.press('Quitar recorrido de referencia')
    return screen


def clean_route(category):
    """With a category chosen before, its places are the only ones over the route."""
    short = category.lower().replace(' ', '-')

    def screen(visit):
        visit.back_to_map()
        visit.open_chat()  # after the first chat the map no longer explains who Boro is
        time.sleep(4)
        visit.back_to_map()
        visit.quiet()
        visit.press(category, wait=8, exact=True)
        visit.press('Cerrar' if category == 'Semana Santa' else 'Cerrar '+category, exact=True)
        open_day(visit, 'viernes')
        visit.phone.tap(visit.reach('Ver recorrido de 2026'))
        time.sleep(8)
        visit.phone.tap(visit.reach('Mostrar este recorrido en el mapa principal'))
        time.sleep(12)
        visit.drawn(60)
        visit.quiet()
        visit.burst(f'recorrido-y-{short}', 16, .3)
        visit.zoom()
        time.sleep(8)
        visit.burst(f'recorrido-y-{short}-lejos', 16, .3)
        visit.press('Quitar recorrido de referencia')
        visit.press('Todos', exact=True)
    return screen


def holy_week_panel(visit):
    visit.back_to_map()
    visit.quiet()
    visit.press('Semana Santa', wait=8, exact=True)
    visit.burst('semana-santa-panel', 14, .3)
    visit.press('Todos')


def live(visit):
    visit.back_to_map()
    visit.press('Procesiones', wait=10)
    visit.burst('procesiones', 3, 4)


PARTS = {
    'mapa': {'mapa': main_map, 'mapa-con-historia': map_with_story, 'menu': menu, 'categorias': categories,
             'ingles': speaks('English', 'ingles'), 'frances': speaks('Français', 'frances'), 'espanol': back_to_spanish, 'informe': report,
             'mapa-otra-vez': map_again},
    'lugares': {'torre': place('torre'), 'humilladero': place('humilladero'), 'ermita': place('ermita'), 'ciudades': cities,
                'mi-plan': my_plan, 'popayan': popayan, 'descargar': download, 'pasaporte': passport, 'rutas': transport},
    'chat': {'saludo': hello, 'ruta': walk, 'ruta-en-el-mapa': walk_on_map, 'respuesta': answers(TOWER, 'boro-respuesta'),
             'puente': answers(BRIDGE, 'boro-respuesta-puente'),
             'ruta-con-nombres': named_walk, 'ruta-con-nombres-en-el-mapa': walk_on_map},
    'semana': {'recorrido-viernes': procession('viernes'), 'viernes': day('viernes'), 'pasos-viernes': steps_of('viernes'),
               'junta': junta, 'panel': holy_week_panel, 'categorias': categories, 'procesiones': live,
               'jueves': day('jueves'), 'recorrido-jueves': procession('jueves'),
               'recorrido-y-semana-santa': clean_route('Semana Santa'), 'recorrido-e-iglesias': clean_route('Iglesias')},
}


def visit():
    import build as b
    from android_matrix_phone import OUT, create, dress, health, install, seal_log, turn_off, turn_on
    from native_qa import PACKAGE, Phone, reach_map, screen_reader
    name, part = os.environ['DEVICE'], os.environ['PART']
    device, wanted = DEVICES[name], os.environ.get('STEPS', '').split() or list(PARTS[part])
    OUT.mkdir()
    try:
        apk = b.ROOT / 'candidate.apk'
        open_sealed(Path(os.environ['SEALED']) / 'candidate.sealed', apk,
                    sealing_key(os.environ['TOURMAPS_PILOT_KEYSTORE_B64'], os.environ['APK_RUN']))
        env = {key: value for key, value in os.environ.items() if not key.startswith('TOURMAPS_')
               and key not in {'GH_TOKEN', 'GITHUB_TOKEN', 'GITHUB_PAT'}}
        env.update(JAVA_HOME=os.environ['JAVA_HOME_17_X64'], ANDROID_USER_HOME=str(b.ROOT / '.android'))
        env['PATH'] = env['JAVA_HOME']+'/bin:'+env['PATH']
        env = create(device, env)
        emulator, adb = turn_on(device, env)
        phone = Phone(adb, env, screen_reader(env, b.ROOT))
        try:
            phone.ask('root')
            phone.ask('wait-for-device', timeout=60)
            time.sleep(5)
            # No dots of the microphone and the GPS, no buttons under the app.
            for command in ('cmd device_config set_sync_disabled_for_tests persistent',
                            'cmd device_config put privacy camera_mic_icons_enabled false default',
                            'cmd device_config put privacy location_indicators_enabled false default',
                            'cmd overlay enable-exclusive --category com.android.internal.systemui.navbar.gestural'):
                phone.shell(command)
            dress(phone, device, emulator)
            if name == 'tableta':  # its launcher keeps a row of apps of others under the one in front
                home = phone.shell('cmd package resolve-activity --brief -a android.intent.action.MAIN '
                                   '-c android.intent.category.HOME').splitlines()[-1].partition('/')[0]
                phone.shell('pm disable-user --user 0 '+home)
            allowed = MOST_QUESTIONS[name] if os.environ.get('QUESTIONS') == 'true' else 0
            shown = store_visit(phone, f'{name}-{part}', device, allowed, env)
            shown.status_bar()
            install(shown, apk, 'install-candidate')
            for last in (False, True):
                shown.launch()
                try:
                    reach_map(phone, 'Boro')
                    break
                except RuntimeError:
                    shown.picture('sin-mapa')
                    if last:
                        raise
                    phone.shell('am force-stop '+PACKAGE)  # once more, as a visitor would do
            shown.status_bar()
            print('Store pictures: on the map.', flush=True)
            with shown.step('mapa-vivo'):
                shown.alive()
                shown.open_chat()  # his page leaves the bars of the phone light, with dark letters
                time.sleep(6)
                shown.back_to_map()
            for step in wanted:
                if time.monotonic()-shown.begun > 27*60:  # what is ready has to arrive
                    shown.told(step, None, 'no time left')
                    continue
                with shown.step(step):
                    PARTS[part][step](shown)
            with contextlib.suppress(RuntimeError, subprocess.TimeoutExpired):
                health(shown)
            (b.LOG / 'fotos/result.json').write_text(json.dumps(shown.result, ensure_ascii=False, indent=1),
                                                     encoding='utf-8')
        finally:
            phone.close()
            turn_off(emulator, adb, env)
    finally:
        seal_log()


if __name__ == '__main__':
    try:
        {'plan': plan, 'visit': visit}[sys.argv[1]]()
    except Exception as error:
        # Only our own words: the output of the tools stays in the private log.
        print('STOP: '+(str(error) if isinstance(error, (RuntimeError, ValueError)) else type(error).__name__),
              file=sys.stderr)
        raise SystemExit(1)
