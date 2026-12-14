import SwiftUI

enum AppearanceTheme: String, CaseIterable {
    case light, dark, auto

    var title: String {
        switch self {
        case .light: "Светлая"
        case .dark: "Тёмная"
        case .auto: "Авто"
        }
    }

    var colorScheme: ColorScheme? {
        switch self {
        case .light: .light
        case .dark: .dark
        case .auto: nil
        }
    }
}

struct AppearanceThemePicker: View {
    @Binding var theme: AppearanceTheme

    var body: some View {
        Picker("Тема оформления", selection: $theme) {
            ForEach(AppearanceTheme.allCases, id: \.self) { option in
                Text(option.title).tag(option)
            }
        }
        .pickerStyle(.segmented)
        .labelsHidden()
        .fixedSize(horizontal: true, vertical: false)
    }
}
