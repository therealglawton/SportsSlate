import AuthenticationServices
import CryptoKit
import Security
import SwiftUI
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

// MARK: - Choosing how to sign in

/// Shown when the scoreboard asks to sign in. App Store Review Guideline 4.8 requires
/// Sign in with Apple alongside Google, and Apple's guidelines ask for it to be at least
/// as prominent, so it comes first.
@MainActor
final class SignInModel: ObservableObject {
    @Published var isPresented = false
    @Published var showError = false

    private weak var webView: WKWebView?
    private var startURL: URL?
    private let google = AccountSignIn()
    private var rawNonce = ""
    private var googleAfterDismiss = false

    func request(from webView: WKWebView, startURL: URL) {
        self.webView = webView
        self.startURL = startURL
        isPresented = true
    }

    func continueWithGoogle() {
        googleAfterDismiss = true
        isPresented = false
    }

    /// The Google flow presents its own browser sheet, so it starts once ours is gone.
    func sheetDismissed() {
        guard googleAfterDismiss else { return }
        googleAfterDismiss = false
        guard let webView, let startURL else { return }
        google.start(from: webView, startURL: startURL) { [weak self] in self?.showError = true }
    }

    func prepare(_ request: ASAuthorizationAppleIDRequest) {
        rawNonce = Self.nonce()
        request.requestedScopes = [.email]
        request.nonce = SHA256.hash(data: Data(rawNonce.utf8)).map { String(format: "%02x", $0) }.joined()
    }

    func complete(_ result: Result<ASAuthorization, Error>) {
        isPresented = false
        switch result {
        case .failure(let error):
            if (error as? ASAuthorizationError)?.code != .canceled { showError = true }
        case .success(let authorization):
            guard let credential = authorization.credential as? ASAuthorizationAppleIDCredential,
                  let identityToken = credential.identityToken.flatMap({ String(data: $0, encoding: .utf8) }),
                  let code = credential.authorizationCode.flatMap({ String(data: $0, encoding: .utf8) }),
                  let webView, let startURL,
                  let endpoint = URL(string: "/api/account/apple/native", relativeTo: startURL)?.absoluteURL else {
                showError = true
                return
            }
            let nonce = rawNonce
            Task {
                do {
                    // Posting from the page lets the server set the session cookie in the web view.
                    let signedIn = try await webView.callAsyncJavaScript("""
                        if (window.location.origin !== new URL(endpoint).origin) return false;
                        const response = await fetch(endpoint, {
                            method: "POST",
                            headers: { "Content-Type": "application/json" },
                            credentials: "same-origin",
                            redirect: "error",
                            signal: globalThis.AbortSignal?.timeout?.(20000),
                            body: JSON.stringify({ identity_token: token, authorization_code: code, nonce })
                        });
                        return response.status === 204;
                        """, arguments: ["endpoint": endpoint.absoluteString, "token": identityToken,
                                         "code": code, "nonce": nonce],
                        contentWorld: .defaultClient)
                    guard signedIn as? Bool == true else { throw URLError(.userAuthenticationRequired) }
                    webView.reload()
                } catch {
                    showError = true
                }
            }
        }
    }

    private static func nonce() -> String {
        var bytes = [UInt8](repeating: 0, count: 32)
        _ = SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes)
        return Data(bytes).base64EncodedString()
            .replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
    }
}

struct SignInSheet: View {
    @ObservedObject var model: SignInModel
    @Environment(\.colorScheme) private var colorScheme

    var body: some View {
        VStack(spacing: 14) {
            Image("LaunchMark")
                .resizable()
                .scaledToFit()
                .frame(width: 56, height: 56)
                .accessibilityHidden(true)
            Text("Sign in to SportsSlate")
                .font(.title3.weight(.bold))
            Text("Keep your favorites and settings on all your devices.")
                .font(.subheadline)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
                .padding(.bottom, 6)

            SignInWithAppleButton(.signIn, onRequest: model.prepare, onCompletion: model.complete)
                .signInWithAppleButtonStyle(colorScheme == .dark ? .white : .black)
                .frame(height: 50)

            Button(action: model.continueWithGoogle) {
                Text("Continue with Google")
                    .font(.system(size: 19, weight: .medium))
                    .frame(maxWidth: .infinity, minHeight: 50)
            }
            .foregroundStyle(.primary)
            .background(RoundedRectangle(cornerRadius: 8).fill(Color(uiColor: .systemBackground)))
            .overlay(RoundedRectangle(cornerRadius: 8).stroke(Color(uiColor: .separator), lineWidth: 1))
        }
        .padding(.horizontal, 24)
        .padding(.top, 28)
        .padding(.bottom, 12)
        .presentationDetents([.height(360)])
        .presentationDragIndicator(.visible)
    }
}
