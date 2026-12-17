import Foundation
import AppKit
import ApplicationServices
import CoreGraphics
import AVFoundation

// MARK: - Subcommand: permissions

func cmdPermissions(_ args: [String]) {
    let parsed = parseArgs(args)
    let prompt = parsed.flags.contains("prompt")

    let accessibility: Bool
    if prompt {
        let opts: CFDictionary = [("AXTrustedCheckOptionPrompt" as CFString): true] as CFDictionary
        accessibility = AXIsProcessTrustedWithOptions(opts)
    } else {
        accessibility = AXIsProcessTrusted()
    }

    var micStatus = AVCaptureDevice.authorizationStatus(for: .audio)
    if micStatus == .notDetermined && prompt {
        let sem = DispatchSemaphore(value: 0)
        AVCaptureDevice.requestAccess(for: .audio) { _ in
            sem.signal()
        }
        sem.wait()
        micStatus = AVCaptureDevice.authorizationStatus(for: .audio)
    }

    let micString: String
    switch micStatus {
    case .authorized: micString = "authorized"
    case .denied: micString = "denied"
    case .restricted: micString = "restricted"
    case .notDetermined: micString = "not_determined"
    @unknown default: micString = "not_determined"
    }

    var screenRecording = CGPreflightScreenCaptureAccess()
    if !screenRecording && prompt {
        screenRecording = CGRequestScreenCaptureAccess()
    }

    printJSON([
        "accessibility": accessibility,
        "microphone": micString,
        "screen_recording": screenRecording
    ])
}

// MARK: - Subcommand: check-abort

func cmdCheckAbort() {
    let raw = CGEventSource.flagsState(.hidSystemState).rawValue
    let leftOpt = (raw & NX_DEVICELALTKEYMASK) != 0
    let rightOpt = (raw & NX_DEVICERALTKEYMASK) != 0
    let aborted = (raw & ABORT_MASK) == ABORT_MASK
    printJSON([
        "aborted": aborted,
        "right_option": rightOpt,
        "left_option": leftOpt
    ])
}

// MARK: - Subcommand: state

func cmdState() {
    let frontApp = NSWorkspace.shared.frontmostApplication
    let appName = frontApp?.localizedName ?? ""
    let bundleId = frontApp?.bundleIdentifier ?? ""
    let pid = frontApp?.processIdentifier ?? 0

    let regularApps = NSWorkspace.shared.runningApplications
        .filter { $0.activationPolicy == .regular }
    let runningApps = regularApps.compactMap { $0.localizedName }
    let runningAppList: [[String: Any]] = regularApps.compactMap { app in
        guard let name = app.localizedName, !name.isEmpty else { return nil }
        return [
            "name": name,
            "pid": Int(app.processIdentifier),
            "bundle_id": app.bundleIdentifier ?? ""
        ]
    }

    let winRect = getWindowAXRect(for: pid)
    let targetScreen = screenContaining(axRect: winRect)
    let screenFrame = targetScreen?.frame ?? CGRect(x: 0, y: 0, width: 1440, height: 900)
    let windowTitle = getWindowTitle(for: pid)
    let selectedText = getSelectedText(for: pid)
    let focusedElem = getFocusedElementSummary(for: pid)

    var payload: [String: Any] = [
        "frontmost_app": appName,
        "bundle_id": bundleId,
        "pid": Int(pid),
        "window_title": windowTitle,
        "selected_text": selectedText,
        "running_apps": runningApps,
        "running_app_list": runningAppList,
        "screen_width": Int(screenFrame.width),
        "screen_height": Int(screenFrame.height),
        "screens": allScreensSnapshot()
    ]
    if let focused = focusedElem {
        payload["focused_element"] = focused
    }
    printJSON(payload)
}

private func enrichStateFields(_ item: inout [String: Any], element: AXUIElement, role: String) {
    if axBoolAttr(element, kAXEnabledAttribute) == false {
        item["enabled"] = false
    }
    if axBoolAttr(element, kAXSelectedAttribute) == true {
        item["selected"] = true
    }
    if axBoolAttr(element, kAXFocusedAttribute) == true {
        item["focused"] = true
    }
    if role == "AXCheckBox" {
        let subrole = axStringAttr(element, kAXSubroleAttribute)
        if subrole == "AXSwitch" {
            item["subrole"] = "AXSwitch"
        }
    }
}

// MARK: - Query Filtering Helpers

private func queryMatchScore(_ item: [String: Any], rawQuery: String, tokens: [String]) -> Int {
    guard !tokens.isEmpty else { return 1 }
    let label = ((item["label"] as? String) ?? "").lowercased()
    let value = ((item["value"] as? String) ?? "").lowercased()
    let url = ((item["url"] as? String) ?? "").lowercased()
    let role = ((item["role"] as? String) ?? "").lowercased()
    let haystack = "\(label) \(value) \(url) \(role)"
    if haystack.contains(rawQuery) {
        return 3
    }
    if tokens.allSatisfy({ haystack.contains($0) }) {
        return 2
    }
    if tokens.contains(where: { haystack.contains($0) }) {
        return 1
    }
    return 0
}

private func filterAndSortElements(
    _ items: [[String: Any]],
    rawQuery: String,
    tokens: [String],
    maxElements: Int
) -> [[String: Any]] {
    if tokens.isEmpty {
        return Array(items.prefix(maxElements))
    }
    var scored: [(score: Int, y: Int, x: Int, item: [String: Any])] = []
    for item in items {
        let score = queryMatchScore(item, rawQuery: rawQuery, tokens: tokens)
        if score > 0 {
            let y = (item["y"] as? Int) ?? 0
            let x = (item["x"] as? Int) ?? 0
            scored.append((score: score, y: y, x: x, item: item))
        }
    }
    scored.sort { lhs, rhs in
        if lhs.score != rhs.score {
            return lhs.score > rhs.score
        }
        if lhs.y != rhs.y {
            return lhs.y < rhs.y
        }
        return lhs.x < rhs.x
    }
    return Array(scored.prefix(maxElements).map { $0.item })
}

// MARK: - Subcommand: ui-tree

func cmdUITree(_ args: [String]) {
    let parsed = parseArgs(args)
    let maxElements = Int(parsed.options["max-elements"] ?? "60") ?? 60
    let rawQuery = (parsed.options["query"] ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    let queryTokens = rawQuery.split(whereSeparator: { $0.isWhitespace }).map(String.init)
    let hasQuery = !queryTokens.isEmpty

    guard AXIsProcessTrusted() else {
        printJSON([
            "ok": false,
            "error": "accessibility_denied",
            "elements": []
        ])
        return
    }

    let targetApp: NSRunningApplication?
    if let pidStr = parsed.options["pid"], let pid = pid_t(pidStr) {
        targetApp = NSRunningApplication(processIdentifier: pid)
    } else {
        targetApp = NSWorkspace.shared.frontmostApplication
    }

    guard let app = targetApp else {
        printJSON([
            "ok": false,
            "error": "no_target_application",
            "elements": []
        ])
        return
    }

    let pid = app.processIdentifier
    let appName = app.localizedName ?? ""
    let appElem = AXUIElementCreateApplication(pid)
    AXUIElementSetMessagingTimeout(appElem, 0.35)
    enableAppAccessibility(appElem)

    var rootWin: AXUIElement? = nil
    if let winRef = axCopyAttr(appElem, kAXFocusedWindowAttribute),
       CFGetTypeID(winRef) == AXUIElementGetTypeID() {
        rootWin = (winRef as! AXUIElement)
    } else if let winRef = axCopyAttr(appElem, kAXMainWindowAttribute),
              CFGetTypeID(winRef) == AXUIElementGetTypeID() {
        rootWin = (winRef as! AXUIElement)
    } else if let winsRef = axCopyAttr(appElem, kAXWindowsAttribute) as? [AXUIElement],
              let first = winsRef.first {
        rootWin = first
    }

    guard let windowElem = rootWin else {
        printJSON([
            "ok": true,
            "app": appName,
            "pid": Int(pid),
            "window_title": "",
            "has_web_area": false,
            "elements": []
        ])
        return
    }

    let winTitle = axStringAttr(windowElem, kAXTitleAttribute)

    var webArea = findWebArea(in: windowElem)
    if isBrowserApp(app) {
        for _ in 0..<3 {
            let hasChildren: Bool
            if let wa = webArea,
               let kids = axCopyAttr(wa, kAXChildrenAttribute) as? [AXUIElement],
               !kids.isEmpty {
                hasChildren = true
            } else {
                hasChildren = false
            }
            if hasChildren { break }
            Thread.sleep(forTimeInterval: 0.25)
            enableAppAccessibility(appElem)
            webArea = findWebArea(in: windowElem)
        }
    }

    if isBrowserApp(app), let webRoot = webArea {
        let webUrl = {
            let u = axURLAttr(webRoot)
            if !u.isEmpty { return u }
            return axURLAttr(windowElem)
        }()
        let isYouTubePage = webUrl.lowercased().contains("youtube.com") || winTitle.lowercased().contains("youtube")
        let ytChromeLabels: Set<String> = [
            "skip navigation", "youtube home", "home", "subscriptions", "history",
            "shorts", "you", "library", "liked videos", "watch later"
        ]
        let ytChromePaths = [
            "/feed/subscriptions", "/feed/history", "/feed/you", "/feed/playlists", "/paid_memberships"
        ]

        let winPos = axPointAttr(windowElem, kAXPositionAttribute) ?? CGPoint.zero
        let winSize = axSizeAttr(windowElem, kAXSizeAttribute) ?? CGSize(width: 1440, height: 900)
        let webPos = axPointAttr(webRoot, kAXPositionAttribute) ?? winPos

        let vpLeft = max(winPos.x, webPos.x)
        let vpTop = max(winPos.y, webPos.y)
        let vpRight = winPos.x + winSize.width
        let vpBottom = winPos.y + winSize.height

        let maxDepth = 45
        let maxVisited = 8000
        let maxStatic = hasQuery ? 40 : 6
        let collectCap = hasQuery ? maxVisited : maxElements * 3

        var visitedCount = 0
        var inputElements: [[String: Any]] = []
        var otherInteractive: [[String: Any]] = []
        var staticElements: [[String: Any]] = []
        var seenKeys: [(String, String, Int)] = []
        var watchIndexById: [String: Int] = [:]
        var queue: [(AXUIElement, Int)] = [(webRoot, 0)]
        var head = 0

        while head < queue.count && visitedCount < maxVisited && (inputElements.count + otherInteractive.count) < collectCap {
            let (curr, depth) = queue[head]
            head += 1
            visitedCount += 1

            let role = axStringAttr(curr, kAXRoleAttribute)
            if interestingRoles.contains(role) {
                let compactFormControl = role == "AXCheckBox" || role == "AXRadioButton" || role == "AXSlider" || role == "AXPopUpButton" || role == "AXButton" || role == "AXMenuItem"
                let minW: CGFloat = compactFormControl ? 8 : 14
                let minH: CGFloat = compactFormControl ? 8 : 12
                if let pos = axPointAttr(curr, kAXPositionAttribute),
                   let sz = axSizeAttr(curr, kAXSizeAttribute),
                   sz.width >= minW && sz.height >= minH {

                    let clickX: Int
                    if role == "AXLink" && sz.width > 240 {
                        clickX = Int(pos.x + min(sz.width / 2.0, 110.0))
                    } else {
                        clickX = Int(pos.x + sz.width / 2.0)
                    }
                    let clickY: Int
                    if role == "AXLink" && sz.height > 80 {
                        clickY = Int(pos.y + min(sz.height / 2.0, 28.0))
                    } else {
                        clickY = Int(pos.y + sz.height / 2.0)
                    }

                    if CGFloat(clickX) >= vpLeft && CGFloat(clickX) <= vpRight &&
                       CGFloat(clickY) >= vpTop && CGFloat(clickY) <= vpBottom {

                        let label = extractRichLabel(curr, role: role)
                        let value = cleanText(axStringAttr(curr, kAXValueAttribute), maxLen: 80)
                        let linkUrl = (role == "AXLink") ? axURLAttr(curr) : ""

                        var keep = true
                        if role == "AXStaticText" {
                            if staticElements.count >= maxStatic || (label.isEmpty && value.isEmpty) || label.count > 100 {
                                keep = false
                            }
                        } else if role == "AXLink" {
                            if label.isEmpty || isTimestampBadgeOnly(label) {
                                keep = false
                            } else if isYouTubePage {
                                let lowLabel = label.lowercased()
                                let lowUrl = linkUrl.lowercased()
                                if ytChromeLabels.contains(lowLabel) ||
                                   lowUrl == "https://www.youtube.com/" ||
                                   ytChromePaths.contains(where: { lowUrl.contains($0) }) {
                                    keep = false
                                }
                            }
                        } else if label.isEmpty && value.isEmpty && !inputRoles.contains(role) {
                            keep = false
                        }

                        if keep {
                            var item: [String: Any] = [
                                "role": role,
                                "label": label,
                                "value": value,
                                "x": clickX,
                                "y": clickY,
                                "w": Int(sz.width),
                                "h": Int(sz.height)
                            ]
                            enrichStateFields(&item, element: curr, role: role)
                            if !linkUrl.isEmpty {
                                item["url"] = linkUrl
                            }

                            if role == "AXLink", let watchId = extractYouTubeWatchId(linkUrl) {
                                if let existingIdx = watchIndexById[watchId] {
                                    let oldLabel = (otherInteractive[existingIdx]["label"] as? String) ?? ""
                                    if label.count > oldLabel.count {
                                        otherInteractive[existingIdx] = item
                                    }
                                    keep = false
                                } else {
                                    watchIndexById[watchId] = otherInteractive.count
                                    otherInteractive.append(item)
                                    keep = false
                                }
                            }
                        }

                        if keep {
                            let dedupLabel = label.lowercased()
                            let isDup = seenKeys.contains { entry in
                                entry.0 == role && entry.1 == dedupLabel && abs(entry.2 - clickY) <= 60
                            }
                            if !isDup {
                                seenKeys.append((role, dedupLabel, clickY))
                                var item: [String: Any] = [
                                    "role": role,
                                    "label": label,
                                    "value": value,
                                    "x": clickX,
                                    "y": clickY,
                                    "w": Int(sz.width),
                                    "h": Int(sz.height)
                                ]
                                enrichStateFields(&item, element: curr, role: role)
                                if !linkUrl.isEmpty {
                                    item["url"] = linkUrl
                                }
                                if role == "AXStaticText" {
                                    staticElements.append(item)
                                } else if inputRoles.contains(role) {
                                    inputElements.append(item)
                                } else {
                                    otherInteractive.append(item)
                                }
                            }
                        }
                    }
                }
            }

            if depth < maxDepth {
                if let children = axCopyAttr(curr, kAXChildrenAttribute) as? [AXUIElement] {
                    for child in children {
                        if queue.count >= maxVisited * 2 { break }
                        queue.append((child, depth + 1))
                    }
                }
            }
        }

        let visualSort: ([String: Any], [String: Any]) -> Bool = { a, b in
            let ay = (a["y"] as? Int) ?? 0
            let by = (b["y"] as? Int) ?? 0
            if ay != by { return ay < by }
            let ax = (a["x"] as? Int) ?? 0
            let bx = (b["x"] as? Int) ?? 0
            return ax < bx
        }

        inputElements.sort(by: visualSort)
        otherInteractive.sort(by: visualSort)

        let combined: [[String: Any]]
        if hasQuery {
            combined = inputElements + otherInteractive + staticElements
        } else {
            combined = Array(inputElements.prefix(8)) + otherInteractive + staticElements
        }
        let merged = filterAndSortElements(combined, rawQuery: rawQuery, tokens: queryTokens, maxElements: maxElements)
        var elements: [[String: Any]] = []
        for (idx, var item) in merged.enumerated() {
            item["id"] = idx + 1
            elements.append(item)
        }

        var out: [String: Any] = [
            "ok": true,
            "app": appName,
            "pid": Int(pid),
            "window_title": winTitle,
            "web_url": webUrl,
            "has_web_area": true,
            "elements": elements
        ]
        if hasQuery {
            out["query"] = rawQuery
        }
        printJSON(out)
        return
    }

    let maxDepth = 28
    let maxVisited = 2500
    let maxStatic = hasQuery ? 40 : 12
    let collectCap = hasQuery ? maxVisited : maxElements

    let queryWantsChrome = hasQuery && (
        rawQuery.contains("close")
        || rawQuery.contains("minimize")
        || rawQuery.contains("zoom")
        || rawQuery.contains("fullscreen")
    )

    var visitedCount = 0
    var inputElements: [[String: Any]] = []
    var otherInteractive: [[String: Any]] = []
    var staticElements: [[String: Any]] = []
    var keptRows: [(y: Int, label: String)] = []
    var visitedSet = AXVisitedSet()
    var queue: [(AXUIElement, Int)] = []

    let overlays = collectActiveOverlayRoots(appElem: appElem, windowElem: windowElem)
    for ov in overlays {
        if visitedSet.insert(ov) {
            queue.append((ov, 0))
        }
    }
    if visitedSet.insert(windowElem) {
        queue.append((windowElem, 0))
    }
    var head = 0

    while head < queue.count && visitedCount < maxVisited && (inputElements.count + otherInteractive.count) < collectCap {
        let (curr, depth) = queue[head]
        head += 1
        visitedCount += 1

        let role = axStringAttr(curr, kAXRoleAttribute)
        if interestingRoles.contains(role) {
            if let pos = axPointAttr(curr, kAXPositionAttribute),
               let sz = axSizeAttr(curr, kAXSizeAttribute),
               sz.width > 2 && sz.height > 2 && (pos.x + sz.width) >= 0 && (pos.y + sz.height) >= 0 {

                var label = extractRichLabel(curr, role: role)
                let value = cleanText(axStringAttr(curr, kAXValueAttribute), maxLen: 80)
                let centerX = Int(pos.x + sz.width / 2.0)
                let centerY = Int(pos.y + sz.height / 2.0)

                var keep = true
                if isWindowChromeTrafficLight(curr, role: role) {
                    if queryWantsChrome {
                        label = trafficLightLabel(axStringAttr(curr, kAXSubroleAttribute))
                    } else {
                        keep = false
                    }
                } else if role == "AXRow" {
                    let rowSelectable = axBoolAttr(curr, kAXSelectedAttribute) != nil
                    let acts = axActions(curr)
                    let rowInteractive = rowSelectable || acts.contains("AXPress") || acts.contains("AXShowMenu") || sz.height <= 120
                    if label.isEmpty || sz.width < 20 || sz.height < 12 || !rowInteractive {
                        keep = false
                    }
                } else if role == "AXCell" {
                    let lowLbl = label.lowercased()
                    let dupRow = keptRows.contains { row in
                        abs(row.y - centerY) <= 24 && (!lowLbl.isEmpty && (row.label == lowLbl || row.label.contains(lowLbl)))
                    }
                    if label.isEmpty || dupRow {
                        keep = false
                    }
                } else if role == "AXStaticText" {
                    let textCandidate = (!label.isEmpty ? label : value).lowercased()
                    let dupRowText = !textCandidate.isEmpty && keptRows.contains { row in
                        abs(row.y - centerY) <= 24 && row.label.contains(textCandidate)
                    }
                    if staticElements.count >= maxStatic || (label.isEmpty && value.isEmpty) || label.count > 100 || dupRowText {
                        keep = false
                    }
                } else if label.isEmpty && value.isEmpty && !inputRoles.contains(role) {
                    keep = false
                }

                if keep {
                    var item: [String: Any] = [
                        "role": role,
                        "label": label,
                        "value": value,
                        "x": centerX,
                        "y": centerY,
                        "w": Int(sz.width),
                        "h": Int(sz.height)
                    ]
                    enrichStateFields(&item, element: curr, role: role)
                    if role == "AXRow" {
                        keptRows.append((y: centerY, label: label.lowercased()))
                    }
                    if role == "AXStaticText" {
                        staticElements.append(item)
                    } else if inputRoles.contains(role) {
                        inputElements.append(item)
                    } else {
                        otherInteractive.append(item)
                    }
                }
            }
        }

        if depth < maxDepth {
            if let children = axCopyAttr(curr, kAXChildrenAttribute) as? [AXUIElement] {
                for child in children {
                    if queue.count >= maxVisited * 2 { break }
                    if visitedSet.insert(child) {
                        queue.append((child, depth + 1))
                    }
                }
            }
        }
    }

    let combined = inputElements + otherInteractive + staticElements
    let merged = filterAndSortElements(combined, rawQuery: rawQuery, tokens: queryTokens, maxElements: maxElements)
    var elements: [[String: Any]] = []
    for (idx, var item) in merged.enumerated() {
        item["id"] = idx + 1
        elements.append(item)
    }

    var out: [String: Any] = [
        "ok": true,
        "app": appName,
        "pid": Int(pid),
        "window_title": winTitle,
        "has_web_area": false,
        "elements": elements
    ]
    if hasQuery {
        out["query"] = rawQuery
    }
    printJSON(out)
}
