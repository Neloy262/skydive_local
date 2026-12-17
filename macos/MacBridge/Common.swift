import Foundation
import AppKit
import ApplicationServices
import CoreGraphics
import AVFoundation
import Vision
import QuartzCore

// MARK: - Constants & Key Map

let NX_DEVICELALTKEYMASK: UInt64 = 0x00000020
let NX_DEVICERALTKEYMASK: UInt64 = 0x00000040
let ABORT_MASK: UInt64 = NX_DEVICELALTKEYMASK | NX_DEVICERALTKEYMASK

let keyCodeMap: [String: CGKeyCode] = [
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9,
    "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17,
    "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25, "7": 26,
    "-": 27, "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35,
    "return": 36, "enter": 36,
    "l": 37, "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45,
    "m": 46, ".": 47,
    "tab": 48, "space": 49, "`": 50,
    "delete": 51, "backspace": 51,
    "escape": 53, "esc": 53,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97,
    "f7": 98, "f8": 100, "f9": 101, "f10": 109, "f11": 103, "f12": 111,
    "forwarddelete": 117, "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
    "left": 123, "right": 124, "down": 125, "up": 126
]

let interestingRoles: Set<String> = [
    "AXButton", "AXTextField", "AXTextArea", "AXSearchField", "AXCheckBox",
    "AXRadioButton", "AXPopUpButton", "AXMenuButton", "AXMenuItem", "AXTab",
    "AXLink", "AXComboBox", "AXSlider", "AXDisclosureTriangle", "AXStaticText",
    "AXRow", "AXCell", "AXIncrementor", "AXColorWell", "AXDateField", "AXMenuBarItem"
]

let inputRoles: Set<String> = [
    "AXTextField", "AXSearchField", "AXTextArea", "AXComboBox"
]

// MARK: - JSON & Event Helpers

func printJSON(_ obj: Any) {
    guard JSONSerialization.isValidJSONObject(obj),
          let data = try? JSONSerialization.data(withJSONObject: obj, options: []),
          let str = String(data: data, encoding: .utf8) else {
        fputs("{\"ok\":false,\"error\":\"json_serialization_failed\"}\n", stdout)
        fflush(stdout)
        return
    }
    print(str)
    fflush(stdout)
}

func emitEvent(_ name: String) {
    let line = "{\"event\":\"\(name)\"}\n"
    if let data = line.data(using: .utf8) {
        FileHandle.standardError.write(data)
    }
}

func parseArgs(_ args: [String]) -> (flags: Set<String>, options: [String: String]) {
    var flags = Set<String>()
    var options = [String: String]()
    var i = 0
    while i < args.count {
        let arg = args[i]
        if arg.hasPrefix("--") {
            let key = String(arg.dropFirst(2))
            if i + 1 < args.count && !args[i + 1].hasPrefix("--") {
                options[key] = args[i + 1]
                i += 2
            } else {
                flags.insert(key)
                i += 1
            }
        } else {
            i += 1
        }
    }
    return (flags, options)
}

// MARK: - Multi-Monitor Screen Helpers

func primaryScreenHeight() -> CGFloat {
    return NSScreen.screens.first?.frame.height ?? NSScreen.main?.frame.height ?? 900.0
}

func nsRectToAX(_ rect: NSRect, primaryHeight: CGFloat) -> CGRect {
    return CGRect(
        x: rect.origin.x,
        y: primaryHeight - (rect.origin.y + rect.height),
        width: rect.width,
        height: rect.height
    )
}

func screenContaining(axRect: CGRect?) -> NSScreen? {
    let screens = NSScreen.screens
    guard !screens.isEmpty else { return NSScreen.main }
    let pH = primaryScreenHeight()

    if let target = axRect, target.width > 0, target.height > 0 {
        var bestScreen: NSScreen? = nil
        var bestArea: CGFloat = 0
        for screen in screens {
            let screenAX = nsRectToAX(screen.frame, primaryHeight: pH)
            let inter = target.intersection(screenAX)
            if !inter.isNull && !inter.isEmpty {
                let area = inter.width * inter.height
                if area > bestArea {
                    bestArea = area
                    bestScreen = screen
                }
            }
        }
        if let found = bestScreen {
            return found
        }
    }

    let mouseLoc = NSEvent.mouseLocation
    for screen in screens {
        if screen.frame.contains(mouseLoc) {
            return screen
        }
    }
    return NSScreen.main ?? screens.first
}

func allScreensSnapshot() -> [[String: Any]] {
    let screens = NSScreen.screens
    let pH = primaryScreenHeight()
    var list: [[String: Any]] = []
    for (idx, screen) in screens.enumerated() {
        let frameAX = nsRectToAX(screen.frame, primaryHeight: pH)
        let visAX = nsRectToAX(screen.visibleFrame, primaryHeight: pH)
        list.append([
            "index": idx,
            "x": Int(frameAX.origin.x),
            "y": Int(frameAX.origin.y),
            "width": Int(frameAX.width),
            "height": Int(frameAX.height),
            "visible_x": Int(visAX.origin.x),
            "visible_y": Int(visAX.origin.y),
            "visible_width": Int(visAX.width),
            "visible_height": Int(visAX.height),
            "is_primary": idx == 0
        ])
    }
    return list
}

// MARK: - AX Helpers

func axCopyAttr(_ element: AXUIElement, _ attr: String) -> CFTypeRef? {
    var value: CFTypeRef?
    let err = AXUIElementCopyAttributeValue(element, attr as CFString, &value)
    if err == .success {
        return value
    }
    return nil
}

func axStringAttr(_ element: AXUIElement, _ attr: String) -> String {
    guard let val = axCopyAttr(element, attr) else { return "" }
    if let s = val as? String {
        return s
    }
    if let n = val as? NSNumber {
        return n.stringValue
    }
    return ""
}

func axBoolAttr(_ element: AXUIElement, _ attr: String) -> Bool? {
    guard let val = axCopyAttr(element, attr) else { return nil }
    if CFGetTypeID(val) == CFBooleanGetTypeID() {
        return CFBooleanGetValue((val as! CFBoolean))
    }
    if let n = val as? NSNumber {
        return n.boolValue
    }
    return nil
}

func axDoubleAttr(_ element: AXUIElement, _ attr: String) -> Double? {
    guard let val = axCopyAttr(element, attr) else { return nil }
    if let n = val as? NSNumber {
        return n.doubleValue
    }
    return nil
}

func axActions(_ element: AXUIElement) -> [String] {
    var arr: CFArray?
    guard AXUIElementCopyActionNames(element, &arr) == .success,
          let list = arr as? [String] else {
        return []
    }
    return list
}

func isWindowChromeTrafficLight(_ element: AXUIElement, role: String) -> Bool {
    guard role == "AXButton" else { return false }
    let subrole = axStringAttr(element, kAXSubroleAttribute)
    return subrole == "AXCloseButton"
        || subrole == "AXMinimizeButton"
        || subrole == "AXZoomButton"
        || subrole == "AXFullScreenButton"
}

func trafficLightLabel(_ subrole: String) -> String {
    switch subrole {
    case "AXCloseButton": return "Close Window"
    case "AXMinimizeButton": return "Minimize Window"
    case "AXZoomButton", "AXFullScreenButton": return "Zoom Window"
    default: return subrole
    }
}

struct AXVisitedSet {
    private var buckets: [CFHashCode: [AXUIElement]] = [:]

    mutating func insert(_ element: AXUIElement) -> Bool {
        let h = CFHash(element)
        if let existing = buckets[h] {
            for item in existing {
                if CFEqual(item, element) {
                    return false
                }
            }
            buckets[h]?.append(element)
        } else {
            buckets[h] = [element]
        }
        return true
    }

    func contains(_ element: AXUIElement) -> Bool {
        let h = CFHash(element)
        guard let existing = buckets[h] else { return false }
        return existing.contains { CFEqual($0, element) }
    }
}

func collectActiveOverlayRoots(appElem: AXUIElement, windowElem: AXUIElement) -> [AXUIElement] {
    var overlays: [AXUIElement] = []
    var seen = AXVisitedSet()

    func appendIfOverlay(_ el: AXUIElement) {
        if CFEqual(el, windowElem) { return }
        if seen.insert(el) {
            overlays.append(el)
        }
    }

    if let sheets = axCopyAttr(windowElem, "AXSheets") as? [AXUIElement] {
        for s in sheets {
            appendIfOverlay(s)
        }
    }

    let overlayRoles: Set<String> = ["AXSheet", "AXPopover", "AXDialog", "AXMenu"]
    if let children = axCopyAttr(windowElem, kAXChildrenAttribute) as? [AXUIElement] {
        for child in children {
            let role = axStringAttr(child, kAXRoleAttribute)
            let subrole = axStringAttr(child, kAXSubroleAttribute)
            if overlayRoles.contains(role) || subrole == "AXDialog" || subrole == "AXSystemDialog" {
                appendIfOverlay(child)
            }
        }
    }

    if let appWindows = axCopyAttr(appElem, kAXWindowsAttribute) as? [AXUIElement] {
        for win in appWindows {
            if CFEqual(win, windowElem) { continue }
            let role = axStringAttr(win, kAXRoleAttribute)
            let subrole = axStringAttr(win, kAXSubroleAttribute)
            if overlayRoles.contains(role) || subrole == "AXDialog" || subrole == "AXSystemDialog" || subrole == "AXFloatingWindow" {
                appendIfOverlay(win)
            }
        }
    }

    return overlays
}

func axURLAttr(_ element: AXUIElement) -> String {
    for attr in [kAXURLAttribute, kAXDocumentAttribute] {
        guard let val = axCopyAttr(element, attr) else { continue }
        if let u = val as? URL {
            let s = u.absoluteString.trimmingCharacters(in: .whitespacesAndNewlines)
            if !s.isEmpty { return String(s.prefix(400)) }
        } else if let u = val as? NSURL, let s = u.absoluteString?.trimmingCharacters(in: .whitespacesAndNewlines), !s.isEmpty {
            return String(s.prefix(400))
        } else if let s = val as? String {
            let trimmed = s.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty { return String(trimmed.prefix(400)) }
        }
    }
    return ""
}

func isInsideWebArea(_ element: AXUIElement, maxHops: Int = 14) -> Bool {
    var curr: AXUIElement? = element
    for _ in 0..<maxHops {
        guard let node = curr else { break }
        if axStringAttr(node, kAXRoleAttribute) == "AXWebArea" {
            return true
        }
        if let parentRef = axCopyAttr(node, kAXParentAttribute),
           CFGetTypeID(parentRef) == AXUIElementGetTypeID() {
            curr = (parentRef as! AXUIElement)
        } else {
            curr = nil
        }
    }
    return false
}

func activateTargetApp(_ pid: pid_t) {
    guard pid > 0 else { return }
    if NSWorkspace.shared.frontmostApplication?.processIdentifier == pid {
        return
    }
    let appElem = AXUIElementCreateApplication(pid)
    AXUIElementSetMessagingTimeout(appElem, 0.35)
    AXUIElementSetAttributeValue(appElem, kAXFrontmostAttribute as CFString, kCFBooleanTrue)
    if let wRef = axCopyAttr(appElem, kAXFocusedWindowAttribute),
       CFGetTypeID(wRef) == AXUIElementGetTypeID() {
        AXUIElementPerformAction(wRef as! AXUIElement, kAXRaiseAction as CFString)
    } else if let wRef = axCopyAttr(appElem, kAXMainWindowAttribute),
              CFGetTypeID(wRef) == AXUIElementGetTypeID() {
        AXUIElementPerformAction(wRef as! AXUIElement, kAXRaiseAction as CFString)
    }
    if let app = NSRunningApplication(processIdentifier: pid) {
        app.activate(options: [])
    }
    Thread.sleep(forTimeInterval: 0.08)

    if NSWorkspace.shared.frontmostApplication?.processIdentifier != pid,
       let app = NSRunningApplication(processIdentifier: pid),
       let bundleId = app.bundleIdentifier, !bundleId.isEmpty {
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/usr/bin/open")
        proc.arguments = ["-b", bundleId]
        proc.standardOutput = FileHandle.nullDevice
        proc.standardError = FileHandle.nullDevice
        try? proc.run()
        proc.waitUntilExit()
        for _ in 0..<9 {
            if NSWorkspace.shared.frontmostApplication?.processIdentifier == pid {
                break
            }
            Thread.sleep(forTimeInterval: 0.05)
        }
    }
}

func extractYouTubeWatchId(_ urlStr: String) -> String? {
    guard let range = urlStr.range(of: "watch?v=") else { return nil }
    let tail = urlStr[range.upperBound...]
    let vid = tail.prefix { $0 != "&" && $0 != "#" && $0 != " " }
    return vid.isEmpty ? nil : String(vid)
}

func cleanText(_ raw: String, maxLen: Int) -> String {
    let bidiScalarSet: Set<UInt32> = [0x200E, 0x200F, 0x202A, 0x202B, 0x202C, 0x202D, 0x202E, 0x2066, 0x2067, 0x2068, 0x2069]
    let strippedScalars = raw.unicodeScalars.filter { !bidiScalarSet.contains($0.value) }
    let collapsed = String(String.UnicodeScalarView(strippedScalars))
        .replacingOccurrences(of: "\r\n", with: " ")
        .replacingOccurrences(of: "\n", with: " ")
        .replacingOccurrences(of: "\t", with: " ")
        .trimmingCharacters(in: .whitespacesAndNewlines)
    if collapsed.count <= maxLen {
        return collapsed
    }
    let idx = collapsed.index(collapsed.startIndex, offsetBy: maxLen)
    return String(collapsed[..<idx])
}

func axPointAttr(_ element: AXUIElement, _ attr: String) -> CGPoint? {
    guard let val = axCopyAttr(element, attr), CFGetTypeID(val) == AXValueGetTypeID() else {
        return nil
    }
    let axVal = val as! AXValue
    var pt = CGPoint.zero
    if AXValueGetValue(axVal, .cgPoint, &pt) {
        return pt
    }
    return nil
}

func axSizeAttr(_ element: AXUIElement, _ attr: String) -> CGSize? {
    guard let val = axCopyAttr(element, attr), CFGetTypeID(val) == AXValueGetTypeID() else {
        return nil
    }
    let axVal = val as! AXValue
    var sz = CGSize.zero
    if AXValueGetValue(axVal, .cgSize, &sz) {
        return sz
    }
    return nil
}

func enableAppAccessibility(_ appElem: AXUIElement) {
    AXUIElementSetAttributeValue(appElem, "AXManualAccessibility" as CFString, kCFBooleanTrue)
    AXUIElementSetAttributeValue(appElem, "AXEnhancedUserInterface" as CFString, kCFBooleanTrue)
}

func extractDescendantText(_ root: AXUIElement, maxDepth: Int = 4, maxNodes: Int = 16) -> String {
    var parts: [String] = []
    var queue: [(AXUIElement, Int)] = [(root, 0)]
    var head = 0
    var visited = 0
    while head < queue.count && visited < maxNodes {
        let (node, depth) = queue[head]
        head += 1
        visited += 1

        if depth > 0 {
            let role = axStringAttr(node, kAXRoleAttribute)
            if role == "AXStaticText" || role == "AXHeading" {
                let val = cleanText(axStringAttr(node, kAXValueAttribute), maxLen: 120)
                let title = cleanText(axStringAttr(node, kAXTitleAttribute), maxLen: 120)
                let chosen = !val.isEmpty ? val : title
                if !chosen.isEmpty && !parts.contains(chosen) {
                    parts.append(chosen)
                    if parts.joined(separator: " ").count >= 120 {
                        break
                    }
                }
            }
        }
        if depth < maxDepth {
            if let children = axCopyAttr(node, kAXChildrenAttribute) as? [AXUIElement] {
                for child in children.prefix(8) {
                    if queue.count >= maxNodes * 2 { break }
                    queue.append((child, depth + 1))
                }
            }
        }
    }
    return cleanText(parts.joined(separator: " "), maxLen: 120)
}

func extractRichLabel(_ element: AXUIElement, role: String) -> String {
    let title = cleanText(axStringAttr(element, kAXTitleAttribute), maxLen: 120)
    let desc = cleanText(axStringAttr(element, kAXDescriptionAttribute), maxLen: 120)

    if role == "AXLink" && !desc.isEmpty && desc.count > title.count {
        return desc
    }

    if !title.isEmpty { return title }
    if !desc.isEmpty { return desc }

    let placeholder = cleanText(axStringAttr(element, kAXPlaceholderValueAttribute), maxLen: 120)
    if !placeholder.isEmpty { return placeholder }

    let help = cleanText(axStringAttr(element, kAXHelpAttribute), maxLen: 120)
    if !help.isEmpty { return help }

    if role == "AXLink" || role == "AXButton" || role == "AXMenuItem" || role == "AXTab" || role == "AXRow" || role == "AXCell" {
        return extractDescendantText(element)
    }
    return ""
}

func isTimestampBadgeOnly(_ text: String) -> Bool {
    let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    if trimmed.isEmpty || trimmed == "now playing" { return true }
    let pattern = "^\\d{1,2}:\\d{2}(:\\d{2})?$"
    return trimmed.range(of: pattern, options: .regularExpression) != nil
}

func findWebArea(in windowElem: AXUIElement) -> AXUIElement? {
    var queue: [(AXUIElement, Int)] = [(windowElem, 0)]
    var head = 0
    var visited = 0
    var bestArea: AXUIElement? = nil
    var bestPixelArea: CGFloat = 0

    while head < queue.count && visited < 600 {
        let (curr, depth) = queue[head]
        head += 1
        visited += 1

        let role = axStringAttr(curr, kAXRoleAttribute)
        if role == "AXWebArea" {
            if let sz = axSizeAttr(curr, kAXSizeAttribute), sz.width > 100 && sz.height > 100 {
                let area = sz.width * sz.height
                if area > bestPixelArea {
                    bestPixelArea = area
                    bestArea = curr
                }
            } else if bestArea == nil {
                bestArea = curr
            }
            continue
        }

        if depth < 12 {
            if let children = axCopyAttr(curr, kAXChildrenAttribute) as? [AXUIElement] {
                for child in children {
                    if queue.count >= 1200 { break }
                    queue.append((child, depth + 1))
                }
            }
        }
    }
    return bestArea
}

func isBrowserApp(_ app: NSRunningApplication) -> Bool {
    let name = (app.localizedName ?? "").lowercased()
    let bundle = (app.bundleIdentifier ?? "").lowercased()
    let tokens = ["brave", "chrome", "safari", "helium", "firefox", "arc", "webkit", "chromium", "edge"]
    return tokens.contains { name.contains($0) || bundle.contains($0) }
}

func primaryWindow(for pid: pid_t) -> AXUIElement? {
    guard AXIsProcessTrusted(), pid > 0 else { return nil }
    let appElem = AXUIElementCreateApplication(pid)
    AXUIElementSetMessagingTimeout(appElem, 0.25)
    if let winRef = axCopyAttr(appElem, kAXFocusedWindowAttribute),
       CFGetTypeID(winRef) == AXUIElementGetTypeID() {
        return (winRef as! AXUIElement)
    }
    if let winRef = axCopyAttr(appElem, kAXMainWindowAttribute),
       CFGetTypeID(winRef) == AXUIElementGetTypeID() {
        return (winRef as! AXUIElement)
    }
    if let winsRef = axCopyAttr(appElem, kAXWindowsAttribute) as? [AXUIElement],
       let first = winsRef.first {
        return first
    }
    return nil
}

func getWindowTitle(for pid: pid_t) -> String {
    guard let winElem = primaryWindow(for: pid) else { return "" }
    return axStringAttr(winElem, kAXTitleAttribute)
}

func getWindowAXRect(for pid: pid_t) -> CGRect? {
    guard let winElem = primaryWindow(for: pid),
          let pos = axPointAttr(winElem, kAXPositionAttribute),
          let sz = axSizeAttr(winElem, kAXSizeAttribute) else {
        return nil
    }
    return CGRect(origin: pos, size: sz)
}

func getSelectedText(for pid: pid_t) -> String {
    guard AXIsProcessTrusted(), pid > 0 else { return "" }
    let appElem = AXUIElementCreateApplication(pid)
    AXUIElementSetMessagingTimeout(appElem, 0.2)
    guard let focusedRef = axCopyAttr(appElem, kAXFocusedUIElementAttribute),
          CFGetTypeID(focusedRef) == AXUIElementGetTypeID() else {
        return ""
    }
    let focusedElem = focusedRef as! AXUIElement
    let raw = axStringAttr(focusedElem, kAXSelectedTextAttribute)
    return cleanText(raw, maxLen: 500)
}

func getFocusedElementSummary(for pid: pid_t) -> [String: Any]? {
    guard AXIsProcessTrusted(), pid > 0 else { return nil }
    let appElem = AXUIElementCreateApplication(pid)
    AXUIElementSetMessagingTimeout(appElem, 0.2)
    guard let focusedRef = axCopyAttr(appElem, kAXFocusedUIElementAttribute),
          CFGetTypeID(focusedRef) == AXUIElementGetTypeID() else {
        return nil
    }
    let focusedElem = focusedRef as! AXUIElement
    let role = axStringAttr(focusedElem, kAXRoleAttribute)
    guard !role.isEmpty else { return nil }
    let label = extractRichLabel(focusedElem, role: role)
    let value = cleanText(axStringAttr(focusedElem, kAXValueAttribute), maxLen: 120)
    guard inputRoles.contains(role) || !label.isEmpty || !value.isEmpty else {
        return nil
    }
    return [
        "role": role,
        "label": label,
        "value": value
    ]
}
