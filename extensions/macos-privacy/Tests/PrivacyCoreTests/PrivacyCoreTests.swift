import Foundation
import XCTest
@testable import PrivacyCore

final class PrivacyCoreTests: XCTestCase {
    func testDirectModelUsesChosenProtocolAndOnlySendsTokenInHeaders() async throws {
        let connection = try DirectModelConnection(address: "https://models.example.test/v1/", api: .anthropic) { url, body, headers in
            XCTAssertEqual(url.absoluteString, "https://models.example.test/v1/messages")
            XCTAssertEqual(headers["x-api-key"], "test-token")
            XCTAssertEqual(body?["model"] as? String, "claude-test")
            XCTAssertEqual((body?["messages"] as? [[String: String]])?.first?["content"], "Проверка")
            XCTAssertNil(body?["token"])
            return Data(#"{"content":[{"type":"thinking","text":"hidden"},{"type":"text","text":"OK"}]}"#.utf8)
        }
        let result = try await connection.chat([ModelTurn(.user, "Проверка")], model: "claude-test", token: "test-token")
        XCTAssertEqual(result, "OK")
        XCTAssertThrowsError(try DirectModelConnection(address: "http://example.test/v1", api: .openai))
    }

    func testDocumentAndInstructionsAreMaskedAndReversible() throws {
        let task = "Сделай отзыв для Иванова Ильи Николаевича."
        let document = "Иванов Илья Николаевич, ООО «Проба», ИНН 7701234567\nпочта example@privacy.test\nр/с 40702810000000000001."
        let redaction = PrivacyDraft(task: task, document: document, detected: [
            Entity(kind: .person, value: "Иванов Илья Николаевич"),
            Entity(kind: .person, value: "Иванова Ильи Николаевича"),
        ])
        let outbound = try redaction.reviewedPayload()
        for original in ["Иванов", "Проба", "7701234567", "example@privacy.test", "40702810000000000001"] {
            XCTAssertFalse((outbound.task + outbound.document).contains(original))
        }
        XCTAssertEqual(try redaction.restore(outbound.task), task)
        XCTAssertEqual(try redaction.restore(outbound.document), document)
        XCTAssertEqual(redaction.counts[.person], 2)
        XCTAssertEqual(redaction.counts[.bank], 1)
    }

    func testManualReplacementAndUnknownMarker() throws {
        var redaction = PrivacyDraft(task: "Проверь", document: "Особый код МАРС-777", detected: [])
        try redaction.conceal("МАРС-777")
        XCTAssertFalse(redaction.maskedDocument.contains("МАРС"))
        XCTAssertEqual(try redaction.restore(redaction.maskedDocument), "Особый код МАРС-777")
        XCTAssertThrowsError(try redaction.restore("[[AIA-1234567890AB-PRIVATE-1]]"))
        XCTAssertThrowsError(try redaction.restore(redaction.maskedDocument.replacingOccurrences(of: "[[", with: "[")))
    }

    func testLocalModelAcceptsOnlyNumericLoopbackAndCloudRequiresHTTPS() throws {
        XCTAssertNoThrow(try OllamaConnection(address: "http://127.0.0.1:11434"))
        XCTAssertNoThrow(try OllamaConnection(address: "http://[::1]:11434"))
        for address in ["https://example.test", "http://0.0.0.0:11434", "http://127.0.0.1.example.test:11434", "http://localhost:11434", "http://127.0.0.1:11434/api", "http://secret@127.0.0.1:11434"] {
            XCTAssertThrowsError(try OllamaConnection(address: address))
        }
        XCTAssertThrowsError(try AiagentConnection(address: "http://example.test"))
        XCTAssertThrowsError(try AiagentConnection(address: "https://key@example.test"))
        XCTAssertEqual(try AiagentConnection(address: "https://example.test/").credentialAccount, "https://example.test")
    }

    func testWordExportRoundTripsLocally() throws {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString + ".docx")
        defer { try? FileManager.default.removeItem(at: url) }
        let source = "Иванова Анна Петровна\nООО «Проба» <test@example.test> & детали"
        try LocalDocument.saveWord(source, to: url)
        XCTAssertEqual(try LocalDocument.read(url).trimmingCharacters(in: .newlines), source)
    }

    func testLocalWordLayoutAndReadableLinks() throws {
        let target = "https://static.government.ru/files/act(2026).pdf?utm=x&v=2"
        let text = "## Раздел\n\nРабота:\nИсточники (\(target)), [Акт & дата](\(target)).\n" + String(repeating: "Текст ", count: 60)
        let files = LocalDocument.wordParts(text)
        let xml = try XCTUnwrap(files["word/document.xml"])
        let links = try XCTUnwrap(files["word/_rels/document.xml.rels"])
        let paragraphs = xml.components(separatedBy: "<w:p>").dropFirst()
        XCTAssertEqual(paragraphs.count, 5)
        XCTAssertTrue(paragraphs.allSatisfy { $0.contains("<w:widowControl/>") })
        XCTAssertTrue(paragraphs.prefix(3).allSatisfy { $0.contains("<w:keepNext/>") })
        XCTAssertTrue(xml.contains(#"<w:outlineLvl w:val="1"/>"#))
        XCTAssertTrue(xml.contains(">Правительство России (PDF)</w:t>"))
        XCTAssertTrue(xml.contains(">), </w:t>"))
        XCTAssertTrue(xml.contains(">Акт &amp; дата</w:t>"))
        XCTAssertEqual(xml.components(separatedBy: #"r:id="rId1""#).count, 3)
        XCTAssertTrue(links.contains(target.replacingOccurrences(of: "&", with: "&amp;")))
        XCTAssertTrue(XMLParser(data: Data(links.utf8)).parse())
        let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString + ".docx")
        defer { try? FileManager.default.removeItem(at: url) }
        try LocalDocument.saveWord(text, to: url)
        XCTAssertTrue(try LocalDocument.read(url).contains("Источники (Правительство России (PDF)), Акт & дата."))
    }

    func testLocalWordDoesNotTurnCodeOrCredentialsIntoLinks() {
        let files = LocalDocument.wordParts("https://name:secret@example.net/\n[file](file:///a)\n`https://test.invalid`\n```\nhttps://test.invalid\n```")
        XCTAssertNil(files["word/_rels/document.xml.rels"])
    }

    func testAiagentReceivesOnlyMaskedTextAndAnswerRestoresLocally() async throws {
        let name = "Петров Пётр Петрович"
        let mail = "sample@privacy.test"
        let draft = PrivacyDraft(task: "Проверь данные \(name).", document: "Контакт: \(mail)",
                                 detected: [Entity(kind: .person, value: name)])
        let run = "0123456789abcdef0123456789abcdef"
        let connection = try AiagentConnection(address: "https://example.test") { url, body, authorization in
            XCTAssertEqual(authorization, "test-token")
            if url.path == "/api/v1/runs/" + run {
                XCTAssertNil(body)
                return try JSONSerialization.data(withJSONObject: [
                    "events": [["type": "done", "content": draft.maskedDocument]], "done": true
                ])
            }
            XCTAssertEqual(url.path, "/api/v1/runs")
            let body = try XCTUnwrap(body)
            XCTAssertEqual(body["masked_document"] as? Bool, true)
            XCTAssertNil(body["agent"])
            XCTAssertNil(body["session_id"])
            let json = String(decoding: try JSONSerialization.data(withJSONObject: body), as: UTF8.self)
            XCTAssertFalse(json.contains(name))
            XCTAssertFalse(json.contains(mail))
            XCTAssertFalse(json.contains("test-token"))
            XCTAssertTrue(json.contains("[[AIA-"))
            return try JSONSerialization.data(withJSONObject: ["run_id": run])
        }
        let answer = try await connection.ask(draft.reviewedPayload(), model: "openai:test-model", token: "test-token")
        XCTAssertEqual(try draft.restore(answer), "Контакт: \(mail)")
    }

    func testMasksInternalRulesButKeepsPublicLegislation() throws {
        let text = """
        Сверь п. 2.4 СТО РЗ-12 и регламент «Порядок закупок» № РЗ-4 от 12.02.2025.
        Ссылка https://intranet.example.test/documents/purchases.
        Стоимость определяется статьёй 421 ГК РФ.
        """
        let draft = PrivacyDraft(task: "Проверь ссылки", document: text, detected: [])
        let masked = try draft.reviewedPayload().document
        for value in ["СТО", "Порядок закупок", "РЗ-4", "12.02.2025", "intranet"] {
            XCTAssertFalse(masked.contains(value))
        }
        XCTAssertTrue(masked.contains("Стоимость определяется статьёй 421 ГК РФ"))
        XCTAssertEqual(try draft.restore(masked), text)
    }

    func testChatUsesItsOwnSession() async throws {
        let run = "0123456789abcdef0123456789abcdef"
        let session = UUID().uuidString
        let connection = try AiagentConnection(address: "https://example.test") { url, body, _ in
            if url.path == "/api/v1/runs/" + run {
                return try JSONSerialization.data(withJSONObject: [
                    "events": [["type": "done", "content": "Тестовый ответ"]], "done": true
                ])
            }
            XCTAssertEqual(url.path, "/api/v1/runs")
            XCTAssertEqual(body?["session_id"] as? String, session)
            XCTAssertEqual(body?["message"] as? String, "Привет")
            XCTAssertNil(body?["masked_document"])
            return try JSONSerialization.data(withJSONObject: ["run_id": run])
        }
        let answer = try await connection.chat("Привет", model: "openai:test-model", token: "test-token", sessionID: session)
        XCTAssertEqual(answer, "Тестовый ответ")
    }

    func testInstalledOllamaWithSyntheticContract() async throws {
        guard let model = ProcessInfo.processInfo.environment["AIAGENT_TEST_OLLAMA_MODEL"] else {
            throw XCTSkip("AIAGENT_TEST_OLLAMA_MODEL enables a test of the installed local Ollama.")
        }
        let connection = try OllamaConnection(address: OllamaConnection.defaultAddress)
        let document = "Договор поставки. ООО «Альфа-Проба», ИНН 7701234567. Подписал Петров Павел Петрович. Адрес электронной почты: sample@privacy.test. Цена 100 рублей."
        let draft = try await connection.prepare(task: "Проверь сумму и реквизиты Петрова Павла Петровича.", document: document, model: model) { _, _ in }
        let outbound = try draft.reviewedPayload()
        XCTAssertTrue(outbound.document.contains("100 рублей"))
        for value in ["Альфа-Проба", "7701234567", "Петров", "sample@privacy.test"] {
            XCTAssertFalse((outbound.task + outbound.document).contains(value), "Остался фрагмент вымышленного документа: \(value)")
        }
        XCTAssertEqual(try draft.restore(outbound.document), document)
    }

    func testInstalledOllamaWithGenericMultiDocumentTask() async throws {
        guard let model = ProcessInfo.processInfo.environment["AIAGENT_TEST_OLLAMA_MODEL"] else {
            throw XCTSkip("AIAGENT_TEST_OLLAMA_MODEL enables a test of the installed local Ollama.")
        }
        let task = "Проанализируй документ. Выдели существенные условия, риски и вопросы для уточнения."
        let document = "Документ 1\nДоговор поставки. Стоимость 100 рублей.\n\nДокумент 2\nПоставка в течение 10 дней."
        let connection = try OllamaConnection(address: OllamaConnection.defaultAddress)
        let draft = try await connection.prepare(task: task, document: document, model: model) { _, _ in }
        let outbound = try draft.reviewedPayload()
        XCTAssertEqual(outbound.task, task)
        XCTAssertEqual(outbound.document, document)
    }
}
