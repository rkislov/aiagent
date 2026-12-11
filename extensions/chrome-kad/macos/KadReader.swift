import AppKit
import ApplicationServices
import Foundation

private let caller = "chrome-extension://hdbmglkhlgkkilmnebmpiclhbjdinbkp/"
private let maxText = 300_000
private let actPath = try! NSRegularExpression(
    pattern: #"^/(?:Document/Pdf|Kad/PdfDocument)/([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})/([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})/[^/\\\s]+\.pdf$"#,
    options: .caseInsensitive
)

struct Request: Decodable {
    let action: String
    let url: String?
}

struct Response: Encodable {
    let status: String
    var text: String? = nil
    var pages: Int? = nil
}

func actIdentity(_ url: URL) -> String? {
    guard let parts = URLComponents(url: url, resolvingAgainstBaseURL: false),
          parts.scheme == "https", let host = parts.host, ["kad.arbitr.ru", "ras.arbitr.ru"].contains(host),
          parts.user == nil, parts.password == nil, parts.port == nil,
          let match = actPath.firstMatch(in: parts.path, range: NSRange(parts.path.startIndex..., in: parts.path)),
          let caseRange = Range(match.range(at: 1), in: parts.path), let actRange = Range(match.range(at: 2), in: parts.path) else {
        return nil
    }
    return "\(host)/\(parts.path[caseRange].lowercased())/\(parts.path[actRange].lowercased())"
}

private func attribute(_ element: AXUIElement, _ name: String) -> CFTypeRef? {
    var result: CFTypeRef?
    guard AXUIElementCopyAttributeValue(element, name as CFString, &result) == .success else { return nil }
    return result
}

private func element(_ value: CFTypeRef?) -> AXUIElement? {
    guard let value, CFGetTypeID(value) == AXUIElementGetTypeID() else { return nil }
    return (value as! AXUIElement)
}

private func children(_ node: AXUIElement) -> [AXUIElement] {
    attribute(node, kAXChildrenAttribute) as? [AXUIElement] ?? []
}

private func string(_ node: AXUIElement, _ name: String) -> String {
    attribute(node, name) as? String ?? ""
}

private func caption(_ node: AXUIElement) -> String {
    let title = string(node, kAXTitleAttribute)
    return title.isEmpty ? string(node, kAXDescriptionAttribute) : title
}

private func find(in root: AXUIElement, within deadline: Date, matching predicate: (AXUIElement) -> Bool,
                  descend: (AXUIElement) -> Bool = { _ in true }) -> AXUIElement? {
    var stack = [root]
    var visited = 0
    while let item = stack.popLast(), Date() < deadline, visited < 2_500 {
        visited += 1
        if predicate(item) { return item }
        if descend(item) { stack.append(contentsOf: children(item).reversed()) }
    }
    return nil
}

private func document(in window: AXUIElement, matching identity: String, deadline: Date) -> AXUIElement? {
    find(in: window, within: deadline, matching: { node in
        guard string(node, kAXRoleAttribute) == "AXWebArea",
              let address = attribute(node, kAXURLAttribute) as? URL else { return false }
        return actIdentity(address) == identity
    }, descend: { string($0, kAXRoleAttribute) != "AXWebArea" })
}

func pageNumber(_ caption: String) -> Int? {
    guard caption.range(of: #"^(?:Page|Страница)\s+\d+$"#, options: [.regularExpression, .caseInsensitive]) != nil else { return nil }
    return caption.split(whereSeparator: \.isWhitespace).last.flatMap { Int($0) }
}

func documentPageCount(_ caption: String) -> Int? {
    guard caption.lowercased().contains("pdf"), caption.range(of: #"page|страниц"#, options: [.regularExpression, .caseInsensitive]) != nil,
          let number = caption.range(of: #"\d+"#, options: .regularExpression) else { return nil }
    return Int(caption[number])
}

private func readPages(_ root: AXUIElement, _ count: Int, _ deadline: Date) -> Response {
    let pages = children(root).compactMap { node in pageNumber(caption(node)).map { ($0, node) } }
    guard (1...2000).contains(count) else { return Response(status: "limit") }
    guard pages.count == count, pages.enumerated().allSatisfy({ $0.offset + 1 == $0.element.0 }) else {
        return Response(status: "pending")
    }
    var fragments: [String] = []
    var length = 0
    var visited = 0
    for (_, page) in pages {
        var stack = [page]
        let start = length
        while let node = stack.popLast() {
            visited += 1
            guard Date() < deadline, visited <= 45_000 else { return Response(status: "limit") }
            if string(node, kAXRoleAttribute) == kAXStaticTextRole {
                let value = string(node, kAXValueAttribute)
                let text = (value.isEmpty ? caption(node) : value).trimmingCharacters(in: .whitespacesAndNewlines)
                if !text.isEmpty {
                    length += text.utf16.count + 1
                    guard length <= maxText else { return Response(status: "limit") }
                    fragments.append(text)
                }
            } else {
                stack.append(contentsOf: children(node).reversed())
            }
        }
        // A page missing its text layer must not produce a report marked as complete.
        if length == start { return Response(status: "pending") }
    }
    guard length >= 30 else { return Response(status: "pending") }
    return Response(status: "ready", text: fragments.joined(separator: "\n"), pages: count)
}

private func read(_ url: URL) -> Response {
    guard let identity = actIdentity(url) else { return Response(status: "invalid") }
    guard AXIsProcessTrusted() else { return Response(status: "permission") }
    guard let chrome = NSWorkspace.shared.frontmostApplication, chrome.bundleIdentifier == "com.google.Chrome" else {
        return Response(status: "tab_changed")
    }
    let app = AXUIElementCreateApplication(chrome.processIdentifier)
    AXUIElementSetMessagingTimeout(app, 1)
    guard let window = element(attribute(app, kAXFocusedWindowAttribute)) else { return Response(status: "pending") }
    let deadline = Date().addingTimeInterval(6)
    guard let webArea = document(in: window, matching: identity, deadline: deadline) else {
        return Response(status: "tab_changed")
    }
    guard let pdf = find(in: webArea, within: deadline, matching: { documentPageCount(caption($0)) != nil }),
          let count = documentPageCount(caption(pdf)) else { return Response(status: "pending") }
    let result = readPages(pdf, count, deadline)
    guard result.status == "ready", let current = element(attribute(app, kAXFocusedWindowAttribute)),
          CFEqual(window, current), document(in: current, matching: identity, deadline: deadline) != nil else {
        return result.status == "ready" ? Response(status: "tab_changed") : result
    }
    return result
}

private func response(for request: Request) -> Response {
    switch request.action {
    case "status":
        return Response(status: AXIsProcessTrusted() ? "available" : "permission")
    case "prompt":
        let key = kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String
        return Response(status: AXIsProcessTrustedWithOptions([key: true] as CFDictionary) ? "available" : "permission")
    case "read":
        guard let url = request.url.flatMap(URL.init(string:)) else { return Response(status: "invalid") }
        return read(url)
    default:
        return Response(status: "invalid")
    }
}

@main struct KadReader {
    static func main() throws {
        guard CommandLine.arguments.dropFirst().first == caller else { return }
        let input = FileHandle.standardInput
        guard let header = try input.read(upToCount: 4), header.count == 4 else { return }
        let length = header.enumerated().reduce(0) { $0 | Int($1.element) << (8 * $1.offset) }
        guard (1...4096).contains(length), let bytes = try input.read(upToCount: length), bytes.count == length else { return }
        let request = try JSONDecoder().decode(Request.self, from: bytes)
        let json = JSONEncoder()
        var data = try json.encode(response(for: request))
        if data.count >= 1_048_576 { data = try json.encode(Response(status: "limit")) }
        var replyLength = UInt32(data.count).littleEndian
        let output = FileHandle.standardOutput
        try output.write(contentsOf: withUnsafeBytes(of: &replyLength) { Data($0) })
        try output.write(contentsOf: data)
    }
}
