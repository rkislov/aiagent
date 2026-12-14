import SwiftUI

struct ActionButtonStyle: ButtonStyle {
    enum Appearance { case primary, secondary, stop }

    let appearance: Appearance
    @Environment(\.isEnabled) private var enabled
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.controlSize) private var size
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var hovered = false

    init(_ appearance: Appearance = .secondary) {
        self.appearance = appearance
    }

    func makeBody(configuration: Configuration) -> some View {
        let primary = appearance == .primary
        let highlighted = hovered && enabled
        let shape = RoundedRectangle(cornerRadius: size == .small ? 8 : 11, style: .continuous)
        let primaryColor = colorScheme == .dark
            ? Color(red: 0.41, green: 0.32, blue: 0.87)
            : Color(red: 0.32, green: 0.23, blue: 0.78)
        let foreground: Color = primary ? .white : appearance == .stop || configuration.role == .destructive ? .red : .primary
        let secondaryColor = appearance == .stop ? Color.red : Color.primary
        let fill = primary
            ? primaryColor
            : secondaryColor.opacity(highlighted ? 0.10 : 0.055)

        configuration.label
            .font(.callout.weight(.semibold))
            .foregroundStyle(foreground)
            .padding(.horizontal, size == .small ? 10 : 13)
            .frame(minHeight: size == .small ? 29 : size == .large ? 40 : 35)
            .background {
                if primary {
                    shape.fill(fill.gradient)
                } else {
                    shape.fill(fill)
                }
            }
            .overlay {
                shape.strokeBorder(primary ? .white.opacity(highlighted ? 0.28 : 0.15) : .primary.opacity(0.13))
                    .allowsHitTesting(false)
            }
            .contentShape(shape)
            .shadow(color: primary && enabled ? primaryColor.opacity(highlighted ? 0.34 : 0.19) : .clear,
                    radius: highlighted ? 7 : 4, y: 2)
            .opacity(enabled ? (configuration.isPressed ? 0.77 : 1) : 0.46)
            .animation(reduceMotion ? nil : .easeOut(duration: 0.12), value: highlighted)
            .onHover { hovered = $0 }
    }
}

extension View {
    func floatingSurface(corner: CGFloat, shadow radius: CGFloat) -> some View {
        let shape = RoundedRectangle(cornerRadius: corner, style: .continuous)
        return background(.regularMaterial, in: shape)
            .overlay { shape.strokeBorder(.quaternary).allowsHitTesting(false) }
            .shadow(color: .black.opacity(0.10), radius: radius, y: 5)
    }
}

struct SidebarRowStyle: ButtonStyle {
    let active: Bool
    @State private var hover = false

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.callout.weight(active ? .semibold : .regular))
            .foregroundStyle(active ? Color.accentColor : .primary)
            .padding(.horizontal, 8).padding(.vertical, 8)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background((active ? Color.accentColor.opacity(0.13) : Color.primary.opacity(hover ? 0.055 : 0)),
                        in: RoundedRectangle(cornerRadius: 8))
            .contentShape(RoundedRectangle(cornerRadius: 8))
            .opacity(configuration.isPressed ? 0.72 : 1)
            .onHover { hover = $0 }
    }
}

struct WorkflowCardStyle: ButtonStyle {
    @State private var hover = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .foregroundStyle(.primary)
            .offset(y: hover && !configuration.isPressed && !reduceMotion ? -3 : 0)
            .opacity(configuration.isPressed ? 0.77 : 1)
            .animation(reduceMotion ? nil : .easeOut(duration: 0.14), value: hover)
            .onHover { hover = $0 }
    }
}
