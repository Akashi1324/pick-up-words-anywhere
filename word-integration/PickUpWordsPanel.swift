import AppKit
import WebKit

private struct Presentation: Decodable {
    let url: String?
    let title: String?
    let body: String?
    let archive_warning: String?
}

private struct Ticket {
    let file: URL
    let id: String

    var isCurrent: Bool {
        (try? String(contentsOf: file, encoding: .utf8)
            .trimmingCharacters(in: .whitespacesAndNewlines)) == id
    }
}

private struct NotebookSite {
    let port: Int

    var home: URL { URL(string: "http://127.0.0.1:\(port)/")! }

    func accepts(_ url: URL) -> Bool {
        url.scheme == "http" && url.host == "127.0.0.1" && url.port == port
            && url.user == nil && url.password == nil
    }
}

private func report(_ status: String) {
    try? FileHandle.standardOutput.write(contentsOf: Data((status + "\n").utf8))
}

// The native export request stays on the same local service even if it misbehaves.
private final class NoRedirects: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

private final class NotebookWindow: NSPanel {
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { true }
}

private final class PanelSession: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate {
    let owner: NSRunningApplication
    let anchor: NSRect
    let ticket: Ticket
    let site: NotebookSite
    private var panel: NotebookWindow?
    private var browser: WKWebView?
    private var banner: NSStackView?
    private let messageLabel = NSTextField(wrappingLabelWithString: "")
    private var refreshButton: NSButton?
    private var timer: Timer?
    private var reported = false
    private var exportInProgress = false
    private let downloads = URLSession(configuration: .ephemeral, delegate: NoRedirects(), delegateQueue: nil)

    init(owner: NSRunningApplication, anchor: NSRect, ticket: Ticket, site: NotebookSite) {
        self.owner = owner
        self.anchor = anchor
        self.ticket = ticket
        self.site = site
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let events = NSWorkspace.shared.notificationCenter
        events.addObserver(self, selector: #selector(focusChanged(_:)), name: NSWorkspace.didActivateApplicationNotification, object: nil)
        events.addObserver(self, selector: #selector(appExited(_:)), name: NSWorkspace.didTerminateApplicationNotification, object: nil)
        let check = Timer(timeInterval: 0.35, repeats: true) { [weak self] _ in
            guard let self else { return }
            if !self.ticket.isCurrent && !self.exportInProgress { self.finish() }
        }
        RunLoop.main.add(check, forMode: .common)
        timer = check
        DispatchQueue.global(qos: .userInitiated).async {
            let message = readLine().flatMap { try? JSONDecoder().decode(Presentation.self, from: Data($0.utf8)) }
            DispatchQueue.main.async { self.present(message) }
        }
    }

    private func present(_ message: Presentation?) {
        guard let message, ticket.isCurrent, !owner.isTerminated else { finish(); return }
        var url: URL?
        if let address = message.url {
            guard let target = URL(string: address), site.accepts(target), target.path == "/" else { finish(); return }
            url = target
        } else {
            guard message.body?.isEmpty == false else { finish(); return }
        }

        // Match the Zotero viewer's outer frame. On smaller screens the anchor helper
        // clamps both dimensions to the usable part of the selected display.
        let frame = WordAnchor.panelFrame(size: NSSize(width: 540, height: 790), near: anchor)
        let window = NotebookWindow(contentRect: frame, styleMask: [.titled, .closable, .resizable, .miniaturizable],
                                    backing: .buffered, defer: false)
        window.setFrame(frame, display: false)
        window.minSize = NSSize(width: min(330, frame.width), height: min(260, frame.height))
        window.title = "Pick Up Words Anywhere · " + (owner.localizedName ?? "Office")
        window.isReleasedWhenClosed = false
        window.hidesOnDeactivate = false
        window.level = .floating
        window.collectionBehavior = [.moveToActiveSpace, .fullScreenAuxiliary]
        window.delegate = self
        panel = window
        installMenus()
        if let url {
            installNotebook(in: window, url: url, message: message)
        } else {
            // No verified service responded. Do not navigate to whichever process owns the port.
            let label = NSTextField(wrappingLabelWithString: [message.title, message.body].compactMap { $0 }.joined(separator: "\n\n"))
            let content = NSView()
            window.contentView = content
            content.addSubview(label)
            label.translatesAutoresizingMaskIntoConstraints = false
            NSLayoutConstraint.activate([
                label.topAnchor.constraint(equalTo: content.topAnchor, constant: 16),
                label.leadingAnchor.constraint(equalTo: content.leadingAnchor, constant: 16),
                label.trailingAnchor.constraint(equalTo: content.trailingAnchor, constant: -16)
            ])
        }
        reported = true
        if acceptsFocus(NSWorkspace.shared.frontmostApplication) {
            window.orderFrontRegardless()
            report("shown")
        } else {
            // The automation consent dialog can take focus on the first use.
            // Keep the result ready for the next activation of its Office host.
            report("deferred")
        }
    }

    private func installNotebook(in window: NotebookWindow, url: URL, message: Presentation) {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.preferences.javaScriptCanOpenWindowsAutomatically = false
        let web = WKWebView(frame: .zero, configuration: config)
        web.navigationDelegate = self
        browser = web
        let stack = NSStackView()
        stack.orientation = .vertical
        stack.spacing = 0
        stack.alignment = .leading
        stack.distribution = .fill
        let notice = makeBanner()
        stack.addArrangedSubview(notice)
        stack.addArrangedSubview(web)
        window.contentView = stack
        web.widthAnchor.constraint(equalTo: stack.widthAnchor).isActive = true
        notice.widthAnchor.constraint(equalTo: stack.widthAnchor).isActive = true
        banner = notice
        let errorMessage = [message.title, message.body].compactMap { $0 }.joined(separator: " ")
        showNotice(message.archive_warning ?? errorMessage)
        window.initialFirstResponder = web
        web.load(URLRequest(url: url))
    }

    private func makeBanner() -> NSStackView {
        let close = NSButton(image: NSImage(systemSymbolName: "xmark", accessibilityDescription: "Dismiss message")!,
                             target: self, action: #selector(hideNotice))
        close.isBordered = false
        close.toolTip = "Dismiss message"
        let retry = NSButton(title: "Reopen", target: self, action: #selector(retryPage))
        retry.bezelStyle = .rounded
        retry.setContentHuggingPriority(.required, for: .horizontal)
        refreshButton = retry
        messageLabel.font = .systemFont(ofSize: 12)
        messageLabel.maximumNumberOfLines = 0
        messageLabel.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        let row = NSStackView(views: [messageLabel, retry, close])
        row.orientation = .horizontal
        row.edgeInsets = NSEdgeInsets(top: 7, left: 10, bottom: 7, right: 8)
        return row
    }

    private func showNotice(_ text: String, retry: Bool = false) {
        messageLabel.stringValue = text
        refreshButton?.isHidden = !retry
        banner?.isHidden = text.isEmpty
    }

    @objc private func hideNotice() { showNotice("") }
    @objc private func retryPage() {
        showNotice("")
        browser?.load(URLRequest(url: site.home))
    }

    private func installMenus() {
        let menu = NSMenu()
        let file = NSMenu(title: "Window")
        file.addItem(withTitle: "Close window", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        menu.addItem(withTitle: "Window", action: nil, keyEquivalent: "").submenu = file
        let edit = NSMenu(title: "Edit")
        for (label, selector, key) in [("Undo", "undo:", "z"), ("Redo", "redo:", "Z"), ("Cut", "cut:", "x"),
                                       ("Copy", "copy:", "c"), ("Paste", "paste:", "v"), ("Select all", "selectAll:", "a")] {
            edit.addItem(withTitle: label, action: Selector(selector), keyEquivalent: key)
        }
        menu.addItem(withTitle: "Edit", action: nil, keyEquivalent: "").submenu = edit
        NSApp.mainMenu = menu
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url, site.accepts(url), action.request.httpMethod == "GET" else {
            decisionHandler(.cancel); return
        }
        if url.path == "/api/export" && (action.navigationType == .linkActivated || action.shouldPerformDownload) {
            decisionHandler(.cancel)
            export(url)
            return
        }
        decisionHandler(action.targetFrame?.isMainFrame == true && url.path == "/" ? .allow : .cancel)
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        showLoadError(error)
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        showLoadError(error)
    }

    private func showLoadError(_ error: Error) {
        let reason = error as NSError
        guard reason.code != NSURLErrorCancelled && !(reason.domain == "WebKitErrorDomain" && reason.code == 102) else { return }
        showNotice("Could not load the notebook. Check that it is running.", retry: true)
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        showNotice("The notebook page stopped responding. Reopen it to continue.", retry: true)
    }

    private func export(_ url: URL) {
        guard let panel, !exportInProgress else { return }
        exportInProgress = true
        // Fetch exact bytes and the server's suggested filename. This GET never records a lookup.
        downloads.dataTask(with: url) { [weak self] data, response, error in
            DispatchQueue.main.async {
                guard let self else { return }
                guard error == nil, let http = response as? HTTPURLResponse, http.statusCode == 200,
                      http.value(forHTTPHeaderField: "Content-Disposition")?.lowercased().hasPrefix("attachment") == true,
                      let name = http.suggestedFilename, let data else {
                    self.exportInProgress = false
                    self.showNotice("Could not export. Check that the local notebook is running and try again.")
                    return
                }
                let save = NSSavePanel()
                save.nameFieldStringValue = (name as NSString).lastPathComponent
                save.canCreateDirectories = true
                save.beginSheetModal(for: panel) { result in
                    defer { self.exportInProgress = false }
                    guard result == .OK, let destination = save.url else { return }
                    do { try data.write(to: destination, options: .atomic) }
                    catch { self.showNotice("Could not save the export: " + error.localizedDescription) }
                }
            }
        }.resume()
    }

    private func acceptsFocus(_ app: NSRunningApplication?) -> Bool {
        guard let app else { return false }
        if app.processIdentifier == owner.processIdentifier || app.processIdentifier == ProcessInfo.processInfo.processIdentifier { return true }
        // macOS may briefly give the Services runner focus while delivering the selected text.
        return app.bundleIdentifier.map(WordAnchor.serviceRunnerIDs.contains) ?? false
    }

    @objc private func focusChanged(_ note: Notification) {
        guard let panel, !panel.isMiniaturized,
              let app = note.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication else { return }
        if acceptsFocus(app) {
            if !panel.isVisible && ticket.isCurrent { panel.orderFrontRegardless() }
        } else if panel.attachedSheet == nil && !exportInProgress {
            // Leave a working notebook available when the user returns to its Office app.
            panel.orderOut(nil)
        }
    }

    @objc private func appExited(_ note: Notification) {
        if (note.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication)?.processIdentifier == owner.processIdentifier { finish() }
    }

    func windowWillClose(_ notification: Notification) {
        if NSApp.isActive && !owner.isTerminated { _ = owner.activate(options: []) }
        finish()
    }

    private func finish() {
        if !reported { report("dismissed"); reported = true }
        panel?.orderOut(nil)
        NSApp.terminate(nil)
    }

    func applicationWillTerminate(_ notification: Notification) {
        timer?.invalidate()
        downloads.invalidateAndCancel()
        NSWorkspace.shared.notificationCenter.removeObserver(self)
    }
}

@main
private enum PickUpWordsPanel {
    @MainActor static func main() {
        let args = Array(CommandLine.arguments.dropFirst())
        if args == ["--powerpoint-selection"] {
            guard let text = WordAnchor.powerPointSelection() else { exit(1) }
            FileHandle.standardOutput.write(Data((text + "\n").utf8))
            return
        }
        guard args.count == 4, WordAnchor.supportedBundleIDs.contains(args[2]),
              let port = Int(args[3]), (1...65535).contains(port) else { return }
        let ticket = Ticket(file: URL(fileURLWithPath: args[0]), id: args[1])
        guard ticket.isCurrent, let owner = NSRunningApplication.runningApplications(withBundleIdentifier: args[2]).first(where: { !$0.isTerminated })
        else { report("dismissed"); return }
        let pointer = NSRect(origin: NSEvent.mouseLocation, size: .zero)
        let anchor = WordAnchor.capture(hostPID: owner.processIdentifier) ?? pointer
        let app = NSApplication.shared
        app.setActivationPolicy(.accessory)
        let session = PanelSession(owner: owner, anchor: anchor, ticket: ticket, site: NotebookSite(port: port))
        app.delegate = session
        withExtendedLifetime(session) { app.run() }
    }
}
