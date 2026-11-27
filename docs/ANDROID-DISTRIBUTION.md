# HydroAgent Android Distribution

Android releases use a separate workflow and OSS namespace from desktop and Web releases.

- Release tags: `android-vX.Y.Z`
- Signed APK: GitHub Release asset `HydroAgent-Android-X.Y.Z.apk`
- OSS release archive: `hydroagent/app/android/releases/android-vX.Y.Z/`
- Stable download: `https://hdupdate.myseek.fun/hydroagent/app/android/download.html`
- Direct APK: `https://hdupdate.myseek.fun/hydroagent/app/android/HydroAgentApp.apk`
- Legacy direct APK alias: `https://hdupdate.myseek.fun/hydroagent/app/android/latest.apk`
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

Android `0.2.87` is published from commit `155b10f03af7bb09c65e714293dae4e9a6593423`; CI run [46021628178](https://github.com/ynzys/HydroAgent/actions/runs/46021628178) succeeded, including APK signature verification, GitHub Release publication, and OSS upload. APK SHA-256: `611f8733b14395c4b9edbbdff51392bc051fe98bcb75e9f96574ad2413ebf7c5`.

Push an annotated tag from a commit containing the workflow and build script. Never move or reuse an existing release tag; publish fixes under a new patch version:

```powershell
git tag -a android-vX.Y.Z RELEASE_COMMIT -m "HydroAgent Android X.Y.Z"
git push origin android-vX.Y.Z
```

The workflow builds a release APK, verifies its signature, publishes a GitHub Release, and uploads the versioned APK plus `latest.apk`, `latest.json`, and `download.html` to OSS. Android `versionCode` is derived from the numeric version as `MAJOR * 1000000 + MINOR * 10000 + PATCH`.

Android `0.2.85` is published from commit `4275f5e1d8f09790e63e0a4efe254753ce48b297`; CI run [45745054780](https://github.com/ynzys/HydroAgent/actions/runs/45745054780) built and verified the signed APK and uploaded the GitHub Release and OSS download assets. APK SHA-256: `59d89b6fbf2b82dc8702b8eef18e29c072237c22a3d36e5d99cbc47dcb0a8159`.

## In-App Update

The Android app shows its installed version and a manual update check in Account settings. It reads the Android `latest.json` manifest, compares the numeric `versionCode`, and offers the newer release when one is available. The app downloads the APK over HTTPS, verifies its declared size and SHA-256, then opens Android's package installer. Android may first ask the user to allow HydroAgent to install unknown apps, and the user must confirm installation in the system installer.

In-app installation is disabled in debug builds. Debug and release APKs use different signing keys, so offering an official release from a USB/debug build would fail Android's signature check. Install the first official release manually after uninstalling the debug build; subsequent release-signed updates can be installed in place.

## First Install From the Browser

Open the stable download page on the phone and tap the download button. Open the completed APK from the browser download notification, or find it under Downloads in the file manager. If Android blocks installation, open Settings from its prompt, allow installs from that browser/file manager, return to the installer and tap Install. Android always requires this system confirmation; a web page cannot silently install an APK.

The app previously installed by USB debugging uses a different debug signature. Uninstall that build once before the first formal APK install; this clears local login state and preferences, while server-side projects and messages remain. Later APKs signed with the release keystore can upgrade in place and preserve app-local data.
