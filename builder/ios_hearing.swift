// How Apple writes the name of Boro when somebody says it, with the recognizer
// that works inside the device, as the one that waits for his name on an
// iPhone. A simulator has none, but a Mac with macOS 26 installs it.
//
//   ios_hearing es-MX FILE.wav…    one line for each file: what it writes, its
//   other readings, and what it writes when nobody told it that name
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
            // The hints of ios/Runner/TourmapsLocalVoice.swift.
            let told = try await hear(file, locale, hints: ["Oye Boro", "Boro", "Jarvis", "TourMaps"])
            let line = try JSONSerialization.data(withJSONObject: [
                "file": (file as NSString).lastPathComponent, "text": told.text, "others": told.others,
                "without": try await hear(file, locale, hints: []).text,
            ])
            print(String(decoding: line, as: UTF8.self))
        }
    }

    static func hear(_ file: String, _ locale: Locale, hints: [String]) async throws -> (text: String, others: [String]) {
        var phrase = DictationTranscriber.Preset.phrase
        phrase.reportingOptions.insert(.alternativeTranscriptions)
        let ear = DictationTranscriber(locale: locale, preset: phrase)
        let analyzer = SpeechAnalyzer(modules: [ear])
        let context = AnalysisContext()
        context.contextualStrings[.general] = hints
        try await analyzer.setContext(context)
        try await analyzer.start(inputAudioFile: AVAudioFile(forReading: URL(fileURLWithPath: file)), finishAfterFile: true)
        var text = "", others: [String] = []
        for try await result in ear.results {
            // The name is in the first piece; the rest of the call follows any reading of it.
            let rest = String(result.text.characters)
            others = text.isEmpty ? result.alternatives.map { String($0.characters) } : others.map { $0 + rest }
            text += rest
        }
        return (text, others)
    }
}
