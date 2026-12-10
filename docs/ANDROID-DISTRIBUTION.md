# HyperAgent Mobile App Distribution

Android and iOS mobile release instructions are collected here. Android uses a tagged release workflow and public APK distribution. iOS uses an `ios-vX.Y.Z` release tag, publishes the signed IPA to GitHub Releases, and uploads the build to TestFlight. iOS releases do not upload to OSS.

The release records below document historical HydroAgent builds. The current HyperAgent mobile package IDs and download paths use the new identity listed above.

- Release tags: `android-vX.Y.Z`
- Signed APK: GitHub Release asset `HyperAgent-Android-X.Y.Z.apk`
- OSS release archive: `hyperagent/app/android/releases/android-vX.Y.Z/`
- Stable download: `https://hdupdate.myseek.fun/hyperagent/app/android/download.html`
- Direct APK: `https://hdupdate.myseek.fun/hyperagent/app/android/HyperAgentApp.apk`
- Legacy direct APK alias: `https://hdupdate.myseek.fun/hyperagent/app/android/latest.apk`
- Manifest: `https://hdupdate.myseek.fun/hyperagent/app/android/latest.json`

Android/iOS release workflows require the repository variable `HYPERAGENT_API_URL` to point to the HyperAgent HTTPS service. For the default-port HTTPS API, Android Release uses `https://mobile.<API host>` as its local WebView origin; configure the exact origin shown in the generated `capacitor.config.json` in the service's `HYPERAGENT_WEB_CSRF_ORIGINS`. iOS uses `capacitor://localhost`, which the backend permits for native Capacitor clients.

For the production service `https://ha.myseek.fun`, the Android Release WebView origin is `https://mobile.ha.myseek.fun`. Add that exact origin to `/etc/hyperagent-web/web.env` on the server:

```env
HYPERAGENT_WEB_CSRF_ORIGINS=https://mobile.ha.myseek.fun
```

If the variable already contains origins, append this origin with a comma and keep the existing entries. Then restart `hyperagent-web.service`. The application reads this setting for both CSRF origin validation and CORS, so the Nginx proxy does not need a separate `Access-Control-Allow-Origin` override. `HYPERAGENT_ALLOWED_HOSTS` validates the API request's Host, which remains `ha.myseek.fun`, so the Android WebView origin does not need to be added there. When reinstalling or upgrading the Linux Web package, the installer also accepts `HYPERAGENT_WEB_CSRF_ORIGINS` and writes it to `web.env`. Pass the complete desired comma-separated value because the installer replaces the configured value.

Verify the production CORS preflight from any machine that can reach the service:

```bash
curl -i -X OPTIONS 'https://ha.myseek.fun/api/web/v1/auth/login' \
  -H 'Origin: https://mobile.ha.myseek.fun' \
  -H 'Access-Control-Request-Method: POST' \
  -H 'Access-Control-Request-Headers: content-type,x-hyperagent-csrf'
```

The response should be `200` and include `Access-Control-Allow-Origin: https://mobile.ha.myseek.fun`.

## Signing Setup

Create a dedicated upload keystore once and keep a protected offline backup. Never commit it or use a debug keystore. Configure these repository Actions secrets:

- `HYPERAGENT_ANDROID_RELEASE_KEYSTORE_BASE64`: base64-encoded HyperAgent JKS keystore
- `HYPERAGENT_ANDROID_KEYSTORE_PASSWORD`: HyperAgent keystore password
- `HYPERAGENT_ANDROID_KEY_ALIAS`: HyperAgent signing key alias
- `HYPERAGENT_ANDROID_KEY_PASSWORD`: HyperAgent signing key password

The workflow fails before building if any signing secret is missing. Keep the same keystore for every release: Android only permits in-place upgrades when package ID and signing identity match. Losing the keystore means users must uninstall the existing app before installing a differently signed package, which clears local app data.

The USB-installed package created during setup is debug-signed. It cannot be upgraded in place with the formal release key. Before installing the first release, uninstall that debug build once; this clears local preferences and login state, while server-side projects and messages remain intact. Later release-signed versions can upgrade in place.

## Release

HyperAgent Android `0.2.107` is the current release. The signed APK, GitHub Release, and OSS download manifest were verified. Android Release uses the HTTPS WebView origin described above. See the release record and SHA-256 in [`VERSIONING.md`](VERSIONING.md).

Android `0.2.94` was built and published successfully, but its Android WebView used the nonstandard `capacitor://localhost` scheme. Capacitor 8.6 warns that non-HTTP(S) schemes can break URL routing on Android WebView 117 and later. Use `0.2.95` or later for Android testing.

Android `0.2.87` is published from commit `155b10f03af7bb09c65e714293dae4e9a6593423`; CI run [46021628178](https://github.com/ynzys/HydroAgent/actions/runs/46021628178) succeeded, including APK signature verification, GitHub Release publication, and OSS upload. APK SHA-256: `611f8733b14395c4b9edbbdff51392bc051fe98bcb75e9f96574ad2413ebf7c5`.

Push an annotated tag from a commit containing the workflow and build script. Never move or reuse an existing release tag; publish fixes under a new patch version:

```powershell
git tag -a android-vX.Y.Z RELEASE_COMMIT -m "HyperAgent Android X.Y.Z"
git push origin android-vX.Y.Z
```

The workflow builds a release APK, verifies its signature, publishes a GitHub Release, and uploads the versioned APK plus `latest.apk`, `latest.json`, and `download.html` to OSS. Android `versionCode` is derived from the numeric version as `MAJOR * 1000000 + MINOR * 10000 + PATCH`.

Android `0.2.85` is published from commit `4275f5e1d8f09790e63e0a4efe254753ce48b297`; CI run [45745054780](https://github.com/ynzys/HydroAgent/actions/runs/45745054780) built and verified the signed APK and uploaded the GitHub Release and OSS download assets. APK SHA-256: `59d89b6fbf2b82dc8702b8eef18e29c072237c22a3d36e5d99cbc47dcb0a8159`.

## In-App Update

The Android app shows its installed version and a manual update check in Account settings. It reads the Android `latest.json` manifest, compares the numeric `versionCode`, and offers the newer release when one is available. The app downloads the APK over HTTPS, verifies its declared size and SHA-256, then opens Android's package installer. Android may first ask the user to allow HyperAgent to install unknown apps, and the user must confirm installation in the system installer.

In-app installation is disabled in debug builds. Debug and release APKs use different signing keys, so offering an official release from a USB/debug build would fail Android's signature check. Install the first official release manually after uninstalling the debug build; subsequent release-signed updates can be installed in place.

## First Install From the Browser

Open the stable download page on the phone and tap the download button. Open the completed APK from the browser download notification, or find it under Downloads in the file manager. If Android blocks installation, open Settings from its prompt, allow installs from that browser/file manager, return to the installer and tap Install. Android always requires this system confirmation; a web page cannot silently install an APK.

The app previously installed by USB debugging uses a different debug signature. Uninstall that build once before the first formal APK install; this clears local login state and preferences, while server-side projects and messages remain. Later APKs signed with the release keystore can upgrade in place and preserve app-local data.

## iOS TestFlight

For a formal iOS release, push an annotated tag in `ios-vX.Y.Z` format from the release commit. The workflow builds a signed IPA, uploads it to App Store Connect TestFlight, and attaches the IPA to a GitHub Release. It does not upload to OSS or submit the app for public App Store release. TestFlight processing and tester availability are managed in App Store Connect.

```powershell
git tag -a ios-vX.Y.Z RELEASE_COMMIT -m "HyperAgent iOS X.Y.Z"
git push origin ios-vX.Y.Z
```

For a non-tagged build, dispatch `HyperAgent iOS release` from GitHub Actions and enter a marketing version in `X.Y.Z` format. The IPA is uploaded to TestFlight and retained as a workflow artifact for 7 days. A manually dispatched run does not create a GitHub Release.

Configure these repository Actions secrets before dispatching the workflow:

- `IOS_APPLE_TEAM_ID`: Apple Developer team ID
- `IOS_CERTIFICATE_P12_BASE64`: base64-encoded Apple Distribution certificate in PKCS#12 format
- `IOS_CERTIFICATE_PASSWORD`: password for the PKCS#12 certificate
- `IOS_PROVISIONING_PROFILE_BASE64`: base64-encoded App Store provisioning profile for `com.hyperagent.mobile`
- `APPLE_API_KEY_ID`: App Store Connect API key ID
- `APPLE_API_ISSUER`: App Store Connect issuer ID
- `APPLE_API_KEY_P8`: base64-encoded App Store Connect API private key

The iOS build uses `HYPERAGENT_API_URL` and the version entered at dispatch time. The iOS bundle identifier is `com.hyperagent.mobile`. `CURRENT_PROJECT_VERSION` is set to the GitHub Actions run ID, so each workflow run gets a distinct build number. Keep the distribution certificate, provisioning profile, API key, and HyperAgent service URL available for subsequent uploads.
