// The listener of the app, ios/Runner/TourmapsLocalVoice.swift as it is, while
// the guide of a place sounds. A simulator has no recognizer inside the device,
// so this one understands nothing; the microphone, the sound session and the
// sound are real, and the Mac records what is heard.
//
// It does what the map does and writes each thing as a line of JSON.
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

/// What an iPhone would do with the voice of a visitor.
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

        let state = NSSelectorFromString("applicationState")
        typealias State = @convention(c) (AnyObject, Selector) -> Int
        let real = unsafeBitCast(class_getMethodImplementation(UIApplication.self, state)!, to: State.self)
        let now: @convention(block) (AnyObject) -> Int = { covered ? UIApplication.State.inactive.rawValue : real($0, state) }
        change(UIApplication.self, "applicationState", now)

        // Who opens and closes the sound of the app, and how it is shared.
        let active = NSSelectorFromString("setActive:withOptions:error:")
        typealias SetActive = @convention(c) (AnyObject, Selector, Bool, UInt, UnsafeMutableRawPointer?) -> Bool
        let before = unsafeBitCast(class_getMethodImplementation(AVAudioSession.self, active)!, to: SetActive.self)
        let spy: @convention(block) (AnyObject, Bool, UInt, UnsafeMutableRawPointer?) -> Bool = { session, open, options, error in
            let started = Date(), done = before(session, active, open, options, error)
            say("session", ["open": open, "done": done, "ms": Int(Date().timeIntervalSince(started) * 1000),
                            "options": AVAudioSession.sharedInstance().categoryOptions.rawValue])
            return done
        }
        change(AVAudioSession.self, "setActive:withOptions:error:", spy)
    }
}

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
        ask("configure", ["locale": "es-CO", "wakeOnly": true])
        await waits()
        await rest(36)
        await during("turn") { await waits(asking: false) }
        await during("error") {
            Ear.heard?(nil, NSError(domain: "kAFAssistantErrorDomain", code: 1110))
            await rest(1)
            await waits()
        }
        await during("covered") {
            NotificationCenter.default.post(name: UIApplication.willResignActiveNotification, object: UIApplication.shared)
            Ear.covered = true
            ask("stop")
            await rest(2)
            Ear.covered = false
            await waits()
        }
        // The page of a place takes the microphone away before it plays.
        await during("place") { ask("stop") }
        guide.pause()
        await waits()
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
        let map = Map()
        self.map = map
        Task { @MainActor in
            try? await Task.sleep(nanoseconds: 1_000_000_000)
            await map.run()
        }
        return true
    }
}
