// The listener of the app, ios/Runner/TourmapsLocalVoice.swift as it is, while
// a guide sounds in the app and music in another one. A simulator has no
// recognizer inside the device, so this one hears nothing; the microphone, the
// sound session and both sounds are real, and the Mac records what is heard.
//
// The same program is two apps. The one of the music goes on in the background.
// The other one waits for the name of Boro and does what the map does, and
// writes each thing it does as a line of JSON.
import AVFoundation
import Flutter
import ObjectiveC
import Speech
import UIKit

func say(_ what: String, _ more: [String: Any] = [:]) {
    var line = more
    line["what"] = what
    line["at"] = Date().timeIntervalSince1970
    print(String(decoding: try! JSONSerialization.data(withJSONObject: line, options: .sortedKeys), as: UTF8.self))
    fflush(stdout)
}

func sound(_ name: String) -> URL { Bundle.main.url(forResource: name, withExtension: "wav")! }

/// Another app with music, which stops and goes on when the phone tells it to.
final class Music {
    private let player = try! AVAudioPlayer(contentsOf: sound("music"))

    init() {
        try! AVAudioSession.sharedInstance().setCategory(.playback)
        try! AVAudioSession.sharedInstance().setActive(true)
        player.numberOfLoops = -1
        say("music", ["plays": player.play()])
        NotificationCenter.default.addObserver(forName: AVAudioSession.interruptionNotification, object: nil, queue: .main) { [player] in
            let ended = $0.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt == AVAudioSession.InterruptionType.ended.rawValue
            say("music", ["told": ended ? "go on" : "stop", "plays": ended ? player.play() : player.isPlaying])
        }
    }
}

/// What the phone would do with the voice of a visitor.
enum Ear {
    typealias Heard = @convention(block) (SFSpeechRecognitionResult?, NSError?) -> Void
    static var heard: Heard?
    /// The notifications cover the app.
    static var covered = false

    final class Nothing: SFSpeechRecognitionTask {
        override func cancel() {}
        override func finish() {}
    }

    private static func change(_ type: AnyClass, _ name: String, of kind: Bool = false, _ block: Any) {
        let method = kind ? class_getClassMethod(type, NSSelectorFromString(name)) : class_getInstanceMethod(type, NSSelectorFromString(name))
        method_setImplementation(method!, imp_implementationWithBlock(block))
    }

    static func open() {
        let yes: @convention(block) (AnyObject) -> Bool = { _ in true }
        change(SFSpeechRecognizer.self, "supportsOnDeviceRecognition", yes)
        change(SFSpeechRecognizer.self, "isAvailable", yes)
        let allowed: @convention(block) (AnyObject, @convention(block) (Int) -> Void) -> Void = { _, answer in
            answer(SFSpeechRecognizerAuthorizationStatus.authorized.rawValue)
        }
        change(SFSpeechRecognizer.self, "requestAuthorization:", of: true, allowed)
        let hear: @convention(block) (AnyObject, AnyObject, @escaping Heard) -> SFSpeechRecognitionTask = { _, _, heard in
            Self.heard = heard
            return Nothing()
        }
        change(SFSpeechRecognizer.self, "recognitionTaskWithRequest:resultHandler:", hear)

        let state = class_getInstanceMethod(UIApplication.self, NSSelectorFromString("applicationState"))!
        typealias State = @convention(c) (AnyObject, Selector) -> Int
        let real = unsafeBitCast(method_getImplementation(state), to: State.self)
        let now: @convention(block) (AnyObject) -> Int = { app in
            covered ? UIApplication.State.inactive.rawValue : real(app, NSSelectorFromString("applicationState"))
        }
        change(UIApplication.self, "applicationState", now)

        // Who opens and closes the sound of the app, and what the phone answers.
        let active = NSSelectorFromString("setActive:withOptions:error:")
        typealias SetActive = @convention(c) (AnyObject, Selector, Bool, UInt, UnsafeMutableRawPointer?) -> Bool
        let before = unsafeBitCast(method_getImplementation(class_getInstanceMethod(AVAudioSession.self, active)!), to: SetActive.self)
        let spy: @convention(block) (AnyObject, Bool, UInt, UnsafeMutableRawPointer?) -> Bool = { session, open, options, error in
            let started = Date(), done = before(session, active, open, options, error)
            say("session", ["open": open, "done": done, "ms": Int(Date().timeIntervalSince(started) * 1000)])
            return done
        }
        change(AVAudioSession.self, "setActive:withOptions:error:", spy)
    }
}

final class Messenger: FlutterBinaryMessenger {}

@MainActor final class Map {
    private let listener = TourmapsLocalVoice(messenger: Messenger())
    /// As audioplayers plays the guide of a place.
    private let guide = AVPlayer(url: sound("guide"))
    private var ready = 0

    private func ask(_ method: String, _ arguments: [String: Any]? = nil) {
        FlutterMethodChannel.handler!(FlutterMethodCall(method, arguments)) { _ in }
    }

    private func rest(_ seconds: Double) async { try? await Task.sleep(nanoseconds: UInt64(seconds * 1e9)) }

    /// He waits for his name again, as after a turn or a retry of the map.
    private func waits(_ start: Bool = true) async {
        let before = ready
        if start { ask("start", ["boro": true]) }
        for _ in 0..<600 where ready == before { await rest(0.1) }
        if ready == before { say("deaf") }
    }

    /// Does it while the guide sounds. Whether the guide went on.
    private func during(_ what: String, _ event: () async -> Void) async {
        guide.playImmediately(atRate: 1)
        await rest(3)
        say("during", ["event": what, "from": guide.currentTime().seconds, "rate": guide.rate])
        await event()
        await rest(1)
        let from = guide.currentTime().seconds
        await rest(3)
        say("after", ["event": what, "from": from, "to": guide.currentTime().seconds, "rate": guide.rate])
    }

    func run() async {
        _ = FlutterEventChannel.handler!.onListen(withArguments: nil) { [weak self] event in
            let event = event as! [String: Any]
            if event["type"] as? String == "ready" { self?.ready += 1 }
            say("listener", event.filter { $0.key != "text" })
        }
        guide.actionAtItemEnd = .pause
        ask("configure", ["locale": "es-CO", "wakeOnly": true])
        await waits()
        // Only the music of the other app: two of his turns.
        await waits(false)
        await waits(false)
        await rest(38)
        await during("turn") { await waits(false) }
        await during("error") {
            Ear.heard?(nil, NSError(domain: "kAFAssistantErrorDomain", code: 1110))
            await rest(1)
            await waits()
        }
        await during("covered") {
            NotificationCenter.default.post(name: UIApplication.willResignActiveNotification, object: UIApplication.shared)
            Ear.covered = true
            ask("stop")
            await rest(3)
            Ear.covered = false
            await waits()
        }
        // A place opens: its page takes the microphone away before it plays.
        await during("place") { ask("stop") }
        guide.pause()
        await waits()
        say("leave")
    }
}

@main final class Probe: UIResponder, UIApplicationDelegate {
    var window: UIWindow?
    private var music: Music?, map: Map?

    func application(_ application: UIApplication, didFinishLaunchingWithOptions options: [UIApplication.LaunchOptionsKey: Any]?) -> Bool {
        window = UIWindow(frame: UIScreen.main.bounds)
        window?.rootViewController = UIViewController()
        window?.makeKeyAndVisible()
        if Bundle.main.bundleIdentifier!.hasSuffix("music") { music = Music(); return true }
        Ear.open()
        let map = Map()
        self.map = map
        Task { @MainActor in
            try? await Task.sleep(nanoseconds: 1_000_000_000)
            await map.run()
        }
        return true
    }

    func applicationDidEnterBackground(_ application: UIApplication) { say("background") }
    func applicationDidBecomeActive(_ application: UIApplication) { say("active") }
}
