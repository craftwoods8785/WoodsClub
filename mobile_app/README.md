# WoodsClub Mobile App

Premium Flutter Android client for WoodsClub.

## Setup

Run `flutter create .` inside this directory, then `flutter pub get`.

Configure Firebase/FCM for Android and keep the Firebase private configuration out of GitHub.

Add this OAuth redirect in Discord Developer Portal:

`https://woodsclub.onrender.com/api/v1/mobile/auth/callback`

Add this Android deep-link intent filter to the main activity in `android/app/src/main/AndroidManifest.xml`:

`<intent-filter><action android:name="android.intent.action.VIEW"/><category android:name="android.intent.category.DEFAULT"/><category android:name="android.intent.category.BROWSABLE"/><data android:scheme="woodsclub" android:host="auth"/></intent-filter>`

Set Render environment variable `FIREBASE_SERVICE_ACCOUNT_JSON` to the Firebase service-account JSON string.

Create a Render Cron Job using the same repo/environment:

`python -m scripts.notification_cron`

Run it once daily. The job is idempotent per user/day.

The app uses Discord OAuth in the system browser, a one-time backend exchange code, an opaque mobile session token, FCM device registration, and a luxury dark/glass interface.
