import AppKit
import ApplicationServices

enum WordAnchor {
    static let serviceRunnerIDs: Set<String> = [
        "com.apple.automator.xpc.workflowServiceRunner", "com.apple.WorkflowServiceRunner", "com.apple.AutomatorRunner"
    ]
    static let supportedBundleIDs: Set<String> = ["com.microsoft.Word", "com.microsoft.Powerpoint"]

    /// Capture once when the service starts, before a lookup gives the mouse time to move.
    @MainActor static func capture(hostPID: pid_t) -> NSRect? {
        guard let id = NSRunningApplication(processIdentifier: hostPID)?.bundleIdentifier,
              supportedBundleIDs.contains(id) else { return nil }
        let screens = NSScreen.screens
        guard let primary = screens.first else { return nil }
        let pointer = NSEvent.mouseLocation
        let visibleFrames = screens.map(usableFrame)
        let window = frontHostWindow(hostPID)
        let selection = AXIsProcessTrusted() ? selectedBounds(hostPID) : nil
        return anchor(
            selection: selection.map { appKitRect($0, primaryTop: primary.frame.maxY) },
            window: window.map { appKitRect($0, primaryTop: primary.frame.maxY) },
            pointer: pointer, visibleFrames: visibleFrames
        )
    }

    @MainActor static func panelFrame(size: NSSize, near anchor: NSRect) -> NSRect {
        let screens = NSScreen.screens.map(usableFrame)
        let screen = bestFrame(for: anchor, in: screens) ?? NSRect(origin: anchor.origin, size: size)
        return panelFrame(size: size, near: anchor, within: screen)
    }

    @MainActor private static func usableFrame(_ screen: NSScreen) -> NSRect {
        if #available(macOS 12.0, *) {
            let inset = screen.safeAreaInsets
            let frame = screen.frame
            return screen.visibleFrame.intersection(NSRect(
                x: frame.minX + inset.left, y: frame.minY + inset.bottom,
                width: frame.width - inset.left - inset.right, height: frame.height - inset.top - inset.bottom
            ))
        }
        return screen.visibleFrame
    }

    /// The on-screen list is ordered front to back. Only owner, layer, opacity and bounds are used.
    private static func frontHostWindow(_ pid: pid_t) -> CGRect? {
        let options: CGWindowListOption = [.optionOnScreenOnly, .excludeDesktopElements]
        guard let windows = CGWindowListCopyWindowInfo(options, kCGNullWindowID) as? [[String: Any]]
        else { return nil }
        for window in windows {
            guard window[kCGWindowOwnerPID as String] as? pid_t == pid,
                  window[kCGWindowLayer as String] as? Int == 0,
                  (window[kCGWindowAlpha as String] as? Double ?? 1) > 0,
                  let bounds = window[kCGWindowBounds as String] as? NSDictionary,
                  let rect = CGRect(dictionaryRepresentation: bounds),
                  usable(rect) else { continue }
            return rect
        }
        return nil
    }

    private static func attribute(_ element: AXUIElement, _ name: String) -> CFTypeRef? {
        var result: CFTypeRef?
        guard AXUIElementCopyAttributeValue(element, name as CFString, &result) == .success else { return nil }
        return result
    }

    private static func hostElement(_ value: CFTypeRef?, pid: pid_t) -> AXUIElement? {
        guard let value, CFGetTypeID(value) == AXUIElementGetTypeID() else { return nil }
        let element = value as! AXUIElement
        var owner: pid_t = 0
        guard AXUIElementGetPid(element, &owner) == .success, owner == pid else { return nil }
        AXUIElementSetMessagingTimeout(element, 0.12)
        return element
    }

    private static func parameter(_ node: AXUIElement, _ name: String, _ range: CFTypeRef) -> CFTypeRef? {
        var result: CFTypeRef?
        guard AXUIElementCopyParameterizedAttributeValue(node, name as CFString, range, &result) == .success else { return nil }
        return result
    }

    private static func bounds(_ node: AXUIElement, for range: CFTypeRef, using name: String) -> CGRect? {
        guard let result = parameter(node, name, range), CFGetTypeID(result) == AXValueGetTypeID() else { return nil }
        let value = result as! AXValue
        var rect = CGRect.zero
        guard AXValueGetType(value) == .cgRect, AXValueGetValue(value, .cgRect, &rect), usable(rect)
        else { return nil }
        return rect
    }

    private static func selectionBounds(in node: AXUIElement) -> CGRect? {
        if let range = attribute(node, kAXSelectedTextRangeAttribute), CFGetTypeID(range) == AXValueGetTypeID() {
            let value = range as! AXValue
            var offsets = CFRange()
            if AXValueGetType(value) == .cfRange, AXValueGetValue(value, .cfRange, &offsets),
               offsets.location >= 0, offsets.length > 0,
               let rect = bounds(node, for: value, using: kAXBoundsForRangeParameterizedAttribute) {
                return rect
            }
        }
        // Some editors expose opaque text markers instead of integer character offsets.
        guard let range = attribute(node, kAXSelectedTextMarkerRangeAttribute),
              CFGetTypeID(range) == AXTextMarkerRangeGetTypeID() else { return nil }
        let markers = range as! AXTextMarkerRange
        guard !CFEqual(AXTextMarkerRangeCopyStartMarker(markers), AXTextMarkerRangeCopyEndMarker(markers))
        else { return nil }
        return bounds(node, for: markers, using: kAXBoundsForTextMarkerRangeParameterizedAttribute)
    }

    private static func selectedBounds(_ pid: pid_t) -> CGRect? {
        let app = AXUIElementCreateApplication(pid)
        AXUIElementSetMessagingTimeout(app, 0.12)
        let deadline = ProcessInfo.processInfo.systemUptime + 0.35
        var candidate = hostElement(attribute(app, kAXFocusedUIElementAttribute), pid: pid)
        // The focused leaf can sit inside the text area. Never traverse the document tree.
        for depth in 0..<3 {
            guard let node = candidate, ProcessInfo.processInfo.systemUptime < deadline else { break }
            if let result = selectionBounds(in: node) { return result }
            if depth < 2 { candidate = hostElement(attribute(node, kAXParentAttribute), pid: pid) }
        }
        return nil
    }

    static func checkedSelection(_ text: String?, length: Int) -> String? {
        guard (1...240).contains(length), let text, text.utf16.count == length,
              !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              text.rangeOfCharacter(from: .controlCharacters.union(.newlines)) == nil else { return nil }
        return text
    }

    private static func offsets(_ value: CFTypeRef?) -> CFRange? {
        guard let value, CFGetTypeID(value) == AXValueGetTypeID() else { return nil }
        let range = value as! AXValue
        var result = CFRange()
        guard AXValueGetType(range) == .cfRange, AXValueGetValue(range, .cfRange, &result),
              result.location >= 0 else { return nil }
        return result
    }

    // Distinguish a focused editor with a caret from a leaf that exposes no selection.
    // In the former case, looking up a parent's remembered selection could save the wrong word.
    private enum SelectionRead { case unsupported, result(String?) }

    private static func readSelection(_ node: AXUIElement) -> SelectionRead {
        if let value = attribute(node, kAXSelectedTextRangeAttribute) {
            guard let range = offsets(value), (1...240).contains(range.length) else { return .result(nil) }
            let text = (parameter(node, kAXStringForRangeParameterizedAttribute, value) as? String)
                ?? (attribute(node, kAXSelectedTextAttribute) as? String)
            // AXSelectedText can describe a live selection rather than the captured range.
            guard let now = offsets(attribute(node, kAXSelectedTextRangeAttribute)),
                  now.location == range.location, now.length == range.length else { return .result(nil) }
            return .result(checkedSelection(text, length: range.length))
        }
        guard let value = attribute(node, kAXSelectedTextMarkerRangeAttribute) else { return .unsupported }
        guard CFGetTypeID(value) == AXTextMarkerRangeGetTypeID() else { return .result(nil) }
        let range = value as! AXTextMarkerRange
        let start = AXTextMarkerRangeCopyStartMarker(range)
        let end = AXTextMarkerRangeCopyEndMarker(range)
        guard !CFEqual(start, end) else { return .result(nil) }
        let length: Int
        if let measured = parameter(node, kAXLengthForTextMarkerRangeParameterizedAttribute, range) as? Int {
            length = measured
        } else if let first = parameter(node, kAXIndexForTextMarkerParameterizedAttribute, start) as? Int,
                  let last = parameter(node, kAXIndexForTextMarkerParameterizedAttribute, end) as? Int,
                  first >= 0, last >= first {
            length = last - first
        } else { return .result(nil) }
        guard (1...240).contains(length) else { return .result(nil) }
        let text = parameter(node, kAXStringForTextMarkerRangeParameterizedAttribute, range) as? String
        return .result(checkedSelection(text, length: length))
    }

    @MainActor static func powerPointSelection() -> String? {
        guard AXIsProcessTrusted(), let front = NSWorkspace.shared.frontmostApplication else { return nil }
        let id = "com.microsoft.Powerpoint"
        let owner: NSRunningApplication
        if front.bundleIdentifier == id {
            owner = front
        } else {
            // A menu service can briefly activate its runner. Never use a background
            // presentation when an unrelated application is active.
            guard let frontID = front.bundleIdentifier,
                  serviceRunnerIDs.contains(frontID) else { return nil }
            let matching = NSRunningApplication.runningApplications(withBundleIdentifier: id).filter { !$0.isTerminated }
            guard matching.count == 1 else { return nil }
            owner = matching[0]
        }
        let pid = owner.processIdentifier
        let app = AXUIElementCreateApplication(pid)
        AXUIElementSetMessagingTimeout(app, 0.15)
        var candidate = hostElement(attribute(app, kAXFocusedUIElementAttribute), pid: pid)
        for depth in 0..<3 {
            guard let node = candidate else { break }
            switch readSelection(node) {
            case .result(let text): return text
            case .unsupported:
                if depth < 2 { candidate = hostElement(attribute(node, kAXParentAttribute), pid: pid) }
            }
        }
        return nil
    }

    private static func usable(_ rect: NSRect) -> Bool {
        rect.minX.isFinite && rect.minY.isFinite && rect.maxX.isFinite && rect.maxY.isFinite &&
            rect.size.width > 0 && rect.size.height > 0
    }

    // AX and WindowServer use top-left origins in desktop points. AppKit uses bottom-left origins.
    static func appKitRect(_ rect: CGRect, primaryTop: CGFloat) -> NSRect {
        NSRect(x: rect.minX, y: primaryTop - rect.maxY, width: rect.width, height: rect.height)
    }

    static func bestFrame(for target: NSRect, in frames: [NSRect]) -> NSRect? {
        var best: NSRect?
        var bestArea: CGFloat = -1
        var bestDistance = CGFloat.infinity
        for frame in frames where usable(frame) {
            let overlap = frame.intersection(target)
            let area = overlap.isNull ? 0 : overlap.width * overlap.height
            let dx = max(0, frame.minX - target.midX, target.midX - frame.maxX)
            let dy = max(0, frame.minY - target.midY, target.midY - frame.maxY)
            let distance = dx * dx + dy * dy
            if area > bestArea || (area == bestArea && distance < bestDistance) {
                best = frame
                bestArea = area
                bestDistance = distance
            }
        }
        return best
    }

    static func anchor(selection: NSRect?, window: NSRect?, pointer: NSPoint, visibleFrames: [NSRect]) -> NSRect? {
        let hostWindow = window.flatMap { usable($0) ? $0 : nil }
        if let selection, usable(selection) {
            let inWindow = hostWindow?.intersection(selection) ?? selection
            if usable(inWindow), let screen = bestFrame(for: inWindow, in: visibleFrames) {
                let visible = inWindow.intersection(screen)
                if usable(visible) { return visible }
            }
        }
        let cursor = NSRect(origin: pointer, size: NSSize(width: 1, height: 1))
        guard let pointerScreen = bestFrame(for: cursor, in: visibleFrames) else { return nil }
        // A menu service can leave the pointer on another screen or on the host's title bar.
        if pointerScreen.contains(pointer), pointer.y < pointerScreen.maxY - 24,
           hostWindow.map({ $0.contains(pointer) && pointer.y < $0.maxY - 32 }) ?? true {
            return cursor
        }
        var fallback = pointerScreen
        if let hostWindow, let screen = bestFrame(for: hostWindow, in: visibleFrames) {
            let visibleWindow = hostWindow.intersection(screen)
            if usable(visibleWindow) { fallback = visibleWindow }
        }
        return NSRect(x: fallback.midX, y: fallback.midY, width: 1, height: 1)
    }

    static func panelFrame(size: NSSize, near anchor: NSRect, within screen: NSRect) -> NSRect {
        let margin = min(8, screen.width / 8, screen.height / 8)
        let available = screen.insetBy(dx: margin, dy: margin)
        let width = min(size.width, available.width)
        let height = min(size.height, available.height)
        let gap: CGFloat = 8
        let below = anchor.minY - gap - available.minY
        let above = available.maxY - anchor.maxY - gap
        var x = anchor.minX
        var y = anchor.minY - gap - height
        if below < height {
            if above >= height {
                y = anchor.maxY + gap
            } else if available.maxX - anchor.maxX >= width + gap {
                x = anchor.maxX + gap
                y = anchor.midY - height / 2
            } else if anchor.minX - available.minX >= width + gap {
                x = anchor.minX - gap - width
                y = anchor.midY - height / 2
            } else if above > below {
                y = anchor.maxY + gap
            }
        }
        return NSRect(x: min(max(x, available.minX), available.maxX - width),
                      y: min(max(y, available.minY), available.maxY - height), width: width, height: height)
    }
}
