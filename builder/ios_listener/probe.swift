// The listener of the app, ios/Runner/TourmapsLocalVoice.swift as it is, while
// the guide of a place sounds. This does what the map does, writes each thing
// as a line of JSON, and the Mac records what is heard.
import AVFoundation
import Flutter
import UIKit

final class Messenger: FlutterBinaryMessenger {}

@MainActor final class Map {
    private let listener = TourmapsLocalVoice(messenger: Messenger())
    /// As audioplayers plays the guide of a place.
    private let guide = AVPlayer(url: Bundle.main.url(forResource: "guide", withExtension: "wav")!)
    private var ready = 0

    private func ask(_ method: String, _ arguments: [String: Any]? = nil) {
        FlutterMethodChannel.handler!(FlutterMethodCall(method, arguments)) { _ in }
    }

    private func rest(_ seconds: Double) async { try? await Task.sleep(nanoseconds: UInt64(seconds * 1e9)) }

    /// He waits for his name again: by himself after a turn, or because the map asks for it.
    private func waits(asking: Bool = true) async {
        let before = ready
        if asking { ask("start", ["boro": true]) }
        for _ in 0..<600 where ready == before { await rest(0.1) }
    }

    /// Something happens while the guide sounds.
    private func during(_ event: String, _ happens: () async -> Void) async {
        await guide.seek(to: .zero)
        guide.playImmediately(atRate: 1)
        await rest(3)
        say("during", ["event": event, "guide": guide.currentTime().seconds])
        await happens()
        await rest(3)
        say("after", ["event": event, "guide": guide.currentTime().seconds])
    }

    func run() async {
        _ = FlutterEventChannel.handler!.onListen(withArguments: nil) { [weak self] event in
            let event = event as! [String: Any]
            if event["type"] as? String == "ready" { self?.ready += 1 }
            say("listener", event)
        }
        let alone = Bundle.main.bundleIdentifier!.hasSuffix("none")
        if !alone {
            ask("configure", ["locale": "es-CO", "wakeOnly": true])
            await waits()
        }
        await rest(36)
        await guide.seek(to: .zero)
        guide.playImmediately(atRate: 1)
        await rest(1)
        for event in alone ? ["open"] : ["open", "closed", "again"] {
            if event == "closed" { ask("stop") }
            if event == "again" { await waits() }
            await rest(1)
            let route = AVAudioSession.sharedInstance().currentRoute
            say("during", ["event": event, "guide": guide.currentTime().seconds, "volume": AVAudioSession.sharedInstance().outputVolume,
                           "out": route.outputs.map { $0.portType.rawValue }, "in": route.inputs.map { $0.portType.rawValue }])
            await rest(event == "open" ? 10 : 3)
            say("after", ["event": event, "guide": guide.currentTime().seconds])
        }
        guide.pause()
        ask("stop")
        say("leave")
    }
}

@main final class Probe: UIResponder, UIApplicationDelegate {
    var window: UIWindow?
    private var map: Map?

    func application(_ application: UIApplication, didFinishLaunchingWithOptions options: [UIApplication.LaunchOptionsKey: Any]?) -> Bool {
        window = UIWindow(frame: UIScreen.main.bounds)
        window?.rootViewController = UIViewController()
        window?.makeKeyAndVisible()
        Ear.open()
        return true
    }

    /// Before this the listener does not start, and the map does not ask for it.
    func applicationDidBecomeActive(_ application: UIApplication) {
        guard map == nil else { return }
        let map = Map()
        self.map = map
        Task { @MainActor in await map.run() }
    }
}
