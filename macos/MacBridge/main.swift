import Foundation

// MARK: - Subcommand Dispatch & Persistent Daemon

func dispatchSubcommand(_ subcommand: String, _ restArgs: [String]) -> Bool {
    switch subcommand {
    case "permissions":
        cmdPermissions(restArgs)
        return true
    case "check-abort":
        cmdCheckAbort()
        return true
    case "state":
        cmdState()
        return true
    case "ui-tree":
        cmdUITree(restArgs)
        return true
    case "click":
        cmdClick(restArgs)
        return true
    case "type":
        cmdType(restArgs)
        return true
    case "hotkey":
        cmdHotkey(restArgs)
        return true
    case "ocr-screen":
        cmdOCRScreen(restArgs)
        return true
    case "scroll":
        cmdScroll(restArgs)
        return true
    case "window":
        cmdWindow(restArgs)
        return true
    case "set-value":
        cmdSetValue(restArgs)
        return true
    case "menu-list":
        cmdMenuList(restArgs)
        return true
    case "menu-click":
        cmdMenuClick(restArgs)
        return true
    default:
        return false
    }
}

func cmdDaemon() {
    setbuf(stdout, nil)
    while let line = readLine(strippingNewline: true) {
        let trimmed = line.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.isEmpty {
            continue
        }
        guard let data = trimmed.data(using: .utf8),
              let obj = try? JSONSerialization.jsonObject(with: data, options: []) as? [String: Any],
              let cmd = obj["cmd"] as? String else {
            printJSON(["ok": false, "error": "invalid_daemon_request"])
            continue
        }

        if cmd == "quit" || cmd == "exit" {
            printJSON(["ok": true, "quit": true])
            return
        }
        if cmd == "ping" {
            printJSON([
                "ok": true,
                "pong": true,
                "pid": Int(ProcessInfo.processInfo.processIdentifier)
            ])
            continue
        }

        let restArgs = (obj["args"] as? [String]) ?? []
        RunLoop.main.run(mode: .default, before: Date(timeIntervalSinceNow: 0.005))
        if !dispatchSubcommand(cmd, restArgs) {
            printJSON(["ok": false, "error": "unknown_subcommand: \(cmd)"])
        }
    }
}

// MARK: - Main Entrypoint

let cliArgs = Array(CommandLine.arguments.dropFirst())
guard let subcommand = cliArgs.first else {
    fputs("Usage: mac_bridge <permissions|check-abort|state|ui-tree|click|type|hotkey|set-value|record|ocr-screen|scroll|window|menu-list|menu-click|hud|daemon> [options]\n", stderr)
    exit(1)
}
let restArgs = Array(cliArgs.dropFirst())

if subcommand == "daemon" {
    cmdDaemon()
} else if subcommand == "record" {
    cmdRecord(restArgs)
} else if subcommand == "hud" {
    cmdHud(restArgs)
} else if !dispatchSubcommand(subcommand, restArgs) {
    fputs("Unknown subcommand: \(subcommand)\n", stderr)
    exit(1)
}
