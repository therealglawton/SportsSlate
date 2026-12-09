import AuthenticationServices
import CryptoKit
import Security
import WebKit

@MainActor
final class AccountSignIn: NSObject, ASWebAuthenticationPresentationContextProviding {
    private static let callbackScheme = "com.getsportsslate.ios"
    private var authentication: ASWebAuthenticationSession?
    private weak var presentationWindow: UIWindow?

    func start(from webView: WKWebView, startURL: URL, onFailure: @escaping () -> Void) {
        guard authentication == nil else { return }
        guard let window = webView.window,
              let verifier = Self.randomToken(),
              let state = Self.randomToken(),
              let login = URL(string: "/api/account/ios/login", relativeTo: startURL),
              var loginURL = URLComponents(url: login.absoluteURL, resolvingAgainstBaseURL: false) else {
            onFailure()
            return
        }
        let challenge = Self.base64URL(Data(SHA256.hash(data: Data(verifier.utf8))))
        loginURL.queryItems = [
            URLQueryItem(name: "state", value: state),
            URLQueryItem(name: "challenge", value: challenge),
        ]
        guard let url = loginURL.url else {
            onFailure()
            return
        }

        presentationWindow = window
        let session = ASWebAuthenticationSession(url: url, callbackURLScheme: Self.callbackScheme) {
            [weak self, weak webView] callbackURL, error in
            Task { @MainActor in
                guard let self else { return }
                defer { self.authentication = nil }
                if (error as? ASWebAuthenticationSessionError)?.code == .canceledLogin { return }
                guard let webView else { return }
                do {
                    guard let callbackURL, error == nil else { throw SignInError.invalidResponse }
                    try await self.finish(callbackURL, state: state, verifier: verifier, startURL: startURL, webView: webView)
                } catch {
                    onFailure()
                }
            }
        }
        session.presentationContextProvider = self
        authentication = session
        if !session.start() {
            authentication = nil
            onFailure()
        }
    }

    func presentationAnchor(for session: ASWebAuthenticationSession) -> ASPresentationAnchor {
        presentationWindow ?? ASPresentationAnchor()
    }

    private func finish(
        _ callback: URL, state: String, verifier: String, startURL: URL, webView: WKWebView
    ) async throws {
        guard callback.scheme == Self.callbackScheme, callback.host == "auth",
              let parameters = URLComponents(url: callback, resolvingAgainstBaseURL: false)?.queryItems,
              parameters.first(where: { $0.name == "state" })?.value == state,
              let code = parameters.first(where: { $0.name == "code" })?.value,
              let exchange = URL(string: "/api/account/ios/exchange", relativeTo: startURL)?.absoluteURL else {
            throw SignInError.invalidResponse
        }

        let signedIn = try await webView.callAsyncJavaScript("""
            if (window.location.origin !== new URL(exchange).origin) return false;
            const response = await fetch(exchange, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                credentials: "same-origin",
                redirect: "error",
                signal: globalThis.AbortSignal?.timeout?.(20000),
                body: JSON.stringify({ code, verifier })
            });
            return response.status === 204;
            """, arguments: ["exchange": exchange.absoluteString, "code": code, "verifier": verifier],
            contentWorld: .defaultClient)
        guard signedIn as? Bool == true else {
            throw SignInError.invalidResponse
        }
        webView.reload()
    }

    private static func randomToken() -> String? {
        var bytes = [UInt8](repeating: 0, count: 32)
        guard SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes) == errSecSuccess else { return nil }
        return base64URL(Data(bytes))
    }

    private static func base64URL(_ bytes: Data) -> String {
        bytes.base64EncodedString()
            .replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
    }

    private enum SignInError: Error {
        case invalidResponse
    }
}
