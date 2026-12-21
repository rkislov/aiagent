# aiagent для iPhone и iPad

Нативный клиент для iOS и iPadOS 17 и новее открывает веб-интерфейс в WKWebView. Для входа и после ухода в фон он использует [проверку биометрии LocalAuthentication](https://developer.apple.com/documentation/localauthentication/lapolicy/deviceownerauthenticationwithbiometrics). Нужны зарегистрированные Face ID или Touch ID. При отмене, блокировке датчика или отсутствии биометрии чат остаётся закрытым. Приложение не предлагает переход на код устройства.

## Установка на устройство

1. Откройте `aiagent.xcodeproj` в Xcode. Для своего сервера измените `siteURL` в `App.swift`. Используйте корневой адрес HTTPS. По умолчанию открывается `https://ai.kislovs.ru/`.
2. В **Signing & Capabilities** выберите свою команду разработчика и доступный Bundle Identifier. Выберите подключённый iPhone или iPad и нажмите **Run**. Для распространения создайте подписанный архив через **Product → Archive** и используйте канал распространения организации.

Сборка для симулятора из каталога `extensions/ios` не требует сертификата.

```sh
xcodebuild -project aiagent.xcodeproj -scheme aiagent -configuration Debug -destination 'generic/platform=iOS Simulator' build
```

На устройстве проверьте отмену и успешный биометрический вход, возврат из фона и корпоративную авторизацию. Серверный вход выполняется отдельно. Экспорт загружаемых файлов в этом клиенте пока не реализован. Для него откройте сайт в Safari.

Вариант без сборки — добавить сайт через Safari на домашний экран. В этом режиме проверка выполняется по ключу доступа и iOS может предложить системный код.
