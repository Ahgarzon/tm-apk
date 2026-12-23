// A walk through the whole app with Boro, on an iPhone or iPad simulator: the
// real screens and plugins, and an assistant that lives inside the phone.
//
// It is an app, not a unit test. builder/ios_simulators.py puts it in the
// integration_test folder of the app, compiles it, takes the pictures from
// outside and reads `Documents/walk/report.json`. It also walks through an app
// that still has Jarvis; the stops that only Boro has are left out.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:mapa_turistico/main.dart' show MyApp;
import 'package:mapa_turistico/services/tourmaps_local_voice.dart';
import 'package:mapa_turistico/services/tourmaps_wake_status.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'device_kit.dart';

Finder _named(String type) => find.byWidgetPredicate((w) => '${w.runtimeType}' == type);

Future<void> main() async {
  await runZonedGuarded(() async {
    WalkBinding();
    final shown = FlutterError.onError;
    FlutterError.onError = (details) {
      Walk.failed(details.exceptionAsString(), details.stack, '${details.library}: ${details.context}');
      shown?.call(details);
    };
    WidgetsBinding.instance.platformDispatcher.onError = (error, stack) {
      Walk.failed(error, stack, 'platform');
      return true;
    };
    final walk = await Walk.start(), store = await SharedPreferences.getInstance();
    await store.clear();
    await store.setBool('privacidad_aceptada', true);
    await store.setString('idioma_audio', 'es');
    TourmapsLocalVoice.instance.events.listen((event) {
      if (event['type'] == 'error') Ear.deaf = event['code'] == 'on-device-language-unavailable';
    });
    walk.service.guide = walk.outside.guide;
    runApp(const MyApp());
    final tour = _Tour(walk, store);
    try {
      await (walk.outside.guide ? walk.step('guide', tour.guide) : tour.run());
    } catch (error, stack) {
      Walk.failed(error, stack, 'the walk itself');
    }
    await walk.finish();
  }, (error, stack) => Walk.failed(error, stack, 'zone'),
      zoneSpecification: ZoneSpecification(print: (self, parent, zone, line) {
        Walk.log.add('${DateTime.now().toIso8601String().substring(11, 23)} $line');
        parent.print(zone, line);
      }));
}

class _Tour {
  _Tour(this.walk, this.store);
  final Walk walk;
  final SharedPreferences store;

  PretendService get service => walk.service;

  late final bool _boro = walk.seen(_named('BoroMapButton'));

  /// The conversation is on the screen.
  bool get _chatting => walk.seen(find.byTooltip(RegExp(r'^(Enviar|Send|Envoyer)$')));

  bool get _speaking => _boro
      ? walk.boro?.talking == true
      : walk.seen(find.textContaining(RegExp('está hablando|is speaking')));

  Future<void> _open() async {
    if (_chatting) return;
    await _toMap();
    // His face on the map; on a short map only the toolbar has him.
    final face = _named('_Portrait');
    for (var again = 0; again < 3 && !_chatting; again++) {
      // The screen before may still be leaving on top of him.
      await walk.tap(walk.seen(face) ? face : _named('TourmapsWakeAccess'));
      for (var i = 0; i < 20 && !_chatting; i++) {
        await walk.pause(.2);
      }
    }
    await walk.until('the conversation opens', () => _chatting);
    await walk.pause(.9); // it slides in
  }

  Future<void> _toMap() async {
    for (var i = 0; i < 5; i++) {
      final navigator = walk.tester.state<NavigatorState>(find.byType(Navigator).first);
      if (!navigator.canPop()) return;
      navigator.pop();
      await walk.pause(.7);
      // A slow Mac is still taking it away, and what is asked to that one is lost.
      if (!navigator.canPop()) await walk.until('the conversation closes', () => !_chatting);
    }
  }

  Future<void> _write(String question) async {
    await walk.tap(find.byType(TextField));
    await walk.pause(1.2);
    walk.tester.state<EditableTextState>(find.byType(EditableText).last).userUpdateTextEditingValue(
        TextEditingValue(text: question, selection: TextSelection.collapsed(offset: question.length)),
        SelectionChangedCause.keyboard);
    await walk.pause(.3);
  }

  Future<void> _ask(String question) async {
    await _open();
    await _write(question);
    await walk.tap(find.byTooltip(RegExp(r'^(Enviar|Send|Envoyer)$')));
    FocusManager.instance.primaryFocus?.unfocus();
  }

  /// Quiet and ready for another question.
  Future<void> _quiet() async {
    if (_speaking) {
      await walk.tap(_boro ? find.byKey(const Key('boro_status')) : find.byKey(const Key('jarvis_voice_banner')));
    }
    await walk.until('he is quiet', () => !_speaking);
    await walk.pause(.5);
  }

  /// The guide of a place, from its start until his ear has closed and opened
  /// again under it: that happens every 45 s while he waits for his name.
  Future<void> guide() async {
    var turns = 0;
    final ear = TourmapsLocalVoice.instance.events.listen((event) {
      if (event['type'] == 'ready') turns++;
    });
    bool sounds() => walk.seen(find.byWidgetPredicate((w) => w is Icon && w.semanticLabel == 'Pausar audio guía'));
    await walk.until('the guide of the place arrives', () => service.asked.containsKey('fotos/guide.mp3 200'), seconds: 90);
    await walk.until('the guide of the place sounds', sounds, seconds: 30);
    await walk.until('he waits for his name', () => TourmapsWakeStatus.state.value == TourmapsWakeState.listening, seconds: 30);
    await walk.picture('guide');
    int now() => DateTime.now().millisecondsSinceEpoch;
    final from = now(), before = turns;
    await walk.until('his ear opens again', () => turns > before, seconds: 90);
    final again = now();
    await walk.pause(6);
    walk.note('sounds', [from, again, now()]);
    await walk.picture('guide-goes-on');
    await ear.cancel();
    if (!sounds()) throw StateError('the guide stopped');
  }

  Future<void> run() async {
    await walk.step('map', () async {
      await walk.until('the places arrive', () => service.asked.keys.any((k) => k.endsWith('lugares 200')),
          seconds: 60);
      await walk.until('the assistant can be called',
          () => walk.seen(_named('TourmapsWakeAccess')), seconds: 30);
      await walk.pause(6); // Apple draws the streets
      walk.note('boro', _boro);
      await walk.picture('map');
    });
    await walk.step('greeting', () async {
      await _open();
      if (_boro) await walk.until('his pictures open', () => walk.boro != null);
      await walk.pause(.4);
      await walk.picture('greeting');
      await walk.pause(3.5);
      await walk.picture('ready');
    });
    if (_boro) await walk.step('listening', _listening);
    await walk.step('thinking', () async {
      service.thinking = const Duration(milliseconds: 6500);
      await _ask('¿Qué me recomiendas para empezar?');
      await walk.pause(1.8);
      await walk.picture('thinking');
      // From here on he says, with the phone's voice, that he is looking for it.
      await walk.pause(1.8);
      await walk.picture('one-moment');
      await walk.until('the answer arrives', () => walk.seen(find.textContaining('Empieza por el Parque Caldas')));
      service.thinking = const Duration(milliseconds: 900);
      await _quiet();
    });
    await walk.step('own-voice', () async {
      await walk.listen('own-voice', () => _speaking, () => _ask('¿Y después?'));
      walk.note('served', service.voices.length);
      await _quiet();
      await walk.picture('answered');
      if (_boro && service.voices.isEmpty) throw StateError('he never asked for his own voice');
    });
    await walk.step('phone-voice', () async {
      service.voice = false;
      await walk.listen('phone-voice', () => _speaking, () => _ask('¿Cómo es la Torre del Reloj?'));
      await _quiet();
      await walk.picture('photos');
    });
    await walk.step('walk', _walk);
    await walk.step('long-answer', _long);
    await walk.step('keyboard', () async {
      await _quiet();
      await _write('¿Dónde puedo comer empanadas de pipián cerca del Parque Caldas?');
      await walk.pause(1);
      final keyboard = walk.scene()['keyboard'];
      walk.note('keyboard', keyboard);
      await walk.picture('keyboard');
      FocusManager.instance.primaryFocus?.unfocus();
      await walk.pause(.8);
      if (keyboard == 0) throw StateError('the keyboard did not open');
    });
    await walk.step('sideways', _sideways);
    await walk.step('no-network', () async {
      service
        ..online = false
        ..voice = true;
      await _ask('¿Qué museos hay?');
      await walk.until('he says it', () => walk.seen(find.textContaining(RegExp('Revisa tu internet|No tengo internet'))), seconds: 25);
      await walk.pause(1.5);
      await walk.picture('no-network');
      await _quiet();
      await _ask('Hubo un accidente y necesito una ambulancia');
      final number = find.textContaining(RegExp('llama ya al 1(23|12)'));
      await walk.until('he gives the number to call', () => walk.seen(number), seconds: 25);
      await walk.pause(1.5);
      await walk.picture('emergency');
      if (_boro) {
        await walk.until('there is a button to call',
            () => walk.seen(find.textContaining(RegExp('Llamar al 1(23|12)'))), seconds: 3);
      }
      await _quiet();
      service.online = true;
      await _ask('¿Y ahora qué me recomiendas?');
      await walk.until('he answers again', () => _speaking, seconds: 25);
      await walk.picture('network-back');
      await _quiet();
    });
    await walk.step('large-letters', () async {
      if (!await walk.outside.ask('letters', 'extra-extra-extra-large')) return walk.note('letters', 'not changed');
      await walk.pause(1.5);
      await walk.picture('large-letters-chat');
      await _toMap();
      await walk.pause(1.5);
      await walk.picture('large-letters-map');
      await walk.outside.ask('letters', 'large');
      await walk.pause(1);
    });
    if (_boro) await walk.step('called', _called);
    if (_boro) await walk.step('about', () async {
      await _open();
      await walk.tap(find.byIcon(Icons.more_horiz_rounded));
      await walk.pause(.6);
      await walk.picture('options');
      await walk.tap(find.text('Acerca de Boro'));
      await walk.pause(.8);
      await walk.picture('about');
      await walk.tap(find.text('Entendido'));
    });
    for (final (language, question) in [('en', 'What should I see first?'), ('fr', 'Que voir en premier ?')]) {
      await walk.step('language-$language', () async {
        await _toMap();
        await store.setString('idioma_audio', language);
        service.voice = false;
        await _open();
        await walk.pause(1.5);
        await walk.picture('greeting-$language');
        await walk.listen('voice-$language', () => _speaking, () => _ask(question), seconds: 6);
        await _quiet();
      });
    }
    await walk.step('end', () async {
      await store.setString('idioma_audio', 'es');
      await _toMap();
      await walk.pause(2);
      await walk.picture('end');
    });
    await walk.step('first-day', () async {
      // What somebody sees who has just installed it.
      runApp(const SizedBox());
      await walk.pause(1);
      await store.clear();
      runApp(const MyApp());
      final accept = find.text('ACEPTAR Y CONTINUAR');
      await walk.until('the privacy notice opens', () => walk.seen(accept), seconds: 30);
      await walk.pause(2);
      await walk.picture('privacy');
      await walk.tap(find.byType(Checkbox));
      await walk.tap(accept);
      await walk.until('it closes', () => !walk.seen(accept));
      await walk.pause(6);
      await walk.picture('first-map');
    });
  }

  Future<void> _listening() async {
    // The upper part of the screen is Boro; touching him is talking to him.
    final boro = walk.tester.getRect(_named('BoroCharacter').last);
    Future<void> touch() => walk.tester.tapAt(Offset(boro.center.dx, boro.top + boro.height * .62));
    bool says(String words) => '${walk.scene()['status']}'.contains(words);
    await touch();
    // This Mac has no microphone: the app tries every ear of the phone, and says so.
    for (var i = 0; i < 24 && !says('pausa') && !says('Te escucho'); i++) {
      await walk.pause(.5);
    }
    walk.note('real ear', walk.scene()['status']);
    await walk.picture('real-ear');
    // Nobody speaks for a while. The app closes this ear after 25 s and opens
    // another: what the phone answers to that must not leave the chat deaf.
    await walk.pause(34);
    walk.note('after a silence', walk.scene()['status']);
    walk.note('the phone said', Ear.said.join(' | '));
    await walk.picture('silence');
    // What follows is what a phone with a microphone would tell.
    await Ear.pretendToHear();
    await touch();
    await walk.until('he listens', () => says('Te escucho'));
    await walk.pause(.8);
    await walk.picture('listening');
    hearsWords('qué tengo');
    await walk.pause(1);
    walk.note('hears', walk.scene()['status']);
    await walk.picture('hearing');
    hearsWords('¿Qué tengo cerca?', last: true);
    await walk.until('he answers what he heard',
        () => walk.seen(find.textContaining('Cerca tienes la Catedral')), seconds: 25);
    await walk.until('he says it', () => _speaking, seconds: 25);
    await walk.picture('spoken-question');
    await _quiet();
  }

  Future<void> _walk() async {
    service.voice = true;
    walk.note('positions', Ear.positions);
    await _ask('Llévame al Puente del Humilladero');
    await walk.until('the walk opens', () => walk.seen(find.text('Tu ruta en TourMaps')), seconds: 60);
    await walk.pause(5);
    await walk.picture('walk');
    if (_boro) {
      // With the walk on top he is called by his name, as on any other screen.
      hearsName('Boro, ¿qué tengo cerca?');
    } else {
      await walk.tap(find.byType(BackButton));
    }
    await walk.until('the conversation is back', () => _chatting);
    if (_boro) await walk.until('he answers the call', () => _speaking, seconds: 25);
    await walk.pause(1);
    await walk.picture('walk-in-chat');
    await _quiet();
  }

  Future<void> _long() async {
    service.voice = true;
    await _ask('Cuéntame la historia de la ciudad');
    await walk.until('the answer arrives', () => walk.seen(find.textContaining('Popayán nació en 1537')), seconds: 25);
    await walk.until('he speaks', () => _speaking, seconds: 25);
    await walk.pause(1);
    await walk.picture('long-answer');
    // Pulls the sheet up to read, while he goes on speaking.
    final middle = walk.tester.getCenter(find.byType(_boro ? CustomScrollView : ListView).first);
    await walk.tester.timedDragFrom(middle, const Offset(0, -220), const Duration(milliseconds: 500));
    await walk.pause(1);
    await walk.picture('reading');
    await walk.tester.timedDragFrom(middle, const Offset(0, -260), const Duration(milliseconds: 500));
    await walk.pause(1);
    await walk.picture('reading-more');
    walk.note('still speaking', _speaking);
    final left = await walk.outside.ask('leave');
    walk.note('left', left);
    await walk.pause(1.2);
    await walk.picture('back');
    walk.note('speaking after coming back', _speaking);
    if (_boro && walk.boro == null) throw StateError('he is not there after coming back');
    await _quiet();
  }

  Future<void> _sideways() async {
    bool wide() => (walk.scene()['size'] as List).cast<int>().reduce((a, b) => a - b) > 0;
    Future<bool> turn(List<DeviceOrientation> how, bool Function() done) async {
      await SystemChrome.setPreferredOrientations(how);
      try {
        await walk.until('it turns', done, seconds: 5);
        return true;
      } catch (_) {
        return false;
      }
    }

    // An iPad only turns with the hand: somebody outside has to do it.
    final was = wide();
    var turned = await turn(const [DeviceOrientation.landscapeLeft], () => wide() != was);
    final byHand = !turned;
    if (byHand) {
      await SystemChrome.setPreferredOrientations(const []);
      turned = await walk.outside.ask('rotate');
      await walk.pause(2);
      turned = wide() != was;
    }
    walk.note('turned', turned ? (byHand ? 'by hand' : 'by the app') : 'no');
    if (!turned) throw StateError('it did not turn');
    await walk.pause(1.5);
    await walk.picture('sideways');
    await _write('¿Qué hay cerca?');
    await walk.pause(1);
    await walk.picture('sideways-keyboard');
    FocusManager.instance.primaryFocus?.unfocus();
    await walk.pause(.6);
    service.voice = true;
    await _ask('¿Qué me recomiendas para empezar?');
    await walk.until('he speaks', () => _speaking, seconds: 25);
    await walk.pause(1);
    await walk.picture('sideways-speaking');
    await _quiet();
    await _toMap();
    await walk.pause(3);
    await walk.picture('sideways-map');
    if (byHand) {
      await walk.outside.ask('rotate-back');
    } else {
      // And it stays so: nobody holds this phone, and free to choose it lies down.
      await turn(const [DeviceOrientation.portraitUp], () => wide() == was);
    }
    await walk.pause(1.5);
    await _open();
  }

  /// His name is enough, on the map and on any other screen.
  Future<void> _called() async {
    await _toMap();
    await walk.pause(1);
    hearsName('Boro');
    await walk.until('he answers on the map', () => _chatting, seconds: 10);
    await walk.pause(1.5);
    await walk.picture('called-on-the-map');
    await _toMap();
    await walk.pause(1);
    await walk.tap(_named('TourmapsRouteBanner'));
    await walk.pause(2);
    await walk.picture('another-screen');
    // «Oro», «toro»… are already «Boro» here: ios/Runner/TourmapsLocalVoice.swift
    // changes them, and its own test proves it.
    hearsName('Boro, ¿qué me recomiendas para empezar?');
    await walk.until('he answers on another screen', () => _chatting, seconds: 10);
    await walk.until('he speaks', () => _speaking, seconds: 25);
    await walk.picture('called-on-another-screen');
    await _quiet();
    for (final (index, screen) in const ['Ciudades', 'Pasaporte'].indexed) {
      await _toMap();
      await walk.tap(find.text(screen));
      await walk.pause(2);
      await walk.picture('screen-${index + 1}');
      hearsName('Boro');
      await walk.until('he answers on $screen', () => _chatting, seconds: 10);
      await walk.pause(1);
    }
  }
}
