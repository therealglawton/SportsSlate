# SportsSlate for iPhone

Open `SportsSlate.xcodeproj` in Xcode, select the **SportsSlate** scheme and an iPhone simulator, then press **Run**. The app targets iOS 17 or later and uses the existing hosted scoreboard. It needs an internet connection. For a physical iPhone, select your Apple development team in **Signing & Capabilities**.

## What the app shares with the website

The SwiftUI app hosts the scoreboard in `WKWebView`. The web interface and its same-origin FastAPI calls come from the same SportsSlate deployment. In-app WebKit storage keeps guest settings across launches. SportsSlate pages stay in the app, and external links open through iOS. Swipe from the left edge to go back after navigating to another page.

Tapping **Sign in** opens a native sheet with **Sign in with Apple** and **Continue with Google**. Apple sign-in needs the server settings in `ACCOUNT_SETUP.md`. Google sign-in uses the iOS system authentication browser. **Profile** offers game alerts; turning one on asks for notification permission, and the server sends alerts once it has an APNs key (see `ACCOUNT_SETUP.md`). Xcode builds get alerts from Apple's development push servers; TestFlight and App Store builds from production. Deploy the accompanying FastAPI changes to enable the iPhone sign-in and code exchange. The browser uses the existing HTTPS Google callback configured for the website. After the app signs in, the existing SportsSlate account supplies preferences and favorites to the scoreboard.

To test the existing simulated scores and demo account in a Debug build, set the environment variable `SPORTSSLATE_START_URL` under **Product → Scheme → Edit Scheme → Run → Arguments** to `https://www.getsportsslate.com/dev/busy-saturday`.

## Next migration milestone

Build a native Live Now view using the existing `/api/live` endpoint. Keep the web screens available as individual views migrate.
