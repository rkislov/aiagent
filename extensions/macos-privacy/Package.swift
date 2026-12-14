// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "AIAgentPrivacy",
    platforms: [.macOS(.v14)],
    products: [.executable(name: "AIAgentPrivacy", targets: ["AIAgentPrivacy"])],
    targets: [
        .target(name: "PrivacyCore"),
        .executableTarget(name: "AIAgentPrivacy", dependencies: ["PrivacyCore"]),
        .testTarget(name: "PrivacyCoreTests", dependencies: ["PrivacyCore"])
    ]
)
