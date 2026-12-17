import Foundation
import AVFoundation
import CoreGraphics

// MARK: - Subcommand: record

func cmdRecord(_ args: [String]) {
    let parsed = parseArgs(args)
    guard let outPath = parsed.options["out"], !outPath.isEmpty else {
        printJSON(["status": "error", "error": "missing_out_path"])
        return
    }
    let mode = (parsed.options["mode"] ?? "ptt").lowercased()
    let maxSeconds = Double(parsed.options["max-seconds"] ?? "30.0") ?? 30.0
    let speechDb = Double(parsed.options["speech-db"] ?? "-35.0") ?? -35.0
    let silenceDb = Double(parsed.options["silence-db"] ?? "-42.0") ?? -42.0
    let silenceDuration = Double(parsed.options["silence-duration"] ?? "1.2") ?? 1.2

    var micStatus = AVCaptureDevice.authorizationStatus(for: .audio)
    if micStatus == .notDetermined {
        let sem = DispatchSemaphore(value: 0)
        AVCaptureDevice.requestAccess(for: .audio) { _ in
            sem.signal()
        }
        sem.wait()
        micStatus = AVCaptureDevice.authorizationStatus(for: .audio)
    }
    guard micStatus == .authorized else {
        printJSON(["status": "error", "error": "microphone_denied"])
        return
    }

    let outURL = URL(fileURLWithPath: outPath)
    let settings: [String: Any] = [
        AVFormatIDKey: Int(kAudioFormatLinearPCM),
        AVSampleRateKey: 16000.0,
        AVNumberOfChannelsKey: 1,
        AVLinearPCMBitDepthKey: 16,
        AVLinearPCMIsBigEndianKey: false,
        AVLinearPCMIsFloatKey: false
    ]

    let recorder: AVAudioRecorder
    do {
        recorder = try AVAudioRecorder(url: outURL, settings: settings)
        recorder.isMeteringEnabled = true
        recorder.prepareToRecord()
    } catch {
        printJSON(["status": "error", "error": "recorder_init_failed: \(error.localizedDescription)"])
        return
    }

    var maxPeakDb: Float = -160.0

    if mode == "ptt" {
        emitEvent("waiting_for_ptt")
        while true {
            let raw = CGEventSource.flagsState(.hidSystemState).rawValue
            if (raw & ABORT_MASK) == ABORT_MASK {
                printJSON(["status": "aborted"])
                return
            }
            if (raw & NX_DEVICERALTKEYMASK) != 0 {
                break
            }
            Thread.sleep(forTimeInterval: 0.015)
        }

        recorder.record()
        emitEvent("recording_started")
        let startTime = Date()

        while true {
            let raw = CGEventSource.flagsState(.hidSystemState).rawValue
            if (raw & ABORT_MASK) == ABORT_MASK {
                recorder.stop()
                printJSON(["status": "aborted"])
                return
            }
            recorder.updateMeters()
            let peak = recorder.peakPower(forChannel: 0)
            if peak > maxPeakDb { maxPeakDb = peak }

            let elapsed = Date().timeIntervalSince(startTime)
            if (raw & NX_DEVICERALTKEYMASK) == 0 || elapsed >= maxSeconds {
                break
            }
            Thread.sleep(forTimeInterval: 0.02)
        }

        Thread.sleep(forTimeInterval: 0.08)
        let elapsed = Date().timeIntervalSince(startTime)
        recorder.stop()
        emitEvent("recording_stopped")

        printJSON([
            "status": "ok",
            "path": outPath,
            "duration": round(elapsed * 1000.0) / 1000.0,
            "peak_db": Double(maxPeakDb)
        ])
    } else if mode == "vad" {
        recorder.record()
        emitEvent("waiting_for_speech")
        let waitStart = Date()
        var consecutiveSpeechFrames = 0
        var speechTriggered = false

        while Date().timeIntervalSince(waitStart) < 15.0 {
            let raw = CGEventSource.flagsState(.hidSystemState).rawValue
            if (raw & ABORT_MASK) == ABORT_MASK {
                recorder.stop()
                printJSON(["status": "aborted"])
                return
            }
            recorder.updateMeters()
            let avg = recorder.averagePower(forChannel: 0)
            let peak = recorder.peakPower(forChannel: 0)
            if peak > maxPeakDb { maxPeakDb = peak }

            if Double(avg) > speechDb {
                consecutiveSpeechFrames += 1
                if consecutiveSpeechFrames >= 2 {
                    speechTriggered = true
                    break
                }
            } else {
                consecutiveSpeechFrames = 0
            }
            Thread.sleep(forTimeInterval: 0.04)
        }

        guard speechTriggered else {
            recorder.stop()
            printJSON(["status": "timeout"])
            return
        }

        emitEvent("recording_started")
        let speechStart = Date()
        var silenceStart: Date? = nil

        while true {
            let raw = CGEventSource.flagsState(.hidSystemState).rawValue
            if (raw & ABORT_MASK) == ABORT_MASK {
                recorder.stop()
                printJSON(["status": "aborted"])
                return
            }
            recorder.updateMeters()
            let avg = recorder.averagePower(forChannel: 0)
            let peak = recorder.peakPower(forChannel: 0)
            if peak > maxPeakDb { maxPeakDb = peak }

            let now = Date()
            if Double(avg) < silenceDb {
                if silenceStart == nil {
                    silenceStart = now
                } else if now.timeIntervalSince(silenceStart!) >= silenceDuration {
                    break
                }
            } else {
                silenceStart = nil
            }

            if now.timeIntervalSince(speechStart) >= maxSeconds {
                break
            }
            Thread.sleep(forTimeInterval: 0.04)
        }

        let totalElapsed = Date().timeIntervalSince(waitStart)
        recorder.stop()
        emitEvent("recording_stopped")

        printJSON([
            "status": "ok",
            "path": outPath,
            "duration": round(totalElapsed * 1000.0) / 1000.0,
            "peak_db": Double(maxPeakDb)
        ])
    } else {
        printJSON(["status": "error", "error": "unknown_mode: \(mode)"])
    }
}
