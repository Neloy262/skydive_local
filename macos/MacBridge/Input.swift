import Foundation
import AppKit
import ApplicationServices
import CoreGraphics

// MARK: - Subcommand: click

func cmdClick(_ args: [String]) {
    let parsed = parseArgs(args)
    guard let xStr = parsed.options["x"], let yStr = parsed.options["y"],
          let x = Int(xStr), let y = Int(yStr) else {
        printJSON(["ok": false, "error": "missing_x_or_y"])
        return
    }
    guard AXIsProcessTrusted() else {
        printJSON(["ok": false, "error": "accessibility_denied: enable Accessibility for your terminal app in System Settings -> Privacy & Security -> Accessibility"])
        return
    }
    let isDouble = parsed.flags.contains("double")
    let isRight = parsed.flags.contains("right")
    let desiredRole = parsed.options["role"] ?? ""

    let targetPid: pid_t
    if let pidStr = parsed.options["pid"], let p = pid_t(pidStr) {
        targetPid = p
    } else {
        targetPid = NSWorkspace.shared.frontmostApplication?.processIdentifier ?? 0
    }

    if targetPid > 0 {
        activateTargetApp(targetPid)
    }

    let pressableRoles: Set<String> = ["AXLink", "AXButton", "AXCheckBox", "AXRadioButton", "AXMenuItem"]
    if !isDouble && !isRight && pressableRoles.contains(desiredRole) && targetPid > 0 {
        let appElem = AXUIElementCreateApplication(targetPid)
        AXUIElementSetMessagingTimeout(appElem, 0.35)
        enableAppAccessibility(appElem)
        var hitRef: AXUIElement? = nil
        if AXUIElementCopyElementAtPosition(appElem, Float(x), Float(y), &hitRef) == .success,
           let hit = hitRef {
            var curr: AXUIElement? = hit
            for _ in 0..<6 {
                guard let node = curr else { break }
                if axStringAttr(node, kAXRoleAttribute) == desiredRole {
                    if AXUIElementPerformAction(node, kAXPressAction as CFString) == .success {
                        printJSON([
                            "ok": true,
                            "x": x,
                            "y": y,
                            "double": false,
                            "method": "ax_press"
                        ])
                        return
                    }
                    break
                }
                if let parentRef = axCopyAttr(node, kAXParentAttribute),
                   CFGetTypeID(parentRef) == AXUIElementGetTypeID() {
                    curr = (parentRef as! AXUIElement)
                } else {
                    curr = nil
                }
            }
        }
    }

    let pt = CGPoint(x: CGFloat(x), y: CGFloat(y))
    let button: CGMouseButton = isRight ? .right : .left
    let downType: CGEventType = isRight ? .rightMouseDown : .leftMouseDown
    let upType: CGEventType = isRight ? .rightMouseUp : .leftMouseUp

    if let moveEv = CGEvent(mouseEventSource: nil, mouseType: .mouseMoved, mouseCursorPosition: pt, mouseButton: button) {
        moveEv.post(tap: .cghidEventTap)
        Thread.sleep(forTimeInterval: 0.02)
    }

    let clicks = isDouble ? 2 : 1
    for clickState in 1...clicks {
        if let downEv = CGEvent(mouseEventSource: nil, mouseType: downType, mouseCursorPosition: pt, mouseButton: button) {
            downEv.setIntegerValueField(.mouseEventClickState, value: Int64(clickState))
            downEv.post(tap: .cghidEventTap)
        }
        Thread.sleep(forTimeInterval: 0.015)
        if let upEv = CGEvent(mouseEventSource: nil, mouseType: upType, mouseCursorPosition: pt, mouseButton: button) {
            upEv.setIntegerValueField(.mouseEventClickState, value: Int64(clickState))
            upEv.post(tap: .cghidEventTap)
        }
        if clickState < clicks {
            Thread.sleep(forTimeInterval: 0.03)
        }
    }

    if targetPid > 0 {
        let appElem = AXUIElementCreateApplication(targetPid)
        AXUIElementSetMessagingTimeout(appElem, 0.25)
        var hitRef: AXUIElement? = nil
        if AXUIElementCopyElementAtPosition(appElem, Float(x), Float(y), &hitRef) == .success,
           let hit = hitRef {
            var curr: AXUIElement? = hit
            for _ in 0..<4 {
                guard let node = curr else { break }
                let role = axStringAttr(node, kAXRoleAttribute)
                if inputRoles.contains(role) {
                    AXUIElementSetAttributeValue(node, kAXFocusedAttribute as CFString, kCFBooleanTrue)
                    break
                }
                if let parentRef = axCopyAttr(node, kAXParentAttribute),
                   CFGetTypeID(parentRef) == AXUIElementGetTypeID() {
                    curr = (parentRef as! AXUIElement)
                } else {
                    curr = nil
                }
            }
        }
    }

    printJSON([
        "ok": true,
        "x": x,
        "y": y,
        "double": isDouble,
        "method": "cgevent"
    ])
}

// MARK: - Subcommand: type

private func postCGEventText(_ text: String, evSrc: CGEventSource?) {
    let lines = text.components(separatedBy: "\n")
    for (lineIdx, segment) in lines.enumerated() {
        if !segment.isEmpty {
            let utf16Units = Array(segment.utf16)
            let chunkSize = 8
            var offset = 0
            while offset < utf16Units.count {
                let end = min(offset + chunkSize, utf16Units.count)
                var chunk = Array(utf16Units[offset..<end])
                if let downEv = CGEvent(keyboardEventSource: evSrc, virtualKey: 0, keyDown: true) {
                    downEv.keyboardSetUnicodeString(stringLength: chunk.count, unicodeString: &chunk)
                    downEv.post(tap: .cghidEventTap)
                }
                if let upEv = CGEvent(keyboardEventSource: evSrc, virtualKey: 0, keyDown: false) {
                    upEv.keyboardSetUnicodeString(stringLength: chunk.count, unicodeString: &chunk)
                    upEv.post(tap: .cghidEventTap)
                }
                Thread.sleep(forTimeInterval: 0.005)
                offset = end
            }
        }
        if lineIdx < lines.count - 1 {
            if let downEv = CGEvent(keyboardEventSource: evSrc, virtualKey: 36, keyDown: true) {
                downEv.post(tap: .cghidEventTap)
            }
            Thread.sleep(forTimeInterval: 0.01)
            if let upEv = CGEvent(keyboardEventSource: evSrc, virtualKey: 36, keyDown: false) {
                upEv.post(tap: .cghidEventTap)
            }
        }
    }
}

private func pasteTextWithRestore(_ text: String, evSrc: CGEventSource?) -> Bool {
    let pb = NSPasteboard.general
    let prevText = pb.string(forType: .string)
    pb.clearContents()
    guard pb.setString(text, forType: .string) else {
        return false
    }
    Thread.sleep(forTimeInterval: 0.02)
    let vKey: CGKeyCode = 9
    if let downEv = CGEvent(keyboardEventSource: evSrc, virtualKey: vKey, keyDown: true) {
        downEv.flags = .maskCommand
        downEv.post(tap: .cghidEventTap)
    }
    Thread.sleep(forTimeInterval: 0.015)
    if let upEv = CGEvent(keyboardEventSource: evSrc, virtualKey: vKey, keyDown: false) {
        upEv.flags = .maskCommand
        upEv.post(tap: .cghidEventTap)
    }
    Thread.sleep(forTimeInterval: 0.06)
    pb.clearContents()
    if let prev = prevText {
        pb.setString(prev, forType: .string)
    }
    return true
}

func cmdType(_ args: [String]) {
    let parsed = parseArgs(args)
    let text = parsed.options["text"] ?? ""
    let submit = parsed.flags.contains("submit")
    let requestedMethod = (parsed.options["method"] ?? "auto").lowercased()

    guard AXIsProcessTrusted() else {
        printJSON(["ok": false, "error": "accessibility_denied: enable Accessibility for your terminal app in System Settings -> Privacy & Security -> Accessibility"])
        return
    }

    let targetPid: pid_t
    if let pidStr = parsed.options["pid"], let p = pid_t(pidStr), p > 0 {
        targetPid = p
        activateTargetApp(targetPid)
    } else {
        targetPid = NSWorkspace.shared.frontmostApplication?.processIdentifier ?? 0
    }

    var focusedInputElem: AXUIElement? = nil
    var focusedRawElem: AXUIElement? = nil
    if targetPid > 0 {
        let appElem = AXUIElementCreateApplication(targetPid)
        AXUIElementSetMessagingTimeout(appElem, 0.25)
        if let focRef = axCopyAttr(appElem, kAXFocusedUIElementAttribute),
           CFGetTypeID(focRef) == AXUIElementGetTypeID() {
            let rawNode = focRef as! AXUIElement
            focusedRawElem = rawNode
            var curr: AXUIElement? = rawNode
            for _ in 0..<3 {
                guard let node = curr else { break }
                let role = axStringAttr(node, kAXRoleAttribute)
                if inputRoles.contains(role) {
                    focusedInputElem = node
                    break
                }
                if let parentRef = axCopyAttr(node, kAXParentAttribute),
                   CFGetTypeID(parentRef) == AXUIElementGetTypeID() {
                    curr = (parentRef as! AXUIElement)
                } else {
                    curr = nil
                }
            }
        }
    }

    let inWebArea: Bool
    if let inputEl = focusedInputElem {
        inWebArea = isInsideWebArea(inputEl)
    } else if let rawEl = focusedRawElem {
        inWebArea = isInsideWebArea(rawEl)
    } else {
        inWebArea = false
    }

    let evSrc = CGEventSource(stateID: .hidSystemState)
    var methodUsed = "cgevent"

    if !text.isEmpty {
        if requestedMethod == "paste" || (requestedMethod == "auto" && inWebArea && (text.count > 120 || text.contains("\n"))) {
            if pasteTextWithRestore(text, evSrc: evSrc) {
                methodUsed = "paste"
            } else {
                postCGEventText(text, evSrc: evSrc)
                methodUsed = "cgevent"
            }
        } else if requestedMethod == "ax" || (requestedMethod == "auto" && !inWebArea) {
            var typedViaAX = false
            if let inputEl = focusedInputElem {
                if AXUIElementSetAttributeValue(inputEl, kAXValueAttribute as CFString, text as CFTypeRef) == .success {
                    typedViaAX = true
                    AXUIElementSetAttributeValue(inputEl, kAXFocusedAttribute as CFString, kCFBooleanTrue)
                    methodUsed = "ax_value"
                }
            }
            if !typedViaAX {
                postCGEventText(text, evSrc: evSrc)
                methodUsed = "cgevent"
            }
        } else {
            // Inside AXWebArea for short single-line input (e.g. React/Vue/ProseMirror), CGEvent fires genuine DOM input events.
            postCGEventText(text, evSrc: evSrc)
            methodUsed = "cgevent"
        }
    }

    if submit {
        Thread.sleep(forTimeInterval: 0.10)
        if !inWebArea, let inputEl = focusedInputElem {
            AXUIElementPerformAction(inputEl, kAXConfirmAction as CFString)
            Thread.sleep(forTimeInterval: 0.05)
        }
        if let downEv = CGEvent(keyboardEventSource: evSrc, virtualKey: 36, keyDown: true) {
            downEv.post(tap: .cghidEventTap)
        }
        Thread.sleep(forTimeInterval: 0.02)
        if let upEv = CGEvent(keyboardEventSource: evSrc, virtualKey: 36, keyDown: false) {
            upEv.post(tap: .cghidEventTap)
        }
    }

    printJSON([
        "ok": true,
        "typed_length": text.count,
        "submitted": submit,
        "method": methodUsed,
        "in_web_area": inWebArea
    ])
}

// MARK: - Subcommand: hotkey

func cmdHotkey(_ args: [String]) {
    let parsed = parseArgs(args)
    guard let combo = parsed.options["keys"], !combo.isEmpty else {
        printJSON(["ok": false, "error": "missing_keys"])
        return
    }
    guard AXIsProcessTrusted() else {
        printJSON(["ok": false, "error": "accessibility_denied: enable Accessibility for your terminal app in System Settings -> Privacy & Security -> Accessibility"])
        return
    }

    if let pidStr = parsed.options["pid"], let targetPid = pid_t(pidStr), targetPid > 0 {
        activateTargetApp(targetPid)
    }

    let parts = combo.lowercased()
        .split(separator: "+")
        .map { String($0).trimmingCharacters(in: .whitespaces) }

    var modifiers: CGEventFlags = []
    var mainKey: String? = nil

    for part in parts {
        switch part {
        case "cmd", "command":
            modifiers.insert(.maskCommand)
        case "shift":
            modifiers.insert(.maskShift)
        case "opt", "option", "alt":
            modifiers.insert(.maskAlternate)
        case "ctrl", "control":
            modifiers.insert(.maskControl)
        case "fn":
            modifiers.insert(.maskSecondaryFn)
        default:
            mainKey = part
        }
    }

    guard let keyName = mainKey, let keyCode = keyCodeMap[keyName] else {
        printJSON(["ok": false, "error": "unknown_key: \(mainKey ?? combo)"])
        return
    }

    if let downEv = CGEvent(keyboardEventSource: nil, virtualKey: keyCode, keyDown: true) {
        downEv.flags = modifiers
        downEv.post(tap: .cghidEventTap)
    }
    Thread.sleep(forTimeInterval: 0.015)
    if let upEv = CGEvent(keyboardEventSource: nil, virtualKey: keyCode, keyDown: false) {
        upEv.flags = modifiers
        upEv.post(tap: .cghidEventTap)
    }

    printJSON([
        "ok": true,
        "keys": combo
    ])
}

// MARK: - Subcommand: scroll

func cmdScroll(_ args: [String]) {
    let parsed = parseArgs(args)
    let direction = (parsed.options["direction"] ?? "down").lowercased()
    let amount = max(1, min(30, Int(parsed.options["amount"] ?? "6") ?? 6))

    guard AXIsProcessTrusted() else {
        printJSON(["ok": false, "error": "accessibility_denied: enable Accessibility for your terminal app in System Settings -> Privacy & Security -> Accessibility"])
        return
    }

    let targetPid: pid_t
    if let pidStr = parsed.options["pid"], let p = pid_t(pidStr) {
        targetPid = p
    } else {
        targetPid = NSWorkspace.shared.frontmostApplication?.processIdentifier ?? 0
    }

    if targetPid > 0 {
        activateTargetApp(targetPid)
    }

    if direction == "top" || direction == "bottom" {
        let keyCode: CGKeyCode = direction == "top" ? 126 : 125
        if let downEv = CGEvent(keyboardEventSource: nil, virtualKey: keyCode, keyDown: true) {
            downEv.flags = .maskCommand
            downEv.post(tap: .cghidEventTap)
        }
        Thread.sleep(forTimeInterval: 0.015)
        if let upEv = CGEvent(keyboardEventSource: nil, virtualKey: keyCode, keyDown: false) {
            upEv.flags = .maskCommand
            upEv.post(tap: .cghidEventTap)
        }
        printJSON(["ok": true, "direction": direction, "amount": amount, "method": "cmd_arrow"])
        return
    }

    var wheel1: Int32 = 0
    var wheel2: Int32 = 0
    let perTick = Int32(max(2, amount))
    switch direction {
    case "down":
        wheel1 = -perTick
    case "up":
        wheel1 = perTick
    case "left":
        wheel2 = perTick
    case "right":
        wheel2 = -perTick
    default:
        printJSON(["ok": false, "error": "unknown_direction: \(direction)"])
        return
    }

    if targetPid > 0 {
        if let win = primaryWindow(for: targetPid),
           let winPos = axPointAttr(win, kAXPositionAttribute),
           let winSz = axSizeAttr(win, kAXSizeAttribute) {
            let centerPt = CGPoint(x: winPos.x + winSz.width / 2.0, y: winPos.y + winSz.height / 2.0)
            if let moveEv = CGEvent(mouseEventSource: nil, mouseType: .mouseMoved, mouseCursorPosition: centerPt, mouseButton: .left) {
                moveEv.post(tap: .cghidEventTap)
                Thread.sleep(forTimeInterval: 0.02)
            }
        }
    }

    let evSrc = CGEventSource(stateID: .hidSystemState)
    for tick in 0..<5 {
        if let ev = CGEvent(
            scrollWheelEvent2Source: evSrc,
            units: .line,
            wheelCount: 2,
            wheel1: wheel1,
            wheel2: wheel2,
            wheel3: 0
        ) {
            ev.post(tap: .cghidEventTap)
        }
        if tick < 4 {
            Thread.sleep(forTimeInterval: 0.025)
        }
    }

    printJSON(["ok": true, "direction": direction, "amount": amount, "method": "cgevent_scroll"])
}
