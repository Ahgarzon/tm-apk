// The few words of Flutter that ios/Runner/TourmapsLocalVoice.swift uses, so
// that the listener of the app works here without the rest of it.
import Foundation

public typealias FlutterResult = (Any?) -> Void
public typealias FlutterEventSink = (Any?) -> Void
public let FlutterMethodNotImplemented = NSObject()
public protocol FlutterBinaryMessenger: AnyObject {}
public final class FlutterError: NSObject {}

public final class FlutterMethodCall: NSObject {
    public let method: String, arguments: Any?
    public init(_ method: String, _ arguments: Any? = nil) {
        self.method = method
        self.arguments = arguments
    }
}

@objc public protocol FlutterStreamHandler {
    func onListen(withArguments arguments: Any?, eventSink events: @escaping FlutterEventSink) -> FlutterError?
    func onCancel(withArguments arguments: Any?) -> FlutterError?
}

public final class FlutterMethodChannel {
    public static var handler: ((FlutterMethodCall, @escaping FlutterResult) -> Void)?
    public init(name: String, binaryMessenger: FlutterBinaryMessenger) {}
    public func setMethodCallHandler(_ handler: ((FlutterMethodCall, @escaping FlutterResult) -> Void)?) { Self.handler = handler }
}

public final class FlutterEventChannel {
    public static var handler: FlutterStreamHandler?
    public init(name: String, binaryMessenger: FlutterBinaryMessenger) {}
    public func setStreamHandler(_ handler: FlutterStreamHandler?) { Self.handler = handler }
}
