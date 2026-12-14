import Foundation

public struct PrivacyError: LocalizedError {
    public let errorDescription: String?
    public init(_ message: String) { errorDescription = message }
}

public enum EntityKind: String, Codable, Hashable {
    case person = "PERSON", organization = "ORG", address = "ADDRESS", email = "EMAIL", phone = "PHONE", bank = "BANK", registration = "REG", internalReference = "INTERNAL", other = "PRIVATE"

    public var label: String {
        switch self {
        case .person: "ФИО"
        case .organization: "Организации"
        case .address: "Адреса"
        case .email: "Почта"
        case .phone: "Телефоны"
        case .bank: "Банковские реквизиты"
        case .registration: "Регистрационные данные"
        case .internalReference: "Внутренние документы"
        case .other: "Скрыто вручную"
        }
    }
}

public struct Entity: Codable, Equatable {
    public let kind: EntityKind
    public let value: String
    public init(kind: EntityKind, value: String) { self.kind = kind; self.value = value }

    func grounded(in text: String) -> [Entity] {
        let literal = value.trimmingCharacters(in: .whitespacesAndNewlines)
        guard (2...350).contains(literal.count) else { return [] }
        if text.range(of: literal, options: .literal) != nil { return [Entity(kind: kind, value: literal)] }

        let tokens = try! NSRegularExpression(pattern: #"[\p{L}\p{N}]+"#)
        func words(_ input: String) -> [(range: Range<String.Index>, normalized: String)] {
            tokens.matches(in: input, range: NSRange(input.startIndex..., in: input)).compactMap { match in
                guard let range = Range(match.range, in: input) else { return nil }
                return (range, input[range].lowercased().replacingOccurrences(of: "ё", with: "е"))
            }
        }
        let expected = words(literal).map(\.normalized)
        let actual = words(text)
        guard !expected.isEmpty, actual.count >= expected.count else { return [] }
        let inflect = kind == .person && (2...4).contains(expected.count)
        var matches: [Entity] = []
        for start in 0...(actual.count - expected.count) {
            let end = start + expected.count - 1
            let window = actual[start...end]
            guard zip(expected, window).allSatisfy({ candidate, word in
                if candidate == word.normalized { return true }
                if inflect, candidate.count == 1, text[word.range].first?.isUppercase == true {
                    return word.normalized.hasPrefix(candidate)
                }
                let prefix = zip(candidate, word.normalized).prefix { $0 == $1 }.count
                return inflect && prefix >= 3 && candidate.count - prefix <= 2 && word.normalized.count - prefix <= 2
            }) else { continue }
            let range = actual[start].range.lowerBound..<actual[end].range.upperBound
            let candidate = String(text[range])
            guard !candidate.contains("\n") else { continue }
            if inflect, candidate.range(of: #"^[\p{L}\p{N}\s]+$"#, options: .regularExpression) == nil { continue }
            if kind == .organization, range.upperBound < text.endIndex, "»”\"'".contains(text[range.upperBound]) {
                let endWithQuote = text.index(after: range.upperBound)
                matches.append(Entity(kind: kind, value: String(text[range.lowerBound..<endWithQuote])))
            } else {
                matches.append(Entity(kind: kind, value: candidate))
            }
        }
        return matches
    }
}

public struct ReviewedPayload {
    public let task: String
    public let document: String
    fileprivate init(task: String, document: String) { self.task = task; self.document = document }
}

public struct PrivacyDraft {
    private let nonce = UUID().uuidString.replacingOccurrences(of: "-", with: "").prefix(12)
    private var replacements: [String: String] = [:]
    private var kinds: [String: EntityKind] = [:]
    private var fields: [String]
    public let unmatchedSuggestions: Int
    public var maskedTask: String { fields[0] }
    public var maskedDocument: String { fields[1] }
    public var counts: [EntityKind: Int] { Dictionary(grouping: kinds.values, by: { $0 }).mapValues(\.count) }

    public init(task: String, document: String, detected: [Entity], unmatchedSuggestions: Int = 0) {
        self.unmatchedSuggestions = unmatchedSuggestions
        fields = [task, document]
        let entities = Self.uniqueCandidates(detected + Self.structured(in: fields))
            .sorted {
                if $0.value.count == $1.value.count { return $0.value < $1.value }
                return $0.value.count > $1.value.count
            }
        for entity in entities { replace(entity) }
    }

    public mutating func conceal(_ text: String) throws {
        let value = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard value.count >= 2, !value.contains("[[AIA-") else { throw PrivacyError("Укажите исходный фрагмент для замены.") }
        let before = replacements.count
        replace(Entity(kind: .other, value: value))
        guard before != replacements.count else { throw PrivacyError("Фрагмент не найден в подготовленном тексте.") }
    }

    public func reviewedPayload() throws -> ReviewedPayload {
        let remaining = fields.joined(separator: "\n").replacingOccurrences(
            of: #"\[\[AIA-[A-F0-9]{12}-[A-Z]+-\d+\]\]"#, with: " ", options: .regularExpression)
        guard !replacements.values.contains(where: { remaining.range(of: $0, options: [.literal, .caseInsensitive]) != nil }) else {
            throw PrivacyError("Часть обнаруженных данных осталась в тексте. Проверьте маскировку.")
        }
        return ReviewedPayload(task: maskedTask, document: maskedDocument)
    }

    public func restore(_ answer: String) throws -> String {
        let marker = try NSRegularExpression(pattern: #"\[\[AIA-[A-F0-9]{12}-[A-Z]+-\d+\]\]"#)
        let matches = marker.matches(in: answer, range: NSRange(answer.startIndex..., in: answer))
        let mutable = NSMutableString(string: answer)
        for match in matches.reversed() {
            let token = mutable.substring(with: match.range)
            guard let value = replacements[token] else { throw PrivacyError("Модель вернула неизвестную метку. Повторите запрос.") }
            mutable.replaceCharacters(in: match.range, with: value)
        }
        let result = mutable as String
        guard !result.localizedCaseInsensitiveContains("AIA-\(nonce)"), !result.contains("[[AIA-") else {
            throw PrivacyError("Модель изменила метку. Повторите запрос, чтобы восстановить данные точно.")
        }
        return result
    }

    private mutating func replace(_ entity: Entity) {
        let value = entity.value.trimmingCharacters(in: .whitespacesAndNewlines)
        guard value.count >= 2, !value.contains("[[AIA-") else { return }
        let pattern = NSRegularExpression.escapedPattern(for: value)
        guard let regex = try? NSRegularExpression(pattern: #"(?<![\p{L}\p{N}])"# + pattern + #"(?![\p{L}\p{N}])"#, options: .caseInsensitive) else { return }
        let markers = try! NSRegularExpression(pattern: #"\[\[AIA-[A-F0-9]{12}-[A-Z]+-\d+\]\]"#)
        for index in fields.indices {
            let text = fields[index]
            let range = NSRange(text.startIndex..., in: text)
            let protected = markers.matches(in: text, range: range).map(\.range)
            let mutable = NSMutableString(string: text)
            for match in regex.matches(in: text, range: range).reversed() {
                guard !protected.contains(where: { NSIntersectionRange($0, match.range).length > 0 }) else { continue }
                let original = mutable.substring(with: match.range)
                let token: String
                if let existing = replacements.first(where: { $0.value == original })?.key {
                    token = existing
                } else {
                    token = "[[AIA-\(nonce)-\(entity.kind.rawValue)-\(replacements.count + 1)]]"
                    replacements[token] = original
                    kinds[token] = entity.kind
                }
                mutable.replaceCharacters(in: match.range, with: token)
            }
            fields[index] = mutable as String
        }
    }

    private static func uniqueCandidates(_ entities: [Entity]) -> [Entity] {
        var seen = Set<String>()
        return entities.filter { seen.insert($0.value.lowercased()).inserted }
    }

    private static func structured(in fields: [String]) -> [Entity] {
        let rules: [(EntityKind, String, Int)] = [
            (.email, #"[\p{L}\p{N}._%+\-]+@[\p{L}\p{N}\-]+(?:\.[\p{L}\p{N}\-]+)+"#, 0),
            (.phone, #"(?<!\d)(?:(?:\+7|8)[ -]?\(?\d{3}\)?|\+\d{1,3}[ -]\d{2,4})[ \-]?\d{3}[ \-]?\d{2}[ \-]?\d{2}(?!\d)"#, 0),
            (.registration, #"(?i)\b(?:ИНН|КПП|ОГРНИП|ОГРН|ОКПО)[:\s№]*([\d]{8,15})\b"#, 1),
            (.bank, #"(?i)\b(?:БИК|IBAN|SWIFT|(?:расч[её]тный|корреспондентский) сч[её]т|[рк]\s*/\s*с)[:\s№]*([A-Z\d]{8,34})\b"#, 1),
            (.bank, #"\b\d{20}\b"#, 0),
            (.organization, #"(?i)\b(?:ООО|АО|ПАО|ЗАО|НКО|ИП|ФГУП|ГУП)\s+(?:«[^»\n]{2,100}»|\"[^\"\n]{2,100}\")"#, 0),
            (.address, #"(?im)(?:юридический адрес|почтовый адрес|фактический адрес|место нахождения)\s*:\s*([^\n;]{5,170})"#, 1),
            (.person, #"\b[А-ЯЁ][а-яё-]{1,35}\s+[А-ЯЁ][а-яё-]{1,35}\s+[А-ЯЁ][а-яё-]{1,32}(?:ич(?:а|у|ем|е)?|вн(?:а|ы|е|у|ой|ою)|ичн(?:а|ы|е|у|ой|ою))\b"#, 0),
            (.person, #"\b(?:[А-ЯЁ]\.[ \t]*[А-ЯЁ]\.[ \t]*[А-ЯЁ][а-яё-]{2,35}|[А-ЯЁ][а-яё-]{2,35}[ \t]+[А-ЯЁ]\.[ \t]*[А-ЯЁ]\.)(?!\p{L})"#, 0),
            (.internalReference, #"(?i)(?:\b(?:п\.|пп\.|пункт[ау]?)\s*\d+(?:\.\d+)*\s+)?\b(?:СТО|СТП|ПВТР|ЛНА)\b\s*(?:№\s*)?[А-ЯЁA-Z0-9][А-ЯЁA-Z0-9._/\-]*(?:\s+от\s+\d{2}\.\d{2}\.\d{4})?"#, 0),
            (.internalReference, #"(?i)(?:\b(?:п\.|пп\.|пункт[ау]?)\s*\d+(?:\.\d+)*\s+)?\b(?:внутренн[а-яё]{0,5}\s+)?(?:регламент[а-яё]{0,3}|положени[еяюи]|инструкци[яиюей]{1,2}|политик[аиуеой]{1,2}|приказ[а-яё]{0,3})\s+[«"][^»"\n]{2,120}[»"](?:\s*№\s*[А-ЯЁA-Z0-9][А-ЯЁA-Z0-9._/\-]*)?(?:\s+от\s+\d{2}\.\d{2}\.\d{4})?"#, 0),
            (.internalReference, #"(?i)(?:https?://(?:intranet|wiki|confluence|sharepoint)(?:[.][\p{L}\p{N}\-]+)*(?::\d+)?/[^\s<>«»"\])]+|\\\\[^\s<>«»"]+)"#, 0),
        ]
        return fields.flatMap { text in
            let range = NSRange(text.startIndex..., in: text)
            return rules.flatMap { kind, pattern, group in
                guard let rule = try? NSRegularExpression(pattern: pattern) else { return [Entity]() }
                return rule.matches(in: text, range: range).compactMap { match in
                    guard let span = Range(match.range(at: group), in: text) else { return nil }
                    return Entity(kind: kind, value: String(text[span]))
                }
            }
        }
    }
}
