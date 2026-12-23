// What the walk on a phone needs: an assistant that lives inside the phone,
// somebody outside who takes the pictures, and a record of what the app did.
import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:flutter/foundation.dart';
import 'package:flutter/scheduler.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:path_provider/path_provider.dart';

/// Everything the app asks is answered here, at its usual addresses. No
/// question leaves the phone; only Apple's map uses the real network.
class PretendService extends HttpOverrides {
  PretendService._(this._server, this._recording, this._photo);

  static Future<PretendService> open() async {
    Future<Uint8List> asset(String name) async {
      final data = await rootBundle.load(name);
      return data.buffer.asUint8List(data.offsetInBytes, data.lengthInBytes);
    }

    final service = PretendService._(
      await HttpServer.bind(InternetAddress.loopbackIPv4, 0),
      _mp3Frames(await asset('assets/camara.mp3')),
      await asset('assets/boro/torre.webp').catchError((_) => asset('assets/LogoTourmaps.gif')),
    );
    service._server.listen((request) => service._answer(request).catchError((_) {}));
    HttpOverrides.global = service;
    return service;
  }

  final HttpServer _server;
  final List<Uint8List> _recording;
  final Uint8List _photo;

  bool online = true;

  /// Whether the server's own voice is free. When it is not, the phone speaks.
  bool voice = true;
  Duration thinking = const Duration(milliseconds: 900);

  /// How many times each address was asked, and how it was answered.
  final asked = <String, int>{};

  /// The visitor stands before a place with a guide, which sounds by itself.
  bool guide = false;

  /// Every piece of voice served, with the mouth that went with it.
  final voices = <Map<String, Object>>[];

  @override
  HttpClient createHttpClient(SecurityContext? context) => super.createHttpClient(context)
    ..connectionFactory = (_, __, ___) => online
        ? Socket.startConnect(InternetAddress.loopbackIPv4, _server.port)
        : Future.error(const SocketException('Network is unreachable'));

  Future<void> _answer(HttpRequest request) async {
    final path = request.uri.path, body = await utf8.decodeStream(request);
    final response = request.response..persistentConnection = false;
    Object? json;
    if (path.endsWith('/tourist/chat')) {
      await Future<void>.delayed(thinking);
      json = _reply('${(jsonDecode(body) as Map)['message']}'.toLowerCase());
    } else if (path.endsWith('/tourist/voice')) {
      await Future<void>.delayed(const Duration(milliseconds: 250));
      if (voice) {
        final (sound, mouth) = _speech('${(jsonDecode(body) as Map)['texto']}');
        response.headers
          ..contentType = ContentType('audio', 'mpeg')
          ..set('X-Boro-Mouth', mouth);
        response.add(sound);
      } else {
        response.statusCode = 503;
        json = {'error': 'voice-busy'};
      }
    } else if (path.endsWith('.mp3')) {
      response.add(_narration(300));
    } else if (path.contains('/fotos/') || path.contains('/photo/')) {
      response.add(_photo);
    } else {
      json = switch (path.split('/').last) {
        'status' => {'state': 'available'},
        'lugares' || 'catalog' when request.uri.queryParameters.isEmpty => [
          if (guide) {..._place(99, 'Casa Mosquera', 'Museos', 2.4418, -76.6063), 'activar_audio': true, 'audioUrl': 'guide.mp3'},
          ...places,
        ],
        'zonas-seguridad' || 'municipios' => <Object>[],
        'configuracion' => {'activanadia': true},
        'eventos-radar-inicio' ||
        'evento-en-vivo-cercano' ||
        'obtener-logo-cercano' => {'encontrado': false, 'eventos': <Object>[]},
        _ => null,
      };
      if (json == null) response.statusCode = 404;
    }
    final row = '${path.split('/').skip(1).join('/')} ${response.statusCode}';
    asked[row] = (asked[row] ?? 0) + 1;
    if (json != null) {
      response.headers.contentType = ContentType.json;
      response.write(jsonEncode(json));
    }
    await response.close();
  }

  static const _home = 'https://tourmaps-api-62-171-153-218.sslip.io';

  Map<String, Object> _reply(String asks) {
    if (asks.contains('humilladero')) {
      return {
        'text': 'El Puente del Humilladero está muy cerca. Te llevo caminando por el centro.',
        'action': {
          'type': 'route', 'place_ids': ['104'], 'theme': 'mixed', 'typical': false, 'stop_count': 1,
        },
      };
    }
    final text = _answers.entries.where((e) => asks.contains(e.key)).firstOrNull?.value ??
        'Empieza por el Parque Caldas. A una cuadra tienes la Torre del Reloj, y más abajo '
            'el Puente del Humilladero. Se recorre caminando, sin afán.';
    return {
      'text': text,
      'action': {'type': 'answer'},
      if (asks.contains('torre'))
        'images': [
          {
            'place': 'Torre del Reloj', 'id_lugar': '101',
            for (final key in ['url', 'source', 'license_url']) key: '$_home/fotos/torre.jpg',
            'author': 'TourMaps', 'license': 'Catálogo TourMaps',
          },
        ],
    };
  }

  static const _answers = {
    'historia': longAnswer,
    'cerca': 'Cerca tienes la Catedral Basílica y la Iglesia San Francisco.',
    'torre': 'Esta es la Torre del Reloj. Está junto al Parque Caldas y todos la usan para encontrarse.',
    'what': 'Start at Caldas Park. From there you can walk to the clock tower and the old bridge.',
    'que voir': 'Commence par le parc Caldas. La tour de l’horloge et le vieux pont sont tout près.',
  };

  static const longAnswer =
      'Popayán nació en 1537 y durante siglos fue una de las ciudades más importantes del sur. '
      'Por eso su centro tiene tantas iglesias, casas con patio y paredes blancas: de ahí viene su nombre de Ciudad Blanca.\n\n'
      'Empieza en el Parque Caldas, donde se cruzan todas las calles principales. A un lado queda la catedral y, muy cerca, '
      'la Torre del Reloj, que la gente llama la nariz de Popayán. El reloj se detuvo con el terremoto del 31 de marzo de 1983, '
      'que cayó en plena Semana Santa. La ciudad se reconstruyó con sus mismas fachadas, y por eso hoy la caminas casi como era.\n\n'
      'Después baja al Puente del Humilladero, con sus arcos de ladrillo. Al lado está el puente pequeño, más antiguo, '
      'que usaban las personas y los animales de carga. Si te gusta mirar desde arriba, sube al Morro de Tulcán al final de la tarde, '
      'cuando baja el sol y se ve toda la ciudad.\n\n'
      'Las procesiones de Semana Santa son patrimonio de la humanidad, y también lo es su cocina: prueba las empanadas de pipián, '
      'los tamales y el champús. Si me dices cuánto tiempo tienes, te armo el recorrido con descansos para comer.';

  /// The centre of Popayán, as full of pins as the real one.
  static final places = [
    for (final (index, (name, kind, lat, lon)) in const [
      ('Torre del Reloj', 'Sitios de Interés', 2.4412, -76.6062),
      ('Catedral Basílica', 'Iglesias', 2.4409, -76.6066),
      ('Parque Caldas', 'Sitios de Interés', 2.4417, -76.6066),
      ('Puente del Humilladero', 'Sitios de Interés', 2.4447, -76.6052),
      ('Morro de Tulcán', 'Sitios de Interés', 2.4446, -76.6003),
      ('Iglesia San Francisco', 'Iglesias', 2.4421, -76.6083),
    ].indexed)
      _place(101 + index, name, kind, lat, lon),
    for (var i = 0; i < 120; i++)
      _place(
        201 + i,
        'Lugar de prueba ${i + 1}',
        const ['Restaurantes', 'Hoteles', 'Museos', 'Iglesias', 'Sitios de Interés', 'Cafés & Brunch'][i % 6],
        2.4418 + .00011 * i * math.sin(i * 2.4),
        -76.6063 + .00011 * i * math.cos(i * 2.4),
      ),
  ];

  static Map<String, Object> _place(int id, String name, String kind, double lat, double lon) => {
        'idLugar': id, 'nombre': name, 'categoria': kind, 'Ciudad': 'Popayán',
        'latitud': lat, 'longitud': lon, 'Descripcion': 'Un lugar de la prueba.',
        'activar_audio': false,
      };

  // ---- A voice ----

  int _next = 33; // the bundled narration starts to speak here

  /// A piece of a narration the app already carries, as long as [text] takes to
  /// say, and a mouth that opens and closes like speech.
  (Uint8List, String) _speech(String text) {
    final seconds = math.max(1.4, text.length / 14.5), sound = _narration(seconds);
    final shapes = Uint8List((seconds * 25).round() * 2);
    for (var i = 0; i < shapes.length ~/ 2; i++) {
      final t = i / 25, open = math.sin(t * 27 + 2.2 * math.sin(t * 2.3)) * .8 + math.sin(t * 9) * .3;
      shapes[i * 2] = (math.max(0, open).clamp(0, 1) * 235).round();
      shapes[i * 2 + 1] = (90 + 80 * math.sin(t * 4)).round();
    }
    final mouth = base64Url.encode(shapes).replaceAll('=', '');
    voices.add({'at': DateTime.now().millisecondsSinceEpoch, 'letters': text.length,
      'seconds': seconds, 'mouth': mouth});
    return (sound, '1.25.$mouth');
  }

  Uint8List _narration(double seconds) {
    const frame = 576 / 22050;
    final sound = BytesBuilder();
    for (var i = 0; i < seconds / frame; i++) {
      sound.add(_recording[_next]);
      _next = _next + 1 < _recording.length ? _next + 1 : 33;
    }
    return sound.takeBytes();
  }

  static List<Uint8List> _mp3Frames(Uint8List data) {
    // MPEG-2, layer III, one channel: the format of this recording.
    const rates = [22050, 24000, 16000], speeds = [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160];
    final frames = <Uint8List>[];
    for (var i = 0; i + 4 < data.length;) {
      final speed = data[i + 2] >> 4, rate = data[i + 2] >> 2 & 3;
      if (data[i] != 0xFF || data[i + 1] & 0xFE != 0xF2 || speed == 0 || speed == 15 || rate == 3) {
        i++;
        continue;
      }
      final size = 72000 * speeds[speed] ~/ rates[rate] + (data[i + 2] >> 1 & 1);
      if (i + size > data.length) break;
      frames.add(Uint8List.sublistView(data, i, i + size));
      i += size;
    }
    return frames;
  }
}

/// The computer the phone is connected to. It takes the pictures from outside,
/// so they show what a person would see and not what Flutter believes.
/// Requests and answers are files in the app's own documents.
class Outside {
  Outside._(this.folder);
  final Directory folder;
  int _asked = 0;

  static Future<Outside> find() async => Outside._(
      await Directory('${(await getApplicationDocumentsDirectory()).path}/walk').create());

  bool get _there => File('${folder.path}/outside').existsSync();

  late final String _told = _there ? File('${folder.path}/outside').readAsStringSync() : '';

  /// This Mac needs a minute or more for a picture.
  late final bool slow = _told.contains('slow');

  /// This time only the guide of a place, with an ear that opens.
  late final bool guide = _told.contains('guide');

  /// Whether it did it.
  Future<bool> ask(String what, [String name = '']) async {
    if (!_there) return false;
    final file = '${folder.path}/${'${++_asked}'.padLeft(3, '0')}';
    await File('$file.part').writeAsString(jsonEncode({'do': what, 'name': name}), flush: true);
    await File('$file.part').rename('$file.ask');
    final done = File('$file.done'), clock = Stopwatch()..start();
    while (clock.elapsed.inSeconds < (slow ? 300 : 120)) {
      await Future<void>.delayed(const Duration(milliseconds: 60));
      if (done.existsSync()) return done.readAsStringSync().trim() == 'yes';
    }
    return false;
  }
}

/// Goes through the app and writes down what happened.
class Walk {
  Walk._(this.outside, this.service) {
    SchedulerBinding.instance.addTimingsCallback(_frames.addAll);
  }

  static Future<Walk> start() async => Walk._(await Outside.find(), await PretendService.open());

  /// Filled from anywhere: Flutter, plugins and lost futures.
  static final errors = <Map<String, Object>>[], log = <String>[];

  static void failed(Object error, StackTrace? stack, [String where = '']) {
    final text = '$error', known = errors.where((e) => e['error'] == text).firstOrNull;
    if (known != null) {
      known['times'] = (known['times'] as int) + 1;
      return;
    }
    errors.add({'error': text, 'where': where, 'times': 1, 'step': _step,
      'stack': '$stack'.split('\n').take(12).join('\n')});
  }

  final Outside outside;
  final PretendService service;
  final tester = LiveWidgetController(WidgetsBinding.instance);
  final _frames = <FrameTiming>[], _steps = <Map<String, Object?>>[];
  static String _step = '';

  Future<void> pause(double seconds) =>
      Future.delayed(Duration(milliseconds: (seconds * 1000).round()));

  bool seen(Finder what) => what.evaluate().isNotEmpty;

  Future<void> until(String what, bool Function() ready, {int seconds = 15}) async {
    final clock = Stopwatch()..start();
    while (!ready()) {
      if (clock.elapsed.inSeconds >= seconds) throw StateError('did not happen: $what');
      await pause(.05);
    }
  }

  Future<void> tap(Finder what) async {
    await until('something to touch: ${what.describeMatch(Plurality.one)}', () => seen(what));
    // While a screen slides in, a finger waits for it.
    Offset? before;
    for (var i = 0; i < 50; i++) {
      final now = tester.getCenter(what.first);
      if (now == before) break;
      before = now;
      await pause(.15);
    }
    await tester.tap(what.first, warnIfMissed: false);
    await pause(.25);
  }

  /// One stop of the walk. A stop that fails is written down and the walk goes
  /// on: one run must show everything that is wrong.
  Future<void> step(String name, Future<void> Function() what) async {
    _step = name;
    final from = _frames.length, clock = Stopwatch()..start();
    String? problem;
    try {
      await what();
    } catch (error) {
      problem = '$error';
    }
    final seconds = clock.elapsedMilliseconds / 1000;
    if (problem != null) await picture('$name-problem');
    _steps.add({'name': name, 'ok': problem == null, 'problem': problem, 'seconds': seconds,
      'memory': ProcessInfo.currentRss ~/ 1048576, ..._pace(from), ..._notes});
    _notes.clear();
    await _save();
  }

  final _notes = <String, Object?>{}, _pictures = <Map<String, Object?>>[];

  /// Something measured in this step.
  void note(String name, Object? value) => _notes[name] = value;

  /// A slow Mac takes it sooner if the app does not draw meanwhile. [moving]
  /// is for the picture of something that is being measured.
  Future<bool> picture(String name, {bool moving = false}) async {
    final before = scene(), clock = Stopwatch()..start();
    WalkBinding.still = outside.slow && !moving;
    final taken = await outside.ask('picture', name);
    WalkBinding.still = false;
    SchedulerBinding.instance.scheduleFrame();
    _pictures.add({'name': name, 'taken': taken, 'seconds': clock.elapsedMilliseconds / 1000,
      'before': before, 'after': scene()});
    return taken;
  }

  /// What the app believes it is showing, to compare with the picture.
  Map<String, Object?> scene() {
    final view = WidgetsBinding.instance.platformDispatcher.views.first, scale = view.devicePixelRatio;
    final status = find.descendant(
        of: find.byKey(const Key('boro_status')), matching: find.byType(Text)).evaluate();
    final engine = boro;
    return {
      'size': [(view.physicalSize.width / scale).round(), (view.physicalSize.height / scale).round()],
      'safe': [view.padding.left, view.padding.top, view.padding.right, view.padding.bottom]
          .map((v) => (v / scale).round()).toList(),
      'keyboard': (view.viewInsets.bottom / scale).round(),
      if (status.isNotEmpty) 'status': (status.first.widget as Text).data,
      if (engine != null) 'boro': '${engine.state}/${engine.pose}',
      if (engine != null) 'mouth': ((engine.openness as double) * 100).round(),
    };
  }

  /// Boro's engine, looked for by name: this walk also runs in an app without him.
  dynamic get boro {
    final found = find.byWidgetPredicate((w) => '${w.runtimeType}' == 'BoroCharacter').evaluate();
    return found.isEmpty ? null : ((found.last as StatefulElement).state as dynamic).engine;
  }

  /// Asks him something and follows his mouth from the first sound until he
  /// stops or [seconds] pass.
  Future<void> listen(String name, bool Function() speaking, Future<void> Function() ask,
      {double seconds = 12}) async {
    // A video takes seconds to start: it is running before he is asked.
    final recording = await outside.ask('record', name);
    final served = service.voices.length, mouth = <List<int>>[];
    try {
      await ask();
      final waited = Stopwatch()..start();
      await until('he starts to speak', speaking, seconds: 25);
      note('silence', waited.elapsedMilliseconds / 1000);
      // He may say first that he is looking for it: a short silence is not the end.
      final clock = Stopwatch()..start(), quiet = Stopwatch()..start();
      var shown = false;
      while (quiet.elapsedMilliseconds < 3000 && clock.elapsedMilliseconds < seconds * 1000) {
        final engine = boro;
        if (speaking()) quiet.reset();
        if (engine != null && speaking()) {
          mouth.add([DateTime.now().millisecondsSinceEpoch, ((engine.openness as double) * 100).round()]);
        }
        if (!shown && clock.elapsedMilliseconds > 1500) {
          shown = true;
          unawaited(picture(name, moving: true));
        }
        await pause(.03);
      }
      note('spoke', (clock.elapsedMilliseconds - quiet.elapsedMilliseconds) / 1000);
    } finally {
      if (recording) await outside.ask('stop', name);
    }
    note('pieces', service.voices.length - served);
    note('mouth', mouth);
    if (mouth.isEmpty) return;
    // Each time that it turns back. The phone's voice never closes it between two words.
    var opening = true, moves = 0, widest = 0, end = mouth.first[1];
    for (final [_, open] in mouth) {
      widest = math.max(widest, open);
      if (opening ? open > end : open < end) {
        end = open;
      } else if ((open - end).abs() >= 15) {
        opening = !opening;
        end = open;
        moves++;
      }
    }
    note('opens', widest);
    note('moves', moves);
    if (moves < 4) throw StateError('he speaks with a still mouth: $moves moves, $widest %');
  }

  Map<String, Object?> _pace(int from) {
    final some = _frames.sublist(from);
    int worst(Duration Function(FrameTiming) part, double share) {
      final all = [for (final frame in some) part(frame).inMicroseconds]..sort();
      return all.isEmpty ? 0 : (all[((all.length - 1) * share).round()] / 1000).round();
    }

    return {
      'frames': some.length,
      'build90': worst((f) => f.buildDuration, .9),
      'raster90': worst((f) => f.rasterDuration, .9),
      'worst': worst((f) => f.totalSpan, 1),
      'late': some.where((f) => f.buildDuration.inMilliseconds + f.rasterDuration.inMilliseconds > 33).length,
      'frozen': some.where((f) => f.totalSpan.inMilliseconds > 700).length,
    };
  }

  Future<void> _save({bool finished = false}) async {
    final part = File('${outside.folder.path}/report.part');
    await part.writeAsString(jsonEncode({
      'finished': finished, 'system': Platform.operatingSystemVersion, 'steps': _steps,
      'pictures': _pictures, 'errors': errors, 'asked': service.asked, 'voices': service.voices,
      'log': log, 'collisions': Ear.collisions,
    }), flush: true);
    await part.rename('${outside.folder.path}/report.json');
  }

  Future<void> finish() async {
    await _save(finished: true);
    await outside.ask('finish');
  }
}

/// The app's way to the phone, with somebody who watches the microphone.
class WalkBinding extends WidgetsFlutterBinding {
  /// While it is true nothing new is drawn.
  static bool still = false;

  @override
  void scheduleFrame() {
    if (!still) super.scheduleFrame();
  }

  @override
  BinaryMessenger createBinaryMessenger() => Ear._(super.createBinaryMessenger());
}

/// A simulator hears nothing, and speech_to_text opens the microphone even when
/// it answers that the phone does not understand the language by itself. The app
/// then tries again, and with two at once it closes. The walk counts it as a
/// defect and stops the first one, to be able to see the rest.
class Ear extends BinaryMessenger {
  Ear._(this._phone);
  final BinaryMessenger _phone;
  static const _codec = StandardMethodCodec();

  /// The phone said that it does not understand the language by itself.
  static bool deaf = false;
  static int collisions = 0;

  /// From here on there is a microphone that works, and hears what the walk says.
  static Future<void> pretendToHear() async {
    // The real one is still open and its end would reach the pretended one. The
    // app opens another a second after this one closes.
    await const MethodChannel('plugin.csdcorp.com/speech_to_text').invokeMethod<void>('cancel');
    await Future<void>.delayed(const Duration(milliseconds: 600));
    pretend = true;
  }

  static bool pretend = false;
  int _turn = 0;

  /// What the phone's own recognizer told the app, and when.
  static final said = <String>[];

  @override
  Future<ByteData?>? send(String channel, ByteData? message) {
    if (channel == 'plugin.csdcorp.com/speech_to_text' && message != null) {
      final call = _codec.decodeMethodCall(message);
      if (pretend && call.method == 'listen') {
        final turn = ++_turn;
        Timer(const Duration(milliseconds: 250), () {
          if (turn == _turn) hearsStatus('listening');
        });
        return Future.value(_codec.encodeSuccessEnvelope(true));
      }
      if (pretend && const ['cancel', 'stop'].contains(call.method)) {
        _turn++;
        hearsStatus('notListening');
        hearsStatus('done');
        return Future.value(_codec.encodeSuccessEnvelope(true));
      }
      if (deaf && call.method == 'listen' && (call.arguments as Map)['onDevice'] == true) {
        collisions++;
        return Future.value(_codec.encodeErrorEnvelope(
            code: 'onDeviceError', message: 'on device recognition is not supported on this device'));
      }
    }
    final answer = _phone.send(channel, message);
    return channel == 'flutter.baseflow.com/geolocator_apple' ? answer?.then(_walker) : answer;
  }

  /// The first positions as the phone gave them: age in milliseconds and the rest.
  static final positions = <Map<String, Object?>>[];

  /// The position that a Mac gives may be simulated, old or rough, and the app
  /// refuses those. Here it is the one of somebody who walks with a good signal.
  static ByteData? _walker(ByteData? message) {
    try {
      final told = message == null ? null : _codec.decodeEnvelope(message);
      if (told is Map && told['latitude'] is num) {
        final now = DateTime.now().millisecondsSinceEpoch;
        if (positions.length < 8) {
          positions.add({
            'age': now - ((told['timestamp'] ?? now) as num),
            for (final key in const ['accuracy', 'is_mocked', 'speed', 'speed_accuracy']) key: told[key],
          });
        }
        return _codec.encodeSuccessEnvelope(
            {...told, 'timestamp': now.toDouble(), 'accuracy': 8.0, 'is_mocked': false});
      }
    } on PlatformException catch (_) {
      // What went wrong stays as the phone said it.
    }
    return message;
  }

  @override
  void setMessageHandler(String channel, MessageHandler? handler) {
    if (channel == 'flutter.baseflow.com/geolocator_updates_apple' && handler != null) {
      return _phone.setMessageHandler(channel, (message) => handler(_walker(message)));
    }
    if (channel != 'plugin.csdcorp.com/speech_to_text' || handler == null) {
      return _phone.setMessageHandler(channel, handler);
    }
    _phone.setMessageHandler(channel, (message) {
      final call = message == null || pretend ? null : _codec.decodeMethodCall(message);
      if (const ['notifyStatus', 'notifyError'].contains(call?.method)) {
        said.add('${DateTime.now().toIso8601String().substring(11, 23)} ${call!.arguments}');
      }
      return handler(message);
    });
  }

  @override
  Future<void> handlePlatformMessage(
          String channel, ByteData? data, PlatformMessageResponseCallback? callback) =>
      // ignore: deprecated_member_use
      _phone.handlePlatformMessage(channel, data, callback);
}

/// What the phone's own ear would say. Only the microphone is pretended.
void earSays(String channel, ByteData? message) =>
    ServicesBinding.instance.channelBuffers.push(channel, message, (_) {});

/// Somebody says his name while no conversation is open.
void hearsName(String words) => earSays(
    'tourmaps/local_voice/events',
    const StandardMethodCodec().encodeSuccessEnvelope(
        {'type': 'final', 'text': words, 'wakeValidated': true}));

/// The recognizer of the conversation: 'listening', then words.
void hearsStatus(String status) => earSays('plugin.csdcorp.com/speech_to_text',
    const StandardMethodCodec().encodeMethodCall(MethodCall('notifyStatus', status)));

void hearsWords(String words, {bool last = false}) => earSays(
    'plugin.csdcorp.com/speech_to_text',
    const StandardMethodCodec().encodeMethodCall(MethodCall('textRecognition', jsonEncode({
      'alternates': [
        {'recognizedWords': words, 'recognizedPhrases': null, 'confidence': .9},
      ],
      'resultType': last ? 2 : 0,
    }))));
