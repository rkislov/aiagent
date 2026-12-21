import SwiftUI
import LocalAuthentication
import WebKit

private let siteURL = URL(string: "https://ai.kislovs.ru/")!

@main
struct AgentApp: App {
    var body: some Scene {
        WindowGroup { Workspace() }
    }
}

@MainActor
final class Access: ObservableObject {
    @Published private(set) var unlocked = false
    @Published private(set) var busy = false
    @Published private(set) var message = "Для входа подтвердите личность."
    @Published private(set) var browser: WKWebView?
    private var current: LAContext?
    @Published private(set) var address = siteURL.host ?? ""
    private var promptOnActivation = true
    private let navigation = Navigation()

    init() {
        navigation.onChange = { [weak self] in self?.address = $0 }
    }

    func activate() {
        if promptOnActivation { authenticate() }
    }

    func lock() {
        promptOnActivation = true
        unlocked = false
        browser?.isHidden = true
        current?.invalidate()
        current = nil
        busy = false
    }

    func authenticate() {
        guard !busy, !unlocked else { return }
        promptOnActivation = false
        let context = LAContext()
        context.localizedFallbackTitle = ""
        context.localizedCancelTitle = "Отмена"
        guard context.canEvaluatePolicy(.deviceOwnerAuthenticationWithBiometrics, error: nil) else {
            message = "Биометрия недоступна. Проверьте Face ID или Touch ID в настройках устройства."
            return
        }
        busy = true
        current = context
        Task {
            defer {
                if current === context {
                    current = nil
                    busy = false
                }
            }
            do {
                let success = try await context.evaluatePolicy(.deviceOwnerAuthenticationWithBiometrics,
                    localizedReason: "Разблокируйте aiagent")
                guard current === context, success else { return }
                if browser == nil {
                    let view = WKWebView()
                    view.allowsBackForwardNavigationGestures = true
                    view.navigationDelegate = navigation
                    view.load(URLRequest(url: siteURL))
                    browser = view
                }
                browser?.isHidden = false
                unlocked = true
            } catch {
                if current === context { message = "Вход не подтверждён. Повторите проверку." }
            }
        }
    }

    // Only the configured site and the current OIDC sign-in page may take over the main view.
    private final class Navigation: NSObject, WKNavigationDelegate {
        var onChange: ((String) -> Void)?
        private var realm: String?
        func webView(_ view: WKWebView, decidePolicyFor action: WKNavigationAction,
                     decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
            guard let url = action.request.url, url.scheme == "https", let host = url.host,
                  url.user == nil, url.password == nil else { decisionHandler(.cancel); return }
            if action.targetFrame?.isMainFrame == false { decisionHandler(.allow); return }
            let site = host + ":" + String(url.port ?? 443)
            if host == siteURL.host && (url.port ?? 443) == (siteURL.port ?? 443) {
                onChange?(host)
                realm = nil
                decisionHandler(.allow)
            } else if site == realm {
                decisionHandler(.allow)
            } else if url.path.hasSuffix("/protocol/openid-connect/auth") {
                onChange?(site)
                realm = site
                decisionHandler(.allow)
            } else {
                decisionHandler(.cancel)
                if action.navigationType == .linkActivated { UIApplication.shared.open(url) }
            }
        }
    }
}

struct Browser: UIViewRepresentable {
    let web: WKWebView
    func makeUIView(context: Context) -> WKWebView { web }
    func updateUIView(_ uiView: WKWebView, context: Context) {}
}

struct Workspace: View {
    @Environment(\.scenePhase) private var phase
    @StateObject private var access = Access()
    var body: some View {
        let visible = access.unlocked && phase == .active
        ZStack {
            if let browser = access.browser {
                VStack(spacing: 0) {
                    Label(access.address, systemImage: "lock.fill").font(.footnote).padding(8)
                    Browser(web: browser)
                }.opacity(visible ? 1 : 0)
                    .allowsHitTesting(visible).accessibilityHidden(!visible)
            }
            if !visible {
                Color(uiColor: .systemGroupedBackground).ignoresSafeArea()
                VStack(spacing: 18) {
                    Image(systemName: "lock.shield.fill").font(.system(size: 52)).foregroundStyle(.indigo)
                    Text("aiagent").font(.largeTitle.bold())
                    Text(access.message).foregroundStyle(.secondary).multilineTextAlignment(.center)
                    Button("Разблокировать") { access.authenticate() }
                        .buttonStyle(.borderedProminent).tint(.indigo).controlSize(.large).disabled(access.busy)
                }.padding(30).background(.background, in: RoundedRectangle(cornerRadius: 28)).padding()
            }
        }
        .onChange(of: phase, initial: true) { _, next in
            if next == .background { access.lock() }
            if next == .active { access.activate() }
        }
    }
}
