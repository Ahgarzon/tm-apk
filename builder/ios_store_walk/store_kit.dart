// What the store pictures need: a simulator that behaves like a phone in the
// hands of a visitor, somebody outside who takes the pictures, and a record of
// the walk. The service, the catalogue, the photographs and Apple's map are real.
import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:path_provider/path_provider.dart';

/// The computer that holds the phone. Requests and answers are files in the
/// app's own documents, as in the other walk.
class Outside {
  Outside._(this.folder, this.asked);
  final Directory folder;

  /// What builder/ios_store_pictures.py wants from this walk.
  final Map asked;
  int _count = 0;

  static Future<Outside> find() async {
    final folder = Directory('${(await getApplicationDocumentsDirectory()).path}/walk');
    final file = File('${folder.path}/asked.json');
    return Outside._(folder, file.existsSync() ? jsonDecode(file.readAsStringSync()) as Map : const {});
  }

  Future<bool> ask(String what, [String name = '']) async {
    final file = '${folder.path}/${'${++_count}'.padLeft(3, '0')}';
    await File('$file.part').writeAsString(jsonEncode({'do': what, 'name': name}), flush: true);
    await File('$file.part').rename('$file.ask');
    final done = File('$file.done'), clock = Stopwatch()..start();
    while (clock.elapsed.inSeconds < 300) {
      await Future<void>.delayed(const Duration(milliseconds: 40));
      if (done.existsSync()) return done.readAsStringSync().trim() == 'yes';
    }
    return false;
  }
}

class StoreBinding extends WidgetsFlutterBinding {
  /// While it is true nothing new is drawn: the picture is of this very frame.
  static bool still = false;

  @override
  void scheduleFrame() {
    if (!still) super.scheduleFrame();
  }

  @override
  BinaryMessenger createBinaryMessenger() => Handset._(super.createBinaryMessenger());
}

/// What a simulator lacks and every phone has: a microphone, a good GPS signal
/// and fingers that reach Apple's map. Nothing else is pretended.
class Handset extends BinaryMessenger {
  Handset._(this._phone);
  final BinaryMessenger _phone;
  static const _codec = StandardMethodCodec();
  static const _speech = 'plugin.csdcorp.com/speech_to_text';
  static const _wake = 'tourmaps/local_voice';
  static const _position = 'flutter.baseflow.com/geolocator_apple';
  static const _positions = 'flutter.baseflow.com/geolocator_updates_apple';
  static const _map = 'apple_maps_plugin.luisthein.de/apple_maps_';

  /// The live procession of the city needs a private file that this build does
  /// not have, and until it answers the audio guide keeps silent. While this is
  /// true the app does not find that event, like on a day without processions.
  static bool noEvent = false;

  /// Apple's maps, in the order they were opened.
  static final maps = <String>[];
  int _turn = 0;

  @override
  Future<ByteData?>? send(String channel, ByteData? message) {
    if (message != null && const [_speech, _wake, _position].contains(channel)) {
      final call = _codec.decodeMethodCall(message);
      final answer = switch (channel) {
        _speech => _hears(call),
        _wake => _waits(call),
        _ => noEvent && call.method == 'getCurrentPosition' && (call.arguments as Map?)?['accuracy'] == 1
            ? _codec.encodeErrorEnvelope(code: 'LOCATION_UPDATE_FAILURE', message: 'No position yet')
            : null,
      };
      if (answer != null) return Future.value(answer);
    }
    final answer = _phone.send(channel, message);
    return channel == _position ? answer?.then(_walker) : answer;
  }

  /// The microphone of the conversation opens, and nobody says anything.
  ByteData? _hears(MethodCall call) {
    if (call.method == 'listen') {
      final turn = ++_turn;
      Timer(const Duration(milliseconds: 250), () {
        if (turn == _turn) _status('listening');
      });
    } else if (const ['cancel', 'stop'].contains(call.method)) {
      _turn++;
      _status('notListening');
      _status('done');
    } else {
      return null;
    }
    return _codec.encodeSuccessEnvelope(true);
  }

  /// The one that waits for his name on the map.
  ByteData? _waits(MethodCall call) {
    if (call.method == 'start') {
      Timer(const Duration(milliseconds: 300),
          () => _tell('tourmaps/local_voice/events', _codec.encodeSuccessEnvelope({'type': 'ready'})));
    }
    return _codec.encodeSuccessEnvelope(switch (call.method) {
      'diagnostics' => {'running': true, 'paused': false, 'starting': false},
      _ => true,
    });
  }

  static void _status(String status) =>
      _tell(_speech, _codec.encodeMethodCall(MethodCall('notifyStatus', status)));

  static void _tell(String channel, ByteData? message) =>
      ServicesBinding.instance.channelBuffers.push(channel, message, (_) {});

  /// The position that a Mac gives is marked as simulated, and the app refuses
  /// it. The place is the one of the simulator: Parque Caldas.
  static ByteData? _walker(ByteData? message) {
    try {
      final told = message == null ? null : _codec.decodeEnvelope(message);
      if (told is Map && told['latitude'] is num) {
        return _codec.encodeSuccessEnvelope({
          ...told,
          'timestamp': DateTime.now().millisecondsSinceEpoch.toDouble(),
          'accuracy': 8.0,
          'is_mocked': false,
        });
      }
    } on PlatformException catch (_) {
      // What went wrong stays as the phone said it.
    }
    return message;
  }

  @override
  void setMessageHandler(String channel, MessageHandler? handler) {
    if (channel.startsWith(_map) && handler != null && !maps.contains(channel)) maps.add(channel);
    if (channel == _positions && handler != null) {
      return _phone.setMessageHandler(channel, (message) => handler(_walker(message)));
    }
    _phone.setMessageHandler(channel, handler);
  }

  @override
  Future<void> handlePlatformMessage(
          String channel, ByteData? data, PlatformMessageResponseCallback? callback) =>
      // ignore: deprecated_member_use
      _phone.handlePlatformMessage(channel, data, callback);

  /// Moves a map as two fingers would: a touch of this walk does not reach it.
  static Future<void> look(String map, double latitude, double longitude, double zoom,
          {double pitch = 0, double heading = 0}) =>
      MethodChannel(map).invokeMethod<void>('camera#animate', {
        'cameraUpdate': [
          'newCameraPosition',
          {
            'target': [latitude, longitude],
            'heading': heading,
            'pitch': pitch,
            'zoom': zoom,
          },
        ],
      });

  /// Moves a map of that [size] so that all the [points] (latitude, longitude)
  /// are in sight, with their pins, under what covers its first [top] points.
  static Future<void> fit(String map, Size size, Iterable<(double, double)> points, {double top = 0}) {
    final north = points.map((p) => p.$1).reduce(max), south = points.map((p) => p.$1).reduce(min);
    final east = points.map((p) => p.$2).reduce(max), west = points.map((p) => p.$2).reduce(min);
    final metres = 111320 * cos(north * pi / 180);
    final room = Size(size.width - 90, size.height - top - 110); // a pin is as tall as this margin
    final scale = max((east - west) * metres / room.width, (north - south) * 111320 / room.height);
    final zoom = min(18.0, log(156543 / scale) / ln2);
    final up = (top / 2 + 12) * 156543 / pow(2, zoom) / 111320;
    return look(map, (north + south) / 2 + up, (east + west) / 2, zoom);
  }
}

/// The way to Boro's service. His answers are real; what he said once to a
/// question is kept, so that the next phone and the next round do not ask again.
class Remembering extends http.BaseClient {
  Remembering(this.outside) : left = (outside.asked['questions'] as int?) ?? 0;
  final Outside outside;
  final _real = http.Client();

  /// Real questions that may still be asked.
  int left;

  /// Answers given to the app, real or kept.
  int answered = 0;

  File _file(String path, String said, String language) {
    var sum = 0x811c9dc5; // FNV-1a
    for (final byte in utf8.encode('$said|${language.split(RegExp('[-_]')).first}')) {
      sum = ((sum ^ byte) * 0x01000193) & 0xffffffff;
    }
    return File('${outside.folder.path}/answers/${path.split('/').last}-${sum.toRadixString(16)}.json');
  }

  bool knows(String question, String language) => left > 0 || _file('chat', question, language).existsSync();

  @override
  Future<http.StreamedResponse> send(http.BaseRequest request) async {
    final path = request.url.path, question = path.endsWith('/tourist/chat');
    if (request is! http.Request || !question && !path.endsWith('/tourist/voice')) return _real.send(request);
    final body = jsonDecode(request.body) as Map;
    final kept = _file(path, '${body['message'] ?? body['texto']}', '${body['locale'] ?? body['idioma']}');
    if (!kept.existsSync()) {
      if (question) {
        if (left <= 0) throw const SocketException('No more questions today');
        left--;
        File('${outside.folder.path}/questions.txt').writeAsStringSync('one\n', mode: FileMode.append, flush: true);
      }
      final reply = await http.Response.fromStream(await _real.send(request));
      if (reply.statusCode != 200) {
        return http.StreamedResponse(Stream.value(reply.bodyBytes), reply.statusCode, headers: reply.headers);
      }
      await kept.parent.create(recursive: true);
      await kept.writeAsString(jsonEncode({
        if (question) 'question': body['message'],
        if (question) 'text': utf8.decode(reply.bodyBytes),
        'headers': reply.headers,
        'body': base64Encode(reply.bodyBytes),
      }), flush: true);
    } else {
      await Future<void>.delayed(const Duration(milliseconds: 1200));
    }
    final reply = jsonDecode(await kept.readAsString()) as Map;
    if (question) answered++;
    return http.StreamedResponse(Stream.value(base64Decode('${reply['body']}')), 200,
        headers: (reply['headers'] as Map).cast<String, String>());
  }
}

/// The logo of the header is a film of two names. It is followed from its first
/// frame, to know when «TourMaps GO+» is whole.
class Logo {
  static const _frames = 210, _whole = (44, 62);
  static int _seen = 0;

  static void follow() => const AssetImage('assets/LogoTourmaps.gif')
      .resolve(ImageConfiguration(bundle: rootBundle))
      .addListener(ImageStreamListener((frame, _) {
        _seen++;
        frame.dispose();
      }));

  static Future<void> whole() async {
    final clock = Stopwatch()..start();
    while (clock.elapsed.inSeconds < 20) {
      final frame = (_seen - 1) % _frames;
      if (frame >= _whole.$1 && frame <= _whole.$2) return;
      await Future<void>.delayed(const Duration(milliseconds: 12));
    }
  }
}

/// Goes through the app and writes down what happened.
class Walk {
  Walk(this.outside);

  /// Filled from anywhere: Flutter, plugins and lost futures.
  static final errors = <Map<String, Object>>[], log = <String>[];
  static String _step = '';

  static void failed(Object error, StackTrace? stack, [String where = '']) {
    final text = '$error', known = errors.where((e) => e['error'] == text).firstOrNull;
    if (known != null) {
      known['times'] = (known['times'] as int) + 1;
    } else {
      errors.add({'error': text, 'where': where, 'times': 1, 'step': _step,
        'stack': '$stack'.split('\n').take(12).join('\n')});
    }
  }

  final Outside outside;
  final tester = LiveWidgetController(WidgetsBinding.instance);
  final _steps = <Map<String, Object?>>[], _notes = <String, Object?>{};
  int _pictures = 0;

  Future<void> pause(double seconds) => Future.delayed(Duration(milliseconds: (seconds * 1000).round()));

  bool seen(Finder what) => what.evaluate().isNotEmpty;

  Future<void> until(String what, bool Function() ready, {int seconds = 20}) async {
    final clock = Stopwatch()..start();
    Object? why;
    while (true) {
      try {
        if (WidgetsBinding.instance.rootElement != null && ready()) return;
      } catch (error) {
        why = error; // a screen that is just coming or leaving
      }
      if (clock.elapsed.inSeconds >= seconds) throw StateError('did not happen: $what${why == null ? '' : ' ($why)'}');
      await pause(.05);
    }
  }

  /// The same, for something that the picture can do without.
  Future<bool> hope(String what, bool Function() ready, {int seconds = 20}) async {
    try {
      await until(what, ready, seconds: seconds);
      return true;
    } on StateError {
      note('missing', '${_notes['missing'] ?? ''} $what;');
      return false;
    }
  }

  void note(String name, Object? value) => _notes[name] = value;

  Rect get screen {
    final view = WidgetsBinding.instance.platformDispatcher.views.first;
    return Offset.zero & view.physicalSize / view.devicePixelRatio;
  }

  /// What the clock and the camera of the phone take at the top.
  double get top {
    final view = WidgetsBinding.instance.platformDispatcher.views.first;
    return view.padding.top / view.devicePixelRatio;
  }

  bool _inSight(Element element) {
    final box = element.renderObject;
    if (box is! RenderBox || !box.attached || !box.hasSize || box.size.isEmpty) return false;
    return (box.localToGlobal(Offset.zero) & box.size).overlaps(screen);
  }

  /// Every photograph in sight is there and nothing turns.
  bool get drawn =>
      !find.byType(RawImage).evaluate().any((e) => (e.widget as RawImage).image == null && _inSight(e)) &&
      !find.byWidgetPredicate((w) => w is ProgressIndicator && w.value == null).evaluate().any(_inSight);

  Future<void> whenDrawn({int seconds = 25, double after = 1}) async {
    await pause(.6);
    await hope('all the photographs', () => drawn, seconds: seconds);
    await pause(after);
  }

  Future<void> tap(Finder what) async {
    await until('something to touch: ${what.describeMatch(Plurality.one)}', () => seen(what));
    Offset? before; // while a screen slides in, a finger waits for it
    for (var i = 0; i < 40; i++) {
      final now = tester.getCenter(what.first);
      if (now == before) break;
      before = now;
      await pause(.12);
    }
    await tester.tap(what.first, warnIfMissed: false);
    await pause(.3);
  }

  /// Moves the page until [what] is [below] points under the top of the screen.
  Future<bool> bring(Finder what, {double below = 180}) async {
    for (var i = 0; i < 60; i++) {
      final page = tester.stateList<ScrollableState>(find.byType(Scrollable)).where((s) =>
          axisDirectionToAxis(s.axisDirection) == Axis.vertical &&
          (ModalRoute.of(s.context)?.isCurrent ?? false) &&
          s.position.hasContentDimensions && s.position.maxScrollExtent > 0).firstOrNull?.position;
      if (page == null) return seen(what);
      final there = seen(what), by = there ? tester.getTopLeft(what.first).dy - below : 420.0;
      if (there && by.abs() < 2) return true;
      final to = (page.pixels + by).clamp(page.minScrollExtent, page.maxScrollExtent);
      if ((to - page.pixels).abs() < 1) return there;
      page.jumpTo(to);
      await pause(.25);
    }
    return seen(what);
  }

  NavigatorState get navigator => tester.state<NavigatorState>(find.byType(Navigator).first);

  Future<void> open(Widget Function() screen) async {
    unawaited(navigator.push(MaterialPageRoute<void>(builder: (_) => screen())));
    await pause(1);
  }

  /// Back to the main map, whatever is open.
  Future<void> home() async {
    navigator.popUntil((route) => route.isFirst);
    await pause(1);
  }

  /// One picture of a step. A step that fails is written down and the walk goes on.
  Future<void> step(String name, Future<void> Function() what) async {
    final wanted = (outside.asked['screens'] as List?) ?? const [];
    if (wanted.isNotEmpty && !wanted.contains(name)) return;
    _step = name;
    final from = _pictures, clock = Stopwatch()..start();
    String? problem;
    try {
      await home();
      await what().timeout(const Duration(minutes: 5));
    } catch (error, stack) {
      problem = '$error\n${'$stack'.split('\n').take(6).join('\n')}';
    }
    if (problem != null) await picture('$name-problem');
    _steps.add({'name': name, 'ok': problem == null, 'problem': problem, 'pictures': _pictures - from,
      'seconds': clock.elapsedMilliseconds / 1000, ..._notes});
    _notes.clear();
    await _save();
  }

  Future<bool> picture(String name) async {
    final taken = await outside.ask('picture', name);
    if (taken) _pictures++;
    return taken;
  }

  /// Several of the same moment, to keep the best. With [logo] the header is
  /// waited for and the app holds that frame until the picture is taken.
  Future<void> shoot(String name, {int times = 2, double gap = 1.5, bool logo = false}) async {
    for (var i = 1; i <= times; i++) {
      if (logo) {
        await Logo.whole();
        StoreBinding.still = true;
        await pause(.08);
      }
      await picture('$name-$i');
      if (StoreBinding.still) {
        StoreBinding.still = false;
        SchedulerBinding.instance.scheduleFrame();
      }
      if (i < times) await pause(gap);
    }
  }

  Future<void> _save({bool finished = false}) async {
    final part = File('${outside.folder.path}/report.part');
    await part.writeAsString(jsonEncode({'finished': finished, 'system': Platform.operatingSystemVersion,
      'steps': _steps, 'errors': errors, 'log': log}), flush: true);
    await part.rename('${outside.folder.path}/report.json');
  }

  Future<void> finish() async {
    await _save(finished: true);
    await outside.ask('finish');
  }
}
