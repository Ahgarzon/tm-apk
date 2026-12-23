// A simulator has no recognizer inside the device, and there the part of the app
// that waits for the name of Boro gives up. With this one it goes on as on an
// iPhone: it understands nothing, but the microphone, the sound session and the
// sound are real. It writes down who opens and closes that session.
import AVFoundation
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

/// ear.c calls it when the whole app opens.
@_cdecl("open_ear") public func openEar() { Ear.open() }
