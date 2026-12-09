import UIKit
import UserNotifications
import WebKit

/// Receives the app's push token from iOS and shows alerts that arrive while the app is open.
final class AppDelegate: NSObject, UIApplicationDelegate, UNUserNotificationCenterDelegate {
    func application(
        _ application: UIApplication,
        didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil
    ) -> Bool {
        UNUserNotificationCenter.current().delegate = self
        PushNotifications.shared.refreshRegistration()
        return true
    }

    func application(_ application: UIApplication, didRegisterForRemoteNotificationsWithDeviceToken deviceToken: Data) {
        PushNotifications.shared.didRegister(deviceToken)
    }

    func application(_ application: UIApplication, didFailToRegisterForRemoteNotificationsWithError error: Error) {
        PushNotifications.shared.didFailToRegister()
    }

    func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        willPresent notification: UNNotification,
        withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void
    ) {
        completionHandler([.banner, .list, .sound])
    }
}

/// Game alerts. The page asks for permission through the "sportsSlatePush" message handler when
/// someone turns on an alert in Profile; the app answers with a "sportsslate:push" event carrying
/// the device token, which the page registers with the signed-in account.
final class PushNotifications: NSObject, WKScriptMessageHandler {
    static let shared = PushNotifications()
    static let handlerName = "sportsSlatePush"
    private static let tokenKey = "pushDeviceToken"

    weak var webView: WKWebView?
    private var waitingForPermission = false

    /// Xcode builds use Apple's development push servers; TestFlight and App Store builds use production.
    private var environment: String {
        #if DEBUG
        return "development"
        #else
        return "production"
        #endif
    }

    private var savedToken: String? {
        UserDefaults.standard.string(forKey: Self.tokenKey)
    }

    /// Puts the last known token on each page, so it can register it after sign-in and
    /// remove it on sign-out.
    func deviceScript() -> WKUserScript {
        let token = savedToken ?? ""
        let source = """
            document.documentElement.dataset.pushDevice = "\(token)";
            document.documentElement.dataset.pushEnvironment = "\(environment)";
            """
        return WKUserScript(source: source, injectionTime: .atDocumentStart, forMainFrameOnly: true)
    }

    /// Picks up a new token on each launch if alerts were allowed before.
    func refreshRegistration() {
        UNUserNotificationCenter.current().getNotificationSettings { settings in
            guard settings.authorizationStatus == .authorized else { return }
            DispatchQueue.main.async {
                UIApplication.shared.registerForRemoteNotifications()
            }
        }
    }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.name == Self.handlerName else { return }
        webView = message.webView
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound]) { granted, _ in
            DispatchQueue.main.async {
                guard granted else {
                    self.notifyPage(status: "denied")
                    return
                }
                self.waitingForPermission = true
                UIApplication.shared.registerForRemoteNotifications()
            }
        }
    }

    func didRegister(_ deviceToken: Data) {
        let token = deviceToken.map { String(format: "%02x", $0) }.joined()
        UserDefaults.standard.set(token, forKey: Self.tokenKey)
        notifyPage(status: "granted", token: token)
    }

    func didFailToRegister() {
        if waitingForPermission {
            notifyPage(status: "failed")
        }
    }

    private func notifyPage(status: String, token: String = "") {
        waitingForPermission = false
        guard let webView else { return }
        let detail: [String: Any] = ["status": status, "token": token, "environment": environment]
        Task { @MainActor in
            _ = try? await webView.callAsyncJavaScript("""
                if (detail.token) {
                    document.documentElement.dataset.pushDevice = detail.token;
                    document.documentElement.dataset.pushEnvironment = detail.environment;
                }
                document.dispatchEvent(new CustomEvent("sportsslate:push", { detail }));
                """, arguments: ["detail": detail], in: nil, contentWorld: .page)
        }
    }
}
