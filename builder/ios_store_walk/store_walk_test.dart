// The walk of the App Store pictures: the real app, with its real public
// catalogue, photographs, map and guide, held by a visitor in Parque Caldas.
//
// It is an app, not a unit test. builder/ios_store_pictures.py puts it in the
// integration_test folder of the app, compiles it and takes the pictures.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:mapa_turistico/boro/boro_look.dart' show TourmapsColors;
import 'package:mapa_turistico/main.dart' show MyApp;
import 'package:mapa_turistico/models/lugar.dart';
import 'package:mapa_turistico/services/jarvis_tourmaps_client.dart';
import 'package:mapa_turistico/services/junta_programa_2026.dart';
import 'package:mapa_turistico/services/junta_route_state.dart';
import 'package:mapa_turistico/services/lugar_service.dart';
import 'package:mapa_turistico/services/plan_service.dart';
import 'package:mapa_turistico/services/tourmaps_location.dart';
import 'package:mapa_turistico/services/tourmaps_map.dart' show TourmapsAppleMap;
import 'package:mapa_turistico/services/tourmaps_pasos_catalogo.dart' show DiaProcesion;
import 'package:mapa_turistico/services/tourmaps_route_planner.dart';
import 'package:mapa_turistico/services/tourmaps_routes.dart';
import 'package:mapa_turistico/views/explorador_detalles.dart';
import 'package:mapa_turistico/views/explorador_screen.dart';
import 'package:mapa_turistico/views/jarvis_tourmaps_screen.dart';
import 'package:mapa_turistico/views/junta_semana_santa_screen.dart';
import 'package:mapa_turistico/views/mi_plan_screen.dart';
import 'package:mapa_turistico/views/pantalla_descarga_offline.dart';
import 'package:mapa_turistico/views/pasaporte_screen.dart';
import 'package:mapa_turistico/views/tourmaps_route_screen.dart';
import 'package:mapa_turistico/views/tourmaps_whatsapp_screen.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'store_kit.dart';

Future<void> main() async {
  await runZonedGuarded(() async {
    StoreBinding();
    final shown = FlutterError.onError;
    FlutterError.onError = (details) {
      Walk.failed(details.exceptionAsString(), details.stack, '${details.library}: ${details.context}');
      shown?.call(details);
    };
    WidgetsBinding.instance.platformDispatcher.onError = (error, stack) {
      Walk.failed(error, stack, 'platform');
      return true;
    };
    final walk = Walk(await Outside.find()), store = await SharedPreferences.getInstance();
    await store.clear();
    await store.setBool('privacidad_aceptada', true);
    await store.setString('idioma_audio', 'es');
    Handset.noEvent = true;
    Logo.follow();
    runApp(const MyApp());
    try {
      await _StoreTour(walk, store).run();
    } catch (error, stack) {
      Walk.failed(error, stack, 'walk');
    }
    await walk.finish();
  }, (error, stack) => Walk.failed(error, stack, 'zone'),
      zoneSpecification: ZoneSpecification(print: (self, parent, zone, line) {
        if (Walk.log.length < 3000) Walk.log.add('${DateTime.now().toIso8601String().substring(11, 23)} $line');
        parent.print(zone, line);
      }));
}

Finder _named(String type) => find.byWidgetPredicate((w) => '${w.runtimeType}' == type);

class _StoreTour {
  _StoreTour(this.walk, this.store);
  final Walk walk;
  final SharedPreferences store;
  late final _service = Remembering(walk.outside);
  late final _client = JarvisTourmapsClient(
      endpoint: Uri.parse(const String.fromEnvironment('TOURMAPS_JARVIS_URL')), httpClient: _service);
  List<Lugar> _places = const [];

  static const _latitude = 2.4419, _longitude = -76.6063; // Parque Caldas

  bool get _chatting => walk.seen(find.byTooltip(RegExp(r'^(Enviar|Send|Envoyer)$')));

  bool get _speaking {
    final found = _named('BoroCharacter').evaluate();
    return found.isNotEmpty && ((found.last as StatefulElement).state as dynamic).engine.talking == true;
  }

  Future<void> _look(double zoom, {double north = 0, double east = 0}) async {
    await Handset.look(Handset.maps.first, _latitude + north, _longitude + east, zoom);
    await walk.pause(3.5); // Apple draws the streets
  }

  Future<Map<String, dynamic>> _place(int id) async {
    if (_places.isEmpty) _places = await LugarService().fetchLugares();
    return _places.firstWhere((place) => '${place.idLugar}' == '$id').toJson();
  }

  Future<void> run() async {
    await walk.hope('the places arrive', () {
      final maps = find.byType(TourmapsAppleMap).evaluate();
      return maps.isNotEmpty && (maps.first.widget as TourmapsAppleMap).map.markers.length > 100;
    }, seconds: 90);
    await walk.hope('Boro is on the map', () => walk.seen(_named('BoroMapButton')), seconds: 30);
    await walk.step('mapa', _map);
    await walk.step('boro-saludo', _greeting);
    // When the audio guide of the map is over, and before any page with a dark
    // bar: the map keeps the white clock of those.
    await walk.step('categoria', _category);
    await walk.step('menu', () async {
      await walk.tap(find.byIcon(Icons.menu_rounded));
      await walk.pause(1);
      await walk.shoot('menu', times: 1, logo: true);
      await walk.tap(find.byIcon(Icons.menu_rounded));
    });
    await walk.step('boro-respuesta', () => _answer('boro-respuesta', '¿Qué es el Puente del Humilladero?', 'es'));
    await walk.step('boro-cerca', () => _answer('boro-cerca', '¿Qué puedo visitar cerca de mí?', 'es'));
    await walk.step('ruta', _route);
    await walk.step('semana-santa-dia', _day);
    // After a page with a dark bar the clock is white, as these photographs need.
    await walk.step('lugar', () async {
      for (final (id, name) in [(48, 'torre'), (104, 'humilladero'), (35, 'ermita')]) {
        await walk.home();
        final place = await _place(id);
        await walk.open(() => ExploradorDetalles(lugar: place));
        await walk.whenDrawn(after: 1);
        await walk.tap(find.byIcon(Icons.play_arrow_rounded));
        await walk.hope('the audio guide speaks', () => walk.seen(find.byIcon(Icons.pause_rounded)));
        await walk.pause(9);
        await walk.shoot('lugar-$name', times: 1);
        await walk.tester.timedDragFrom(walk.screen.center, const Offset(0, -260), const Duration(milliseconds: 500));
        await walk.whenDrawn(after: 1.5);
        await walk.shoot('lugar-$name-abajo', times: 1);
      }
    });
    await walk.step('semana-santa-mapa', _procession);
    await walk.step('semana-santa-paso', _float);
    await walk.step('ciudades', _cities);
    await walk.step('semana-santa-junta', () async {
      await walk.open(() => const JuntaSemanaSantaScreen());
      await walk.whenDrawn();
      await walk.shoot('semana-santa-junta', times: 1);
    });
    await walk.step('mi-plan', () async {
      for (final id in [48, 43, 104, 35, 93, 95, 50, 25]) {
        await PlanService().guardarLugar(await _place(id));
      }
      // The plan asks for the position in the same way as the event does, and
      // without it the places stay as they were saved, not by nearness.
      Handset.noEvent = false;
      await walk.open(() => const MiPlanScreen());
      await walk.whenDrawn();
      Handset.noEvent = true;
      await walk.shoot('mi-plan', times: 1);
      await walk.tap(find.text('VER MI RUTA OPTIMIZADA'));
      await walk.whenDrawn(after: 6);
      await walk.shoot('mi-plan-ruta', times: 1);
    });
    await walk.step('descargar', () async {
      await walk.open(() => const PantallaDescargaOffline());
      await walk.pause(3);
      await walk.shoot('descargar-aviso', times: 1);
      if (walk.seen(find.text('AHORA NO'))) walk.navigator.pop(); // that button leaves the page as well
      await walk.whenDrawn(after: 1);
      await walk.tap(find.text('DESCARGAR MAPAS OFFLINE DE OTRAS CIUDADES'));
      await walk.whenDrawn(after: 1.5);
      await walk.shoot('descargar-ciudades', times: 1);
      walk.navigator.pop();
    });
    await walk.step('pasaporte', () async {
      await walk.open(() => const PasaporteScreen());
      await walk.whenDrawn(after: 2);
      await walk.shoot('pasaporte', times: 1);
      await walk.tap(find.text('Consultar la guía del pasaporte'));
      await walk.pause(14); // it is a book in a page of the web
      await walk.shoot('pasaporte-guia', times: 2, gap: 4);
    });
    await walk.step('informe', () async {
      await walk.open(() => TourmapsColors(child: TourmapsWhatsappScreen(client: _client)));
      await walk.whenDrawn(after: 2);
      await walk.shoot('informe', times: 1);
    });
    for (final (language, id, question) in [
      ('en', 'boro-ingles', 'What should I see first in Popayán?'),
      ('fr', 'boro-frances', 'Que voir en premier à Popayán ?'),
    ]) {
      await walk.step(id, () async {
        await store.setString('idioma_audio', language);
        try {
          await walk.open(() => JarvisTourmapsScreen(client: _client, historyLoader: () async => const []));
          await walk.until('the conversation opens', () => _chatting);
          await walk.pause(1);
          await walk.shoot('$id-saludo', times: 3, gap: .8);
          await walk.home();
          await _answer(id, question, language);
        } finally {
          await store.setString('idioma_audio', 'es');
        }
      });
    }
  }

  Future<void> _map() async {
    await walk.hope('the place in front', () => walk.seen(find.text('LUGAR FRENTE A TI')), seconds: 30);
    await walk.whenDrawn(after: 4);
    await walk.shoot('mapa-abierto', times: 1, logo: true);
    for (final (name, zoom, north, east) in [
      ('mapa-cerca', 18.0, .0002, .0004),
      ('mapa-centro', 17.3, .0004, .0004),
      ('mapa-este', 17.3, .0004, .0009),
    ]) {
      await _look(zoom, north: north, east: east);
      await walk.shoot(name, times: 2, logo: true);
    }
  }

  Future<void> _greeting() async {
    // His face on the map, as anybody would do it.
    for (var again = 0; again < 3 && !_chatting; again++) {
      await walk.tap(_named('_Portrait'));
      await walk.hope('the conversation opens', () => _chatting, seconds: 5);
    }
    await walk.until('his pictures open', () => walk.seen(_named('BoroCharacter')));
    await walk.pause(.5);
    await walk.shoot('boro-saludo', times: 6, gap: .35);
    await walk.pause(3);
    await walk.shoot('boro-listo', times: 2);
    await walk.home();
    await _look(17.3, north: .0004, east: .0009);
    await walk.shoot('mapa-sin-globo', times: 2, logo: true);
    await walk.open(() => JarvisTourmapsScreen(client: _client, historyLoader: () async => const []));
    await walk.until('the conversation opens', () => _chatting);
    await walk.pause(1);
    await walk.shoot('boro-saludo-otra', times: 4, gap: .5);
  }

  Future<void> _answer(String id, String question, String language) async {
    if (!_service.knows(question, language)) return walk.note('asked', false);
    final before = _service.answered;
    await walk.open(() => JarvisTourmapsScreen(
        client: _client, initialQuery: question, historyLoader: () async => const []));
    await walk.until('he answers', () => _service.answered > before, seconds: 100);
    final speaks = await walk.hope('he speaks', () => _speaking, seconds: 25);
    await walk.hope('all the photographs', () => walk.drawn, seconds: 10);
    await walk.shoot('$id-habla', times: 4, gap: 1.1);
    walk.note('speaks', speaks);
    // The sheet goes up to read, and he goes on speaking above it.
    for (final (name, by) in [('sube', -230.0), ('foto', -260.0)]) {
      await walk.tester.timedDragFrom(
          Offset(walk.screen.center.dx, walk.screen.height * .68), Offset(0, by), const Duration(milliseconds: 500));
      await walk.whenDrawn(seconds: 10, after: .4);
      await walk.shoot('$id-$name', times: 2, gap: 1);
    }
  }

  Future<void> _route() async {
    final here = await TourmapsLocationContext.refresh(requestPermission: true, requireRouteFix: true);
    if (here == null) throw StateError('there is no position');
    final planner = TourmapsRoutePlanner();
    final TouristRoute route;
    try {
      route = await planner.plan('Recorrido a pie por el centro', location: here,
          intent: const TouristRouteIntent(theme: 'mixed', stopCount: 4, typical: false,
              placeIds: ['48', '50', '35', '104'], preserveOrder: true));
    } finally {
      planner.close();
    }
    walk.note('stops', [for (final stop in route.stops) '${stop.id} ${stop.name} | ${stop.cover}']);
    walk.note('older streets', route.olderBundledStreets);
    TourmapsRouteState.show(route);
    await walk.open(() => TourmapsRouteScreen(route: route, narration: route.narrationForLocale('es-CO')));
    await walk.whenDrawn(after: 3);
    final sights = [(_latitude, _longitude), for (final stop in route.stops) (stop.point.lat, stop.point.lon)];
    await Handset.fit(Handset.maps.last, walk.tester.getSize(find.byType(TourmapsAppleMap).last), sights);
    await walk.pause(5);
    await walk.shoot('ruta', times: 2);
    // The stops with their photographs.
    await walk.tester.timedDragFrom(
        Offset(walk.screen.center.dx, walk.screen.height * .8), const Offset(0, -240), const Duration(milliseconds: 500));
    await walk.whenDrawn(after: 1);
    await walk.shoot('ruta-paradas', times: 1);
    await walk.home();
    await walk.pause(3);
    await Handset.fit(Handset.maps.first, walk.tester.getSize(find.byType(TourmapsAppleMap).first), sights, top: 150);
    await walk.pause(5);
    await walk.shoot('ruta-mapa', times: 2, logo: true);
    TourmapsRouteState.clear();
  }

  Future<void> _day() async {
    await walk.open(() => const JuntaSemanaSantaScreen(initialDay: DiaProcesion.viernes));
    await walk.whenDrawn(after: 4);
    await walk.shoot('semana-santa-dia', times: 2);
    await walk.bring(find.textContaining('pasos del programa'));
    await walk.whenDrawn(after: 1.5);
    await walk.shoot('semana-santa-dia-pasos', times: 1);
    await walk.bring(find.text('Recorrido en el mapa de TourMaps'));
    await walk.whenDrawn(after: 4);
    await walk.shoot('semana-santa-dia-mapa', times: 1);
  }

  Future<void> _procession() async {
    await walk.open(() => const JuntaSemanaSantaScreen(initialDay: DiaProcesion.viernes));
    await walk.whenDrawn();
    await walk.bring(find.text('Ver recorrido de 2026'), below: 400);
    await walk.tap(find.text('Ver recorrido de 2026'));
    await walk.whenDrawn(after: 5);
    await walk.shoot('semana-santa-recorrido', times: 2);
    await walk.home();
    await walk.open(() => TourmapsColors(child: TourmapsWhatsappScreen(client: _client)));
    await walk.whenDrawn();
    await walk.home();
    for (final (day, name) in [(DiaProcesion.viernes, 'viernes'), (DiaProcesion.jueves, 'jueves')]) {
      JuntaRouteState.show(day);
      await walk.pause(4);
      await Handset.fit(Handset.maps.first, walk.tester.getSize(find.byType(TourmapsAppleMap).first),
          [for (final corner in JuntaRouteState.geometry) (corner.latitude, corner.longitude)], top: 10);
      await walk.pause(4);
      await walk.shoot('semana-santa-mapa-$name', times: 2, logo: true);
    }
    JuntaRouteState.clear();
  }

  Future<void> _float() async {
    for (final (day, floats) in [(DiaProcesion.viernes, [5, 12]), (DiaProcesion.jueves, [3, 6])]) {
      final programme = juntaPrograma2026[day]!;
      for (final index in floats.where((i) => i < programme.pasos.length)) {
        await walk.home();
        await walk.open(() => JuntaSemanaSantaScreen(initialDay: day));
        await walk.whenDrawn();
        final tile = find.widgetWithText(ListTile, programme.pasos[index]);
        if (!await walk.bring(tile, below: 300)) continue;
        await walk.tap(tile);
        await walk.whenDrawn(after: 1.5);
        await walk.shoot('semana-santa-paso-${day.name}-$index', times: 1);
      }
    }
  }

  Future<void> _category() async {
    for (final name in ['Iglesias', 'Museos', 'Semana Santa', 'Restaurantes']) {
      if (!walk.seen(find.text(name))) continue;
      await Scrollable.ensureVisible(walk.tester.element(find.text(name).first), alignment: .5);
      await walk.tap(find.text(name));
      await walk.whenDrawn(after: 2);
      await walk.shoot('categoria-${name.toLowerCase().replaceAll(' ', '-')}', times: 1, logo: true);
    }
    await Scrollable.ensureVisible(walk.tester.element(find.text('Todos').first));
    await walk.tap(find.text('Todos'));
  }

  Future<void> _cities() async {
    await walk.open(() => const ExploradorScreen());
    await walk.whenDrawn(seconds: 40, after: 2);
    await walk.shoot('ciudades', times: 3, gap: 5);
    final popayan = find.textContaining(RegExp('^popay[aá]n', caseSensitive: false));
    final bar = walk.top + kToolbarHeight;
    for (final (name, above, below) in [
      ('lista', 'Destinos disponibles', bar + 6),
      ('mundo', 'Cajibío', bar - 56),
      ('popayan', 'Piamonte', bar - 56),
    ]) {
      await walk.bring(find.text(above), below: below);
      await walk.whenDrawn(seconds: 40, after: 1.5);
      await walk.shoot('ciudades-$name', times: 1);
    }
    if (!await walk.bring(popayan, below: 300)) return;
    await walk.tap(popayan);
    await walk.whenDrawn(after: 2);
    await walk.shoot('categorias-ciudad', times: 1);
    final churches = find.textContaining(RegExp('^iglesias', caseSensitive: false));
    if (!await walk.bring(churches, below: 300)) return;
    await walk.tap(churches);
    await walk.whenDrawn(seconds: 40, after: 2);
    await walk.shoot('categoria-lista', times: 1);
  }
}
