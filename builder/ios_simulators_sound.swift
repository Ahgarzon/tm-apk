// Records what the speakers of this Mac would play: the voice of the simulators.
//   ios_simulators_sound FOLDER     until it is interrupted
// It leaves sound.pcm (16 kHz, one channel, 16 bits) and sound.txt: when its
// first sample was heard, in seconds since 1970. In deaf.txt, from when to when
// this Mac did not hear a phone that was sounding.
import CoreMedia
import Foundation
import ScreenCaptureKit

final class Ear: NSObject, SCStreamOutput {
  /// The capture that is open now.
  static var stream: SCStream?

  private let folder: URL, file: FileHandle
  private var first: Double?, began = 0.0, deaf = ""
  /// What has arrived of the last capture.
  private var last: SCStream?, arrived = 0
  /// When something last sounded, in seconds since 1970.
  private(set) var sounded = 0.0

  init(_ folder: URL) throws {
    self.folder = folder
    let sound = folder.appendingPathComponent("sound.pcm")
    FileManager.default.createFile(atPath: sound.path, contents: nil)
    file = try FileHandle(forWritingTo: sound)
  }

  func stream(_ stream: SCStream, didOutputSampleBuffer sample: CMSampleBuffer, of type: SCStreamOutputType) {
    guard type == .audio, sample.isValid else { return }
    let at = sample.presentationTimeStamp.seconds
    if first == nil {
      first = at
      let clock = CMClockGetTime(CMClockGetHostTimeClock()).seconds
      began = Date().timeIntervalSince1970 - clock + at
      try? "\(began)\n".write(to: folder.appendingPathComponent("sound.txt"), atomically: true, encoding: .utf8)
    }
    if stream !== last { (last, arrived) = (stream, 0) }
    try? sample.withAudioBufferList { list, _ in
      guard let data = list.first?.mData, let bytes = list.first?.mDataByteSize else { return }
      let heard = UnsafeBufferPointer(start: data.assumingMemoryBound(to: Float.self), count: Int(bytes) / 4)
      // The first sounds of a Mac that has just started may not be numbers.
      let samples = heard.map { $0.isFinite ? Int16(max(-1, min(1, $0)) * 32767) : 0 }
      if samples.contains(where: { abs(Int($0)) > 300 }) {
        let now = began + at - first!, before = max(began, sounded)
        // It sounds from the first moment of this capture: the one before had gone deaf.
        if arrived < 3200, now - before > 3 {
          deaf += "\(before) \(now)\n"
          try deaf.write(to: folder.appendingPathComponent("deaf.txt"), atomically: true, encoding: .utf8)
        }
        sounded = now
      }
      arrived += samples.count
      // At its own place: a gap in what arrives is a silence, not a shorter recording.
      try file.seek(toOffset: UInt64(max(0, ((at - first!) * 16000).rounded())) * 2)
      try samples.withUnsafeBytes { try file.write(contentsOf: $0) }
    }
  }
}

signal(SIGINT, SIG_IGN)
let interrupted = DispatchSource.makeSignalSource(signal: SIGINT, queue: .global())
interrupted.setEventHandler {
  // Who leaves without closing the capture may leave the next one deaf.
  DispatchQueue.global().asyncAfter(deadline: .now() + 5) { exit(0) }
  guard let stream = Ear.stream else { exit(0) }
  stream.stopCapture { _ in exit(0) }
}
interrupted.resume()

let ear = try Ear(URL(fileURLWithPath: CommandLine.arguments[1]))
let options = SCStreamConfiguration()
options.capturesAudio = true
options.sampleRate = 16000
options.channelCount = 1
options.width = 16  // the picture is not used
options.height = 16
options.minimumFrameInterval = CMTime(value: 5, timescale: 1)
let screen = try await SCShareableContent.current.displays[0], queue = DispatchQueue(label: "ear")
// A capture may go deaf while the phone goes on sounding: after three seconds
// of silence there is a new one.
while true {
  let stream = SCStream(filter: SCContentFilter(display: screen, excludingWindows: []), configuration: options, delegate: nil)
  try stream.addStreamOutput(ear, type: .audio, sampleHandlerQueue: queue)
  Ear.stream = stream
  await withCheckedContinuation { (done: CheckedContinuation<Void, Never>) in
    stream.startCapture { error in
      print(Date().timeIntervalSince1970, error.map { "\($0)" } ?? "listening")
      fflush(stdout)
      done.resume()
    }
  }
  let since = Date().timeIntervalSince1970
  repeat { try await Task.sleep(nanoseconds: 500_000_000) }
  while Date().timeIntervalSince1970 - max(since, ear.sounded) < 3
  await withCheckedContinuation { (done: CheckedContinuation<Void, Never>) in
    stream.stopCapture { _ in done.resume() }
  }
}
