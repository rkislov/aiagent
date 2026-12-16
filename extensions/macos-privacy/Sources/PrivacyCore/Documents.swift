import AppKit
import Foundation
import PDFKit
import Vision

public enum LocalDocument {
    public static func read(_ url: URL) throws -> String {
        let values = try url.resourceValues(forKeys: [.fileSizeKey, .isRegularFileKey])
        guard values.isRegularFile == true, let size = values.fileSize, size <= 30_000_000 else {
            throw PrivacyError("Выберите файл размером до 30 МБ.")
        }
        switch url.pathExtension.lowercased() {
        case "txt", "md", "csv":
            return try String(contentsOf: url, encoding: .utf8)
        case "pdf":
            guard let pdf = PDFDocument(url: url), !pdf.isLocked, pdf.pageCount <= 40 else {
                throw PrivacyError("Откройте PDF без пароля и разделите документ, если в нём больше 40 страниц.")
            }
            var pages = [String]()
            for index in 0..<pdf.pageCount {
                try Task.checkCancellation()
                guard let page = pdf.page(at: index) else { throw PrivacyError("Страница PDF недоступна.") }
                let layer = page.string?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
                if layer.count >= 40 { pages.append(layer); continue }
                let bitmap = page.thumbnail(of: NSSize(width: 1700, height: 2200), for: .cropBox)
                guard let image = bitmap.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
                    throw PrivacyError("Страницу PDF не удалось распознать.")
                }
                let request = VNRecognizeTextRequest()
                request.recognitionLevel = .accurate
                let languages = try request.supportedRecognitionLanguages()
                request.recognitionLanguages = ["ru-RU", "en-US"].filter(languages.contains)
                try VNImageRequestHandler(cgImage: image).perform([request])
                let ocr = (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: "\n")
                pages.append(ocr.isEmpty ? layer : ocr)
            }
            let result = pages.joined(separator: "\n\n")
            guard !result.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { throw PrivacyError("В PDF не удалось прочитать текст.") }
            return result
        case "docx":
            let listing = try run("/usr/bin/unzip", ["-Z1", url.path], limit: 500_000)
            let allowed = #"^word/(document|header\d+|footer\d+|footnotes|endnotes|comments)\.xml$"#
            let parts = String(decoding: listing, as: UTF8.self).split(separator: "\n").map(String.init)
                .filter { $0.range(of: allowed, options: .regularExpression) != nil }
            guard parts.contains("word/document.xml"), parts.count <= 30 else { throw PrivacyError("Не удалось прочитать структуру DOCX.") }
            let ordered = ["word/document.xml"] + parts.filter { $0 != "word/document.xml" }
            return try ordered.map { part in
                try Task.checkCancellation()
                let data = try run("/usr/bin/unzip", ["-p", url.path, part], limit: 4_000_000)
                let reader = WordText()
                let parser = XMLParser(data: data)
                parser.shouldResolveExternalEntities = false
                parser.delegate = reader
                guard parser.parse() else { throw PrivacyError("Текст DOCX повреждён или недоступен.") }
                return reader.text
            }.joined(separator: "\n\n")
        default:
            throw PrivacyError("Поддерживаются DOCX, PDF и текстовые файлы UTF-8.")
        }
    }

    public static func saveWord(_ text: String, to target: URL) throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
        defer { try? FileManager.default.removeItem(at: directory) }
        let files = wordParts(text)
        for folder in ["_rels", "word", "word/_rels"] {
            try FileManager.default.createDirectory(at: directory.appendingPathComponent(folder), withIntermediateDirectories: false)
        }
        for (path, body) in files {
            try ("<?xml version=\"1.0\" encoding=\"UTF-8\"?>" + body).write(to: directory.appendingPathComponent(path), atomically: true, encoding: .utf8)
        }
        let archive = directory.appendingPathComponent("result.docx")
        _ = try run("/usr/bin/zip", ["-q", "-X", archive.path] + files.keys.sorted(), limit: 64_000, directory: directory)
        try Data(contentsOf: archive).write(to: target, options: .atomic)
    }

    // The browser and desktop exporters work offline. These are native Word
    // pagination rules, so they also apply when the user changes paper size.
    static func wordParts(_ text: String) -> [String: String] {
        var links = [String: String]()
        var fenced = false
        let lines = text.replacingOccurrences(of: "\r\n", with: "\n")
            .replacingOccurrences(of: #"\n+$"#, with: "", options: .regularExpression)
        let paragraphs = lines.components(separatedBy: "\n").map { line in
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            let marker = trimmed.hasPrefix("```")
            let code = fenced || marker
            if marker { fenced.toggle() }
            let heading = code ? nil : line.wholeMatch(of: #/(?:(#{1,6})\s+(.+)|\*\*(.+)\*\*)/#)
            let value = (heading?.2 ?? heading?.3).map(String.init) ?? line
            let keep = !code && (heading != nil || trimmed.isEmpty || (line.count < 120 && trimmed.hasSuffix(":")))
            let left = heading != nil || code || trimmed.range(of: #"^(?:[-*•]|\d+[.)])\s"#, options: .regularExpression) != nil
            var props = keep ? "<w:keepNext/>" : ""
            if line.count < 220 { props += "<w:keepLines/>" }
            props += "<w:widowControl/>"
            props += trimmed.isEmpty ? #"<w:spacing w:line="80" w:lineRule="exact"/>"# : #"<w:spacing w:after="60"/>"#
            props += left ? #"<w:jc w:val="left"/>"# : #"<w:ind w:firstLine="710"/><w:jc w:val="both"/>"#
            if let heading { props += #"<w:outlineLvl w:val="\#((heading.1?.count ?? 1) - 1)"/>"# }
            let body = code ? wordRun(value) : inline(value, heading: heading != nil, links: &links)
            return "<w:p><w:pPr>" + props + "</w:pPr>" + body + "</w:p>"
        }.joined()
        let office = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        var files = [
            "[Content_Types].xml": #"<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>"#,
            "_rels/.rels": #"<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>"#,
            "word/document.xml": #"<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="\#(office)"><w:body>"# + paragraphs +
                #"<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1134" w:right="1134" w:bottom="1134" w:left="1417"/></w:sectPr></w:body></w:document>"#,
        ]
        if !links.isEmpty {
            let entries = links.map { target, id in
                #"<Relationship Id="\#(id)" Type="\#(office)/hyperlink" Target="\#(xml(target))" TargetMode="External"/>"#
            }.joined()
            files["word/_rels/document.xml.rels"] = #"<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">"# + entries + "</Relationships>"
        }
        return files
    }

    private static let linkPattern = try! NSRegularExpression(
        pattern: #"`[^`]*`|\[([^\]]{1,256})\]\(((?:https?://|www\.)(?:[^\s()<>"«»]|\([^\s()<>"«»]*\))+)\)|(?<![\p{L}\p{N}._/@])(?:https?://|www\.)(?:[^\s()<>"«»]|\([^\s()<>"«»]*\))+"#,
        options: .caseInsensitive)
    private static let sources = [
        "consultant.ru": "КонсультантПлюс", "garant.ru": "ГАРАНТ", "base.garant.ru": "ГАРАНТ",
        "government.ru": "Правительство России", "static.government.ru": "Правительство России",
        "pravo.gov.ru": "Правовая информация", "publication.pravo.gov.ru": "Правовая информация",
        "kad.arbitr.ru": "Картотека арбитражных дел", "vsrf.ru": "Верховный Суд РФ",
    ]

    private static func wordRun(_ value: String, _ properties: String = "") -> String {
        guard !value.isEmpty else { return "" }
        let content = value.components(separatedBy: "\t").map {
            #"<w:t xml:space="preserve">"# + xml($0) + "</w:t>"
        }.joined(separator: "<w:tab/>")
        return "<w:r>" + properties + content + "</w:r>"
    }

    private static func inline(_ text: String, heading: Bool, links: inout [String: String]) -> String {
        let normal = heading ? #"<w:rPr><w:b/><w:sz w:val="26"/></w:rPr>"# : ""
        let line = text as NSString
        var output = "", offset = 0
        for match in linkPattern.matches(in: text, range: NSRange(location: 0, length: line.length)) {
            let full = line.substring(with: match.range)
            if full.hasPrefix("`") { continue }
            let named = match.range(at: 1).location != NSNotFound
            let raw = named ? line.substring(with: match.range(at: 2)) :
                full.replacingOccurrences(of: #"[.,:;!?\]]+$"#, with: "", options: .regularExpression)
            let target = raw.lowercased().hasPrefix("www.") ? "https://" + raw : raw
            guard !target.contains("\\"), target.rangeOfCharacter(from: .controlCharacters) == nil,
                  let url = URLComponents(string: target), url.user == nil, url.password == nil,
                  var host = url.host?.lowercased(), !host.isEmpty else { continue }
            if host.hasPrefix("www.") { host.removeFirst(4) }
            let label = named ? line.substring(with: match.range(at: 1)) : raw
            var title = label
            if label == raw && (raw.count > 40 || url.query != nil) {
                title = sources[host] ?? (host == "sudrf.ru" || host.hasSuffix(".sudrf.ru") ? "ГАС «Правосудие»" : host)
                if url.path.lowercased().hasSuffix(".pdf") { title += " (PDF)" }
            }
            let id = links[target] ?? "rId\(links.count + 1)"
            links[target] = id
            output += wordRun(line.substring(with: NSRange(location: offset, length: match.range.location - offset)), normal)
            output += #"<w:hyperlink r:id="\#(id)" w:tooltip="\#(xml(target))">"#
            output += wordRun(title, #"<w:rPr><w:color w:val="214F76"/><w:u w:val="single"/></w:rPr>"#) + "</w:hyperlink>"
            offset = match.range.location + (named ? match.range.length : raw.utf16.count)
        }
        return output + wordRun(line.substring(from: offset), normal)
    }

    private static func xml(_ value: String) -> String {
        let clean = String(value.unicodeScalars.filter { ($0.value >= 32 && $0.value != 0xfffe && $0.value != 0xffff) || $0 == "\t" })
        return clean.replacingOccurrences(of: "&", with: "&amp;").replacingOccurrences(of: "<", with: "&lt;").replacingOccurrences(of: ">", with: "&gt;").replacingOccurrences(of: "\"", with: "&quot;")
    }

    private static func run(_ executable: String, _ arguments: [String], limit: Int, directory: URL? = nil) throws -> Data {
        let process = Process()
        let output = Pipe()
        process.executableURL = URL(fileURLWithPath: executable)
        process.arguments = arguments
        process.currentDirectoryURL = directory
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        try process.run()
        var data = Data()
        while let chunk = try output.fileHandleForReading.read(upToCount: 65_536), !chunk.isEmpty {
            data.append(chunk)
            if data.count > limit {
                process.terminate()
                process.waitUntilExit()
                throw PrivacyError("Фрагмент документа слишком большой.")
            }
        }
        process.waitUntilExit()
        guard process.terminationStatus == 0 else { throw PrivacyError("Не удалось обработать офисный файл.") }
        return data
    }
}

private final class WordText: NSObject, XMLParserDelegate {
    var text = ""
    private var reading = false

    func parser(_ parser: XMLParser, didStartElement name: String, namespaceURI: String?, qualifiedName: String?, attributes: [String: String]) {
        let tag = name.split(separator: ":").last
        if tag == "t" || tag == "delText" { reading = true }
        if tag == "tab" { text += "\t" }
        if tag == "br" { text += "\n" }
    }
    func parser(_ parser: XMLParser, foundCharacters string: String) { if reading { text += string } }
    func parser(_ parser: XMLParser, didEndElement name: String, namespaceURI: String?, qualifiedName: String?) {
        let tag = name.split(separator: ":").last
        if tag == "t" || tag == "delText" { reading = false }
        if tag == "p" { text += "\n" }
    }
}
