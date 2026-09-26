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


## Android build

The repository includes a GitHub Actions workflow at `.github/workflows/build-mobile-apk.yml`.
It generates the Android host project, installs Flutter dependencies, builds a release APK, and uploads the APK as a workflow artifact.

The app login remains **Discord OAuth**. Firebase is used only for Android push notifications.

### Firebase Android setup

1. Create/select the WoodsClub Firebase project.
2. Add an Android app with package name `com.woodsclub.woodsclub`.
3. Download `google-services.json`.
4. Base64-encode the file and save the result as the GitHub Actions repository secret:
   `FIREBASE_ANDROID_CONFIG_B64`.
5. Keep `google-services.json` out of GitHub.
6. Keep the Firebase service-account JSON in Render as:
   `FIREBASE_SERVICE_ACCOUNT_JSON`.

The workflow can build without the Firebase secret, but FCM push registration/delivery requires the Firebase Android configuration.

### Discord OAuth

The Discord Developer Portal redirect URI remains:

`https://woodsclub.onrender.com/api/v1/mobile/auth/callback`

The app returns to:

`woodsclub://auth`

No Google or email login is used.
