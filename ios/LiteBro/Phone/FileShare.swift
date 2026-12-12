import Foundation
import LocalAuthentication
import UIKit
import UniformTypeIdentifiers

/// «Файлы для ПК»: the phone's files over Wi-Fi, after Face ID, for a while. WebDAV (a network folder in
/// Windows Explorer) and a page for any browser, at http://<phone>:<port>/<secret>/. With the rights of
/// TrollStore (no sandbox) the phone's whole user storage, else the Documents folder of LiteBro.
final class FileShare: ObservableObject {
    static let shared = FileShare()
    static let port = 8080
    /// Tried in turn when 8080 is taken (another LiteBro build sharing too); 8081 is the screen's
    static let ports = [8080] + Array(8082...8089)

    @Published private(set) var running = false
    @Published private(set) var url: String?
    @Published private(set) var until: Date?
    @Published var error: String?
    /// The bound port and the secret, for the cloud relay that asks this server at 127.0.0.1
    private(set) var port: Int?
    private(set) var token: String?

    /// The phone's storage when the sandbox lets it be read, else the app's own Documents
    let root: URL
    let wholePhone: Bool

    private var server: MiniHTTP?
    private var timer: Timer?

    private init() {
        let mobile = URL(fileURLWithPath: "/var/mobile")
        if (try? FileManager.default.contentsOfDirectory(atPath: "/var/mobile/Media")) != nil {
            root = mobile
            wholePhone = true
        } else {
            root = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
            wholePhone = false
        }
        // LiteBro off the screen takes no more requests: a virtual keyboard left attached would keep the
        // on-screen keyboard hidden in every app
        NotificationCenter.default.addObserver(forName: UIApplication.didEnterBackgroundNotification, object: nil, queue: nil) { _ in
            VirtualHID.off()
        }
    }

    /// Face ID (or the passcode) first; a new secret every time, so an old address stops working
    /// `cloud`: also through the relay for a session in the cloud (see `CloudRelay`), and then without Wi-Fi too
    func start(minutes: Int, readOnly: Bool, cloud: String? = nil) {
        let ctx = LAContext()
        ctx.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: L("Открыть файлы телефона для компьютера")) { ok, _ in
            DispatchQueue.main.async {
                guard ok else { return }
                if !(cloud != nil && self.running) { self.run(minutes: minutes, readOnly: readOnly, cloud: cloud != nil) }
                if let relay = cloud, self.running { CloudRelay.shared.start(relay: relay) }
            }
        }
    }

    /// Without asking: the caller (`ClaudeAccess`) has asked Face ID itself. `token`: a fixed secret instead of a new one
    func run(minutes: Int, readOnly: Bool, cloud: Bool, token fixed: String? = nil) {
        stop()
        // Through the cloud the server is asked at 127.0.0.1: the mobile network is enough
        guard let ip = MiniHTTP.address() ?? (cloud ? "127.0.0.1" : nil) else {
            error = L("Телефон не подключён к сети Wi-Fi.")
            return
        }
        let token = fixed ?? MiniHTTP.token()
        let s = MiniHTTP()
        let root = self.root
        do {
            var bound: Int?
            for p in Self.ports {
                do {
                    bound = try s.start(port: p) { DAVHandler(root: root, token: token, readOnly: readOnly) }
                    break
                } catch MiniHTTP.Failure.portInUse {
                    continue
                }
            }
            guard let port = bound else {
                // Every port is held, most likely by another LiteBro build (Debug) sharing its files
                error = L("Порты 8080–8089 заняты. Скорее всего, доступ с ПК уже включён в другой сборке LiteBro (например, Debug): выключите его там или закройте её.")
                return
            }
            server = s
            self.port = port
            self.token = token
            url = "http://\(ip):\(port)/\(token)/"
            running = true
            error = nil
            UIApplication.shared.isIdleTimerDisabled = true // a locked phone stops the server
            if minutes > 0 {
                let end = Date().addingTimeInterval(TimeInterval(minutes * 60))
                until = end
                timer = Timer.scheduledTimer(withTimeInterval: TimeInterval(minutes * 60), repeats: false) { [weak self] _ in self?.stop() }
            } else {
                until = nil
            }
        } catch {
            self.error = L("Не удалось открыть порт") + ": \(error)"
        }
    }

    func stop() {
        if CloudRelay.shared.running { CloudRelay.shared.stop() }
        // The time of the full access for Claude is the files' time: everything else goes with them
        ClaudeAccess.shared.filesStopped()
        port = nil
        token = nil
        timer?.invalidate()
        timer = nil
        server?.stop()
        server = nil
        VirtualHID.off()
        running = false
        url = nil
        until = nil
        UIApplication.shared.isIdleTimerDisabled = false
    }
}

/// One connection: WebDAV for Explorer, plain GET with a page for browsers. The secret is the first
/// part of every path; anything else is "not found".
private final class DAVHandler: HTTPHandler {
    private let root: URL
    private let rootPath: String
    private let token: String
    private let readOnly: Bool
    private var upload: (handle: FileHandle, temp: URL, target: URL)?
    private var body = Data()
    private static let work = DispatchQueue(label: "litebro.files", qos: .userInitiated, attributes: .concurrent)

    init(root: URL, token: String, readOnly: Bool) {
        self.root = root
        rootPath = root.resolvingSymlinksInPath().standardizedFileURL.path
        self.token = token
        self.readOnly = readOnly
    }

    deinit {
        // The connection ended in the middle of an upload: its piece is not left beside the target
        if let u = upload {
            try? u.handle.close()
            try? FileManager.default.removeItem(at: u.temp)
        }
    }

    // MARK: Paths

    /// The file of a request path, only inside the shared folder; nil for a wrong secret or a way out
    private func file(_ uri: String) -> (url: URL, rel: [String])? {
        let path = String(uri.split(separator: "?", maxSplits: 1, omittingEmptySubsequences: false).first ?? "")
        var parts = path.split(separator: "/").map { String($0).removingPercentEncoding ?? String($0) }
        guard parts.first == token else { return nil }
        parts.removeFirst()
        if parts.contains(where: { $0 == ".." || $0 == "." || $0.contains("\0") }) { return nil }
        let url = parts.reduce(root) { $0.appendingPathComponent($1) }
        // Through a link nothing outside the folder
        // (for a new file its folder is checked: the nearest one that is there)
        var there = url
        while !FileManager.default.fileExists(atPath: there.path), there.pathComponents.count > 1 {
            there = there.deletingLastPathComponent()
        }
        let real = there.resolvingSymlinksInPath().standardizedFileURL.path
        if !(real == rootPath || real.hasPrefix(rootPath + "/")) { return nil }
        return (url, parts)
    }

    /// Whether the path goes through a link before its last part. Reading through a link is fine; a change is
    /// not: a program that empties a folder file by file before removing it (Explorer does) would, given a
    /// linked folder, empty the folder the link leads to. The link itself (the last part) can be removed.
    private func throughLink(_ f: (url: URL, rel: [String])) -> Bool {
        var u = root
        for part in f.rel.dropLast() {
            u.appendPathComponent(part)
            if (try? FileManager.default.destinationOfSymbolicLink(atPath: u.path)) != nil { return true }
        }
        return false
    }

    /// The addresses that are commands, not files
    private func isCommand(_ uri: String) -> Bool {
        let path = String(uri.split(separator: "?").first ?? "")
        return path == "/\(token)/_touch" || path.hasPrefix("/\(token)/_remote/")
    }

    private func href(_ rel: [String], dir: Bool) -> String {
        var allowed = CharacterSet.urlPathAllowed
        allowed.remove(charactersIn: "/?#[]@!$&'()*+,;=")
        let enc = rel.map { $0.addingPercentEncoding(withAllowedCharacters: allowed) ?? $0 }
        return "/" + ([token] + enc).joined(separator: "/") + (dir && !rel.isEmpty ? "/" : rel.isEmpty ? "/" : "")
    }

    /// Only LiteBro's own build is installed by a command from the computer: the address is sent over plain
    /// HTTP, and what TrollStore installs gets the whole phone. The iOS workflow keeps the build in a draft
    /// release (user's decision 2026-12-12: not public), so the computer asks GitHub with its token for the
    /// file LiteBro-PC-install.tipa and sends the signed address GitHub redirects to (anyone may fetch it for
    /// an hour): only such an address of a file of this repository (its id) with that name.
    static let ownBuildHost = "release-assets.githubusercontent.com"
    static let ownBuildPath = "/github-production-release-asset/1392621808/"
    static let ownBuildName = "attachment; filename=LiteBro-PC-install.tipa"

    private static func isOwnBuild(_ u: URL) -> Bool {
        guard let c = URLComponents(url: u, resolvingAgainstBaseURL: false), c.scheme == "https",
              c.host == ownBuildHost, c.port == nil, c.user == nil, c.fragment == nil,
              c.percentEncodedPath.hasPrefix(ownBuildPath),
              !c.percentEncodedPath.dropFirst(ownBuildPath.count).contains("/"),
              let query = c.percentEncodedQuery else { return false }
        // rscd: the name GitHub gives the download (form encoding: + is a space)
        let names = query.split(separator: "&").filter { $0.hasPrefix("rscd=") }.map {
            $0.dropFirst(5).replacingOccurrences(of: "+", with: " ").removingPercentEncoding
        }
        return names.count == 1 && names[0] == ownBuildName
    }

    // MARK: Request

    func onHead(_ h: HTTPRequest, _ c: HTTPConnection) {
        body = Data()
        upload = nil
        // (a PUT to a command would leave its piece behind: nothing takes it)
        if h.method == "PUT", !readOnly, !isCommand(h.uri), let f = file(h.uri), !throughLink(f) {
            let dir = f.url.deletingLastPathComponent()
            let temp = dir.appendingPathComponent(".litebro-upload-" + UUID().uuidString)
            if FileManager.default.createFile(atPath: temp.path, contents: nil),
               let handle = try? FileHandle(forWritingTo: temp) {
                upload = (handle, temp, f.url)
            }
        }
    }

    func onBody(_ d: Data, _ c: HTTPConnection) {
        if let u = upload {
            u.handle.write(d)
        } else if body.count < 1 << 20 {
            body.append(d)
        }
    }

    func onEnd(_ h: HTTPRequest, _ c: HTTPConnection) {
        let up = upload
        upload = nil
        Self.work.async { [self] in
            self.handle(h, upload: up, channel: c, keepAlive: h.keepAlive)
        }
    }

    private func handle(_ h: HTTPRequest, upload: (handle: FileHandle, temp: URL, target: URL)?,
                        channel: HTTPConnection, keepAlive: Bool) {
        let fm = FileManager.default
        // Taps from the computer, sent by the app itself: the broadcast extension's sandbox keeps it from the
        // HID event system, the app (no sandbox, TrollStore) reaches it. Only with «Управление касаниями» on.
        let path = String(h.uri.split(separator: "?").first ?? "")
        // An update from the computer: TrollStore installs the build at the given address (its own URL command),
        // then LiteBro restarts. Only with «Управление касаниями» on, as for taps.
        if path == "/\(token)/_install", h.method == "POST" {
            guard ScreenShare.control,
                  let m = (try? JSONSerialization.jsonObject(with: body)) as? [String: Any],
                  let from = m["url"] as? String, let src = URL(string: from), Self.isOwnBuild(src),
                  let enc = from.addingPercentEncoding(withAllowedCharacters: .alphanumerics),
                  let command = URL(string: "apple-magnifier://install?url=" + enc)
            else { return channel.respond(403, keepAlive: keepAlive) }
            // The system Magnifier owns this scheme too and takes it when TrollStore does not
            // (it opened with the camera on the user's phone, 2026-11-26): only when TrollStore is the one
            guard Remote.trollStoreTakes(command) else {
                return channel.respond(409, headers: [("Content-Type", "text/plain; charset=utf-8")],
                                       body: Data(L("Команду установки примет не TrollStore: включите в настройках TrollStore схему URL (URL Scheme).").utf8),
                                       keepAlive: keepAlive)
            }
            DispatchQueue.main.async { UIApplication.shared.open(command) }
            return channel.respond(202, keepAlive: keepAlive)
        }
        // Test commands from the computer (address, page JavaScript, a click on a control); only with
        // «Управление касаниями» on, as for taps, and behind the same secret
        if path.hasPrefix("/\(token)/_remote/") {
            guard ScreenShare.control else { return channel.respond(403, keepAlive: keepAlive) }
            let m = (try? JSONSerialization.jsonObject(with: body)) as? [String: Any] ?? [:]
            let name = String(path.dropFirst("/\(token)/_remote/".count))
            if name == "shot" {
                // LiteBro's own screen as a picture: its screens are checked from the computer without the
                // screen recording (which shows the whole phone and needs its own address)
                // (asked of the main thread without waiting for it here: closing the access from the main
                // thread waits for this queue, and the two would wait for each other)
                DispatchQueue.main.async {
                    guard let jpeg = Remote.shot() else { return channel.respond(409, keepAlive: keepAlive) }
                    channel.respond(200, headers: [("Content-Type", "image/jpeg"), ("Cache-Control", "no-store")],
                                    body: jpeg, keepAlive: keepAlive)
                }
                return
            }
            Remote.run(name, m) { status, json in
                channel.respond(status, headers: [("Content-Type", "application/json; charset=utf-8")],
                                body: Data(json.utf8), keepAlive: keepAlive)
            }
            return
        }
        if path == "/\(token)/_touch" {
            guard ScreenShare.control else { return channel.respond(403, keepAlive: keepAlive) }
            if h.method == "POST", let m = (try? JSONSerialization.jsonObject(with: body)) as? [String: Any] {
                if let hid = m["hid"] as? String {
                    // A virtual mouse, touch screen or keyboard: answered with what was made and sent
                    let info = VirtualHID.request(hid, m)
                    return channel.respond(200, headers: [("Content-Type", "application/json")], body: Data(info.utf8), keepAlive: keepAlive)
                }
                if let b = m["button"] as? String {
                    Touch.button(b == "side" ? 0x30 : 0x40)
                } else if let text = m["type"] as? String {
                    Touch.type(text)
                } else if let p = (m["t"] as? String).flatMap(Touch.Phase.init(rawValue:)),
                          let x = m["x"] as? Double, let y = m["y"] as? Double {
                    let o = Touch.Options(m)
                    let cx = min(max(x, 0), 1), cy = min(max(y, 0), 1)
                    if o.inApp {
                        // Answered with what happened, so a tap that does nothing says why
                        let info = DispatchQueue.main.sync { Touch.fingerInApp(p, x: o.points ? cx : x, y: o.points ? cy : y, o) }
                        return channel.respond(200, headers: [("Content-Type", "application/json")], body: Data(info.utf8), keepAlive: keepAlive)
                    }
                    Touch.finger(p, x: cx, y: cy, o)
                }
                return channel.respond(204, keepAlive: keepAlive)
            }
            let info = Touch.report
            return channel.respond(200, headers: [("Content-Type", "application/json")], body: Data(info.utf8), keepAlive: keepAlive)
        }
        guard let f = file(h.uri) else {
            if let upload { try? upload.handle.close(); try? fm.removeItem(at: upload.temp) }
            return channel.respond(404, keepAlive: keepAlive)
        }
        let writes = ["PUT", "DELETE", "MKCOL", "MOVE", "COPY", "PROPPATCH"]
        if writes.contains(h.method) && (readOnly || throughLink(f)) { return channel.respond(403, keepAlive: keepAlive) }
        var isDir: ObjCBool = false
        let exists = fm.fileExists(atPath: f.url.path, isDirectory: &isDir)

        switch h.method {
        case "OPTIONS":
            channel.respond(200, headers: [("DAV", "1, 2"), ("MS-Author-Via", "DAV"),
                                           ("Allow", "OPTIONS, GET, HEAD, PUT, DELETE, MKCOL, MOVE, COPY, PROPFIND, PROPPATCH, LOCK, UNLOCK")],
                            keepAlive: keepAlive)
        case "PROPFIND":
            guard exists else { return channel.respond(404, keepAlive: keepAlive) }
            let depth = h.header("Depth") ?? "1"
            var xml = "<?xml version=\"1.0\" encoding=\"utf-8\"?>\n<D:multistatus xmlns:D=\"DAV:\">\n"
            xml += entry(f.url, rel: f.rel)
            if isDir.boolValue && depth != "0" {
                let names = (try? fm.contentsOfDirectory(atPath: f.url.path)) ?? []
                for n in names where !n.hasPrefix(".litebro-upload-") {
                    xml += entry(f.url.appendingPathComponent(n), rel: f.rel + [n])
                }
            }
            xml += "</D:multistatus>\n"
            channel.respond(207, headers: [("Content-Type", "application/xml; charset=utf-8")],
                            body: Data(xml.utf8), keepAlive: keepAlive)
        case "PROPPATCH":
            let xml = "<?xml version=\"1.0\" encoding=\"utf-8\"?>\n<D:multistatus xmlns:D=\"DAV:\"><D:response><D:href>"
                + Self.escape(href(f.rel, dir: isDir.boolValue)) + "</D:href><D:propstat><D:prop/><D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response></D:multistatus>"
            channel.respond(207, headers: [("Content-Type", "application/xml; charset=utf-8")],
                            body: Data(xml.utf8), keepAlive: keepAlive)
        case "GET", "HEAD":
            guard exists else { return channel.respond(404, keepAlive: keepAlive) }
            if isDir.boolValue {
                if !h.uri.split(separator: "?").first!.hasSuffix("/") {
                    return channel.respond(301, headers: [("Location", href(f.rel, dir: true))], keepAlive: keepAlive)
                }
                let page = Data(listing(f.url, rel: f.rel).utf8)
                channel.respond(200, headers: [("Content-Type", "text/html; charset=utf-8"), ("Cache-Control", "no-store"),
                                               ("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self'; media-src 'self'; connect-src 'self'")],
                                body: h.method == "HEAD" ? nil : page, keepAlive: keepAlive)
            } else {
                send(f.url, head: h, channel: channel, keepAlive: keepAlive)
            }
        case "PUT":
            guard let upload else { return channel.respond(409, keepAlive: keepAlive) }
            try? upload.handle.close()
            // Never a file in place of a folder: replaceItemAt would take the folder with all it holds
            if isDir.boolValue {
                try? fm.removeItem(at: upload.temp)
                return channel.respond(405, keepAlive: keepAlive)
            }
            do {
                let had = fm.fileExists(atPath: upload.target.path)
                if had { _ = try fm.replaceItemAt(upload.target, withItemAt: upload.temp) } else { try fm.moveItem(at: upload.temp, to: upload.target) }
                channel.respond(had ? 204 : 201, keepAlive: keepAlive)
            } catch {
                try? fm.removeItem(at: upload.temp)
                channel.respond(403, keepAlive: keepAlive)
            }
        case "DELETE":
            guard exists, !f.rel.isEmpty else { return channel.respond(exists ? 403 : 404, keepAlive: keepAlive) }
            do { try fm.removeItem(at: f.url); channel.respond(204, keepAlive: keepAlive) }
            catch { channel.respond(403, keepAlive: keepAlive) }
        case "MKCOL":
            if exists { return channel.respond(405, keepAlive: keepAlive) }
            do { try fm.createDirectory(at: f.url, withIntermediateDirectories: false); channel.respond(201, keepAlive: keepAlive) }
            catch { channel.respond(409, keepAlive: keepAlive) }
        case "MOVE", "COPY":
            guard exists, !f.rel.isEmpty, let d = h.header("Destination"),
                  let path = URLComponents(string: d)?.percentEncodedPath ?? Optional(d), let to = file(path) else {
                return channel.respond(400, keepAlive: keepAlive)
            }
            if throughLink(to) { return channel.respond(403, keepAlive: keepAlive) }
            let overwrite = h.header("Overwrite")?.uppercased() != "F"
            let had = fm.fileExists(atPath: to.url.path)
            if had && !overwrite { return channel.respond(412, keepAlive: keepAlive) }
            do {
                if had { try fm.removeItem(at: to.url) }
                if h.method == "MOVE" { try fm.moveItem(at: f.url, to: to.url) } else { try fm.copyItem(at: f.url, to: to.url) }
                channel.respond(had ? 204 : 201, keepAlive: keepAlive)
            } catch {
                channel.respond(409, keepAlive: keepAlive)
            }
        case "LOCK":
            // Explorer writes only with a lock; one person, one computer: every lock is granted
            let lock = "opaquelocktoken:" + UUID().uuidString
            let xml = "<?xml version=\"1.0\" encoding=\"utf-8\"?>\n<D:prop xmlns:D=\"DAV:\"><D:lockdiscovery><D:activelock>"
                + "<D:locktype><D:write/></D:locktype><D:lockscope><D:exclusive/></D:lockscope><D:depth>0</D:depth>"
                + "<D:timeout>Second-3600</D:timeout><D:locktoken><D:href>\(lock)</D:href></D:locktoken>"
                + "</D:activelock></D:lockdiscovery></D:prop>"
            channel.respond(200, headers: [("Content-Type", "application/xml; charset=utf-8"), ("Lock-Token", "<\(lock)>")],
                            body: Data(xml.utf8), keepAlive: keepAlive)
        case "UNLOCK":
            channel.respond(204, keepAlive: keepAlive)
        default:
            channel.respond(405, keepAlive: keepAlive)
        }
    }

    // MARK: Answers

    private static let httpDate: DateFormatter = {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.timeZone = TimeZone(identifier: "GMT")
        f.dateFormat = "EEE, dd MMM yyyy HH:mm:ss 'GMT'"
        return f
    }()

    static func escape(_ s: String) -> String {
        s.replacingOccurrences(of: "&", with: "&amp;").replacingOccurrences(of: "<", with: "&lt;")
            .replacingOccurrences(of: ">", with: "&gt;").replacingOccurrences(of: "\"", with: "&quot;")
    }

    private static func type(_ url: URL) -> String {
        UTType(filenameExtension: url.pathExtension)?.preferredMIMEType ?? "application/octet-stream"
    }

    /// The attributes of what a path leads to. attributesOfItem describes a link itself: a linked folder
    /// would be listed as a file, and a linked file would be sent cut to the length of the link.
    /// A link that leaves the shared folder stays the link it is: nothing is told of what is outside.
    private func attributes(_ url: URL) -> [FileAttributeKey: Any] {
        let real = url.resolvingSymlinksInPath().standardizedFileURL.path
        let inside = real == rootPath || real.hasPrefix(rootPath + "/")
        return (try? FileManager.default.attributesOfItem(atPath: inside ? real : url.path)) ?? [:]
    }

    private func entry(_ url: URL, rel: [String]) -> String {
        let a = attributes(url)
        let dir = (a[.type] as? FileAttributeType) == .typeDirectory
        let size = (a[.size] as? NSNumber)?.int64Value ?? 0
        let mod = a[.modificationDate] as? Date ?? Date()
        let made = a[.creationDate] as? Date ?? mod
        var x = "<D:response><D:href>" + Self.escape(href(rel, dir: dir)) + "</D:href><D:propstat><D:prop>"
        x += "<D:displayname>" + Self.escape(rel.last ?? "") + "</D:displayname>"
        x += dir ? "<D:resourcetype><D:collection/></D:resourcetype>"
                 : "<D:resourcetype/><D:getcontentlength>\(size)</D:getcontentlength><D:getcontenttype>\(Self.type(url))</D:getcontenttype>"
        x += "<D:getlastmodified>" + Self.httpDate.string(from: mod) + "</D:getlastmodified>"
        x += "<D:creationdate>" + ISO8601DateFormatter().string(from: made) + "</D:creationdate>"
        x += "<D:supportedlock><D:lockentry><D:lockscope><D:exclusive/></D:lockscope><D:locktype><D:write/></D:locktype></D:lockentry></D:supportedlock>"
        x += "</D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>\n"
        return x
    }

    /// A file in pieces, with Range for video in the browser; the next piece waits for the network
    private func send(_ url: URL, head h: HTTPRequest, channel: HTTPConnection, keepAlive: Bool) {
        guard let handle = try? FileHandle(forReadingFrom: url) else { return channel.respond(403, keepAlive: keepAlive) }
        defer { try? handle.close() }
        let attrs = attributes(url)
        let size = (attrs[.size] as? NSNumber)?.int64Value ?? 0
        var start: Int64 = 0, end = size - 1, partial = false
        if let r = h.header("Range"), r.hasPrefix("bytes="), !r.contains(",") {
            let p = r.dropFirst(6).split(separator: "-", omittingEmptySubsequences: false).map(String.init)
            if p.count == 2 {
                if p[0].isEmpty, let n = Int64(p[1]) { start = max(0, size - n) }
                else if let a = Int64(p[0]) { start = a; if let b = Int64(p[1]) { end = min(b, size - 1) } }
                partial = true
            }
        }
        if size > 0 && (start > end || start >= size) {
            return channel.respond(416, headers: [("Content-Range", "bytes */\(size)")], keepAlive: keepAlive)
        }
        let length = size == 0 ? 0 : end - start + 1
        // A file of the phone is shown, never run: a saved web page opened by this address would otherwise act
        // with the address's secret (read and delete the other files). Only what can carry script: a PDF or
        // a video in such a sandbox would not open in Chrome and Edge.
        let mime = Self.type(url)
        let scripted = ["html", "xml", "svg"].contains { mime.contains($0) }
        var headers = [("Content-Type", mime), ("Content-Length", String(length)), ("Accept-Ranges", "bytes"),
                       ("X-Content-Type-Options", "nosniff"),
                       ("Last-Modified", Self.httpDate.string(from: attrs[.modificationDate] as? Date ?? Date()))]
        if scripted { headers.append(("Content-Security-Policy", "sandbox")) }
        if partial { headers.append(("Content-Range", "bytes \(start)-\(end)/\(size)")) }
        if !keepAlive { headers.append(("Connection", "close")) }
        channel.sendHead(partial ? 206 : 200, headers: headers)
        if h.method == "GET" && length > 0 {
            try? handle.seek(toOffset: UInt64(start))
            var left = length
            while left > 0 && channel.isActive {
                let piece = handle.readData(ofLength: Int(min(left, 256 * 1024)))
                if piece.isEmpty { break }
                left -= Int64(piece.count)
                channel.sendAndWait(piece)
            }
        }
        channel.finish(keepAlive: keepAlive)
    }

    /// The page of a folder: files, upload, new folder and delete (unless read-only)
    private func listing(_ dir: URL, rel: [String]) -> String {
        let fm = FileManager.default
        let names = ((try? fm.contentsOfDirectory(atPath: dir.path)) ?? []).filter { !$0.hasPrefix(".litebro-upload-") }
        var rows: [(name: String, dir: Bool, size: Int64, date: Date)] = []
        for n in names {
            let a = attributes(dir.appendingPathComponent(n))
            rows.append((n, (a[.type] as? FileAttributeType) == .typeDirectory, (a[.size] as? NSNumber)?.int64Value ?? 0,
                         a[.modificationDate] as? Date ?? .distantPast))
        }
        rows.sort { $0.dir != $1.dir ? $0.dir : $0.name.localizedStandardCompare($1.name) == .orderedAscending }
        let df = DateFormatter()
        df.dateFormat = "yyyy-MM-dd HH:mm"
        let bf = ByteCountFormatter()
        var crumbs = "<a href=\"" + href([], dir: true) + "\">" + Self.escape(L("Телефон")) + "</a>"
        for i in rel.indices {
            crumbs += " / <a href=\"" + href(Array(rel[...i]), dir: true) + "\">" + Self.escape(rel[i]) + "</a>"
        }
        var list = ""
        if !rel.isEmpty { list += "<tr><td><a href=\"../\">..</a></td><td></td><td></td><td></td></tr>" }
        for r in rows {
            let link = href(rel + [r.name], dir: r.dir)
            list += "<tr><td><a href=\"\(link)\">" + (r.dir ? "📁 " : "") + Self.escape(r.name) + "</a></td>"
            list += "<td class=n>" + (r.dir ? "" : bf.string(fromByteCount: r.size)) + "</td><td class=n>" + df.string(from: r.date) + "</td>"
            list += readOnly ? "<td></td>" : "<td><button data-del=\"\(link)\">✕</button></td>"
            list += "</tr>"
        }
        let tools = readOnly ? "" : """
        <p class=tools><label class=btn>\(Self.escape(L("Загрузить файлы")))<input type=file multiple hidden id=up></label>
        <button id=mk>\(Self.escape(L("Новая папка")))</button> <span id=st></span></p>
        """
        let script = readOnly ? "" : """
        <script>
        const st = document.getElementById("st");
        document.getElementById("up").onchange = async e => {
          for (const f of e.target.files) {
            st.textContent = f.name + "…";
            const r = await fetch(encodeURIComponent(f.name), { method: "PUT", body: f });
            if (!r.ok) { st.textContent = f.name + ": " + r.status; return; }
          }
          location.reload();
        };
        document.getElementById("mk").onclick = async () => {
          const n = prompt("\(L("Имя папки"))");
          if (n) { await fetch(encodeURIComponent(n) + "/", { method: "MKCOL" }); location.reload(); }
        };
        for (const b of document.querySelectorAll("[data-del]")) b.onclick = async () => {
          if (!confirm("\(L("Удалить"))?\\n" + decodeURIComponent(b.dataset.del))) return;
          const r = await fetch(b.dataset.del, { method: "DELETE" });
          if (r.ok) location.reload(); else st.textContent = r.status;
        };
        </script>
        """
        return """
        <!doctype html><html><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
        <title>\(Self.escape(rel.last ?? L("Телефон")))</title>
        <style>
        :root { color-scheme: light dark; } body { font: 14px system-ui, sans-serif; margin: 16px; }
        table { border-collapse: collapse; width: 100%; } td { padding: 5px 8px; border-bottom: 1px solid rgba(127,127,127,.25); }
        td.n { color: gray; white-space: nowrap; text-align: right; } a { text-decoration: none; }
        button, .btn { font: inherit; padding: 4px 10px; border: 1px solid rgba(127,127,127,.5); border-radius: 6px; background: none; cursor: pointer; }
        </style></head><body>
        <h3>\(crumbs)</h3>\(tools)
        <table>\(list)</table>\(script)
        </body></html>
        """
    }
}
