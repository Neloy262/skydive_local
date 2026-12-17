import Foundation
import AppKit
import ApplicationServices

// MARK: - Subcommands: menu-list & menu-click

private struct MenuItemEntry {
    let path: String
    let segments: [String]
    let shortcut: String
    let enabled: Bool
    let element: AXUIElement
}

private func normalizeMenuToken(_ raw: String) -> String {
    var s = raw.replacingOccurrences(of: "…", with: "...")
        .trimmingCharacters(in: .whitespacesAndNewlines)
        .lowercased()
    while s.hasSuffix("...") {
        s = String(s.dropLast(3)).trimmingCharacters(in: .whitespacesAndNewlines)
    }
    return s
}

private func formatMenuShortcut(_ item: AXUIElement) -> String {
    let cmdChar = axStringAttr(item, kAXMenuItemCmdCharAttribute)
    guard !cmdChar.isEmpty else { return "" }
    let modVal = Int(axDoubleAttr(item, kAXMenuItemCmdModifiersAttribute) ?? 0)
    var prefix = ""
    if (modVal & 4) != 0 { prefix += "⌃" }
    if (modVal & 2) != 0 { prefix += "⌥" }
    if (modVal & 1) != 0 { prefix += "⇧" }
    if (modVal & 8) == 0 { prefix += "⌘" }
    return prefix + cmdChar.uppercased()
}

private func collectMenuItems(
    appElem: AXUIElement,
    includeApple: Bool = false,
    maxDepth: Int = 3
) -> [MenuItemEntry] {
    guard let mbRef = axCopyAttr(appElem, kAXMenuBarAttribute),
          CFGetTypeID(mbRef) == AXUIElementGetTypeID() else {
        return []
    }
    let menuBar = mbRef as! AXUIElement
    guard let topItems = axCopyAttr(menuBar, kAXChildrenAttribute) as? [AXUIElement] else {
        return []
    }

    var results: [MenuItemEntry] = []

    func walkMenu(_ menuElem: AXUIElement, prefix: [String], depth: Int) {
        guard depth <= maxDepth,
              let children = axCopyAttr(menuElem, kAXChildrenAttribute) as? [AXUIElement] else {
            return
        }
        for child in children {
            let role = axStringAttr(child, kAXRoleAttribute)
            if role == "AXMenu" {
                walkMenu(child, prefix: prefix, depth: depth)
                continue
            }
            let title = cleanText(axStringAttr(child, kAXTitleAttribute), maxLen: 100)
            if title.isEmpty { continue }
            let enabled = axBoolAttr(child, kAXEnabledAttribute) ?? true
            let segments = prefix + [title]

            if let subChildren = axCopyAttr(child, kAXChildrenAttribute) as? [AXUIElement],
               !subChildren.isEmpty {
                var hadSubMenu = false
                for sub in subChildren {
                    if axStringAttr(sub, kAXRoleAttribute) == "AXMenu" {
                        hadSubMenu = true
                        walkMenu(sub, prefix: segments, depth: depth + 1)
                    }
                }
                if hadSubMenu {
                    continue
                }
            }

            results.append(
                MenuItemEntry(
                    path: segments.joined(separator: " > "),
                    segments: segments,
                    shortcut: formatMenuShortcut(child),
                    enabled: enabled,
                    element: child
                )
            )
        }
    }

    for topItem in topItems {
        let topTitle = cleanText(axStringAttr(topItem, kAXTitleAttribute), maxLen: 80)
        if topTitle.isEmpty { continue }
        if !includeApple && topTitle == "Apple" { continue }
        guard let subChildren = axCopyAttr(topItem, kAXChildrenAttribute) as? [AXUIElement] else {
            continue
        }
        for sub in subChildren {
            if axStringAttr(sub, kAXRoleAttribute) == "AXMenu" {
                walkMenu(sub, prefix: [topTitle], depth: 1)
            }
        }
    }

    return results
}

private func resolveMenuTargetApp(_ pidOption: String?) -> NSRunningApplication? {
    if let pidStr = pidOption, let pid = pid_t(pidStr), pid > 0 {
        return NSRunningApplication(processIdentifier: pid)
    }
    return NSWorkspace.shared.frontmostApplication
}

func cmdMenuList(_ args: [String]) {
    let parsed = parseArgs(args)
    let maxItems = max(1, min(200, Int(parsed.options["max-items"] ?? "80") ?? 80))
    let rawQuery = (parsed.options["query"] ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    let tokens = rawQuery.split(whereSeparator: { $0.isWhitespace }).map(String.init)

    guard AXIsProcessTrusted() else {
        printJSON(["ok": false, "error": "accessibility_denied", "items": []])
        return
    }
    guard let app = resolveMenuTargetApp(parsed.options["pid"]) else {
        printJSON(["ok": false, "error": "no_target_application", "items": []])
        return
    }

    let pid = app.processIdentifier
    let appName = app.localizedName ?? ""
    let appElem = AXUIElementCreateApplication(pid)
    AXUIElementSetMessagingTimeout(appElem, 0.35)

    let allEntries = collectMenuItems(appElem: appElem)
    let filtered = allEntries.filter { entry in
        if tokens.isEmpty {
            return entry.enabled
        }
        let hay = "\(entry.path) \(entry.shortcut)".lowercased()
        return tokens.allSatisfy { hay.contains($0) }
    }

    let itemsJSON: [[String: Any]] = filtered.prefix(maxItems).map { entry in
        var obj: [String: Any] = [
            "path": entry.path,
            "enabled": entry.enabled
        ]
        if !entry.shortcut.isEmpty {
            obj["shortcut"] = entry.shortcut
        }
        return obj
    }

    var out: [String: Any] = [
        "ok": true,
        "app": appName,
        "pid": Int(pid),
        "items": itemsJSON,
        "count": itemsJSON.count
    ]
    if !rawQuery.isEmpty {
        out["query"] = rawQuery
    }
    printJSON(out)
}

func cmdMenuClick(_ args: [String]) {
    let parsed = parseArgs(args)
    guard let rawPath = parsed.options["path"], !rawPath.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
        printJSON(["ok": false, "error": "missing_path"])
        return
    }
    guard AXIsProcessTrusted() else {
        printJSON(["ok": false, "error": "accessibility_denied"])
        return
    }
    guard let app = resolveMenuTargetApp(parsed.options["pid"]) else {
        printJSON(["ok": false, "error": "no_target_application"])
        return
    }

    let pid = app.processIdentifier
    let appName = app.localizedName ?? ""
    let appElem = AXUIElementCreateApplication(pid)
    AXUIElementSetMessagingTimeout(appElem, 0.4)

    let entries = collectMenuItems(appElem: appElem)
    let wantParts = rawPath
        .replacingOccurrences(of: "->", with: ">")
        .split(separator: ">")
        .map { normalizeMenuToken(String($0)) }
        .filter { !$0.isEmpty }

    guard !wantParts.isEmpty else {
        printJSON(["ok": false, "error": "missing_path"])
        return
    }

    let wantJoined = wantParts.joined(separator: " > ")

    var match: MenuItemEntry? = nil
    // 1. Exact full normalized path match
    match = entries.first { entry in
        entry.segments.map(normalizeMenuToken).joined(separator: " > ") == wantJoined
    }
    // 2. Single-segment exact leaf match (prefer enabled)
    if match == nil && wantParts.count == 1 {
        let leaf = wantParts[0]
        match = entries.first { $0.enabled && normalizeMenuToken($0.segments.last ?? "") == leaf }
            ?? entries.first { normalizeMenuToken($0.segments.last ?? "") == leaf }
    }
    // 3. Suffix / substring match across enabled items
    if match == nil {
        match = entries.first { entry in
            guard entry.enabled else { return false }
            let normJoined = entry.segments.map(normalizeMenuToken).joined(separator: " > ")
            return normJoined.hasSuffix(wantJoined) || wantParts.allSatisfy { normJoined.contains($0) }
        }
    }

    guard let found = match else {
        let suggestions = entries
            .filter { entry in
                let low = entry.path.lowercased()
                return wantParts.contains { low.contains($0) }
            }
            .prefix(8)
            .map { $0.path }
        printJSON([
            "ok": false,
            "error": "menu_item_not_found: \(rawPath)",
            "app": appName,
            "suggestions": suggestions
        ])
        return
    }

    if !found.enabled {
        printJSON([
            "ok": false,
            "error": "menu_item_disabled: \(found.path)",
            "app": appName
        ])
        return
    }

    activateTargetApp(pid)
    let err = AXUIElementPerformAction(found.element, kAXPressAction as CFString)
    if err == .success {
        printJSON([
            "ok": true,
            "app": appName,
            "pid": Int(pid),
            "path": found.path,
            "method": "ax_menu_press"
        ])
    } else {
        printJSON([
            "ok": false,
            "error": "ax_menu_press_failed: \(err.rawValue)",
            "app": appName,
            "path": found.path
        ])
    }
}
