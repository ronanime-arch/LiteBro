import CryptoKit
import Foundation

/// A computer for the terminal: LiteBro on Windows shows its QR code (start page, «С телефона» → «Терминал»)
struct SSHHost: Identifiable, Codable, Equatable, Hashable {
    var id = UUID()
    var name: String
    var host: String
    var port = 22
    var user: String
    /// The host key as ssh prints it (SHA256:…): from the QR code, or remembered at the first sign-in
    var fingerprint: String?
    /// Signs in with this iPhone's key (behind Face ID) instead of the password
    var useKey = false
    /// A Linux or macOS server, not Windows: its key list and the words on the screens differ
    var server = false
    /// Typed into the shell once it is open, e.g. Claude Code in tmux (the same session again next time)
    var startCommand: String?
    /// A «Claude» button on the start page opens this host's terminal
    var claudeTile = false

    /// Claude Code in a tmux session that outlives the connection: a lost network or a locked phone does
    /// not stop it, the next sign-in comes back to it
    static let claudeCommand = "if command -v tmux >/dev/null && command -v claude >/dev/null; then mkdir -p ~/work && cd ~/work && tmux new -A -s claude 'claude; exec bash -l'; else echo 'LiteBro: no Claude Code here yet: menu ... -> Install Claude Code'; fi"

    init(name: String, host: String, port: Int = 22, user: String, fingerprint: String? = nil) {
        self.name = name
        self.host = host
        self.port = port
        self.user = user
        self.fingerprint = fingerprint
    }

    private enum CodingKeys: String, CodingKey {
        case id, name, host, port, user, fingerprint, useKey, server, startCommand, claudeTile
    }

    // Hosts saved by older builds have no newer fields
    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        id = try c.decode(UUID.self, forKey: .id)
        name = try c.decode(String.self, forKey: .name)
        host = try c.decode(String.self, forKey: .host)
        port = try c.decodeIfPresent(Int.self, forKey: .port) ?? 22
        user = try c.decode(String.self, forKey: .user)
        fingerprint = try c.decodeIfPresent(String.self, forKey: .fingerprint)
        useKey = try c.decodeIfPresent(Bool.self, forKey: .useKey) ?? false
        server = try c.decodeIfPresent(Bool.self, forKey: .server) ?? false
        startCommand = try c.decodeIfPresent(String.self, forKey: .startCommand)
        claudeTile = try c.decodeIfPresent(Bool.self, forKey: .claudeTile) ?? false
    }
}

final class SSHStore: ObservableObject {
    static let shared = SSHStore()

    @Published var hosts: [SSHHost] = [] { didSet { save() } }

    private static let defaultsKey = "sshHosts"
    private static let passService = "io.github.ronanime-arch.LiteBro.ssh"
    private static let keyService = "io.github.ronanime-arch.LiteBro.sshkey"
    private static let keyAccount = "ed25519"

    private init() {
        if let d = UserDefaults.standard.data(forKey: Self.defaultsKey),
           let list = try? JSONDecoder().decode([SSHHost].self, from: d) {
            hosts = list
        }
    }

    private func save() {
        if let d = try? JSONEncoder().encode(hosts) { UserDefaults.standard.set(d, forKey: Self.defaultsKey) }
    }

    func upsert(_ h: SSHHost) {
        if let i = hosts.firstIndex(where: { $0.id == h.id }) { hosts[i] = h } else { hosts.append(h) }
    }

    func remove(_ h: SSHHost) {
        hosts.removeAll { $0.id == h.id }
        Vault.shared.deleteSecret(service: Self.passService, account: h.id.uuidString)
    }

    /// From the QR code of LiteBro on Windows: litebro://ssh?host=…&port=…&user=…&name=…&fp=SHA256:…
    /// The code comes from the computer itself, so its key replaces a remembered one.
    func add(from url: URL) -> SSHHost? {
        guard let l = Self.link(url) else { return nil }
        if var h = known(l) {
            if let fp = l.fingerprint { h.fingerprint = fp }
            if let n = l.name { h.name = n }
            upsert(h)
            return h
        }
        let h = SSHHost(name: l.name ?? l.host, host: l.host, port: l.port, user: l.user, fingerprint: l.fingerprint)
        upsert(h)
        return h
    }

    /// What a litebro://ssh link says
    struct Link {
        let host: String, user: String, port: Int
        let fingerprint: String?, name: String?
    }

    static func link(_ url: URL) -> Link? {
        guard url.scheme?.lowercased() == "litebro", url.host?.lowercased() == "ssh",
              let items = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems else { return nil }
        func value(_ k: String) -> String? { items.first { $0.name == k }?.value.flatMap { $0.isEmpty ? nil : $0 } }
        // Plain short texts only: they are shown in the question, and a line break or a fake address in the
        // user's name would push the real one out of sight
        // (account names may have @, $ and the like: only line breaks and invisible characters are out)
        func plain(_ s: String) -> Bool {
            s.count <= 64 && !s.unicodeScalars.contains {
                CharacterSet.controlCharacters.contains($0) || CharacterSet.newlines.contains($0) || CharacterSet.illegalCharacters.contains($0)
            }
        }
        guard let host = value("host"), let user = value("user"),
              host.count <= 253, host.range(of: "^[A-Za-z0-9.:%-]+\\z", options: .regularExpression) != nil,
              plain(user),
              let port = Optional(value("port").flatMap(Int.init) ?? 22), (1...65535).contains(port) else { return nil }
        let fp = value("fp").flatMap { $0.hasPrefix("SHA256:") && $0.count <= 64
            && $0.dropFirst(7).range(of: "^[A-Za-z0-9+/]+\\z", options: .regularExpression) != nil ? $0 : nil }
        let name = value("name").flatMap { plain($0) ? $0 : nil }
        return Link(host: host, user: user, port: port, fingerprint: fp, name: name)
    }

    /// The computer of a link, when LiteBro has it already
    func known(_ l: Link) -> SSHHost? {
        hosts.first { $0.host == l.host && $0.user == l.user && $0.port == l.port }
    }

    // MARK: Password

    func hasPassword(_ h: SSHHost) -> Bool {
        Vault.shared.hasSecret(service: Self.passService, account: h.id.uuidString)
    }

    func savePassword(_ p: String, for h: SSHHost) {
        Vault.shared.setSecret(Data(p.utf8), service: Self.passService, account: h.id.uuidString)
        objectWillChange.send()
    }

    func deletePassword(_ h: SSHHost) {
        Vault.shared.deleteSecret(service: Self.passService, account: h.id.uuidString)
        objectWillChange.send()
    }

    func password(_ h: SSHHost, done: @escaping (String?) -> Void) {
        Vault.shared.secret(service: Self.passService, account: h.id.uuidString,
                            reason: L("Вход на компьютер") + " " + h.name) { d in
            done(d.map { String(decoding: $0, as: UTF8.self) })
        }
    }

    // MARK: This iPhone's key

    var hasKey: Bool { Vault.shared.hasSecret(service: Self.keyService, account: Self.keyAccount) }

    /// The key after Face ID; nil when cancelled
    func key(done: @escaping (Curve25519.Signing.PrivateKey?) -> Void) {
        Vault.shared.secret(service: Self.keyService, account: Self.keyAccount,
                            reason: L("Вход на компьютер по ключу")) { d in
            done(d.flatMap { try? Curve25519.Signing.PrivateKey(rawRepresentation: $0) })
        }
    }

    /// A new key, kept in the keychain of this device only
    func makeKey() -> Curve25519.Signing.PrivateKey {
        let k = Curve25519.Signing.PrivateKey()
        Vault.shared.setSecret(k.rawRepresentation, service: Self.keyService, account: Self.keyAccount)
        UserDefaults.standard.set(Self.publicLine(k), forKey: Self.publicKey)
        objectWillChange.send()
        return k
    }

    private static let publicKey = "sshPublicKey"

    /// This iPhone's key line for authorized_keys, on the main thread: made when there is none; an older key
    /// is read once behind Face ID. nil when cancelled.
    func publicKeyLine(done: @escaping (String?) -> Void) {
        if hasKey, let line = UserDefaults.standard.string(forKey: Self.publicKey) { return done(line) }
        guard hasKey else { return done(Self.publicLine(makeKey())) }
        key { k in
            let line = k.map { Self.publicLine($0) }
            if let line { UserDefaults.standard.set(line, forKey: Self.publicKey) }
            DispatchQueue.main.async { done(line) }
        }
    }

    /// As in authorized_keys: "ssh-ed25519 AAAA… litebro-iphone"
    static func publicLine(_ k: Curve25519.Signing.PrivateKey) -> String {
        var blob = Data()
        func put(_ d: Data) {
            var n = UInt32(d.count).bigEndian
            blob.append(Data(bytes: &n, count: 4))
            blob.append(d)
        }
        put(Data("ssh-ed25519".utf8))
        put(k.publicKey.rawRepresentation)
        return "ssh-ed25519 " + blob.base64EncodedString() + " litebro-iphone"
    }

    /// The fingerprint of a key line, as ssh and the QR code write it
    static func fingerprint(ofLine line: String) -> String? {
        let parts = line.split(separator: " ")
        guard parts.count >= 2, let blob = Data(base64Encoded: String(parts[1])) else { return nil }
        let b64 = Data(SHA256.hash(data: blob)).base64EncodedString()
        return "SHA256:" + b64.replacingOccurrences(of: "=", with: "")
    }
}
