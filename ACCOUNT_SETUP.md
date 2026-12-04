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

[Neon connection setup](https://neon.com/docs/connect/connect-from-any-app) · [Neon Free plan limits](https://neon.com/docs/introduction/plans)
