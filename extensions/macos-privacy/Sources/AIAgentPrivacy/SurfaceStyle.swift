import SwiftUI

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
