// Hermes Manager.app: a window + menu-bar icon around manager.py's local web UI.
// Built by ../build-app.sh; the path to manager.py is stored in Info.plist (HermesManagerDir).
import Cocoa
import WebKit

let port = 8765
let baseURL = URL(string: "http://127.0.0.1:\(port)/")!

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, NSMenuDelegate {
    var window: NSWindow!
    var web: WKWebView!
    var server: Process?
    var statusItem: NSStatusItem!

    func applicationDidFinishLaunching(_ note: Notification) {
        buildMenu()
        buildWindow()
        buildStatusItem()
        startServerIfNeeded { [weak self] ok in
            guard let self = self else { return }
            if ok {
                self.web.load(URLRequest(url: baseURL))
            } else {
                self.web.loadHTMLString(
                    "<body style='font:14px -apple-system;padding:24px'>Could not start manager.py. " +
                    "See ~/Library/Logs/HermesManager.log</body>", baseURL: nil)
            }
        }
        NSApp.activate(ignoringOtherApps: true)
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
                let dir = Bundle.main.object(forInfoDictionaryKey: "HermesManagerDir") as? String ?? ""
                let logURL = FileManager.default.homeDirectoryForCurrentUser
                    .appendingPathComponent("Library/Logs/HermesManager.log")
                FileManager.default.createFile(atPath: logURL.path, contents: nil)
                let log = try? FileHandle(forWritingTo: logURL)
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
            for _ in 0..<40 {
                if self.serverResponds() { DispatchQueue.main.async { done(true) }; return }
                Thread.sleep(forTimeInterval: 0.25)
            }
            DispatchQueue.main.async { done(false) }
        }
    }

    func applicationWillTerminate(_ note: Notification) {
        server?.terminate()  // services keep running; only the UI backend stops
    }

    // MARK: window

    func buildWindow() {
        web = WKWebView(frame: .zero, configuration: WKWebViewConfiguration())
        web.setValue(false, forKey: "drawsBackground")
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1060, height: 820),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = "Hermes Manager"
        window.contentView = web
        window.minSize = NSSize(width: 420, height: 400)
        window.isReleasedWhenClosed = false
        window.delegate = self
        window.center()
        window.setFrameAutosaveName("HermesManagerWindow")
        window.makeKeyAndOrderFront(nil)
    }

    @objc func showWindow() {
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        showWindow()
        return true
    }

    // Closing the window keeps the menu-bar icon; Cmd+Q quits.
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    // MARK: menu bar icon

    func buildStatusItem() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        statusItem.button?.image = NSImage(systemSymbolName: "server.rack",
                                           accessibilityDescription: "Hermes Manager")
        let menu = NSMenu()
        menu.addItem(withTitle: "Open Hermes Manager", action: #selector(showWindow), keyEquivalent: "")
        menu.addItem(.separator())
        menu.addItem(withTitle: "Start all", action: #selector(startAll), keyEquivalent: "")
        menu.addItem(withTitle: "Stop all", action: #selector(stopAll), keyEquivalent: "")
        menu.addItem(withTitle: "Restart gateway", action: #selector(restartGateway), keyEquivalent: "")
        menu.addItem(.separator())
        awakeItem = menu.addItem(withTitle: "Stay awake with lid closed", action: #selector(toggleAwake),
                                 keyEquivalent: "")
        menu.addItem(.separator())
        menu.addItem(withTitle: "Quit", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        menu.delegate = self
        statusItem.menu = menu
        refreshAwakeIcon()
        // Keep the icon honest if the mode is changed from the window or a terminal.
        Timer.scheduledTimer(withTimeInterval: 15, repeats: true) { [weak self] _ in self?.refreshAwakeIcon() }
    }

    func runAction(_ name: String) { web.evaluateJavaScript("act('\(name)')", completionHandler: nil) }
    @objc func startAll() { runAction("up") }
    @objc func stopAll() { runAction("down") }
    @objc func restartGateway() { runAction("restart:gateway") }

    // MARK: stay awake (pmset disablesleep), read directly so the checkmark is always current

    var awakeItem: NSMenuItem!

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
        let on = sleepDisabled()
        awakeItem?.state = on ? .on : .off
        statusItem.button?.image = NSImage(systemSymbolName: on ? "sun.max.fill" : "server.rack",
                                           accessibilityDescription: on ? "Hermes Manager (staying awake)"
                                                                        : "Hermes Manager")
    }

    func menuNeedsUpdate(_ menu: NSMenu) { refreshAwakeIcon() }

    @objc func toggleAwake() {
        runAction(sleepDisabled() ? "awake:off" : "awake:on")
        // The password prompt takes a moment; check again shortly after.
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
        appMenu.addItem(withTitle: "Quit Hermes Manager",
                        action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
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
app.setActivationPolicy(.regular)
app.run()
