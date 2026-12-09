import SwiftUI

@main
struct SportsSlateApp: App {
    var body: some Scene {
        WindowGroup {
            ScoreboardView(startURL: Self.startURL)
        }
    }

    private static var startURL: URL {
        #if DEBUG
        if let value = ProcessInfo.processInfo.environment["SPORTSSLATE_START_URL"],
           let url = URL(string: value),
           url.scheme == "https",
           url.host != nil {
            return url
        }
        #endif
        return URL(string: "https://www.getsportsslate.com/ui")!
    }
}

private struct ScoreboardView: View {
    let startURL: URL

    @State private var loadState: ScoreboardWebView.LoadState = .loading
    @State private var reloadCount = 0
    @State private var showSignInError = false

    var body: some View {
        ZStack {
            ScoreboardWebView(startURL: startURL, loadState: $loadState) {
                showSignInError = true
            }
            .id(reloadCount)
            .opacity(loadState == .loaded ? 1 : 0)
            .accessibilityHidden(loadState != .loaded)
            .ignoresSafeArea(.container, edges: .bottom)

            switch loadState {
            case .loading:
                ProgressView("Loading SportsSlate")
            case .failed:
                ContentUnavailableView {
                    Label("Couldn’t load SportsSlate", systemImage: "wifi.exclamationmark")
                } actions: {
                    Button("Try Again") {
                        loadState = .loading
                        reloadCount += 1
                    }
                    .buttonStyle(.borderedProminent)
                }
            case .loaded:
                EmptyView()
            }
        }
        .background(Color(uiColor: .systemBackground).ignoresSafeArea())
        .alert("Couldn’t sign in", isPresented: $showSignInError) {
            Button("OK", role: .cancel) {}
        } message: {
            Text("Try signing in again.")
        }
    }
}
