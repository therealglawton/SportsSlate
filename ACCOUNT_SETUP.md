# SportsSlate web accounts

Google confirms the user's identity. SportsSlate creates the session and uses Neon Postgres to store accounts and sessions. For local development, the app can use SQLite instead. The public scoreboard loads separately.

## Set up Google sign-in

1. In the [Google Auth Platform](https://console.cloud.google.com/auth/overview), create or select a project. Set up the app's branding and audience. If Google shows the app in testing mode, add your Google address to its test users.
2. Under **Clients**, create a **Web application** OAuth client. For local testing, add `http://localhost:8765/api/account/callback` under **Authorized redirect URIs**.
3. Put the following values in the SportsSlate checkout's ignored `.env` file. Generate the signing secret by running `python -c 'import secrets; print(secrets.token_urlsafe(48))'`. Keep the generated secret and Google's client secret out of chat and source control.

   ```dotenv
   SPORTS_SLATE_ORIGIN=http://localhost:8765
   GOOGLE_CLIENT_ID=YOUR_GOOGLE_CLIENT_ID
   GOOGLE_CLIENT_SECRET=YOUR_GOOGLE_CLIENT_SECRET
   ACCOUNT_OAUTH_SECRET=YOUR_RANDOM_SIGNING_SECRET
   ```

4. Install `requirements.txt`, restart the local server on port 8765, and open [SportsSlate locally](http://localhost:8765/ui). Sign in with Google, refresh to check that the session survives, and sign out. Without `ACCOUNT_DATABASE_URL`, local accounts are saved to an ignored SQLite file.

[Google OpenID Connect setup](https://developers.google.com/identity/openid-connect/openid-connect)

## Connect the free database for production

1. In the [Neon console](https://console.neon.tech/), create a project on the **Free** tier. Use **Connect** to copy the PostgreSQL connection string. It contains the database password.
2. Add `https://www.getsportsslate.com/api/account/callback` as an authorized redirect URI in the production Google OAuth client. To let all visitors sign in, set the audience and publishing status accordingly.
3. In the Render service's environment, set the Google client ID and secret, generate a separate `ACCOUNT_OAUTH_SECRET`, set `SPORTS_SLATE_ORIGIN=https://www.getsportsslate.com`, and put the Neon connection string in `ACCOUNT_DATABASE_URL`. The app creates the account tables when it first needs them.
4. Confirm sign-in, refresh, and sign-out on production. On a test instance, use an unreachable database to verify that account requests report the failure and the public scoreboard loads.

Neon wakes the database on the next request after inactivity. Guest score requests use no Neon quota. If account usage reaches a Free plan limit, account requests may be unavailable until the quota resets.

## Set up Sign in with Apple for the iPhone app

The iPhone app offers Sign in with Apple next to Google (App Store Review Guideline 4.8). The app signs in natively and posts Apple's identity token to `/api/account/apple/native`. The server checks the token and stores Apple accounts under an `apple:` prefix. When someone deletes an Apple account, the server revokes SportsSlate's access with Apple, as Guideline 5.1.1(v) requires.

1. In [Certificates, IDs & Profiles](https://developer.apple.com/account/resources/identifiers/list), open the `com.getsportsslate.ios` App ID and turn on **Sign in with Apple**. Xcode's automatic signing also does this when it archives the app.
2. Under **Keys**, create a key with **Sign in with Apple** enabled and choose the app as its primary App ID. Download the `.p8` file. Apple lets you download it only once. Note the 10-character **Key ID**.
3. In the Render service's environment, set:

   ```dotenv
   APPLE_BUNDLE_ID=com.getsportsslate.ios
   APPLE_TEAM_ID=YOUR_10_CHARACTER_TEAM_ID
   APPLE_KEY_ID=YOUR_10_CHARACTER_KEY_ID
   APPLE_PRIVATE_KEY=CONTENTS_OF_THE_P8_FILE
   ```

   Paste the whole `.p8` file, including its `BEGIN` and `END` lines. If the dashboard keeps only one line, replace each line break with `\n`. Keep the key out of chat and source control.
4. Redeploy, then sign in with Apple in the iPhone app, delete the account from **Profile**, and check that **Settings → [your name] → Sign in with Apple** no longer lists SportsSlate.

Without these four values, the server still runs and `/api/account/apple/native` answers 404, so Apple sign-in in the app shows "Couldn’t sign in".

## Set up game alerts (push notifications)

People who use the iPhone app can turn on alerts in **Profile** for their favorite teams and saved games: game starting in 15 minutes, close game late, and final score. The server checks those games about once a minute and sends alerts through Apple Push Notification service (APNs).

1. In [Certificates, IDs & Profiles](https://developer.apple.com/account/resources/authkeys/list), create a key with **Apple Push Notifications service (APNs)** enabled. For **Environment**, choose **Sandbox & Production**. Download the `.p8` file and note its **Key ID**.
2. In the Render service's environment, add:

   ```dotenv
   APNS_KEY_ID=YOUR_10_CHARACTER_KEY_ID
   APNS_PRIVATE_KEY=CONTENTS_OF_THE_APNS_P8_FILE
   ```

   Alerts also use `APPLE_BUNDLE_ID` and `APPLE_TEAM_ID` from Sign in with Apple. Paste the `.p8` the same way.
3. The checker only runs while the server is awake. A Render **Free** instance sleeps after 15 minutes without visitors, so alerts stop until someone opens SportsSlate. Use a paid instance type for reliable alerts.

Without `APNS_KEY_ID` and `APNS_PRIVATE_KEY`, the server runs as before and Profile hides the alert switches. To turn the checker off without removing the key, set `GAME_ALERTS=off`.

[Neon connection setup](https://neon.com/docs/connect/connect-from-any-app) · [Neon Free plan limits](https://neon.com/docs/introduction/plans)
