// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "MacScheduler",
    platforms: [.macOS(.v14)],
    targets: [
        .executableTarget(
            name: "MacScheduler",
            path: "Sources/MacScheduler"
        )
    ]
)
