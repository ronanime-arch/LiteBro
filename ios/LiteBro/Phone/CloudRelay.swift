import AVFoundation
import CryptoKit
import Foundation
import Security

/// «Через облако»: the files address (and the screen's) for a Claude session in the cloud, with the computer off.
/// The phone and the session meet at a public relay (Piping Server, https://ppng.io by default): the phone
/// waits there with GET, the session sends a request with POST, the phone does it on its own servers at
/// 127.0.0.1 and sends the answer back the same way. Everything is AES-256-GCM with the code's key, the
/// relay's paths are HMACs of it: the relay sees only sizes and times. Two lanes: 0 for requests, 1 for
/// the pictures of the screen (`GET <screen>/frame`), so watching the screen does not hold a tap up.
///
/// The message: "LB1" + nonce (12) + ciphertext + tag. Inside: 4 bytes big-endian length of a JSON head,
/// the head, then the body. A request's head: {v, id, t, op: hello|http, target: files|screen, method,
/// path, headers}; the answer's: {status, headers: [[name, value]]}. The cloud side is the iphone skill's
/// `scripts/iphone-cloud.py`, which also makes the screen's stream out of `frame?after=N`.
final class CloudRelay: ObservableObject {
    static let shared = CloudRelay()
    static let defaultRelay = "https://ppng.io"

    @Published private(set) var running = false
    @Published private(set) var status = ""
    @Published private(set) var failed = false
    @Published private(set) var lastRequest: Date?
    @Published private(set) var code: String?

    private let q = DispatchQueue(label: "litebro.cloud")
    private var generation = 0
    private var relay = ""
    private var encKey: SymmetricKey?
    private var pathKey: SymmetricKey?
    private var session: URLSession?
    private var seen: [String: Date] = [:]
    private let local = URLSession(configuration: .ephemeral, delegate: NoRedirects(), delegateQueue: nil)

    // MARK: Start and stop

    /// Only while the files access is open: its server answers what comes through the relay
    func start(relay: String) {
        let base = relay.trimmingCharacters(in: .whitespaces).trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        guard let u = URL(string: base), u.scheme == "https", u.host != nil else {
            return publish(L("Адрес ретранслятора должен начинаться с https://"), failed: true)
        }
        let key = Self.key()
        q.async {
            self.stopLocked()
            self.generation += 1
            self.relay = base
            self.encKey = Self.derive(key, "litebro enc")
            self.pathKey = Self.derive(key, "litebro path")
            let c = URLSessionConfiguration.ephemeral
            c.timeoutIntervalForRequest = 100
            c.timeoutIntervalForResource = 600
            c.waitsForConnectivity = false
            self.session = URLSession(configuration: c)
            let gen = self.generation
            for lane in 0...1 { self.listen(lane, gen) }
            let code = "litebro-cloud:" + base + "/#" + Self.b64url(key)
            DispatchQueue.main.async {
                self.code = code
                self.running = true
                KeepAwake.shared.update()
            }
            self.publish(L("Подключение к ретранслятору…"), failed: false)
        }
    }

    func stop() {
        q.async { self.stopLocked() }
        DispatchQueue.main.async {
            self.running = false
            self.status = ""
            self.failed = false
            KeepAwake.shared.update()
        }
    }

    private func stopLocked() {
        generation += 1
        session?.invalidateAndCancel()
        session = nil
    }

    /// A new key: the old code stops working at once
    func newCode(relay: String) {
        Self.deleteKey()
        let was = running
        stop()
        if was { start(relay: relay) }
    }

    private func publish(_ text: String, failed: Bool) {
        DispatchQueue.main.async {
            self.status = text
            self.failed = failed
        }
    }

    // MARK: The relay

    private func path(_ name: String) -> String {
        guard let k = pathKey else { return "none" }
        let mac = HMAC<SHA256>.authenticationCode(for: Data(name.utf8), using: k)
        return Data(mac).prefix(20).map { String(format: "%02x", $0) }.joined()
    }

    /// Waits at the relay for the next request of the lane; the next wait starts as soon as one came
    private func listen(_ lane: Int, _ gen: Int) {
        guard gen == generation, let s = session, let url = URL(string: relay + "/" + path("req-\(lane)")) else { return }
        var r = URLRequest(url: url)
        r.cachePolicy = .reloadIgnoringLocalCacheData
        r.timeoutInterval = 100
        s.dataTask(with: r) { data, resp, err in
            self.q.async {
                guard gen == self.generation else { return }
                let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
                if code == 200, let data, !data.isEmpty {
                    self.publish(L("На связи"), failed: false)
                    self.listen(lane, gen)
                    self.handle(data, lane: lane, gen: gen)
                    return
                }
                // A wait with nobody coming ends in a timeout: that is normal, wait again at once
                let quiet = (err as? URLError)?.code == .timedOut || (code == 200 && err == nil)
                if !quiet {
                    let why = err.map { $0.localizedDescription } ?? "HTTP \(code)"
                    self.publish(L("Ретранслятор не отвечает") + ": " + why, failed: true)
                }
                self.q.asyncAfter(deadline: .now() + (quiet ? 0 : 5)) { self.listen(lane, gen) }
            }
        }.resume()
    }

    private func handle(_ data: Data, lane: Int, gen: Int) {
        guard let plain = open(data, aad: "req"), plain.count >= 4 else { return }
        let n = Int(plain[plain.startIndex]) << 24 | Int(plain[plain.startIndex + 1]) << 16
            | Int(plain[plain.startIndex + 2]) << 8 | Int(plain[plain.startIndex + 3])
        guard plain.count >= 4 + n,
              let head = (try? JSONSerialization.jsonObject(with: plain.subdata(in: plain.startIndex + 4 ..< plain.startIndex + 4 + n))) as? [String: Any],
              head["v"] as? Int == 1, let id = head["id"] as? String, id.count == 32,
              id.allSatisfy({ $0.isHexDigit }), let t = head["t"] as? Double
        else { return }
        // Only fresh and only once: a request copied off the relay does nothing later
        let now = Date()
        guard abs(now.timeIntervalSince1970 - t) < 300, seen[id] == nil else { return }
        seen = seen.filter { now.timeIntervalSince($0.value) < 600 }
        seen[id] = now
        let body = plain.subdata(in: plain.startIndex + 4 + n ..< plain.endIndex)
        DispatchQueue.main.async { self.lastRequest = now }
        let answer: (Int, [[String]], Data) -> Void = { status, headers, body in
            self.q.async { self.reply(id, status, headers, body, gen) }
        }
        switch head["op"] as? String {
        case "hello": hello(answer)
        case "http": forward(head, body, answer)
        default: answer(400, [], Data())
        }
    }

    private func reply(_ id: String, _ status: Int, _ headers: [[String]], _ body: Data, _ gen: Int) {
        guard gen == generation, let s = session, let url = URL(string: relay + "/" + path("resp-" + id)) else { return }
        let head = (try? JSONSerialization.data(withJSONObject: ["status": status, "headers": headers])) ?? Data("{}".utf8)
        var plain = Data([UInt8(head.count >> 24 & 0xff), UInt8(head.count >> 16 & 0xff), UInt8(head.count >> 8 & 0xff), UInt8(head.count & 0xff)])
        plain.append(head)
        plain.append(body)
        guard let sealed = seal(plain, aad: "resp:" + id) else { return }
        var r = URLRequest(url: url)
        r.httpMethod = "POST"
        r.timeoutInterval = 60
        r.setValue("application/octet-stream", forHTTPHeaderField: "Content-Type")
        s.uploadTask(with: r, from: sealed) { _, _, _ in }.resume()
    }

    // MARK: What the phone does

    private func hello(_ answer: @escaping (Int, [[String]], Data) -> Void) {
        DispatchQueue.main.async {
            let f = FileShare.shared
            let screen = ScreenShare.token
            let info: [String: Any] = [
                "files": f.running && f.port != nil ? ["port": f.port!, "token": f.token ?? ""] as Any : NSNull() as Any,
                "screen": screen.map { ["port": ScreenShare.port, "token": $0] as Any } ?? NSNull() as Any,
                "screenLive": Self.screenAnswers(),
                "taps": ScreenShare.control,
                "wholePhone": f.wholePhone,
                "background": KeepAwake.shared.on,
                "claude": ClaudeAccess.shared.until.map { ["until": $0.timeIntervalSince1970] as Any } ?? NSNull() as Any,
            ]
            let d = (try? JSONSerialization.data(withJSONObject: info)) ?? Data()
            answer(200, [["Content-Type", "application/json"]], d)
        }
    }

    /// A request to the phone's own server, as it came from the session
    private func forward(_ head: [String: Any], _ body: Data, _ answer: @escaping (Int, [[String]], Data) -> Void) {
        let target = head["target"] as? String
        DispatchQueue.main.async {
            let port = target == "screen" ? (ScreenShare.token != nil ? ScreenShare.port : nil) : FileShare.shared.port
            guard let port, let p = head["path"] as? String, p.hasPrefix("/"),
                  let url = URL(string: "http://127.0.0.1:\(port)" + p) else {
                return answer(502, [["X-LiteBro-Cloud", "refused"]], Data())
            }
            var r = URLRequest(url: url)
            r.httpMethod = (head["method"] as? String) ?? "GET"
            r.timeoutInterval = 90
            r.cachePolicy = .reloadIgnoringLocalCacheData
            let skip: Set<String> = ["host", "connection", "content-length", "transfer-encoding", "keep-alive", "accept-encoding"]
            for (k, v) in (head["headers"] as? [String: String]) ?? [:] where !skip.contains(k.lowercased()) {
                r.setValue(v, forHTTPHeaderField: k)
            }
            if !body.isEmpty { r.httpBody = body }
            self.local.dataTask(with: r) { data, resp, err in
                guard let h = resp as? HTTPURLResponse else {
                    let refused = (err as? URLError)?.code == .cannotConnectToHost
                    return answer(refused ? 502 : 504, [["X-LiteBro-Cloud", refused ? "refused" : "timeout"]], Data())
                }
                var headers: [[String]] = []
                for (k, v) in h.allHeaderFields {
                    let name = "\(k)"
                    if ["content-length", "connection", "transfer-encoding", "content-encoding"].contains(name.lowercased()) { continue }
                    headers.append([name, "\(v)"])
                }
                let d = data ?? Data()
                if d.count > Self.maxBody {
                    return answer(413, [["X-LiteBro-Cloud", "too-big"]], Data())
                }
                answer(h.statusCode, headers, d)
            }.resume()
        }
    }

    /// Bigger answers would not fit in memory twice (plain and sealed); a file that big is read in parts (Range)
    static let maxBody = 48 << 20

    private static func screenAnswers() -> Bool {
        let fd = socket(AF_INET, SOCK_STREAM, 0)
        guard fd >= 0 else { return false }
        defer { close(fd) }
        var a = sockaddr_in()
        a.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        a.sin_family = sa_family_t(AF_INET)
        a.sin_port = UInt16(ScreenShare.port).bigEndian
        a.sin_addr.s_addr = inet_addr("127.0.0.1")
        return withUnsafePointer(to: &a) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { connect(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) == 0 }
        }
    }

    // MARK: Keys

    private func seal(_ d: Data, aad: String) -> Data? {
        guard let k = encKey, let box = try? AES.GCM.seal(d, using: k, authenticating: Data(aad.utf8)), let c = box.combined else { return nil }
        return Data("LB1".utf8) + c
    }

    private func open(_ d: Data, aad: String) -> Data? {
        guard let k = encKey, d.count > 3 + 12 + 16, d.prefix(3) == Data("LB1".utf8),
              let box = try? AES.GCM.SealedBox(combined: d.dropFirst(3)) else { return nil }
        return try? AES.GCM.open(box, using: k, authenticating: Data(aad.utf8))
    }

    private static func derive(_ key: Data, _ label: String) -> SymmetricKey {
        SymmetricKey(data: Data(HMAC<SHA256>.authenticationCode(for: Data(label.utf8), using: SymmetricKey(data: key))))
    }

    static func b64url(_ d: Data) -> String {
        d.base64EncodedString().replacingOccurrences(of: "+", with: "-").replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
    }

    private static let account = "cloud-key"
    private static let service = "io.github.ronanime-arch.LiteBro.cloud"

    /// The key of the code, made the first time: the full access for Claude takes its secrets from it too
    static func key() -> Data { storedKey() ?? newKey() }

    /// The code without starting anything: what Claude keeps
    static func code(relay: String) -> String {
        "litebro-cloud:" + relay.trimmingCharacters(in: .whitespaces).trimmingCharacters(in: CharacterSet(charactersIn: "/"))
            + "/#" + b64url(key())
    }

    /// The key stays in the keychain (this device only): the same code works until «Новый код»
    private static func storedKey() -> Data? {
        let q: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service,
                                kSecAttrAccount as String: account, kSecReturnData as String: true]
        var out: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let d = out as? Data, d.count == 32 else { return nil }
        return d
    }

    private static func newKey() -> Data {
        var b = [UInt8](repeating: 0, count: 32)
        _ = SecRandomCopyBytes(kSecRandomDefault, b.count, &b)
        let d = Data(b)
        deleteKey()
        let add: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service,
                                  kSecAttrAccount as String: account, kSecValueData as String: d,
                                  kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly]
        SecItemAdd(add as CFDictionary, nil)
        return d
    }

    static func deleteKey() {
        let q: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service,
                                kSecAttrAccount as String: account]
        SecItemDelete(q as CFDictionary)
    }
}

/// Answers of the phone's own servers as they are: a folder without "/" answers 301, and the session follows it
private final class NoRedirects: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

/// «Работать в фоне»: silent sound keeps LiteBro running when it leaves the screen or the phone locks, so the
/// session still reaches it (the app has the audio background mode). Only while the cloud access is on.
final class KeepAwake {
    static let shared = KeepAwake()
    private var player: AVAudioPlayer?
    private var observer: NSObjectProtocol?

    var on: Bool { player?.isPlaying == true }

    /// Prefs: on unless the person switched it off
    static var wanted: Bool {
        get { UserDefaults.standard.object(forKey: "cloudBackground") as? Bool ?? true }
        set { UserDefaults.standard.set(newValue, forKey: "cloudBackground") }
    }

    func update() {
        if CloudRelay.shared.running && Self.wanted { start() } else { stop() }
    }

    private func start() {
        if player?.isPlaying == true { return }
        let s = AVAudioSession.sharedInstance()
        try? s.setCategory(.playback, mode: .default, options: [.mixWithOthers])
        try? s.setActive(true)
        if player == nil {
            player = try? AVAudioPlayer(data: Self.silence())
            player?.numberOfLoops = -1
            player?.volume = 0
        }
        player?.play()
        if observer == nil {
            // A call or another app's sound stops it: play again when it is over
            observer = NotificationCenter.default.addObserver(forName: AVAudioSession.interruptionNotification, object: nil, queue: .main) { [weak self] n in
                guard let raw = n.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt,
                      AVAudioSession.InterruptionType(rawValue: raw) == .ended else { return }
                self?.player?.play()
            }
        }
    }

    private func stop() {
        player?.stop()
        player = nil
        if let o = observer { NotificationCenter.default.removeObserver(o) }
        observer = nil
    }

    /// One second of silence as WAV: 8 kHz, 16 bits, mono
    private static func silence() -> Data {
        let samples = 8000, bytes = samples * 2
        var d = Data()
        func u32(_ v: Int) { var x = UInt32(v).littleEndian; d.append(Data(bytes: &x, count: 4)) }
        func u16(_ v: Int) { var x = UInt16(v).littleEndian; d.append(Data(bytes: &x, count: 2)) }
        d.append(Data("RIFF".utf8)); u32(36 + bytes); d.append(Data("WAVE".utf8))
        d.append(Data("fmt ".utf8)); u32(16); u16(1); u16(1); u32(8000); u32(16000); u16(2); u16(16)
        d.append(Data("data".utf8)); u32(bytes)
        d.append(Data(count: bytes))
        return d
    }
}
