import Foundation
import Security

public enum ProviderKeychain {
    private static func query(_ account: String) -> [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: "ru.kislovs.aiagent.privacy.api-token",
         kSecAttrAccount as String: account]
    }

    public static func read(_ account: String) throws -> String? {
        var request = query(account)
        request[kSecReturnData as String] = true
        request[kSecMatchLimit as String] = kSecMatchLimitOne
        var result: CFTypeRef?
        let status = SecItemCopyMatching(request as CFDictionary, &result)
        if status == errSecItemNotFound { return nil }
        guard status == errSecSuccess, let bytes = result as? Data else { throw PrivacyError("Связка ключей недоступна.") }
        return String(data: bytes, encoding: .utf8)
    }

    public static func save(_ key: String, account: String) throws {
        let lookup = query(account)
        let value = Data(key.utf8)
        var status = SecItemUpdate(lookup as CFDictionary, [kSecValueData as String: value] as CFDictionary)
        if status == errSecItemNotFound {
            var item = lookup
            item[kSecValueData as String] = value
            status = SecItemAdd(item as CFDictionary, nil)
        }
        guard status == errSecSuccess else { throw PrivacyError("Связка ключей не сохранила токен aiagent.") }
    }

    public static func delete(_ account: String) throws {
        let status = SecItemDelete(query(account) as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound else { throw PrivacyError("Не удалось удалить токен aiagent из связки ключей.") }
    }
}
