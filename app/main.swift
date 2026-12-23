// Brumesse.app: a translucent window + menu-bar icon around manager.py's local web UI.
// Built by ../build-app.sh; the path to manager.py is stored in Info.plist (BrumesseDir).
//
// The window is glass: an NSVisualEffectView blurs the desktop behind it, and the web view on top
// is transparent, so the page's glass panels float over your wallpaper. Launched with --hidden
// (start at login), it lives in the menu bar until you open the window.
import Cocoa
import UserNotifications
import WebKit

let port = 8765
let baseURL = URL(string: "http://127.0.0.1:\(port)/")!
let pageURL = URL(string: "http://127.0.0.1:\(port)/?shell=glass")!
let startHidden = CommandLine.arguments.contains("--hidden")

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, NSMenuDelegate, WKScriptMessageHandler,
                         WKUIDelegate, UNUserNotificationCenterDelegate {
    var window: NSWindow!
    var web: WKWebView!
    var server: Process?
    var statusItem: NSStatusItem!
    var awakeItem: NSMenuItem!

    func applicationDidFinishLaunching(_ note: Notification) {
        buildMenu()
        buildWindow()
        buildStatusItem()
        UNUserNotificationCenter.current().delegate = self  // set early, so a click that opens the app counts
        startServerIfNeeded { [weak self] ok in
            guard let self = self else { return }
            if ok {
                self.web.load(URLRequest(url: pageURL))
            } else {
                self.web.loadHTMLString(
                    "<body style='font:14px -apple-system;padding:24px;color:#888'>Could not start manager.py. " +
                    "See ~/Library/Logs/Brumesse.log</body>", baseURL: nil)
            }
        }
        if startHidden {
            NSApp.setActivationPolicy(.accessory)
        } else {
            showWindow()
        }
    }

    // MARK: server

    func serverResponds() -> Bool {
        var req = URLRequest(url: baseURL)
        req.timeoutInterval = 0.5
        let sem = DispatchSemaphore(value: 0)
        var ok = false
        URLSession.shared.dataTask(with: req) { _, resp, _ in
            ok = (resp as? HTTPURLResponse)?.statusCode == 200
            sem.signal()
        }.resume()
        _ = sem.wait(timeout: .now() + 1)
        return ok
    }

    func startServerIfNeeded(_ done: @escaping (Bool) -> Void) {
        DispatchQueue.global().async {
            if !self.serverResponds() {
                let dir = Bundle.main.object(forInfoDictionaryKey: "BrumesseDir") as? String ?? ""
                let logURL = FileManager.default.homeDirectoryForCurrentUser
                    .appendingPathComponent("Library/Logs/Brumesse.log")
                // Append across launches; start over once the log passes 5 MB.
                let size = (try? FileManager.default.attributesOfItem(atPath: logURL.path))?[.size] as? Int
                if size == nil || size! > 5_000_000 {
                    FileManager.default.createFile(atPath: logURL.path, contents: nil)
                }
                let log = try? FileHandle(forWritingTo: logURL)
                log?.seekToEndOfFile()
                let p = Process()
                p.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
                p.arguments = ["\(dir)/manager.py", "serve", "--port", "\(port)"]
                p.currentDirectoryURL = URL(fileURLWithPath: dir)
                p.standardOutput = log
                p.standardError = log
                do { try p.run() } catch {
                    DispatchQueue.main.async { done(false) }
                    return
                }
                self.server = p
            }
            for _ in 0..<60 {
                if self.serverResponds() { DispatchQueue.main.async { done(true) }; return }
                Thread.sleep(forTimeInterval: 0.25)
            }
            DispatchQueue.main.async { done(false) }
        }
    }

    func applicationWillTerminate(_ note: Notification) {
        server?.terminate()  // the models keep running; only the manager's engine stops
    }

    // MARK: window

    func buildWindow() {
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1180, height: 820),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                          backing: .buffered, defer: false)
        window.title = "Brumesse"
        window.titleVisibility = .hidden
        window.titlebarAppearsTransparent = true
        window.isOpaque = false
        window.backgroundColor = .clear
        window.minSize = NSSize(width: 760, height: 520)
        window.isReleasedWhenClosed = false
        window.delegate = self

        let glass = NSVisualEffectView()
        glass.material = .underWindowBackground
        glass.blendingMode = .behindWindow
        glass.state = .followsWindowActiveState
        window.contentView = glass

        let config = WKWebViewConfiguration()
        config.userContentController.add(self, name: "brumesse")
        web = WKWebView(frame: .zero, configuration: config)
        web.uiDelegate = self
        web.setValue(false, forKey: "drawsBackground")
        if #available(macOS 12.0, *) { web.underPageBackgroundColor = .clear }
        // Leave the title bar strip to the window so it can still be dragged by its top edge.
        web.frame = window.contentLayoutRect
        web.autoresizingMask = [.width, .height]
        glass.addSubview(web)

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
        if !notes.isEmpty { notify(notes.prefix(5)) }
    }

    func showCount(_ n: Int) {
        statusItem.length = n > 0 ? NSStatusItem.variableLength : NSStatusItem.squareLength
        statusItem.button?.imagePosition = n > 0 ? .imageLeft : .imageOnly
        statusItem.button?.title = n > 0 ? " \(n)" : ""
        NSApp.dockTile.badgeLabel = n > 0 ? "\(n)" : nil
    }

    // macOS asks for permission the first time there is something to say.
    func notify(_ notes: ArraySlice<[String: Any]>) {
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

    // The silhouette (Resources/MenuIcon.png, a template image so it follows the menu bar's color);
    // a sun while the Mac stays awake with the lid closed.
    lazy var menuIcon: NSImage? = {
        let img = Bundle.main.image(forResource: "MenuIcon")
        img?.isTemplate = true
        img?.accessibilityDescription = "Brumesse"
        return img
    }()

    func refreshAwakeIcon() {
        let on = sleepDisabled()
        awakeItem?.state = on ? .on : .off
        statusItem.button?.image = on
            ? NSImage(systemSymbolName: "sun.max.fill", accessibilityDescription: "Brumesse (staying awake)")
            : (menuIcon ?? NSImage(systemSymbolName: "server.rack", accessibilityDescription: "Brumesse"))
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

    @objc func reload() { web.reload() }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(startHidden ? .accessory : .regular)
app.run()
