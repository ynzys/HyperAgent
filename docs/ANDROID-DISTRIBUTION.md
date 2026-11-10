# HydroAgent Android Distribution

Android releases use a separate workflow and OSS namespace from desktop and Web releases.

- Release tags: `android-vX.Y.Z`
- Signed APK: GitHub Release asset `HydroAgent-Android-X.Y.Z.apk`
- OSS release archive: `hydroagent/app/android/releases/android-vX.Y.Z/`
- Stable download: `https://hdupdate.myseek.fun/hydroagent/app/android/download.html`
- Direct APK: `https://hdupdate.myseek.fun/hydroagent/app/android/latest.apk`
- Manifest: `https://hdupdate.myseek.fun/hydroagent/app/android/latest.json`

The Android APK connects to `https://ha.myseek.fun`. The Android WebView asset origin is `https://mobile.ha.myseek.fun`; the Web server must keep that origin in `HYDROAGENT_WEB_CSRF_ORIGINS`.

## Signing Setup

Create a dedicated upload keystore once and keep a protected offline backup. Never commit it or use a debug keystore. Configure these repository Actions secrets:

- `ANDROID_RELEASE_KEYSTORE_BASE64`: base64-encoded JKS or PKCS12 keystore
- `ANDROID_KEYSTORE_PASSWORD`: keystore password
- `ANDROID_KEY_ALIAS`: signing key alias
- `ANDROID_KEY_PASSWORD`: signing key password

The workflow fails before building if any signing secret is missing. Keep the same keystore for every release: Android only permits in-place upgrades when package ID and signing identity match. Losing the keystore means users must uninstall the existing app before installing a differently signed package, which clears local app data.

The USB-installed package created during setup is debug-signed. It cannot be upgraded in place with the formal release key. Before installing the first release, uninstall that debug build once; this clears local preferences and login state, while server-side projects and messages remain intact. Later release-signed versions can upgrade in place.

## Release

Push an annotated tag from a commit containing the workflow and build script. Never move or reuse an existing release tag; publish fixes under a new patch version:

```powershell
git tag -a android-vX.Y.Z RELEASE_COMMIT -m "HydroAgent Android X.Y.Z"
git push origin android-vX.Y.Z
```

The workflow builds a release APK, verifies its signature, publishes a GitHub Release, and uploads the versioned APK plus `latest.apk`, `latest.json`, and `download.html` to OSS. Android `versionCode` is derived from the numeric version as `MAJOR * 1000000 + MINOR * 10000 + PATCH`.

## First Install From the Browser

Open the stable download page on the phone, download the APK, open it from the browser download notification, and allow that browser as an install source if Android asks. Later releases signed by the same keystore can be installed over the existing app and preserve app-local data.
