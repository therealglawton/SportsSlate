import SwiftUI
import WebKit

struct ScoreboardWebView: UIViewRepresentable {
    enum LoadState {
        case loading
        case loaded
        case failed
    }

    let startURL: URL
    @Binding var loadState: LoadState
    let onSignInFailure: () -> Void

    func makeCoordinator() -> Coordinator {
        Coordinator(scoreboard: self)
    }

    func makeUIView(context: Context) -> WKWebView {
        let webView = WKWebView(frame: .zero)
        webView.navigationDelegate = context.coordinator
        webView.allowsBackForwardNavigationGestures = true
        #if DEBUG
        webView.isInspectable = true
        #endif
        webView.load(URLRequest(url: startURL, timeoutInterval: 20))
        return webView
    }

    func updateUIView(_ webView: WKWebView, context: Context) {
        context.coordinator.scoreboard = self
    }

    final class Coordinator: NSObject, WKNavigationDelegate {
        var scoreboard: ScoreboardWebView
        private let accountSignIn = AccountSignIn()

        init(scoreboard: ScoreboardWebView) {
            self.scoreboard = scoreboard
        }

        func webView(
            _ webView: WKWebView,
            decidePolicyFor navigation: WKNavigationAction,
            decisionHandler: @escaping (WKNavigationActionPolicy) -> Void
        ) {
            if navigation.targetFrame?.isMainFrame == false {
                decisionHandler(.allow)
                return
            }
            guard let url = navigation.request.url else {
                decisionHandler(.cancel)
                return
            }

            if isSportsSlateOrigin(url) {
                if url.path == "/api/account/login" {
                    decisionHandler(.cancel)
                    accountSignIn.start(from: webView, startURL: scoreboard.startURL, onFailure: scoreboard.onSignInFailure)
                } else if navigation.targetFrame == nil {
                    decisionHandler(.cancel)
                    webView.load(navigation.request)
                } else {
                    decisionHandler(.allow)
                }
                return
            }

            decisionHandler(.cancel)
            if navigation.navigationType == .linkActivated,
               let scheme = url.scheme,
               ["https", "http", "mailto", "tel"].contains(scheme) {
                UIApplication.shared.open(url)
            } else if scoreboard.loadState == .loading {
                scoreboard.loadState = .failed
            }
        }

        func webView(
            _ webView: WKWebView,
            decidePolicyFor navigationResponse: WKNavigationResponse,
            decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void
        ) {
            if navigationResponse.isForMainFrame,
               let response = navigationResponse.response as? HTTPURLResponse,
               response.statusCode >= 400 {
                scoreboard.loadState = .failed
                decisionHandler(.cancel)
            } else {
                decisionHandler(.allow)
            }
        }

        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            scoreboard.loadState = .loaded
        }

        func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
            handleLoadError(error)
        }

        func webView(
            _ webView: WKWebView,
            didFailProvisionalNavigation navigation: WKNavigation!,
            withError error: Error
        ) {
            handleLoadError(error)
        }

        func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
            scoreboard.loadState = .failed
        }

        private func handleLoadError(_ error: Error) {
            let error = error as NSError
            if error.domain == NSURLErrorDomain, error.code == NSURLErrorCancelled {
                return
            }
            scoreboard.loadState = .failed
        }

        private func isSportsSlateOrigin(_ url: URL) -> Bool {
            let startURL = scoreboard.startURL
            return url.scheme == startURL.scheme
                && url.host?.lowercased() == startURL.host?.lowercased()
                && (url.port ?? 443) == (startURL.port ?? 443)
        }
    }
}
