import Foundation
import AppKit
import QuartzCore

// MARK: - Subcommand: hud

final class FloatingHudWindow {
    private let panel: NSPanel
    private let dotView: NSView
    private let titleLabel: NSTextField
    private let subtitleLabel: NSTextField
    private let badgeLabel: NSTextField
    private var hideWorkItem: DispatchWorkItem?

    init() {
        let width: CGFloat = 480
        let height: CGFloat = 60
        let screenFrame = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        let originX = screenFrame.midX - (width / 2.0)
        let originY = screenFrame.maxY - height - 18.0
        let rect = NSRect(x: originX, y: originY, width: width, height: height)

        panel = NSPanel(
            contentRect: rect,
            styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered,
            defer: false
        )
        panel.level = .statusBar
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .ignoresCycle]
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = true
        panel.ignoresMouseEvents = true
        panel.hidesOnDeactivate = false

        let effectView = NSVisualEffectView(frame: NSRect(x: 0, y: 0, width: width, height: height))
        effectView.material = .hudWindow
        effectView.blendingMode = .behindWindow
        effectView.state = .active
        effectView.wantsLayer = true
        effectView.layer?.cornerRadius = 18.0
        effectView.layer?.masksToBounds = true
        effectView.layer?.borderWidth = 1.0
        effectView.layer?.borderColor = NSColor.white.withAlphaComponent(0.18).cgColor

        dotView = NSView(frame: NSRect(x: 18, y: (height - 12.0) / 2.0, width: 12, height: 12))
        dotView.wantsLayer = true
        dotView.layer?.cornerRadius = 6.0
        dotView.layer?.backgroundColor = NSColor.systemTeal.cgColor
        effectView.addSubview(dotView)

        titleLabel = NSTextField(labelWithString: "Skydive")
        titleLabel.frame = NSRect(x: 40, y: 31, width: width - 144, height: 20)
        titleLabel.font = NSFont.systemFont(ofSize: 13.5, weight: .semibold)
        titleLabel.textColor = NSColor.labelColor
        titleLabel.lineBreakMode = .byTruncatingTail
        titleLabel.maximumNumberOfLines = 1
        effectView.addSubview(titleLabel)

        badgeLabel = NSTextField(labelWithString: "")
        badgeLabel.frame = NSRect(x: width - 98, y: 32, width: 84, height: 18)
        badgeLabel.font = NSFont.systemFont(ofSize: 11.5, weight: .medium)
        badgeLabel.textColor = NSColor.tertiaryLabelColor
        badgeLabel.alignment = .right
        badgeLabel.lineBreakMode = .byTruncatingTail
        badgeLabel.maximumNumberOfLines = 1
        effectView.addSubview(badgeLabel)

        subtitleLabel = NSTextField(labelWithString: "")
        subtitleLabel.frame = NSRect(x: 40, y: 11, width: width - 56, height: 17)
        subtitleLabel.font = NSFont.systemFont(ofSize: 12.0, weight: .regular)
        subtitleLabel.textColor = NSColor.secondaryLabelColor
        subtitleLabel.lineBreakMode = .byTruncatingTail
        subtitleLabel.maximumNumberOfLines = 1
        effectView.addSubview(subtitleLabel)

        panel.contentView = effectView
    }

    private func colorForState(_ state: String) -> NSColor {
        switch state.lowercased() {
        case "listening":
            return .systemRed
        case "transcribing":
            return .systemOrange
        case "thinking":
            return .systemBlue
        case "acting":
            return .systemPurple
        case "confirm":
            return .systemYellow
        case "speaking", "done", "ready":
            return .systemGreen
        case "error":
            return .systemPink
        default:
            return .systemTeal
        }
    }

    private func shouldPulse(_ state: String) -> Bool {
        switch state.lowercased() {
        case "listening", "transcribing", "thinking", "acting":
            return true
        default:
            return false
        }
    }

    func update(state: String, title: String, subtitle: String, badge: String, autoHideMs: Int) {
        hideWorkItem?.cancel()
        hideWorkItem = nil

        dotView.layer?.backgroundColor = colorForState(state).cgColor
        dotView.layer?.removeAnimation(forKey: "skydivePulse")
        if shouldPulse(state) {
            let pulse = CABasicAnimation(keyPath: "opacity")
            pulse.fromValue = 1.0
            pulse.toValue = 0.32
            pulse.duration = 0.65
            pulse.autoreverses = true
            pulse.repeatCount = .infinity
            dotView.layer?.add(pulse, forKey: "skydivePulse")
        } else {
            dotView.layer?.opacity = 1.0
        }

        titleLabel.stringValue = title
        subtitleLabel.stringValue = subtitle
        badgeLabel.stringValue = badge

        if let screenFrame = NSScreen.main?.visibleFrame {
            let width = panel.frame.width
            let height = panel.frame.height
            let originX = screenFrame.midX - (width / 2.0)
            let originY = screenFrame.maxY - height - 18.0
            panel.setFrameOrigin(NSPoint(x: originX, y: originY))
        }

        panel.orderFrontRegardless()

        if autoHideMs > 0 {
            let item = DispatchWorkItem { [weak self] in
                self?.panel.orderOut(nil)
            }
            hideWorkItem = item
            DispatchQueue.main.asyncAfter(deadline: .now() + .milliseconds(autoHideMs), execute: item)
        }
    }

    func hide() {
        hideWorkItem?.cancel()
        hideWorkItem = nil
        dotView.layer?.removeAnimation(forKey: "skydivePulse")
        panel.orderOut(nil)
    }
}

func cmdHud(_ args: [String]) {
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)
    let hud = FloatingHudWindow()

    DispatchQueue.global(qos: .userInitiated).async {
        while let line = readLine(strippingNewline: true) {
            let trimmed = line.trimmingCharacters(in: .whitespacesAndNewlines)
            if trimmed.isEmpty { continue }
            guard let data = trimmed.data(using: .utf8),
                  let obj = try? JSONSerialization.jsonObject(with: data, options: []) as? [String: Any] else {
                continue
            }
            if let quit = obj["quit"] as? Bool, quit {
                DispatchQueue.main.async {
                    hud.hide()
                    app.terminate(nil)
                }
                return
            }
            if let hide = obj["hide"] as? Bool, hide {
                DispatchQueue.main.async {
                    hud.hide()
                }
                continue
            }
            let state = (obj["state"] as? String) ?? "ready"
            let title = (obj["title"] as? String) ?? "Skydive"
            let subtitle = (obj["subtitle"] as? String) ?? ""
            let badge = (obj["badge"] as? String) ?? ""
            let autoHideMs = (obj["auto_hide_ms"] as? Int) ?? 0
            DispatchQueue.main.async {
                hud.update(state: state, title: title, subtitle: subtitle, badge: badge, autoHideMs: autoHideMs)
            }
        }
        DispatchQueue.main.async {
            hud.hide()
            app.terminate(nil)
        }
    }

    app.run()
}
