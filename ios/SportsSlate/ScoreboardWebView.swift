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
    let onSignInRequested: (WKWebView) -> Void

    func makeCoordinator() -> Coordinator {
        Coordinator(scoreboard: self)
    }

    func makeUIView(context: Context) -> WKWebView {
        let configuration = WKWebViewConfiguration()
        configuration.userContentController.addUserScript(Self.disableZoomScript)
        configuration.userContentController.addUserScript(Self.nativeAppMarker)
        configuration.userContentController.addUserScript(PushNotifications.shared.deviceScript())
        configuration.userContentController.add(PushNotifications.shared, name: PushNotifications.handlerName)
        let webView = WKWebView(frame: .zero, configuration: configuration)
        PushNotifications.shared.webView = webView
        webView.navigationDelegate = context.coordinator
        Self.lockZoom(webView)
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

    /// The app should feel native, so pinch-to-zoom and double-tap-to-zoom are off.
    /// Pages get a non-scalable viewport (which also removes WebKit's double-tap zoom)
    /// and `touch-action: manipulation`; the scroll view's pinch gesture is disabled too.
    /// This only affects the app: the website keeps normal zoom in Safari.
    private static let disableZoomScript = WKUserScript(source: """
        (function () {
            var content = "width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no, viewport-fit=cover";
            var meta = document.querySelector('meta[name="viewport"]');
            if (!meta) {
                meta = document.createElement("meta");
                meta.name = "viewport";
                (document.head || document.documentElement).appendChild(meta);
            }
            meta.setAttribute("content", content);
            var style = document.createElement("style");
            style.textContent = "html, body { touch-action: manipulation; }";
            (document.head || document.documentElement).appendChild(style);
        })();
        """, injectionTime: .atDocumentEnd, forMainFrameOnly: true)

    /// Lets the page know it's inside the app, where sign-in offers Apple and Google.
    private static let nativeAppMarker = WKUserScript(
        source: #"document.documentElement.dataset.nativeApp = "ios";"#,
        injectionTime: .atDocumentStart, forMainFrameOnly: true)

    fileprivate static func lockZoom(_ webView: WKWebView) {
        let scrollView = webView.scrollView
        scrollView.minimumZoomScale = 1
        scrollView.maximumZoomScale = 1
        scrollView.bouncesZoom = false
        scrollView.pinchGestureRecognizer?.isEnabled = false
    }

    final class Coordinator: NSObject, WKNavigationDelegate {
        var scoreboard: ScoreboardWebView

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
                    scoreboard.onSignInRequested(webView)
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
            // WebKit can recreate the pinch recognizer and zoom limits per page.
            ScoreboardWebView.lockZoom(webView)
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
