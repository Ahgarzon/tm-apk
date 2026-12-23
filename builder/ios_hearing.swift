// How Apple writes the name of Boro when somebody says it, with the recognizer
// that works inside the device, as the one that waits for his name on an
// iPhone. A simulator has none, but a Mac with macOS 26 installs it.
//
//   ios_hearing es-MX FILE.wav…    one line for each file: {"file": …, "text": …}
import AVFoundation
import Speech

@main struct Hearing {
    static func main() async throws {
        let files = CommandLine.arguments.dropFirst(2)
        guard let locale = await DictationTranscriber.supportedLocale(
            equivalentTo: Locale(identifier: CommandLine.arguments[1])) else { exit(3) }
        let first = DictationTranscriber(locale: locale, preset: .phrase)
        if let missing = try await AssetInventory.assetInstallationRequest(supporting: [first]) {
            try await missing.downloadAndInstall()
        }
        for file in files {
            let ear = DictationTranscriber(locale: locale, preset: .phrase)
            let analyzer = SpeechAnalyzer(modules: [ear])
            let hints = AnalysisContext()  // the ones of ios/Runner/TourmapsLocalVoice.swift
            hints.contextualStrings[.general] = ["Oye Boro", "Boro", "Jarvis", "TourMaps"]
            try await analyzer.setContext(hints)
            try await analyzer.start(inputAudioFile: AVAudioFile(forReading: URL(fileURLWithPath: file)), finishAfterFile: true)
            var text = ""
            for try await result in ear.results {
                text += String(result.text.characters)
            }
            let line = try JSONSerialization.data(withJSONObject: ["file": (file as NSString).lastPathComponent, "text": text])
            print(String(decoding: line, as: UTF8.self))
        }
    }
}
