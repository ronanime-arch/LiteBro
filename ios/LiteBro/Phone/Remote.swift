import UIKit
import WebKit

/// Test commands from the computer through the files address, `POST /<secret>/_remote/<name>` with JSON in and out:
/// `state` (the current tab), `open` {url, newTab?}, `js` {code} (the body of an async function in the page's
/// world, its `return` comes back), `click` {x, y} (a UIKit control at 0…1 of the window). So the computer
/// tests sites on the phone without taps. Also `probe` {url, parts?, features?} (a test tab, see `Probe`),
/// `features` (WebKit's switches by name), `closeOthers` (only the tab on the screen stays) and `shot` (LiteBro's
/// screen as a JPEG, answered by `FileShare`), `claude` {do: state|open|back|tab|send|key|close, …} — the «Claude»
/// remote without taps (its SwiftUI controls are not UIKit ones). Only with «Управление касаниями» on (checked by `FileShare`).
enum Remote {
    static func run(_ name: String, _ m: [String: Any], done: @escaping (Int, String) -> Void) {
        DispatchQueue.main.async {
            switch name {
            case "state":
                done(200, json(state()))
            case "open":
                guard let s = m["url"] as? String, let u = URL(string: s), u.scheme != nil, let b = Browser.live
                else { return done(400, json(["error": "url"])) }
                if let tab = b.current, m["newTab"] as? Bool != true { tab.load(u) } else { _ = b.newTab(u) }
                done(200, json(state()))
            case "js":
                guard let code = m["code"] as? String else { return done(400, json(["error": "code"])) }
                guard let w = Browser.live?.current?.webView else { return done(409, json(["error": "no page"])) }
                // Answered once: by the page, or after the timeout when its promise never settles
                var answered = false
                let answer = { (status: Int, body: String) in
                    if answered { return }
                    answered = true
                    done(status, body)
                }
                let seconds = (m["timeout"] as? Double) ?? 20
                DispatchQueue.main.asyncAfter(deadline: .now() + seconds) { answer(504, json(["error": "timeout"])) }
                w.callAsyncJavaScript(code, arguments: [:], in: nil, in: .page) { r in
                    switch r {
                    case .success(let v): answer(200, json(["result": plain(v)]))
                    case .failure(let e): answer(200, json(["error": String(describing: e)]))
                    }
                }
            case "probe":
                // A test tab: WebKit's default web view plus the named parts of LiteBro's (see `Probe`)
                guard let s = m["url"] as? String, let u = URL(string: s), u.scheme != nil, let b = Browser.live
                else { return done(400, json(["error": "url"])) }
                // The test web view has none of LiteBro's rules unless asked: never in the localhost-only mode
                if Prefs.localOnly { return done(409, json(["error": "localhost-only mode is on"])) }
                let parts = Set(m["parts"] as? [String] ?? [])
                let unknown = parts.subtracting(Probe.parts).sorted()
                guard unknown.isEmpty, m["parts"] == nil || m["parts"] is [String]
                else { return done(400, json(["error": "parts", "unknown": unknown, "known": Probe.parts])) }
                var features: [String: Bool] = [:]
                for (k, v) in m["features"] as? [String: Any] ?? [:] {
                    // true and false only (a number or a text would be a mistake of the sender)
                    guard let n = v as? NSNumber, CFGetTypeID(n) == CFBooleanGetTypeID()
                    else { return done(400, json(["error": "features", "notBoolean": k])) }
                    features[k] = n.boolValue
                }
                let (w, applied) = Probe.webView(b, parts: parts, features: features)
                let missing = features.keys.filter { !applied.contains($0) }.sorted()
                if !missing.isEmpty { return done(400, json(["error": "features", "unknown": missing])) }
                b.probeTab(u, w)
                var answer = state()
                answer["parts"] = parts.sorted()
                answer["features"] = applied
                done(200, json(answer))
            case "features":
                done(200, json(Probe.features(in: Browser.live?.current?.webView?.configuration.preferences ?? WKPreferences())))
            case "closeOthers":
                guard let b = Browser.live else { return done(409, json(["error": "no browser"])) }
                b.closeOthers()
                done(200, json(state()))
            case "claude":
                guard let b = Browser.live else { return done(409, json(["error": "no browser"])) }
                claude(b, m) { done($0, json($1)) }
            case "click":
                guard let x = m["x"] as? Double, let y = m["y"] as? Double else { return done(400, json(["error": "x, y"])) }
                done(200, Touch.click(x: min(max(x, 0), 1), y: min(max(y, 0), 1)))
            default:
                done(404, json(["error": "unknown command"]))
            }
        }
    }

    /// The windows of LiteBro as they are on the screen, one over another (menus and alerts have their own)
    static func shot() -> Data? {
        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        // The scene in use (an iPad may hold several)
        guard let scene = scenes.first(where: { $0.activationState == .foregroundActive }) ?? scenes.first else { return nil }
        let windows = scene.windows
            .filter { !$0.isHidden && $0.alpha > 0 }.sorted { $0.windowLevel.rawValue < $1.windowLevel.rawValue }
        guard let first = windows.first else { return nil }
        let format = UIGraphicsImageRendererFormat()
        format.scale = 2
        let image = UIGraphicsImageRenderer(bounds: first.screen.bounds, format: format).image { _ in
            for w in windows { w.drawHierarchy(in: w.frame, afterScreenUpdates: false) }
        }
        return image.jpegData(compressionQuality: 0.6)
    }

    /// What the current tab shows
    private static func state() -> [String: Any] {
        guard let b = Browser.live else { return ["error": "no browser"] }
        let t = b.current
        return ["url": t?.url?.absoluteString ?? "", "title": t?.title ?? "", "loading": t?.isLoading ?? false,
                "tabs": b.tabs.count, "page": t?.webView != nil]
    }

    /// The «Claude» remote, driven from the computer. `do`: `state`, `open` {host?: name}, `back`, `tab` {tab: claude|
    /// terminal|admin}, `send` {text} (as typed), `key` {key: esc|enter|tab|up|down|left|right|ctrl-c}, `paste` {text},
    /// `close`. The answer is the remote's state, a moment after the action.
    private static func claude(_ b: Browser, _ m: [String: Any], done: @escaping (Int, [String: Any]) -> Void) {
        let link = { b.current?.claude }
        switch m["do"] as? String ?? "state" {
        case "state":
            break
        case "open":
            let hosts = SSHStore.shared.hosts
            let name = m["host"] as? String
            guard let h = hosts.first(where: { name == nil ? $0.claudeTile : $0.name == name }) ?? (name == nil ? hosts.first : nil)
            else { return done(404, ["error": "no such server", "servers": hosts.map(\.name)]) }
            b.openClaude(at: h.id)
        case "back":
            guard let t = b.current, t.claudeHost != nil else { return done(409, ["error": "not on the Claude tab"]) }
            b.back(from: t)
        case "close":
            guard let t = b.current, t.claudeHost != nil else { return done(409, ["error": "not on the Claude tab"]) }
            b.close(t)
        case "tab":
            guard let l = link() else { return done(409, ["error": "not on the Claude tab"]) }
            switch m["tab"] as? String {
            case "claude": l.tab = .claude
            case "terminal": l.tab = .terminal
            case "admin": l.tab = .admin
            default: return done(400, ["error": "tab: claude|terminal|admin"])
            }
        case "send", "paste":
            guard let l = link() else { return done(409, ["error": "not on the Claude tab"]) }
            guard let t = m["text"] as? String else { return done(400, ["error": "text"]) }
            if m["do"] as? String == "paste" { l.term.paste(t) } else { l.term.send(t) }
        case "key":
            guard let l = link() else { return done(409, ["error": "not on the Claude tab"]) }
            let keys = ["esc": "\u{1b}", "enter": "\r", "tab": "\t", "up": "\u{1b}[A", "down": "\u{1b}[B",
                        "left": "\u{1b}[D", "right": "\u{1b}[C", "ctrl-c": "\u{03}"]
            guard let k = (m["key"] as? String).flatMap({ keys[$0] }) else { return done(400, ["error": "key", "known": keys.keys.sorted()]) }
            l.term.send(k)
        default:
            return done(400, ["error": "do: state|open|back|tab|send|paste|key|close"])
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.6) { done(200, claudeState(b)) }
    }

    private static func claudeState(_ b: Browser) -> [String: Any] {
        var o: [String: Any] = ["tabs": b.tabs.count, "claudeTabs": b.tabs.filter { $0.claudeHost != nil }.count]
        guard let t = b.current else { return o }
        o["onClaude"] = t.claudeHost != nil
        if t.claudeHost == nil { o["url"] = t.url?.absoluteString ?? "" }
        guard let l = t.claude else { return o }
        let term: String
        switch l.term.state {
        case .idle: term = "idle"
        case .asking: term = "asking"
        case .connecting: term = "connecting"
        case .open: term = "open"
        case .closed(let why): term = "closed" + (why.map { ": " + $0 } ?? "")
        }
        o["term"] = term
        o["host"] = l.term.host.name
        o["tab"] = String(describing: l.tab)
        o["keyboardUp"] = l.term.keyboardUp
        o["inHistory"] = l.term.view.inHistory
        o["note"] = l.term.note ?? ""
        o["pi"] = l.pi.connected
        o["piError"] = l.pi.error ?? ""
        o["kitMissing"] = l.pi.missing
        o["kitOutdated"] = l.pi.outdated
        if let s = l.pi.status {
            o["repos"] = s.repos.map(\.name)
            if let c = s.current {
                o["session"] = c.session
                o["windows"] = c.windows.map { ["index": $0.index, "name": $0.name, "active": $0.active, "state": $0.state ?? ""] }
            }
        }
        let term0 = l.term.view.getTerminal()
        o["size"] = [term0.cols, term0.rows]
        o["mouseMode"] = String(describing: term0.mouseMode)
        o["openedFrom"] = t.openedFrom.flatMap { id in b.tabs.first { $0.id == id }?.url?.absoluteString } ?? ""
        return o
    }

    /// A value of the page as JSON can carry it (dates, nodes and the like become text)
    private static func plain(_ v: Any) -> Any {
        JSONSerialization.isValidJSONObject(["v": v]) ? v : String(describing: v)
    }

    private static func json(_ o: Any) -> String {
        guard JSONSerialization.isValidJSONObject(o),
              let d = try? JSONSerialization.data(withJSONObject: o, options: [.fragmentsAllowed]) else { return "{}" }
        return String(decoding: d, as: UTF8.self)
    }

    /// Whether TrollStore, and not the system Magnifier, opens this `apple-magnifier://` command: both may own
    /// the scheme. LaunchServices' list of the apps for a URL, private API; unknown means no.
    static func trollStoreTakes(_ url: URL) -> Bool {
        guard let cls = NSClassFromString("LSApplicationWorkspace") as? NSObject.Type,
              let ws = cls.value(forKey: "defaultWorkspace") as? NSObject else { return false }
        let sel = NSSelectorFromString("applicationsAvailableForOpeningURL:")
        guard ws.responds(to: sel),
              let apps = ws.perform(sel, with: url)?.takeUnretainedValue() as? [NSObject] else { return false }
        let ids = apps.compactMap { $0.value(forKey: "bundleIdentifier") as? String }
        // The first is the one iOS opens
        return ids.first?.lowercased().contains("trollstore") ?? false
    }
}
