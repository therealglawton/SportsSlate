import SwiftUI

@main
struct SportsSlateApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate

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
    @StateObject private var signIn = SignInModel()
    @State private var showSplash = true
    @State private var splashMinimumElapsed = false

    var body: some View {
        ZStack {
            ScoreboardWebView(startURL: startURL, loadState: $loadState) { webView in
                signIn.request(from: webView, startURL: startURL)
            }
            .id(reloadCount)
            .opacity(loadState == .loaded ? 1 : 0)
            .accessibilityHidden(loadState != .loaded)
            .ignoresSafeArea(.container, edges: .bottom)

            switch loadState {
            case .loading:
                EmptyView()
            case .failed:
                ContentUnavailableView {
                    Label("Couldn’t load SportsSlate", systemImage: "wifi.exclamationmark")
                } actions: {
                    Button("Try Again") {
                        loadState = .loading
                        reloadCount += 1
                        withAnimation(.easeOut(duration: 0.25)) { showSplash = true }
                    }
                    .buttonStyle(.borderedProminent)
                }
            case .loaded:
                EmptyView()
            }

            if showSplash {
                SplashView()
                    .transition(.asymmetric(
                        insertion: .opacity,
                        removal: .opacity.combined(with: .scale(scale: 1.12))
                    ))
                    .zIndex(1)
            }
        }
        .background(Color(uiColor: .systemBackground).ignoresSafeArea())
        .statusBarHidden(showSplash)
        .task {
            // Keep the splash up long enough to read as intentional, not a flicker.
            try? await Task.sleep(for: .seconds(1.4))
            splashMinimumElapsed = true
            dismissSplashIfReady()
        }
        .onChange(of: loadState) { dismissSplashIfReady() }
        .sheet(isPresented: $signIn.isPresented, onDismiss: signIn.sheetDismissed) {
            SignInSheet(model: signIn)
        }
        .alert("Couldn’t sign in", isPresented: $signIn.showError) {
            Button("OK", role: .cancel) {}
        } message: {
            Text("Try signing in again.")
        }
    }

    private func dismissSplashIfReady() {
        guard showSplash, splashMinimumElapsed, loadState != .loading else { return }
        withAnimation(.easeInOut(duration: 0.45)) { showSplash = false }
    }
}

/// Animated splash that picks up exactly where LaunchScreen.storyboard leaves off
/// (same navy background, same 128 pt centered mark), then adds the glow, wordmark
/// and loading bar while the scoreboard loads behind it.
private struct SplashView: View {
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var appeared = false
    @State private var pulsing = false

    private static let brandBlue = Color(red: 0.13, green: 0.56, blue: 1.0)

    var body: some View {
        ZStack {
            Color("SplashBackground").ignoresSafeArea()

            RadialGradient(
                colors: [Self.brandBlue.opacity(0.45), Self.brandBlue.opacity(0.0)],
                center: .center, startRadius: 10, endRadius: 260
            )
            .scaleEffect(pulsing ? 1.12 : 0.92)
            .opacity(appeared ? 1 : 0)
            .ignoresSafeArea()

            Image("LaunchMark")
                .resizable()
                .scaledToFit()
                .frame(width: 128, height: 128)
                .shadow(color: Self.brandBlue.opacity(appeared ? 0.55 : 0), radius: 24)
                .scaleEffect(appeared ? 1.0 : 0.96)
                .overlay(alignment: .top) {
                    VStack(spacing: 8) {
                        (Text("Sports").foregroundStyle(.white)
                         + Text("Slate").foregroundStyle(Self.brandBlue))
                            .font(.system(size: 34, weight: .heavy).italic())
                            .kerning(-0.5)
                        Text("LIVE SCORES & STATS")
                            .font(.system(size: 12, weight: .semibold))
                            .kerning(2.4)
                            .foregroundStyle(.white.opacity(0.55))
                    }
                    .fixedSize()
                    .offset(y: 128 + 28 + (appeared ? 0 : 14))
                    .opacity(appeared ? 1 : 0)
                }

            VStack {
                Spacer()
                LoadingBar(animated: !reduceMotion, tint: Self.brandBlue)
                    .frame(width: 120, height: 4)
                    .opacity(appeared ? 1 : 0)
                    .padding(.bottom, 72)
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Loading SportsSlate")
        .onAppear {
            withAnimation(.spring(response: 0.7, dampingFraction: 0.7).delay(0.1)) {
                appeared = true
            }
            guard !reduceMotion else { return }
            withAnimation(.easeInOut(duration: 1.6).repeatForever(autoreverses: true)) {
                pulsing = true
            }
        }
    }
}

private struct LoadingBar: View {
    let animated: Bool
    let tint: Color
    @State private var phase: CGFloat = -1

    var body: some View {
        GeometryReader { geo in
            Capsule()
                .fill(.white.opacity(0.12))
                .overlay(alignment: .leading) {
                    Capsule()
                        .fill(LinearGradient(colors: [tint.opacity(0), tint, tint.opacity(0)],
                                             startPoint: .leading, endPoint: .trailing))
                        .frame(width: geo.size.width * 0.5)
                        .offset(x: animated ? phase * geo.size.width : geo.size.width * 0.25)
                }
                .clipShape(Capsule())
        }
        .onAppear {
            guard animated else { return }
            withAnimation(.easeInOut(duration: 1.1).repeatForever(autoreverses: false)) {
                phase = 1
            }
        }
    }
}
