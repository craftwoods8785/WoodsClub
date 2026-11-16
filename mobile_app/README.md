# WoodsClub Mobile App

Premium Flutter Android client for WoodsClub.

## Setup

Run `flutter create .` inside this directory, then `flutter pub get`.

Add this OAuth redirect in Discord Developer Portal:

`https://woodsclub-ugtl.onrender.com/api/v1/mobile/auth/callback`

Add this Android deep-link intent filter to the main activity in `android/app/src/main/AndroidManifest.xml`:

`<intent-filter><action android:name="android.intent.action.VIEW"/><category android:name="android.intent.category.DEFAULT"/><category android:name="android.intent.category.BROWSABLE"/><data android:scheme="woodsclub" android:host="auth"/></intent-filter>`

Create a Render Cron Job using the same repo/environment:

`python -m scripts.notification_cron`

Run it once daily. The job is idempotent per user/day.

The app uses Discord OAuth in the system browser, a one-time backend exchange code, an opaque mobile session token, an in-app notification center, and a luxury dark/glass interface.


## Android build

The repository includes a GitHub Actions workflow at `.github/workflows/build-mobile-apk.yml`.
It generates the Android host project, installs Flutter dependencies, builds a release APK, and uploads the APK as a workflow artifact.

### Discord OAuth

The Discord Developer Portal redirect URI remains:

`https://woodsclub-ugtl.onrender.com/api/v1/mobile/auth/callback`

The app returns to:

`woodsclub://auth`

No Google or email login is used.

### Notifications

Notifications are stored and displayed inside the WoodsClub app notification center. WoodsClub does not use Firebase, an external push provider, or phone push notifications.
