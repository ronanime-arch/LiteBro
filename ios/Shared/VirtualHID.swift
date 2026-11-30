import Foundation

/// Devices that iOS takes for hardware: a mouse, a touch screen, a keyboard, media keys. The kernel makes them
/// from a report descriptor (IOHIDUserDevice of IOKit, private API; the entitlement
/// `com.apple.hid.manager.user-access-device`, which TrollStore keeps), and what the computer sends becomes
/// their reports. iOS then does what it does with hardware: on an iPhone a mouse moves the pointer of
/// AssistiveTouch and its button is a tap wherever the pointer is, in any app; a keyboard types and has
/// Cmd+H and Cmd+Space. The way remote-control products drive an iPhone, with a Bluetooth mouse played by the
/// computer; here the mouse is made on the phone itself (the open project icli does the same).
/// Nothing of this was run on a device when it was written: every request is answered with what was made and
/// what the kernel said, so the working way is found from the computer.
enum VirtualHID {
    enum Kind: String, CaseIterable {
        case mouse      // absolute: the pointer goes to the place the report names
        case relative   // an ordinary mouse: steps, buttons, a wheel
        case touch      // a touch screen with one finger
        case keyboard
        case consumer   // system and media keys: Home, power, volume

        /// The name iOS shows (AssistiveTouch lists pointer devices by it)
        var product: String {
            switch self {
            case .mouse: return "LiteBro Pointer"
            case .relative: return "LiteBro Mouse"
            case .touch: return "LiteBro Touch"
            case .keyboard: return "LiteBro Keyboard"
            case .consumer: return "LiteBro Keys"
            }
        }

        var productID: Int { 0x7650 + (Kind.allCases.firstIndex(of: self) ?? 0) }

        /// Usage page and usage of the top collection
        var usage: (Int, Int) {
            switch self {
            case .mouse, .relative: return (0x01, 0x02)
            case .touch: return (0x0D, 0x04)
            case .keyboard: return (0x01, 0x06)
            case .consumer: return (0x0C, 0x01)
            }
        }

        /// The report descriptor. No report ids, no output or feature reports: the system then never asks the
        /// device for anything, and nobody here would answer.
        var descriptor: [UInt8] {
            switch self {
            case .mouse:
                // 7 bytes: buttons, X and Y (0…32767 of the screen), wheel, pan
                return [0x05, 0x01, 0x09, 0x02, 0xA1, 0x01,         // Generic Desktop, Mouse, Application
                        0x09, 0x01, 0xA1, 0x00,                     //   Pointer, Physical
                        0x05, 0x09, 0x19, 0x01, 0x29, 0x03,         //     buttons 1…3
                        0x15, 0x00, 0x25, 0x01, 0x95, 0x03, 0x75, 0x01, 0x81, 0x02,
                        0x95, 0x01, 0x75, 0x05, 0x81, 0x03,         //     5 bits of padding
                        0x05, 0x01, 0x09, 0x30, 0x09, 0x31,         //     X, Y
                        0x15, 0x00, 0x26, 0xFF, 0x7F, 0x75, 0x10, 0x95, 0x02, 0x81, 0x02,   // absolute
                        0x09, 0x38,                                 //     wheel
                        0x15, 0x81, 0x25, 0x7F, 0x75, 0x08, 0x95, 0x01, 0x81, 0x06,         // relative
                        0x05, 0x0C, 0x0A, 0x38, 0x02, 0x81, 0x06,   //     Consumer, AC Pan
                        0xC0, 0xC0]
            case .relative:
                // 6 bytes: buttons, dX and dY (16 bits each), wheel
                return [0x05, 0x01, 0x09, 0x02, 0xA1, 0x01,
                        0x09, 0x01, 0xA1, 0x00,
                        0x05, 0x09, 0x19, 0x01, 0x29, 0x03,
                        0x15, 0x00, 0x25, 0x01, 0x95, 0x03, 0x75, 0x01, 0x81, 0x02,
                        0x95, 0x01, 0x75, 0x05, 0x81, 0x03,
                        0x05, 0x01, 0x09, 0x30, 0x09, 0x31,
                        0x16, 0x01, 0x80, 0x26, 0xFF, 0x7F, 0x75, 0x10, 0x95, 0x02, 0x81, 0x06,
                        0x09, 0x38,
                        0x15, 0x81, 0x25, 0x7F, 0x75, 0x08, 0x95, 0x01, 0x81, 0x06,
                        0xC0, 0xC0]
            case .touch:
                // 6 bytes: tip switch and in range, the contact's number, X and Y
                return [0x05, 0x0D, 0x09, 0x04, 0xA1, 0x01,         // Digitizer, Touch Screen, Application
                        0x09, 0x22, 0xA1, 0x02,                     //   Finger, Logical
                        0x09, 0x42, 0x09, 0x32,                     //     Tip Switch, In Range
                        0x15, 0x00, 0x25, 0x01, 0x75, 0x01, 0x95, 0x02, 0x81, 0x02,
                        0x95, 0x06, 0x81, 0x03,                     //     6 bits of padding
                        0x09, 0x51,                                 //     Contact Identifier
                        0x25, 0x7F, 0x75, 0x08, 0x95, 0x01, 0x81, 0x02,
                        0x05, 0x01, 0x09, 0x30, 0x09, 0x31,         //     X, Y
                        0x26, 0xFF, 0x7F, 0x75, 0x10, 0x95, 0x02, 0x81, 0x02,
                        0xC0, 0xC0]
            case .keyboard:
                // 8 bytes, as a boot keyboard: modifiers, a spare byte, six keys. No lights: see above.
                return [0x05, 0x01, 0x09, 0x06, 0xA1, 0x01,
                        0x05, 0x07, 0x19, 0xE0, 0x29, 0xE7,         //   the eight modifiers, a bit each
                        0x15, 0x00, 0x25, 0x01, 0x75, 0x01, 0x95, 0x08, 0x81, 0x02,
                        0x95, 0x01, 0x75, 0x08, 0x81, 0x03,
                        0x95, 0x06, 0x75, 0x08, 0x15, 0x00, 0x26, 0xFF, 0x00,
                        0x05, 0x07, 0x19, 0x00, 0x2A, 0xFF, 0x00, 0x81, 0x00,
                        0xC0]
            case .consumer:
                // 2 bytes: the usage of the key held, 0 for none. Up to 0x29C: the one after is the Globe key,
                // and the system would take the device for a keyboard that has one.
                return [0x05, 0x0C, 0x09, 0x01, 0xA1, 0x01,
                        0x15, 0x00, 0x26, 0x9C, 0x02, 0x19, 0x00, 0x2A, 0x9C, 0x02,
                        0x75, 0x10, 0x95, 0x01, 0x81, 0x00,
                        0xC0]
            }
        }
    }

    // MARK: IOKit and the accessibility library, by name (the iOS SDK has no headers for these)

    private typealias Create = @convention(c) (CFAllocator?, CFDictionary, UInt32) -> UnsafeMutableRawPointer?
    private typealias HandleReport = @convention(c) (UnsafeMutableRawPointer, UnsafePointer<UInt8>, CFIndex) -> Int32
    private typealias Matching = @convention(c) (UnsafePointer<CChar>) -> UnsafeMutableRawPointer?
    private typealias MatchingServices = @convention(c) (UInt32, UnsafeMutableRawPointer?, UnsafeMutablePointer<UInt32>) -> Int32
    private typealias MatchingService = @convention(c) (UInt32, UnsafeMutableRawPointer?) -> UInt32
    private typealias IteratorNext = @convention(c) (UInt32) -> UInt32
    private typealias ObjectRelease = @convention(c) (UInt32) -> Int32
    private typealias ObjectClass = @convention(c) (UInt32, UnsafeMutablePointer<CChar>) -> Int32
    private typealias SearchProperty = @convention(c) (UInt32, UnsafePointer<CChar>, CFString, CFAllocator?, UInt32) -> UnsafeMutableRawPointer?
    private typealias EntryID = @convention(c) (UInt32, UnsafeMutablePointer<UInt64>) -> Int32
    private typealias ServiceOpen = @convention(c) (UInt32, UInt32, UInt32, UnsafeMutablePointer<UInt32>) -> Int32
    private typealias ServiceClose = @convention(c) (UInt32) -> Int32
    // The makers of events take their last arguments as zeros here and the fields are set after: the headers
    // could not be read, and the versions differ in whether an "old buttons" or a "number" argument is there
    private typealias PointerEvent = @convention(c) (CFAllocator?, UInt64, Double, Double, Double, UInt32, UInt32, UInt32) -> UnsafeMutableRawPointer?
    // (the two numbers at the end: one version takes a pressure, and it would read it from a register nobody set)
    private typealias ButtonEvent = @convention(c) (CFAllocator?, UInt64, UInt32, UInt32, UInt32, UInt32, Double, Double) -> UnsafeMutableRawPointer?
    private typealias ScrollEvent = @convention(c) (CFAllocator?, UInt64, Double, Double, Double, UInt32) -> UnsafeMutableRawPointer?
    private typealias SetPhase = @convention(c) (UnsafeMutableRawPointer, UInt16) -> Void
    private typealias SetInteger = @convention(c) (UnsafeMutableRawPointer, UInt32, Int) -> Void
    private typealias SetFloat = @convention(c) (UnsafeMutableRawPointer, UInt32, Double) -> Void
    private typealias Append = @convention(c) (UnsafeMutableRawPointer, UnsafeMutableRawPointer, UInt32) -> Void
    private typealias Enabled = @convention(c) () -> UInt8
    private typealias SetEnabled = @convention(c) (UInt8) -> Void

    private static let iokit = dlopen("/System/Library/Frameworks/IOKit.framework/IOKit", RTLD_NOW)
    private static let accessibility = dlopen("/usr/lib/libAccessibility.dylib", RTLD_NOW)
    private static func fn<T>(_ library: UnsafeMutableRawPointer?, _ name: String, _: T.Type) -> T? {
        guard let library, let p = dlsym(library, name) else { return nil }
        return unsafeBitCast(p, to: T.self)
    }

    // (the one with two arguments is the oldest and the one icli calls; a third argument it does not read is harmless)
    private static let create = fn(iokit, "IOHIDUserDeviceCreate", Create.self)
        ?? fn(iokit, "IOHIDUserDeviceCreateWithProperties", Create.self)
        ?? fn(iokit, "IOHIDUserDeviceCreateWithOptions", Create.self)
    private static let handleReport = fn(iokit, "IOHIDUserDeviceHandleReport", HandleReport.self)
    private static let matching = fn(iokit, "IOServiceMatching", Matching.self)
    private static let matchingServices = fn(iokit, "IOServiceGetMatchingServices", MatchingServices.self)
    private static let matchingService = fn(iokit, "IOServiceGetMatchingService", MatchingService.self)
    private static let iteratorNext = fn(iokit, "IOIteratorNext", IteratorNext.self)
    private static let objectRelease = fn(iokit, "IOObjectRelease", ObjectRelease.self)
    private static let objectClass = fn(iokit, "IOObjectGetClass", ObjectClass.self)
    private static let searchProperty = fn(iokit, "IORegistryEntrySearchCFProperty", SearchProperty.self)
    private static let entryID = fn(iokit, "IORegistryEntryGetRegistryEntryID", EntryID.self)
    private static let serviceOpen = fn(iokit, "IOServiceOpen", ServiceOpen.self)
    private static let serviceClose = fn(iokit, "IOServiceClose", ServiceClose.self)
    private static let pointerEvent = fn(iokit, "IOHIDEventCreateRelativePointerEvent", PointerEvent.self)
    private static let buttonEvent = fn(iokit, "IOHIDEventCreateButtonEvent", ButtonEvent.self)
    private static let scrollEvent = fn(iokit, "IOHIDEventCreateScrollEvent", ScrollEvent.self)
    private static let setPhase = fn(iokit, "IOHIDEventSetPhase", SetPhase.self)
    private static let setInteger = fn(iokit, "IOHIDEventSetIntegerValue", SetInteger.self)
    private static let setFloat = fn(iokit, "IOHIDEventSetFloatValue", SetFloat.self)
    private static let append = fn(iokit, "IOHIDEventAppendEvent", Append.self)
    private static let assistiveEnabled = fn(accessibility, "_AXSAssistiveTouchEnabled", Enabled.self)
    private static let assistiveSetEnabled = fn(accessibility, "_AXSAssistiveTouchSetEnabled", SetEnabled.self)

    // IOHIDEventFieldDefs.h: (event type << 16) | the field's number
    private static let fieldPointerButtons: UInt32 = (17 << 16) | 3
    private static let fieldButtonMask: UInt32 = (2 << 16) | 0, fieldButtonNumber: UInt32 = (2 << 16) | 1
    private static let fieldButtonPressure: UInt32 = (2 << 16) | 3, fieldButtonState: UInt32 = (2 << 16) | 4

    /// Whether this iOS has the functions at all (whether the kernel lets a device be made, only making one tells)
    static var can: Bool { create != nil && handleReport != nil }

    /// AssistiveTouch is on: on an iPhone the pointer of a mouse exists only with it. nil: cannot be told.
    private static var assistive: Bool? { assistiveEnabled.map { $0() != 0 } }

    // MARK: The devices

    private final class Device {
        let ref: UnsafeMutableRawPointer
        let made: String                 // the properties it was made with
        var service: UInt64?             // the registry id of its event service: the sender of its events
        var serviceClass = ""
        var x = 0.5, y = 0.5             // where the pointer or the finger was last sent
        var held = false                 // its own last report holds a button, or the finger on the glass
        var buttons: UInt32 = 0          // the buttons last said by an event
        var last: UInt64 = 0             // when the last report went, uptime in ns

        init(_ ref: UnsafeMutableRawPointer, made: String) {
            self.ref = ref
            self.made = made
        }
    }

    /// Everything below runs here, one request at a time
    private static let queue = DispatchQueue(label: "litebro.hid")
    private static var devices: [Kind: Device] = [:]
    private static var count = 0
    /// The use a keyboard was last kept for: a later one, or its removal, outdates the timer of an earlier.
    /// Every use has a number of its own, so the timer of a keyboard that is gone never fits the next one.
    private static var uses: [Kind: Int] = [:]
    private static var lastUse = 0

    /// The device of a kind, made at the first request for it. Nil with `info["error"]` when the kernel refused.
    private static func device(_ kind: Kind, _ m: [String: Any], _ info: inout [String: Any]) -> Device? {
        // A touch screen can say it is the phone's own (see `request`): said once, when it is made
        let builtIn = kind == .touch && m["builtIn"] as? Bool == true
        let integrated = kind == .touch && m["integrated"] as? Bool != false
        let made = "\(builtIn) \(integrated)"
        info["device"] = kind.rawValue
        if let d = devices[kind] {
            if d.made == made {
                describe(d, &info)
                return d
            }
            remove(kind)
        }
        guard let create else {
            info["error"] = "this iOS has no IOHIDUserDevice"
            return nil
        }
        count += 1
        let serial = "litebro-\(getpid())-\(kind.rawValue)-\(count)"
        var properties: [String: Any] = [
            "ReportDescriptor": Data(kind.descriptor),
            "VendorID": 0x05AC, "ProductID": kind.productID,
            "Product": kind.product, "Manufacturer": "LiteBro", "SerialNumber": serial,
            "Transport": "USB",
            "PrimaryUsagePage": kind.usage.0, "PrimaryUsage": kind.usage.1,
        ]
        if integrated { properties["DisplayIntegrated"] = true }
        if builtIn { properties["Built-In"] = true }
        guard let ref = create(kCFAllocatorDefault, properties as CFDictionary, 0) else {
            info["error"] = "the kernel did not make the device"
            info["open"] = whyNot()
            return nil
        }
        let d = Device(ref, made: made)
        // The kernel attaches the event driver a moment later, and the system opens the new service a moment
        // after that: a report sent before goes nowhere
        for _ in 0..<50 {
            if let s = service(serial: serial) {
                d.service = s.id
                d.serviceClass = s.name
                break
            }
            usleep(20_000)
        }
        usleep(300_000)
        devices[kind] = d
        info["made"] = true
        describe(d, &info)
        return d
    }

    private static func describe(_ d: Device, _ info: inout [String: Any]) {
        info["service"] = orNull(d.service.map(hex64))
        info["class"] = d.serviceClass
    }

    private static func remove(_ kind: Kind) {
        uses[kind] = nil
        guard let d = devices.removeValue(forKey: kind) else { return }
        // What it holds is let go first: nothing says the system does that for a device that vanishes
        var unused: [String: Any] = [:]
        let letGo = d.held || d.buttons != 0
        if d.held, let rest = atRest(kind, d) { send(d, rest, &unused) }
        if d.buttons != 0 { _ = say(d, buttons: 0) }
        if letGo { usleep(30_000) }
        // The last reference: the kernel's device goes with it
        Unmanaged<AnyObject>.fromOpaque(d.ref).release()
    }

    /// The report of a pointing device with nothing pressed, where it is
    private static func atRest(_ kind: Kind, _ d: Device) -> [UInt8]? {
        var report: [UInt8]
        switch kind {
        case .mouse:
            report = [0]
            report += word(d.x)
            report += word(d.y)
            report += [0, 0]
        case .relative:
            report = [0, 0, 0, 0, 0, 0]
        case .touch:
            report = [0, 0]
            report += word(d.x)
            report += word(d.y)
        default:
            return nil
        }
        return report
    }

    /// The state of the buttons said by an event of the device, as the kernel makes it for a mouse: a pointer
    /// event with the buttons held and, inside it, an event for every button that changed. Nil: the device's
    /// service is not known, or this iOS has no functions for the event.
    private static func say(_ d: Device, buttons: UInt32) -> Bool? {
        guard let sender = d.service, let pointerEvent, let buttonEvent, let setInteger, let append else { return nil }
        // (icli's finding: a button change right after a report is lost)
        let since = DispatchTime.now().uptimeNanoseconds &- d.last
        if since < 20_000_000 { usleep(UInt32((20_000_000 - since) / 1000)) }
        let now = mach_absolute_time()
        guard let event = pointerEvent(kCFAllocatorDefault, now, 0, 0, 0, 0, 0, 0) else { return nil }
        setInteger(event, fieldPointerButtons, Int(buttons))
        for n in 0..<3 where (buttons ^ d.buttons) & (UInt32(1) << UInt32(n)) != 0 {
            guard let one = buttonEvent(kCFAllocatorDefault, now, 0, 0, 0, 0, 0, 0) else { continue }
            let down = buttons & (UInt32(1) << UInt32(n)) != 0
            setInteger(one, fieldButtonMask, Int(buttons))
            setInteger(one, fieldButtonNumber, n + 1)
            setInteger(one, fieldButtonState, down ? 1 : 0)
            setFloat?(one, fieldButtonPressure, down ? 1 : 0)
            append(event, one, 0)
            Unmanaged<AnyObject>.fromOpaque(one).release()
        }
        d.buttons = buttons
        let sent = Touch.post(event, sender: sender)
        Unmanaged<AnyObject>.fromOpaque(event).release()
        return sent
    }

    /// A keyboard hides the on-screen keyboard everywhere while it is attached: it goes after `seconds` unused
    private static func keep(_ kind: Kind, seconds: Int) {
        lastUse += 1
        let use = lastUse
        uses[kind] = use
        queue.asyncAfter(deadline: .now() + .seconds(seconds)) {
            if uses[kind] == use { remove(kind) }
        }
    }

    /// Every device goes: the access closed, or LiteBro left the screen and can take no more requests
    static func off() {
        queue.async { Kind.allCases.forEach(remove) }
    }

    @discardableResult
    private static func send(_ d: Device, _ report: [UInt8], _ info: inout [String: Any]) -> Bool {
        guard let handleReport else { return false }
        let result = report.withUnsafeBufferPointer { p -> Int32 in
            guard let base = p.baseAddress else { return -1 }
            return handleReport(d.ref, base, report.count)
        }
        d.last = DispatchTime.now().uptimeNanoseconds
        info["reports"] = (info["reports"] as? Int ?? 0) + 1
        info["sent"] = report.map { String(format: "%02x", $0) }.joined()
        // (the first refusal stays: later reports of the same request would hide it)
        if info["result"] == nil || result != 0 && info["result"] as? String == "0x0" { info["result"] = hex32(result) }
        if result != 0, info["error"] == nil { info["error"] = "the kernel refused the report: " + hex32(result) }
        return result == 0
    }

    // MARK: The registry

    private static func each(_ className: String, _ body: (UInt32) -> Bool) {
        guard let matching, let matchingServices, let iteratorNext, let objectRelease else { return }
        var iterator: UInt32 = 0
        // (the list of services takes the dictionary's reference)
        guard matchingServices(0, matching(className), &iterator) == 0, iterator != 0 else { return }
        defer { _ = objectRelease(iterator) }
        while true {
            let entry = iteratorNext(iterator)
            if entry == 0 { break }
            let more = body(entry)
            _ = objectRelease(entry)
            if !more { break }
        }
    }

    /// A property of the entry or of what it sits on (the event driver sits on the device)
    private static func property(_ entry: UInt32, _ key: String) -> Any? {
        guard let searchProperty, let p = searchProperty(entry, "IOService", key as CFString, kCFAllocatorDefault, 3) else { return nil }
        return Unmanaged<AnyObject>.fromOpaque(p).takeRetainedValue()
    }

    private static func name(_ entry: UInt32) -> String {
        var buffer = [CChar](repeating: 0, count: 128)
        guard let objectClass, objectClass(entry, &buffer) == 0 else { return "" }
        return String(cString: buffer)
    }

    private static func id(_ entry: UInt32) -> UInt64? {
        var n: UInt64 = 0
        guard let entryID, entryID(entry, &n) == 0 else { return nil }
        return n
    }

    /// The event service of the device with this serial number
    private static func service(serial: String) -> (id: UInt64, name: String)? {
        var found: (UInt64, String)?
        each("IOHIDEventService") { entry in
            guard property(entry, "SerialNumber") as? String == serial, let n = id(entry) else { return true }
            found = (n, name(entry))
            return false
        }
        return found
    }

    /// The event services the system has, for the computer to see what became of a device
    private static func services() -> [[String: Any]] {
        var list: [[String: Any]] = []
        each("IOHIDEventService") { entry in
            var one: [String: Any] = ["class": name(entry), "id": orNull(id(entry).map(hex64))]
            for key in ["Product", "Transport", "PrimaryUsagePage", "PrimaryUsage", "Built-In", "DisplayIntegrated"] {
                if let v = property(entry, key), JSONSerialization.isValidJSONObject([v]) { one[key] = v }
            }
            list.append(one)
            return list.count < 100
        }
        return list
    }

    /// Why no device was made: what opening the kernel's maker of devices says (0xe00002e2: not permitted,
    /// the sandbox; 0xe00002c1: not privileged, the entitlement)
    private static func whyNot() -> String {
        guard let matching, let matchingService, let serviceOpen, let serviceClose, let objectRelease else { return "no IOKit" }
        let maker = matchingService(0, matching("IOHIDResource"))
        guard maker != 0 else { return "no IOHIDResource" }
        defer { _ = objectRelease(maker) }
        var connection: UInt32 = 0
        let result = serviceOpen(maker, mach_task_self_, 0, &connection)
        if result == 0 { _ = serviceClose(connection) }
        return hex32(result)
    }

    // MARK: Requests

    /// One request of the computer: `"hid": name` in the JSON of a touch request, answered with JSON.
    ///
    /// - `mouse` {x, y, buttons, wheel, pan}: a report of the absolute mouse; x, y are 0…1 of the screen and stay
    ///   where they were when left out; buttons: 1 left, 2 right, 4 middle
    /// - `relative` {dx, dy, buttons, wheel}: a report of the ordinary mouse; with `step` (and `interval`, ms) the
    ///   way is made as many small steps, and `moved` in the answer says how far it got
    /// - `touch` {x, y, down, range}: a report of the touch screen; `integrated` (true unless said) and `builtIn`
    ///   are the properties it is made with
    /// - `event` {buttons, of}: the buttons said by an event of the device `of` (mouse unless said), as icli does:
    ///   on its iPad a button pressed by a report was never released
    /// - `scroll` {dx, dy, phase, of}: a scroll event of the device
    /// - `keyboard` {text} or {usages, modifiers, ms}: US keys for the text, or one chord pressed for `ms`;
    ///   `consumer` {usage, ms}: a system or media key; both go after `keep` s unused (30 unless said)
    /// - `state`, `services` (with every event service of the system), `off` {device}, `assistive` {on}
    static func request(_ name: String, _ m: [String: Any]) -> String {
        queue.sync { () -> String in
            let info = run(name, m)
            guard JSONSerialization.isValidJSONObject(info),
                  let d = try? JSONSerialization.data(withJSONObject: info, options: [.sortedKeys]) else { return "{\"error\":\"answer\"}" }
            return String(decoding: d, as: UTF8.self)
        }
    }

    private static func run(_ name: String, _ m: [String: Any]) -> [String: Any] {
        var info: [String: Any] = [:]
        switch name {
        case "state", "services":
            var made: [String: Any] = [:]
            for (kind, d) in devices {
                let one: [String: Any] = ["service": orNull(d.service.map(hex64)), "class": d.serviceClass]
                made[kind.rawValue] = one
            }
            info = ["can": can, "kinds": Kind.allCases.map(\.rawValue), "devices": made, "assistiveTouch": orNull(assistive)]
            if name == "services" { info["services"] = services() }
        case "off":
            let one = (m["device"] as? String).flatMap(Kind.init(rawValue:))
            if m["device"] != nil, one == nil { return ["error": "device: " + Kind.allCases.map(\.rawValue).joined(separator: ", ")] }
            let gone = Kind.allCases.filter { (one == nil || one == $0) && devices[$0] != nil }
            gone.forEach(remove)
            info["removed"] = gone.map(\.rawValue)
        case "assistive":
            guard let on = m["on"] as? Bool else { return ["error": "on: true or false"] }
            guard let assistiveSetEnabled, let was = assistive else { return ["error": "this iOS has no switch of AssistiveTouch to reach"] }
            assistiveSetEnabled(on ? 1 : 0)
            usleep(300_000)
            info = ["was": was, "assistiveTouch": orNull(assistive)]
        case "mouse", "relative", "touch":
            guard let kind = Kind(rawValue: name), let d = device(kind, m, &info) else { return info }
            let buttons = UInt8(int(m, "buttons", 0...7))
            if let x = unit(m, "x") { d.x = x }
            if let y = unit(m, "y") { d.y = y }
            var report: [UInt8] = [buttons]
            switch kind {
            case .mouse:
                report += word(d.x)
                report += word(d.y)
                report.append(byte(int(m, "wheel", -127...127)))
                report.append(byte(int(m, "pan", -127...127)))
            case .relative:
                var dx = int(m, "dx", -32767...32767), dy = int(m, "dy", -32767...32767)
                let chunk = int(m, "step", 0...127)
                if chunk > 0 {
                    // A long way as many small steps: the system speeds a fast mouse up and moves a slow one
                    // evenly, so the way made can be counted. No more steps than fit in about 4 s: `moved`
                    // says how far it got, and the caller asks for the rest.
                    let pause = int(m, "interval", 1...50, 8)
                    let whole = (max(abs(dx), abs(dy)) + chunk - 1) / chunk
                    let steps = min(whole, 4000 / pause)
                    var wentX = 0, wentY = 0, i = 1
                    while i <= steps {
                        let toX = dx * i / whole, toY = dy * i / whole
                        var piece: [UInt8] = [buttons]
                        piece += step(toX - wentX)
                        piece += step(toY - wentY)
                        piece.append(0)
                        send(d, piece, &info)
                        wentX = toX
                        wentY = toY
                        usleep(UInt32(pause) * 1000)
                        i += 1
                    }
                    info["moved"] = ["dx": wentX, "dy": wentY]
                    dx = 0
                    dy = 0
                }
                report += step(dx)
                report += step(dy)
                report.append(byte(int(m, "wheel", -127...127)))
            default:
                // The finger on the glass (the tip switch) and near it (in range: the same unless said)
                let down = m["down"] as? Bool ?? false
                let range = m["range"] as? Bool ?? down
                let tip: UInt8 = down ? 1 : 0, near: UInt8 = range ? 2 : 0
                report = [tip | near, 0]
                report += word(d.x)
                report += word(d.y)
            }
            send(d, report, &info)
            d.held = report[0] != 0
            info["assistiveTouch"] = orNull(assistive)
        case "event", "scroll":
            let kind = (m["of"] as? String).flatMap(Kind.init(rawValue:)) ?? .mouse
            guard kind == .mouse || kind == .relative else { return ["error": "of: mouse or relative"] }
            guard let d = device(kind, m, &info) else { return info }
            guard let sender = d.service else {
                info["error"] = "the device's event service was not found, and an event needs it as its sender"
                return info
            }
            var sent: Bool?
            if name == "scroll" {
                if let event = scrollEvent?(kCFAllocatorDefault, mach_absolute_time(), double(m, "dx"), double(m, "dy"), 0, 0) {
                    let phase = int(m, "phase", 0...255)
                    if phase != 0 { setPhase?(event, UInt16(phase)) }
                    sent = Touch.post(event, sender: sender)
                    Unmanaged<AnyObject>.fromOpaque(event).release()
                }
            } else {
                sent = say(d, buttons: UInt32(int(m, "buttons", 0...7)))
            }
            guard let sent else {
                info["error"] = "this iOS has no functions to make the event"
                return info
            }
            info["dispatched"] = sent
            info["sender"] = hex64(sender)
            info["assistiveTouch"] = orNull(assistive)
        case "keyboard":
            // (what to press is read before the keyboard is made: a request that names nothing must not
            // leave a keyboard attached)
            let text = m["text"] as? String
            let usages = (m["usages"] as? [Int] ?? []).filter { (1...255).contains($0) }.prefix(6).map { UInt8($0) }
            let modifiers = UInt8(int(m, "modifiers", 0...255))
            guard text != nil || !usages.isEmpty || modifiers != 0 else { return ["error": "text, or usages and modifiers"] }
            guard let d = device(.keyboard, m, &info) else { return info }
            if let text {
                // A request must not outlast the computer's patience (about 4 s of typing): the rest is said
                // back, to be sent again
                var typed = 0, skipped = 0
                let ms = int(m, "ms", 1...1000, 12)
                let limit = min(100, max(1, 4000 / (ms + 24)))
                for c in text.prefix(limit) {
                    guard let k = usKey(c) else {
                        skipped += 1
                        continue
                    }
                    chord(d, [k.usage], k.shift ? 0x02 : 0, ms: ms, &info)
                    typed += 1
                }
                info["typed"] = typed
                info["skipped"] = skipped
                info["rest"] = max(text.count - limit, 0)
            } else {
                chord(d, usages, modifiers, ms: int(m, "ms", 1...5000, 60), &info)
            }
            let seconds = int(m, "keep", 1...600, 30)
            keep(.keyboard, seconds: seconds)
            info["keptFor"] = seconds
        case "consumer":
            let usage = int(m, "usage", 0...0x29C)
            guard usage != 0 else { return ["error": "usage: 1..668 of the Consumer page"] }
            guard let d = device(.consumer, m, &info) else { return info }
            send(d, [UInt8(usage & 0xFF), UInt8(usage >> 8)], &info)
            usleep(UInt32(int(m, "ms", 1...5000, 80)) * 1000)
            send(d, [0, 0], &info)
            let seconds = int(m, "keep", 1...600, 30)
            keep(.consumer, seconds: seconds)
            info["keptFor"] = seconds
        default:
            info["error"] = "hid: mouse, relative, touch, event, scroll, keyboard, consumer, state, services, off, assistive"
        }
        return info
    }

    /// One chord of the keyboard: the modifiers go down first and up last, as fingers do it
    private static func chord(_ d: Device, _ usages: [UInt8], _ modifiers: UInt8, ms: Int, _ info: inout [String: Any]) {
        var held: [UInt8] = [modifiers, 0, 0, 0, 0, 0, 0, 0]
        if modifiers != 0 {
            send(d, held, &info)
            usleep(8_000)
        }
        for (i, usage) in usages.prefix(6).enumerated() { held[2 + i] = usage }
        send(d, held, &info)
        usleep(UInt32(ms) * 1000)
        if modifiers != 0 {
            send(d, [modifiers, 0, 0, 0, 0, 0, 0, 0], &info)
            usleep(8_000)
        }
        send(d, [0, 0, 0, 0, 0, 0, 0, 0], &info)
        usleep(8_000)
    }

    private static let plainKeys: [Character: UInt8] = [
        "-": 0x2D, "=": 0x2E, "[": 0x2F, "]": 0x30, "\\": 0x31, ";": 0x33, "'": 0x34, "`": 0x35, ",": 0x36, ".": 0x37, "/": 0x38,
    ]
    private static let shiftedKeys: [Character: UInt8] = [
        "!": 0x1E, "@": 0x1F, "#": 0x20, "$": 0x21, "%": 0x22, "^": 0x23, "&": 0x24, "*": 0x25, "(": 0x26, ")": 0x27,
        "_": 0x2D, "+": 0x2E, "{": 0x2F, "}": 0x30, "|": 0x31, ":": 0x33, "\"": 0x34, "~": 0x35, "<": 0x36, ">": 0x37, "?": 0x38,
    ]

    /// The key of a character on a US keyboard (usage of the Keyboard page) and whether Shift is held with it.
    /// What the phone types with it depends on the layout chosen for hardware keyboards.
    private static func usKey(_ c: Character) -> (usage: UInt8, shift: Bool)? {
        guard let a = c.asciiValue else { return nil }
        switch a {
        case 97...122: return (a - 97 + 0x04, false)
        case 65...90: return (a - 65 + 0x04, true)
        case 49...57: return (a - 49 + 0x1E, false)
        case 48: return (0x27, false)
        case 10, 13: return (0x28, false)
        case 9: return (0x2B, false)
        case 32: return (0x2C, false)
        case 8, 127: return (0x2A, false)
        default: break
        }
        if let u = plainKeys[c] { return (u, false) }
        if let u = shiftedKeys[c] { return (u, true) }
        return nil
    }

    // MARK: Values of a request (nothing here may trap: a number out of range takes the nearest allowed)

    private static func int(_ m: [String: Any], _ key: String, _ range: ClosedRange<Int>, _ unless: Int = 0) -> Int {
        min(max(m[key] as? Int ?? unless, range.lowerBound), range.upperBound)
    }

    private static func double(_ m: [String: Any], _ key: String) -> Double {
        min(max(m[key] as? Double ?? 0, -10_000), 10_000)
    }

    private static func unit(_ m: [String: Any], _ key: String) -> Double? {
        (m[key] as? Double).map { min(max($0, 0), 1) }
    }

    /// 0…1 as the 16 bits of an absolute axis
    private static func word(_ v: Double) -> [UInt8] {
        let n = UInt16((v * 32767).rounded())
        return [UInt8(n & 0xFF), UInt8(n >> 8)]
    }

    private static func step(_ v: Int) -> [UInt8] {
        let n = UInt16(bitPattern: Int16(v))
        return [UInt8(n & 0xFF), UInt8(n >> 8)]
    }

    private static func byte(_ v: Int) -> UInt8 { UInt8(bitPattern: Int8(v)) }

    private static func hex64(_ v: UInt64) -> String { "0x" + String(v, radix: 16) }
    private static func hex32(_ v: Int32) -> String { "0x" + String(UInt32(bitPattern: v), radix: 16) }
    private static func orNull(_ v: Any?) -> Any { v ?? NSNull() }
}
