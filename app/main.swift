// Brumesse.app: a window and a sign in the menu bar around manager.py's local web UI.
// Built by ../build-app.sh; the path to manager.py is stored in Info.plist (BrumesseDir).
//
// The window is one grey room, by night and by day (docs/DESIGN.md). Its title bar has the grey of the page, and
// the web view is clear, so you see the same grey until the page is there. Launched with --hidden (start at
// login), it lives in the menu bar until you open the window.
import Cocoa
import UserNotifications
import WebKit

let port = 8765
let baseURL = URL(string: "http://127.0.0.1:\(port)/")!
let startHidden = CommandLine.arguments.contains("--hidden")

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, NSMenuDelegate, WKScriptMessageHandler,
                         WKUIDelegate, UNUserNotificationCenterDelegate {
    var window: NSWindow!
    var web: WKWebView!
    var server: pid_t = 0        // the manager.py this app looks after; 0: none, or one you started in a terminal
    var child: Process?          // the same one, when this app started it
    var starting = false
    var quitting = false
    var restarts = 0
    var lastRestart = Date.distantPast
    var termSource: DispatchSourceSignal?
    var statusItem: NSStatusItem!
    var awakeItem: NSMenuItem!
    var waiting = 0              // how many things wait for you
    var awake = false            // the Mac stays awake with the lid closed

    func applicationDidFinishLaunching(_ note: Notification) {
        buildMenu()
        buildWindow()
        buildStatusItem()
        UNUserNotificationCenter.current().delegate = self  // set early, so a click that opens the app counts
        quitOnTerm()
        startServer()
        let look = Timer.scheduledTimer(withTimeInterval: 5, repeats: true) { [weak self] _ in self?.checkServer() }
        look.tolerance = 2
        if startHidden {
            NSApp.setActivationPolicy(.accessory)
        } else {
            showWindow()
        }
    }

    // MARK: server

    // If the server crashes, this app starts it again. If this app crashes, the server opens it again
    // (hm/comeback.py). Quit ends the server first, so then nobody comes back.

    /// Does a server answer, and which process is it? No pid: it isn't one an app started.
    func askServer() -> (ok: Bool, pid: pid_t) {
        var req = URLRequest(url: baseURL)
        req.timeoutInterval = 0.5
        let sem = DispatchSemaphore(value: 0)
        var answer: (ok: Bool, pid: pid_t) = (false, 0)
        URLSession.shared.dataTask(with: req) { _, resp, _ in
            if let http = resp as? HTTPURLResponse, http.statusCode == 200 {
                answer = (true, pid_t(http.value(forHTTPHeaderField: "X-Brumesse-Pid") ?? "") ?? 0)
            }
            sem.signal()
        }.resume()
        guard sem.wait(timeout: .now() + 1) == .success else { return (false, 0) }
        return answer
    }

    /// again: the server before this one crashed, so it mustn't run Start all.
    func startServer(again: Bool = false) {
        starting = true
        DispatchQueue.global().async {
            var answer = self.askServer()
            if !answer.ok {
                // On the main thread, like Quit: there is never a server that Quit doesn't know about.
                DispatchQueue.main.sync { if !self.quitting { self.launchServer(again: again) } }
                for _ in 0..<60 {
                    answer = self.askServer()
                    if answer.ok || !DispatchQueue.main.sync(execute: { self.serverAlive() }) { break }
                    Thread.sleep(forTimeInterval: 0.25)
                }
            }
            DispatchQueue.main.async {
                self.starting = false
                if answer.pid > 0 { self.server = answer.pid }
                if answer.ok {
                    self.web.load(URLRequest(url: baseURL))
                } else if self.serverAlive() || self.server == 0 {
                    self.say("Could not start manager.py. See ~/Library/Logs/Brumesse.log")
                }  // else it crashed while starting: checkServer tries again
            }
        }
    }

    func launchServer(again: Bool) {
        server = 0
        child = nil
        let dir = Bundle.main.object(forInfoDictionaryKey: "BrumesseDir") as? String ?? ""
        let logURL = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs/Brumesse.log")
        // Append across launches; start over once the log passes 5 MB.
        let size = (try? FileManager.default.attributesOfItem(atPath: logURL.path))?[.size] as? Int
        if size == nil || size! > 5_000_000 {
            FileManager.default.createFile(atPath: logURL.path, contents: nil)
        }
        let log = try? FileHandle(forWritingTo: logURL)
        log?.seekToEndOfFile()
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        p.arguments = ["\(dir)/manager.py", "serve", "--port", "\(port)", "--app", "\(getpid())"] + (again ? ["--again"] : [])
        p.currentDirectoryURL = URL(fileURLWithPath: dir)
        p.standardOutput = log
        p.standardError = log
        guard (try? p.run()) != nil else { return }
        child = p
        server = p.processIdentifier
    }

    func serverAlive() -> Bool {
        if let p = child, p.processIdentifier == server { return p.isRunning }
        return server > 0 && kill(server, 0) == 0
    }

    /// The same limit as the watchdog: 3 restarts without 10 good minutes in between, then stop trying.
    func checkServer() {
        guard server > 0, !starting, !quitting, !serverAlive() else { return }
        if Date().timeIntervalSince(lastRestart) > 600 { restarts = 0 }
        if restarts >= 3 {
            server = 0
            say("Brumesse was restarted 3 times and keeps stopping, so she stopped trying. " +
                "The reason is in ~/Library/Logs/Brumesse.log. Press ⌘R to try again.")
            notify([["title": "Brumesse needs you",
                     "text": "She was restarted 3 times and keeps stopping. Until you open her, nobody looks after your agents."]])
            return
        }
        restarts += 1
        lastRestart = Date()
        startServer(again: true)
    }

    func say(_ text: String) {
        web.loadHTMLString("""
            <style>body { font: 16px/1.5 -apple-system; max-width: 36em; margin: 0; padding: 40px 24px; color: #3a3a3a }
            @media (prefers-color-scheme: dark) { body { color: #b4b4b4 } }</style>\(text)
            """, baseURL: nil)
    }

    /// `kill` asks politely, so it is a Quit and not a crash. The handler does nothing by itself; ignoring
    /// the signal instead would make the server ignore it too.
    func quitOnTerm() {
        signal(SIGTERM) { _ in }
        termSource = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
        termSource?.setEventHandler { NSApp.terminate(nil) }
        termSource?.resume()
    }

    func applicationWillTerminate(_ note: Notification) {
        quitting = true
        if server == 0 { server = askServer().pid }  // quit before the first answer
        if serverAlive() { kill(server, SIGTERM) }  // the models keep running; only the manager's engine stops
    }

    // MARK: window

    /// The grey of the room: --room in ui/style.css, by night and by day.
    let room = NSColor(name: nil) { look in
        let grey: CGFloat = look.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua ? 0x1a : 0xd6
        return NSColor(srgbRed: grey / 255, green: grey / 255, blue: grey / 255, alpha: 1)
    }

    func buildWindow() {
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1180, height: 820),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                          backing: .buffered, defer: false)
        window.title = "Brumesse"
        window.titleVisibility = .hidden
        window.titlebarAppearsTransparent = true
        window.backgroundColor = room
        window.minSize = NSSize(width: 760, height: 520)
        window.isReleasedWhenClosed = false
        window.delegate = self

        let config = WKWebViewConfiguration()
        config.userContentController.add(self, name: "brumesse")
        web = WKWebView(frame: .zero, configuration: config)
        web.uiDelegate = self
        web.setValue(false, forKey: "drawsBackground")
        // Leave the title bar strip to the window so it can still be dragged by its top edge.
        web.frame = window.contentLayoutRect
        web.autoresizingMask = [.width, .height]
        window.contentView?.addSubview(web)

        window.center()
        window.setFrameAutosaveName("BrumesseWindow")
    }

    // A link that asks for a new window (a pull request) opens in the browser. Only https: the
    // address can come from another machine.
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = navigationAction.request.url, url.scheme == "https" { NSWorkspace.shared.open(url) }
        return nil
    }

    @objc func showWindow() {
        NSApp.setActivationPolicy(.regular)
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    func windowWillClose(_ notification: Notification) {
        // Closing the window leaves only the menu-bar icon (no Dock icon) until it is opened again.
        NSApp.setActivationPolicy(.accessory)
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        showWindow()
        return true
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    // MARK: menu bar icon

    func buildStatusItem() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        let menu = NSMenu()
        menu.addItem(withTitle: "Open Brumesse", action: #selector(showWindow), keyEquivalent: "")
        menu.addItem(.separator())
        menu.addItem(withTitle: "Start all", action: #selector(startAll), keyEquivalent: "")
        menu.addItem(withTitle: "Stop all", action: #selector(stopAll), keyEquivalent: "")
        menu.addItem(.separator())
        menu.addItem(withTitle: "Start llama.cpp", action: #selector(startLlama), keyEquivalent: "")
        menu.addItem(withTitle: "Stop llama.cpp", action: #selector(stopLlama), keyEquivalent: "")
        menu.addItem(withTitle: "Restart gateway", action: #selector(restartGateway), keyEquivalent: "")
        menu.addItem(.separator())
        awakeItem = menu.addItem(withTitle: "Stay awake with lid closed", action: #selector(toggleAwake), keyEquivalent: "")
        menu.addItem(.separator())
        menu.addItem(withTitle: "Quit Brumesse", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        menu.delegate = self
        statusItem.menu = menu
        refreshAwakeIcon()
        Timer.scheduledTimer(withTimeInterval: 15, repeats: true) { [weak self] _ in self?.refreshAwakeIcon() }
    }

    func runAction(_ name: String) { web.evaluateJavaScript("act('\(name)')", completionHandler: nil) }
    @objc func startAll() { runAction("up") }
    @objc func stopAll() { runAction("down") }
    @objc func restartGateway() { runAction("restart:gateway") }
    @objc func startLlama() { runAction("start:llama") }
    @objc func stopLlama() { runAction("stop:llama") }

    // MARK: what waits for you (tellApp in ui/js/core.js sends it)

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame, message.frameInfo.securityOrigin.host == "127.0.0.1",
              let body = message.body as? [String: Any] else { return }
        showCount((body["badge"] as? NSNumber)?.intValue ?? 0)
        let notes = body["notes"] as? [[String: Any]] ?? []
        if !notes.isEmpty { notify(Array(notes.prefix(5))) }
    }

    func showCount(_ n: Int) {
        waiting = n
        showSign()
        statusItem.length = n > 0 ? NSStatusItem.variableLength : NSStatusItem.squareLength
        statusItem.button?.imagePosition = n > 0 ? .imageLeft : .imageOnly
        statusItem.button?.title = n > 0 ? " \(n)" : ""
        NSApp.dockTile.badgeLabel = n > 0 ? "\(n)" : nil
    }

    // macOS asks for permission the first time there is something to say.
    func notify(_ notes: [[String: Any]]) {
        let center = UNUserNotificationCenter.current()
        center.requestAuthorization(options: [.alert, .sound]) { granted, _ in
            guard granted else { return }
            for note in notes {
                let content = UNMutableNotificationContent()
                content.title = note["title"] as? String ?? "Brumesse"
                content.body = note["text"] as? String ?? ""
                content.sound = .default
                center.add(UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil))
            }
        }
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                withCompletionHandler done: @escaping () -> Void) {
        DispatchQueue.main.async {
            self.showWindow()
            self.web.evaluateJavaScript("openPage('chat')", completionHandler: nil)
            done()
        }
    }

    // MARK: stay awake (pmset disablesleep), read directly so the checkmark is always current

    func sleepDisabled() -> Bool {
        let p = Process(), pipe = Pipe()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/pmset")
        p.arguments = ["-g"]
        p.standardOutput = pipe
        guard (try? p.run()) != nil else { return false }
        let out = String(data: pipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
        p.waitUntilExit()
        return out.range(of: #"SleepDisabled\s+1"#, options: .regularExpression) != nil
    }

    func refreshAwakeIcon() {
        awake = sleepDisabled()
        awakeItem.state = awake ? .on : .off
        showSign()
    }

    /// One tone and no colour, like everything in the menu bar: an outline of her while all is well, a sun while
    /// the Mac stays awake with the lid closed, and full only when something waits for you.
    func showSign() {
        let words = waiting > 0 ? "Brumesse needs you" : awake ? "Brumesse (staying awake)" : "Brumesse"
        let sign = waiting == 0 && awake ? NSImage(systemSymbolName: "sun.max", accessibilityDescription: words)
            : Bundle.main.image(forResource: waiting > 0 ? "MenuIconFull" : "MenuIcon")
        sign?.isTemplate = true
        sign?.accessibilityDescription = words
        statusItem.button?.image = sign
        statusItem.button?.toolTip = words
    }

    func menuNeedsUpdate(_ menu: NSMenu) { refreshAwakeIcon() }

    @objc func toggleAwake() {
        runAction(sleepDisabled() ? "awake:off" : "awake:on")
        for delay in [5.0, 15.0, 40.0] {
            DispatchQueue.main.asyncAfter(deadline: .now() + delay) { [weak self] in self?.refreshAwakeIcon() }
        }
    }

    // MARK: app menu (Cmd+Q, and Edit so copy/paste works in text fields)

    func buildMenu() {
        let main = NSMenu()
        let appItem = NSMenuItem(); main.addItem(appItem)
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "Reload", action: #selector(reload), keyEquivalent: "r")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Hide", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(withTitle: "Quit Brumesse", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu

        let editItem = NSMenuItem(); main.addItem(editItem)
        let edit = NSMenu(title: "Edit")
        edit.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: "Redo", action: Selector(("redo:")), keyEquivalent: "Z")
        edit.addItem(.separator())
        edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = edit

        let winItem = NSMenuItem(); main.addItem(winItem)
        let win = NSMenu(title: "Window")
        win.addItem(withTitle: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        win.addItem(withTitle: "Minimize", action: #selector(NSWindow.miniaturize(_:)), keyEquivalent: "m")
        winItem.submenu = win
        NSApp.mainMenu = main
    }

    @objc func reload() {
        if server == 0 && !starting {  // she gave up, or never started: try again
            restarts = 0
            startServer(again: true)
        } else {
            web.reload()
        }
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(startHidden ? .accessory : .regular)
app.run()
