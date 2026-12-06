import Foundation
import notify

/// What the app and the screen extension share: the secret of the screen address and until when it holds.
/// The app writes it after Face ID; the extension shows the screen only while it holds.
enum ScreenShare {
    static let group = "group.io.github.ronanime-arch.LiteBro"
    static let port = 8081
    private static var d: UserDefaults? { UserDefaults(suiteName: group) }

    static var token: String? {
        guard let t = d?.string(forKey: "screenToken"), let until = d?.object(forKey: "screenUntil") as? Date, until > Date() else { return nil }
        return t
    }

    static var until: Date? { d?.object(forKey: "screenUntil") as? Date }

    /// `token`: a fixed secret (the full access for Claude), else a new one
    static func allow(minutes: Int, token fixed: String? = nil) -> String {
        let t = fixed ?? MiniHTTP.token()
        d?.set(t, forKey: "screenToken")
        d?.set(Date().addingTimeInterval(TimeInterval(max(minutes, 1) * 60)), forKey: "screenUntil")
        return t
    }

    /// Taps from the computer too (Face ID in the app); goes with the secret
    static var control: Bool {
        get { token != nil && d?.bool(forKey: "screenControl") == true }
        set { d?.set(newValue, forKey: "screenControl") }
    }

    /// What the extension is doing, for the app: "on" while the screen goes out, else why it stopped
    static var state: (text: String, at: Date)? {
        guard let t = d?.string(forKey: "screenState"), let at = d?.object(forKey: "screenStateAt") as? Date else { return nil }
        return (t, at)
    }

    static func setState(_ text: String) {
        d?.set(text, forKey: "screenState")
        d?.set(Date(), forKey: "screenStateAt")
    }

    /// Whether the extension's server listens on this phone now (the showing goes out)
    static func answers() -> Bool {
        let fd = socket(AF_INET, SOCK_STREAM, 0)
        guard fd >= 0 else { return false }
        defer { close(fd) }
        var a = sockaddr_in()
        a.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        a.sin_family = sa_family_t(AF_INET)
        a.sin_port = UInt16(port).bigEndian
        a.sin_addr.s_addr = inet_addr("127.0.0.1")
        return withUnsafePointer(to: &a) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { connect(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) == 0 }
        }
    }

    /// Does the app see the extension's settings at all (the App Group works with this signature)
    static var shared: Bool { d != nil && FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: group) != nil }

    /// «Запретить показ», said to the extension directly (a Darwin notification): its copy of the shared
    /// settings can stay as it was, and then the showing went on (user bug 2026-11-26)
    static let revoked = "io.github.ronanime-arch.LiteBro.screen.revoked"

    static func revoke() {
        d?.removeObject(forKey: "screenControl")
        d?.removeObject(forKey: "screenToken")
        d?.removeObject(forKey: "screenUntil")
        d?.synchronize()
        notify_post(revoked)
    }
}
