import Foundation
import AppKit
import ApplicationServices
import CoreGraphics
import Vision

// MARK: - Subcommand: ocr-screen

func cmdOCRScreen(_ args: [String]) {
    let parsed = parseArgs(args)
    let maxItems = max(1, min(200, Int(parsed.options["max-items"] ?? "60") ?? 60))

    let frontApp = NSWorkspace.shared.frontmostApplication
    let appName = frontApp?.localizedName ?? "Unknown"
    let pid = frontApp?.processIdentifier ?? 0
    let winTitle = getWindowTitle(for: pid)

    let tmpPath = "/tmp/skydive_ocr_\(ProcessInfo.processInfo.processIdentifier).png"
    defer {
        try? FileManager.default.removeItem(atPath: tmpPath)
    }

    let proc = Process()
    proc.executableURL = URL(fileURLWithPath: "/usr/sbin/screencapture")
    proc.arguments = ["-x", "-m", tmpPath]
    proc.standardOutput = FileHandle.nullDevice
    proc.standardError = FileHandle.nullDevice
    do {
        try proc.run()
        proc.waitUntilExit()
    } catch {
        printJSON(["ok": false, "error": "screen_recording_denied", "elements": []])
        return
    }

    guard proc.terminationStatus == 0,
          FileManager.default.fileExists(atPath: tmpPath),
          let imgData = try? Data(contentsOf: URL(fileURLWithPath: tmpPath)),
          !imgData.isEmpty,
          let nsImage = NSImage(data: imgData),
          let cgImage = nsImage.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
        printJSON(["ok": false, "error": "screen_recording_denied", "elements": []])
        return
    }

    let pH = primaryScreenHeight()
    let primaryNS = NSScreen.screens.first?.frame ?? NSScreen.main?.frame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
    let primaryAX = nsRectToAX(primaryNS, primaryHeight: pH)
    let screenW = primaryAX.width > 0 ? primaryAX.width : CGFloat(cgImage.width)
    let screenH = primaryAX.height > 0 ? primaryAX.height : CGFloat(cgImage.height)

    var recognized: [(y: Int, x: Int, item: [String: Any])] = []
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = true
    request.recognitionLanguages = ["en-US"]

    let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
    do {
        try handler.perform([request])
    } catch {
        printJSON(["ok": false, "error": "ocr_failed: \(error.localizedDescription)", "elements": []])
        return
    }

    if let observations = request.results {
        for obs in observations {
            guard let top = obs.topCandidates(1).first else { continue }
            if top.confidence < 0.35 { continue }
            let label = cleanText(top.string, maxLen: 120)
            if label.count < 2 { continue }
            let box = obs.boundingBox
            let w = max(1, Int(round(box.width * screenW)))
            let h = max(1, Int(round(box.height * screenH)))
            let cx = Int(round(primaryAX.origin.x + (box.origin.x + box.width / 2.0) * screenW))
            let cy = Int(round(primaryAX.origin.y + (1.0 - (box.origin.y + box.height / 2.0)) * screenH))
            let item: [String: Any] = [
                "role": "AXOCRText",
                "label": label,
                "x": cx,
                "y": cy,
                "w": w,
                "h": h,
                "confidence": round(Double(top.confidence) * 1000.0) / 1000.0
            ]
            recognized.append((y: cy, x: cx, item: item))
        }
    }

    recognized.sort { lhs, rhs in
        if abs(lhs.y - rhs.y) > 8 {
            return lhs.y < rhs.y
        }
        return lhs.x < rhs.x
    }

    var elements: [[String: Any]] = []
    for (idx, entry) in recognized.prefix(maxItems).enumerated() {
        var item = entry.item
        item["id"] = idx + 1
        elements.append(item)
    }

    printJSON([
        "ok": true,
        "app": appName,
        "pid": Int(pid),
        "window_title": winTitle,
        "elements": elements
    ])
}

// MARK: - Subcommand: window

private func targetAppsForWindowAction(pidOpt: String?) -> [NSRunningApplication] {
    if let pidStr = pidOpt, let p = pid_t(pidStr), p > 0,
       let app = NSRunningApplication(processIdentifier: p) {
        return [app]
    }
    return NSWorkspace.shared.runningApplications.filter { $0.activationPolicy == .regular }
}

private func isFinderDesktopBackdrop(app: NSRunningApplication, win: AXUIElement, title: String, pos: CGPoint, sz: CGSize) -> Bool {
    guard (app.bundleIdentifier ?? "").lowercased() == "com.apple.finder" else {
        return false
    }
    if !title.isEmpty {
        return false
    }
    let role = axStringAttr(win, kAXRoleAttribute)
    let subrole = axStringAttr(win, kAXSubroleAttribute)
    if role == "AXScrollArea" || subrole == "AXDesktop" {
        return true
    }
    return pos.x <= 1 && pos.y <= 1 && sz.width >= 600 && sz.height >= 500
}

private func cmdWindowList(pidOpt: String?) {
    let frontPid = NSWorkspace.shared.frontmostApplication?.processIdentifier ?? 0
    var windowsOut: [[String: Any]] = []

    for app in targetAppsForWindowAction(pidOpt: pidOpt) {
        let pid = app.processIdentifier
        let appName = app.localizedName ?? ""
        let appElem = AXUIElementCreateApplication(pid)
        AXUIElementSetMessagingTimeout(appElem, 0.2)
        guard let axWins = axCopyAttr(appElem, kAXWindowsAttribute) as? [AXUIElement] else {
            continue
        }
        let focusedWin = primaryWindow(for: pid)
        for win in axWins {
            let title = axStringAttr(win, kAXTitleAttribute)
            let isMin = axBoolAttr(win, kAXMinimizedAttribute) ?? false
            let pos = axPointAttr(win, kAXPositionAttribute) ?? CGPoint.zero
            let sz = axSizeAttr(win, kAXSizeAttribute) ?? CGSize.zero
            if title.isEmpty && sz.width < 10 && sz.height < 10 {
                continue
            }
            if isFinderDesktopBackdrop(app: app, win: win, title: title, pos: pos, sz: sz) {
                continue
            }
            let isFocused = (pid == frontPid) && (focusedWin != nil) && CFEqual(focusedWin!, win)
            windowsOut.append([
                "app": appName,
                "pid": Int(pid),
                "title": title,
                "minimized": isMin,
                "focused": isFocused,
                "x": Int(pos.x),
                "y": Int(pos.y),
                "w": Int(sz.width),
                "h": Int(sz.height)
            ])
        }
    }

    printJSON([
        "ok": true,
        "action": "list",
        "windows": windowsOut,
        "count": windowsOut.count
    ])
}

private func cmdWindowFocus(pidOpt: String?, titleOpt: String?) {
    let wantTitle = (titleOpt ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    var matchedApp: NSRunningApplication? = nil
    var matchedWin: AXUIElement? = nil
    var matchedTitle = ""

    for app in targetAppsForWindowAction(pidOpt: pidOpt) {
        let pid = app.processIdentifier
        let appElem = AXUIElementCreateApplication(pid)
        AXUIElementSetMessagingTimeout(appElem, 0.25)
        guard let axWins = axCopyAttr(appElem, kAXWindowsAttribute) as? [AXUIElement] else {
            continue
        }
        for win in axWins {
            let title = axStringAttr(win, kAXTitleAttribute)
            let pos = axPointAttr(win, kAXPositionAttribute) ?? CGPoint.zero
            let sz = axSizeAttr(win, kAXSizeAttribute) ?? CGSize.zero
            if title.isEmpty && sz.width < 10 && sz.height < 10 {
                continue
            }
            if isFinderDesktopBackdrop(app: app, win: win, title: title, pos: pos, sz: sz) {
                continue
            }
            if wantTitle.isEmpty || title.lowercased().contains(wantTitle) {
                matchedApp = app
                matchedWin = win
                matchedTitle = title
                break
            }
        }
        if matchedWin != nil {
            break
        }
    }

    guard let app = matchedApp, let win = matchedWin else {
        printJSON(["ok": false, "error": "window_not_found"])
        return
    }

    let ownerPid = app.processIdentifier
    let wasMinimized = axBoolAttr(win, kAXMinimizedAttribute) ?? false
    if wasMinimized {
        AXUIElementSetAttributeValue(win, kAXMinimizedAttribute as CFString, kCFBooleanFalse)
        Thread.sleep(forTimeInterval: 0.08)
    }
    AXUIElementSetAttributeValue(win, kAXMainAttribute as CFString, kCFBooleanTrue)
    AXUIElementPerformAction(win, kAXRaiseAction as CFString)
    activateTargetApp(ownerPid)

    printJSON([
        "ok": true,
        "action": "focus",
        "app": app.localizedName ?? "",
        "pid": Int(ownerPid),
        "title": matchedTitle,
        "unminimized": wasMinimized
    ])
}

func cmdWindow(_ args: [String]) {
    let parsed = parseArgs(args)
    let action = (parsed.options["action"] ?? "").lowercased()
    guard !action.isEmpty else {
        printJSON(["ok": false, "error": "missing_action"])
        return
    }
    guard AXIsProcessTrusted() else {
        printJSON(["ok": false, "error": "accessibility_denied: enable Accessibility for your terminal app in System Settings -> Privacy & Security -> Accessibility"])
        return
    }

    if action == "list" || action == "list_windows" {
        cmdWindowList(pidOpt: parsed.options["pid"])
        return
    }
    if action == "focus" || action == "focus_window" {
        cmdWindowFocus(pidOpt: parsed.options["pid"], titleOpt: parsed.options["title"])
        return
    }

    let targetPid: pid_t
    if let pidStr = parsed.options["pid"], let p = pid_t(pidStr) {
        targetPid = p
    } else {
        targetPid = NSWorkspace.shared.frontmostApplication?.processIdentifier ?? 0
    }
    guard targetPid > 0 else {
        printJSON(["ok": false, "error": "no_frontmost_app"])
        return
    }

    activateTargetApp(targetPid)

    let appElem = AXUIElementCreateApplication(targetPid)
    AXUIElementSetMessagingTimeout(appElem, 0.5)

    guard let win = primaryWindow(for: targetPid) else {
        printJSON(["ok": false, "error": "no_window_found"])
        return
    }

    let currentPos = axPointAttr(win, kAXPositionAttribute)
    let currentSz = axSizeAttr(win, kAXSizeAttribute)

    if action == "get_frame" {
        if let pos = currentPos, let sz = currentSz {
            printJSON([
                "ok": true,
                "action": action,
                "x": Int(pos.x),
                "y": Int(pos.y),
                "w": Int(sz.width),
                "h": Int(sz.height)
            ])
        } else {
            printJSON(["ok": false, "error": "window_frame_unavailable"])
        }
        return
    }

    if action == "minimize" {
        AXUIElementSetAttributeValue(win, kAXMinimizedAttribute as CFString, kCFBooleanTrue)
        printJSON(["ok": true, "action": action])
        return
    }

    if action == "fullscreen" {
        AXUIElementSetAttributeValue(win, "AXFullScreen" as CFString, kCFBooleanTrue)
        printJSON(["ok": true, "action": action])
        return
    }

    let currentRect: CGRect? = (currentPos != nil && currentSz != nil)
        ? CGRect(origin: currentPos!, size: currentSz!)
        : nil
    let targetScreen = screenContaining(axRect: currentRect)
    let pH = primaryScreenHeight()
    let visibleNS = targetScreen?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 875)
    let visAX = nsRectToAX(visibleNS, primaryHeight: pH)
    let visX = visAX.origin.x
    let visY = visAX.origin.y
    let visW = visAX.width
    let visH = visAX.height

    let tx: CGFloat
    let ty: CGFloat
    let tw: CGFloat
    let th: CGFloat

    switch action {
    case "left_half":
        tx = visX
        ty = visY
        tw = floor(visW / 2.0)
        th = visH
    case "right_half":
        tx = visX + floor(visW / 2.0)
        ty = visY
        tw = ceil(visW / 2.0)
        th = visH
    case "top_half":
        tx = visX
        ty = visY
        tw = visW
        th = floor(visH / 2.0)
    case "bottom_half":
        tx = visX
        ty = visY + floor(visH / 2.0)
        tw = visW
        th = ceil(visH / 2.0)
    case "maximize", "restore":
        AXUIElementSetAttributeValue(win, "AXFullScreen" as CFString, kCFBooleanFalse)
        tx = visX
        ty = visY
        tw = visW
        th = visH
    case "center":
        tw = floor(visW * 0.75)
        th = floor(visH * 0.80)
        tx = visX + floor((visW - tw) / 2.0)
        ty = visY + floor((visH - th) / 2.0)
    default:
        printJSON(["ok": false, "error": "unknown_window_action: \(action)"])
        return
    }

    AXUIElementSetAttributeValue(win, kAXMinimizedAttribute as CFString, kCFBooleanFalse)
    var pt = CGPoint(x: tx, y: ty)
    var sz = CGSize(width: tw, height: th)
    for _ in 0..<4 {
        if let sVal = AXValueCreate(.cgSize, &sz) {
            AXUIElementSetAttributeValue(win, kAXSizeAttribute as CFString, sVal)
        }
        Thread.sleep(forTimeInterval: 0.04)
        if let pVal = AXValueCreate(.cgPoint, &pt) {
            AXUIElementSetAttributeValue(win, kAXPositionAttribute as CFString, pVal)
        }
        Thread.sleep(forTimeInterval: 0.04)
        if let sVal = AXValueCreate(.cgSize, &sz) {
            AXUIElementSetAttributeValue(win, kAXSizeAttribute as CFString, sVal)
        }
        Thread.sleep(forTimeInterval: 0.04)

        if let actualPos = axPointAttr(win, kAXPositionAttribute),
           let actualSz = axSizeAttr(win, kAXSizeAttribute),
           abs(actualPos.x - tx) <= 15,
           abs(actualPos.y - ty) <= 15,
           abs(actualSz.width - tw) <= 25,
           abs(actualSz.height - th) <= 25 {
            break
        }
    }
    if let actualPos = axPointAttr(win, kAXPositionAttribute),
       abs(actualPos.x - tx) > 15 || abs(actualPos.y - ty) > 15 {
        if let pVal = AXValueCreate(.cgPoint, &pt) {
            AXUIElementSetAttributeValue(win, kAXPositionAttribute as CFString, pVal)
        }
        Thread.sleep(forTimeInterval: 0.04)
    }

    printJSON([
        "ok": true,
        "action": action,
        "x": Int(tx),
        "y": Int(ty),
        "w": Int(tw),
        "h": Int(th)
    ])
}
