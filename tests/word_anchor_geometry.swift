import AppKit

// Compile with word-integration/WordAnchor.swift. These cases use synthetic desktop rectangles only.
@main
struct WordAnchorGeometryTests {
    static func main() {
        assert(WordAnchor.supportedBundleIDs == ["com.microsoft.Word", "com.microsoft.Powerpoint"])
        assert(WordAnchor.capture(hostPID: ProcessInfo.processInfo.processIdentifier) == nil)
        assert(WordAnchor.checkedSelection("bluebird", length: 8) == "bluebird")
        assert(WordAnchor.checkedSelection("A bluebird in a tree", length: 8) == nil)
        assert(WordAnchor.checkedSelection("", length: 0) == nil)
        assert(WordAnchor.checkedSelection("a\nb", length: 3) == nil)
        assert(WordAnchor.checkedSelection("か\u{3099}", length: 2) != nil)
        assert(WordAnchor.checkedSelection("𠮷", length: 2) != nil)
        assert(WordAnchor.checkedSelection("𠮷", length: 1) == nil)
        let main = NSRect(x: 0, y: 50, width: 1440, height: 825)
        let left = NSRect(x: -1200, y: -120, width: 1200, height: 795)
        let upper = NSRect(x: 300, y: 900, width: 1200, height: 750)
        let screens = [main, left, upper]
        let leftWord = NSRect(x: -1100, y: -20, width: 850, height: 645)
        let mouse = NSPoint(x: -700, y: 320)
        let selection = NSRect(x: -940, y: 155, width: 58, height: 21)
        let size = NSSize(width: 350, height: 280)

        func anchor(_ selection: NSRect?, _ pointer: NSPoint, window: NSRect? = leftWord) -> NSRect? {
            WordAnchor.anchor(selection: selection, window: window, pointer: pointer, visibleFrames: screens)
        }
        assert(WordAnchor.appKitRect(NSRect(x: -1000, y: 710, width: 45, height: 20), primaryTop: 900)
               == NSRect(x: -1000, y: 170, width: 45, height: 20))
        assert(WordAnchor.appKitRect(NSRect(x: 510, y: -605, width: 70, height: 20), primaryTop: 900)
               == NSRect(x: 510, y: 1485, width: 70, height: 20))
        assert(anchor(selection, NSPoint(x: 80, y: 890)) == selection)
        assert(anchor(.zero, mouse)?.origin == mouse)
        assert(anchor(NSRect(x: 2300, y: 350, width: 30, height: 18), mouse)?.origin == mouse)
        assert(anchor(nil, NSPoint(x: 80, y: 890))?.origin == NSPoint(x: leftWord.midX, y: leftWord.midY))
        assert(anchor(nil, NSPoint(x: -550, y: 617))?.origin == NSPoint(x: leftWord.midX, y: leftWord.midY))
        assert(anchor(nil, mouse, window: nil)?.origin == mouse)
        assert(WordAnchor.anchor(selection: nil, window: nil, pointer: mouse, visibleFrames: []) == nil)
        assert(WordAnchor.bestFrame(for: NSRect(x: -5, y: 250, width: 40, height: 20), in: screens) == main)
        assert(WordAnchor.bestFrame(for: NSRect(x: 500, y: 1800, width: 1, height: 1), in: screens) == upper)

        func panel(_ rect: NSRect, size desired: NSSize = size, on screen: NSRect = left) -> NSRect {
            let frame = WordAnchor.panelFrame(size: desired, near: rect, within: screen)
            assert(screen.contains(frame))
            return frame
        }
        let high = NSRect(x: -400, y: 620, width: 85, height: 22)
        assert(panel(high).maxY == high.minY - 8)
        let low = NSRect(x: -130, y: -115, width: 90, height: 20)
        assert(panel(low).minY == low.maxY + 8)
        assert(panel(low).maxX < left.maxX)
        let short = NSRect(x: 0, y: 0, width: 800, height: 360)
        let middle = NSRect(x: 320, y: 165, width: 50, height: 20)
        assert(panel(middle, on: short).minX == middle.maxX + 8)
        let tiny = NSRect(x: -680, y: 900, width: 220, height: 190)
        assert(panel(tiny, on: tiny).size == NSSize(width: 204, height: 174))
        // A full notebook window on a smaller display still fits its visible frame.
        let notebook = panel(low, size: NSSize(width: 920, height: 820), on: left)
        assert(notebook.height == left.height - 16 && notebook.width == 920)
        print("Office host and anchor geometry passed")
    }
}
