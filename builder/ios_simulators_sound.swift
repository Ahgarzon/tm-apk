// Records what the speakers of this Mac would play: the voice of the simulators.
//   ios_simulators_sound FOLDER     until it is interrupted
// It leaves sound.pcm (16 kHz, one channel, 16 bits) and sound.txt: when its
// first sample was heard, in seconds since 1970.
import CoreMedia
import Foundation
import ScreenCaptureKit

final class Ear: NSObject, SCStreamOutput {
  private let folder: URL, file: FileHandle
  private var first: Double?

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
      let when = Date().timeIntervalSince1970 - clock + at
      try? "\(when)\n".write(to: folder.appendingPathComponent("sound.txt"), atomically: true, encoding: .utf8)
    }
    try? sample.withAudioBufferList { list, _ in
      guard let data = list.first?.mData, let bytes = list.first?.mDataByteSize else { return }
      let heard = UnsafeBufferPointer(start: data.assumingMemoryBound(to: Float.self), count: Int(bytes) / 4)
      // The first sounds of a Mac that has just started may not be numbers.
      let samples = heard.map { $0.isFinite ? Int16(max(-1, min(1, $0)) * 32767) : 0 }
      // At its own place: a gap in what arrives is a silence, not a shorter recording.
      try file.seek(toOffset: UInt64(max(0, ((at - first!) * 16000).rounded())) * 2)
      try samples.withUnsafeBytes { try file.write(contentsOf: $0) }
    }
  }
}

signal(SIGINT, SIG_IGN)
let interrupted = DispatchSource.makeSignalSource(signal: SIGINT, queue: .global())
interrupted.setEventHandler { exit(0) }
interrupted.resume()

let ear = try Ear(URL(fileURLWithPath: CommandLine.arguments[1]))
let options = SCStreamConfiguration()
options.capturesAudio = true
options.sampleRate = 16000
options.channelCount = 1
options.width = 16  // the picture is not used
options.height = 16
options.minimumFrameInterval = CMTime(value: 5, timescale: 1)
let screen = try await SCShareableContent.current.displays[0]
let stream = SCStream(filter: SCContentFilter(display: screen, excludingWindows: []), configuration: options, delegate: nil)
try stream.addStreamOutput(ear, type: .audio, sampleHandlerQueue: DispatchQueue(label: "ear"))
try await stream.startCapture()
print("listening")
fflush(stdout)
while true { try await Task.sleep(nanoseconds: 1_000_000_000) }
