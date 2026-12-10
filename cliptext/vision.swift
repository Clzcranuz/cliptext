import Foundation
import Vision

struct Label: Codable {
    let name: String
    let confidence: Float
}
struct Result: Codable {
    let text: String
    let labels: [Label]
}

do {
    guard CommandLine.arguments.count == 2 else { exit(2) }
    let url = URL(fileURLWithPath: CommandLine.arguments[1])
    let textRequest = VNRecognizeTextRequest()
    textRequest.recognitionLevel = .accurate
    textRequest.recognitionLanguages = ["zh-Hant", "zh-Hans", "en-US"]
    textRequest.usesLanguageCorrection = true
    let classify = VNClassifyImageRequest()
    try VNImageRequestHandler(url: url, options: [:]).perform([textRequest, classify])
    let text = (textRequest.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: "\n")
    let labels = (classify.results ?? []).filter { $0.confidence >= 0.15 }.prefix(5).map { Label(name: $0.identifier, confidence: $0.confidence) }
    let data = try JSONEncoder().encode(Result(text: text, labels: labels))
    print(String(data: data, encoding: .utf8)!)
} catch {
    fputs("Vision could not read this frame: \(error.localizedDescription)\n", stderr)
    exit(1)
}
