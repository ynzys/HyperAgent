# Android Mobile PoC

当前状态（2026-11-28）：本目录已用于“HyperAgent”Android MVP 的构建与真机内测。Android 选用 Capacitor；iOS TestFlight 工作流正在接入。当前默认开发路线为局域网直连；Cloudflare 与 USB reverse 是可选测试路线，不能与已构建 APK 的地址混用。

- [中文使用手册](../../docs/HydroAgent-移动App使用手册.md)：登录、项目/会话、设置、附件、文件、手势及故障处理。
- [当前设计与验收记录](../../docs/HydroAgent-移动App实施方案与PoC计划.md)：第 11.1 节为设计基线，第 12 节为历史验证记录。

## 局域网开发速查

1. 确认电脑的实际 `192.168.*` 地址；以下 `192.168.1.3` 仅是开发示例。
2. 按下文 LAN 命令启动后端、配置防火墙，再用 `-LanApiUrl` 构建。
3. 手机连接能访问电脑的 Wi-Fi。USB 安装时运行 `adb devices`，确保设备为 `device`，并在手机确认调试/安装授权；多设备时使用 `adb -s <serial> install -r <apk>`。
4. 覆盖安装后打开“HyperAgent”，以 Web 同一账号登录；核对“设置 → 账号”的服务地址，发送测试消息并确认真实回复。
5. LAN 模式可拔掉 USB 继续使用。服务地址随 APK 构建，页面没有地址编辑功能；电脑 IP 改变后需重新构建并覆盖安装。

开发验证包括聊天、项目/会话管理、预览、手势和目录同步；主分支前端全量 753 项、后端 151 项测试、前端和 APK 构建已通过。物理键盘/系统手势、客户设备与网络仍按验收清单验证。这里只记录已完成的开发验证，不代表客户生产环境验收。

## 安装、更新与回退边界

包名为 `com.hyperagent.mobile`，APK 路径见下文。使用同一签名的兼容版本覆盖安装，保留本地状态；不要遇到安装失败就卸载。卸载会清除 App 本地数据，服务端项目和消息仍保留。debug 包可能因不同开发机签名冲突而无法覆盖，需由维护人员确认签名与数据保留方案。

当前没有 App 自动更新或正式回退机制。内测发布应保留原 APK、签名来源、构建提交号、API 地址、包版本及 SHA256；可用 `Get-FileHash <apk> -Algorithm SHA256` 记录包校验值。回退前先验证 Android 版本限制、签名和后端兼容性，不默认使用强制降级或卸载。客户交付还需明确正式签名保管、单调递增版本号、分发渠道和回退演练。

This directory contains the versioned Capacitor scaffold and Android build entry points. Generated Android project files, dependencies, test certificates, runtime data, and APKs remain under the ignored `.build/mobile-master` directory.

## Requirements

- Windows PowerShell 5.1 or PowerShell 7
- Node.js 22 or newer and npm
- Android Studio Android SDK with platform 36 and Build Tools installed
- Android Studio JBR or another compatible JDK
- Frontend dependencies installed from the repository lockfile (including the Vite legacy plugin)
- An Android emulator; the default API endpoint uses the emulator host alias `10.0.2.2`

## Build

Install the repository frontend dependencies if needed, then prepare the Capacitor Android project:

```powershell
npm ci --prefix frontend
powershell -ExecutionPolicy Bypass -File scripts\mobile-poc\prepare-android.ps1
powershell -ExecutionPolicy Bypass -File scripts\mobile-poc\build-android.ps1 -Clean
```

The default debug APK endpoint is the local Web development service at `http://10.0.2.2:8868`. Debug HTTP is restricted to the emulator, explicit USB reverse mode, or the exact LAN host selected below. The main manifest and release network policy remain HTTPS-only. The Web development launcher allows exact mobile origins for CORS and CSRF while keeping the normal browser origin unchanged. Launcher resources in `android/res` use the branch T icon from `frontend/src/assets/transformer-design-icon.svg`, including adaptive and legacy Android launchers.

For a phone on the same LAN, start the backend on the LAN interface and build with its actual address:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start-web.ps1 -ListenOnLan -LanAddress 192.168.1.3
powershell -ExecutionPolicy Bypass -File scripts\mobile-poc\build-android.ps1 -LanApiUrl http://192.168.1.3:8868
adb install -r .build\mobile-master\android\app\build\outputs\apk\debug\app-debug.apk
```

Stop the existing Web development service before starting it with a different listener. `-ListenOnLan` selects a `192.168.*` address on an interface with a default gateway; specify `-LanAddress` if multiple interfaces qualify. The API binds to `0.0.0.0:8868` with exact host and origin allowlists. Vite stays on loopback. The phone must share a reachable network with the PC. If Windows Firewall blocks the port, run this in an administrator PowerShell (adjust the subnet to match the actual LAN):

```powershell
New-NetFirewallRule -DisplayName 'Transformer Mobile API LAN' -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8868 -LocalAddress 192.168.1.3 -RemoteAddress 192.168.1.0/24 -Profile Any
```

The rule includes Public profiles because Wi-Fi may be classified as Public. It restricts access to the specified local interface and LAN subnet. LAN mode needs USB only for installing the APK; API traffic uses Wi-Fi and does not need ADB reverse. Changing the PC's LAN address requires rebuilding the APK and updating the listener/firewall settings.

The experimental `start-web.ps1` launcher supports localhost and LAN access only. For public HTTPS access, deploy the Web service on a server and point the APK at that public API URL:

```powershell
$env:HYPERAGENT_POC_API_URL = "https://app.example.com"
powershell -ExecutionPolicy Bypass -File scripts\mobile-poc\build-android.ps1 -Clean
```

For HTTPS URLs on port 443, the APK keeps Capacitor's local asset origin at `https://mobile.<api-host>` while API requests use the configured API host. This avoids Capacitor treating API paths as local assets and preserves same-site session cookies.

For a USB-connected phone, enable USB debugging and USB installation, connect and authorize the device, then forward the local Web API over ADB:

```powershell
adb reverse tcp:8868 tcp:8868
powershell -ExecutionPolicy Bypass -File scripts\mobile-poc\build-android.ps1 -UsbReverse
adb install -r .build\mobile-master\android\app\build\outputs\apk\debug\app-debug.apk
```

USB reverse mode uses `http://127.0.0.1:8868` on the phone and forwards it only over the authorized USB debugging connection. It does not expose the backend on the Wi-Fi interface or require a firewall rule. Remove the mapping with `adb reverse --remove tcp:8868` when the device test ends.

To point the debug APK to another environment, use an HTTPS URL:

```powershell
$env:HYPERAGENT_POC_API_URL = "https://hyperagent.example.test"
powershell -ExecutionPolicy Bypass -File scripts\mobile-poc\build-android.ps1 -Clean
```

The output is `.build/mobile-master/android/app/build/outputs/apk/debug/app-debug.apk`. `-Clean` clears Gradle build outputs before compiling. The generated debug APK trusts user-installed CA certificates to support isolated emulator tests; release builds trust system CAs only. Never install test CA keys or use the debug signing key for customer distribution.

The mobile build emits a legacy-only bundle targeting Chromium 53. This allows older Android System WebView releases to load the React UI without probing an incompatible modern bundle; it does not establish that every browser API used by the application is available on Android 7 devices. Verify login and Run behavior on the target WebView version.

For a separate generated workspace, pass `-PocRoot` to both scripts. Keep it under `.build` so local credentials, generated projects, and test certificates remain ignored.

## Scope

The scaffold supports Android emulator, USB reverse, and explicit LAN-address debug builds for local/manual testing. Formal HTTPS release builds use `-Release -Version X.Y.Z -ApiUrl https://<hyperagent-service-domain>`, a dedicated signing keystore, and the independent `android-app-release.yml` workflow. Set the workflow repository variable `HYPERAGENT_API_URL` to the HyperAgent service origin. The release APK is copied to `.build/android-release/HyperAgent-Android-X.Y.Z.apk`; OSS publishing and installation steps are documented in [`docs/ANDROID-DISTRIBUTION.md`](../../docs/ANDROID-DISTRIBUTION.md). Real backend chat and cross-client management have been exercised on a Xiaomi device. See the design document sections 11.1 and 12.32 for the current baseline and review validation; customer acceptance and physical IME/back/network-transition checks remain separate.

Android back handling is versioned in android/MainActivity.java and copied by prepare-android.ps1. It delegates to the mobile page hierarchy before moving the task to the background at the root. Verify the physical back button/edge gesture and keyboard dismissal on the target device.

Main-branch migration verification uses a fresh `-PocRoot .build/mobile-master`. If an older generated workspace uses another application ID, choose a fresh directory; Capacitor does not rewrite an existing native project package when only its JSON config changes.

Android 按住录音通过 VoiceRecorder 原生插件实现，不依赖 HTTP LAN 页面不可用的 getUserMedia。首次使用需允许麦克风权限；切到后台会丢弃录音并释放麦克风。桌面与 Web 继续使用浏览器录音 API。主线生成目录默认是 .build/mobile-master，prepare 会拒绝 applicationId 不为 com.hyperagent.mobile 的旧工程。

## iOS TestFlight

iOS 最低支持版本为 16.4。发布构建在上传前检查实际 IPA 的最低系统版本、原生文件传输和 Filesystem 隐私清单。

iOS 使用同一 Capacitor 前端和 Bundle ID `com.hyperagent.mobile`。Xcode 构建在 GitHub Actions 的 macOS runner 上运行，本地 Windows 环境负责代码与工作流维护。工作流为手动触发 `.github/workflows/ios-testflight.yml`，输入三段式版本号后会签名、生成 IPA、上传到 App Store Connect TestFlight，并保留 7 天构建产物。

仓库 Secrets 需要配置 `IOS_APPLE_TEAM_ID`、`IOS_CERTIFICATE_P12_BASE64`、`IOS_CERTIFICATE_PASSWORD`、`IOS_PROVISIONING_PROFILE_BASE64`，以及现有桌面发布工作流使用的 `APPLE_API_KEY_ID`、`APPLE_API_ISSUER`、`APPLE_API_KEY_P8`。iOS 证书必须是 Apple Distribution，profile 必须是 App Store 类型且 Bundle ID 为 `com.hyperagent.mobile`。`.p12` 和 `.mobileprovision` 内容分别作 Base64 后保存，API `.p8` 沿用现有工作流约定的 Base64 Secret。不要把证书、profile 或 API 私钥提交到仓库。

iOS 的 Capacitor 本地来源固定为 `capacitor://localhost`。Web 后端仅在 Web 模式下允许这个精确来源，并对它签发 `SameSite=None; Secure` 会话与 CSRF Cookie。iOS 构建会将 `localhost` 和 API 主机加入 `WKAppBoundDomains`，并启用 `limitsNavigationsToAppBoundDomains`，以支持 WKWebView 向远端 API 保留会话 Cookie。TestFlight 真机验收仍需确认登录、项目加载、项目创建、外部链接、会话恢复、语音录制和附件上传。

Android Release 使用 HTTPS 本地来源 `https://mobile.<API host>`，并须在后端 `HYPERAGENT_WEB_CSRF_ORIGINS` 中允许该精确来源。Android debug 构建仍根据 API 地址选择 HTTP 或 HTTPS 来源以支持模拟器、USB reverse 和 LAN 开发模式。Android WebView 使用非 HTTP(S) 自定义 scheme 可能无法在较新的 WebView 版本中正确路由。

Android Release 的登录状态检查通过 `GET /api/web/v1/auth/me` 验证会话。`/health` 返回正常只证明设备能访问服务，不证明 WebView 来源通过 CORS/CSRF 校验或登录 Cookie 可用。若 App 显示“暂时无法验证登录状态”，确认 Release 包使用的 `https://mobile.<API host>` 已加入服务器 `HYPERAGENT_WEB_CSRF_ORIGINS`，并重启 `hyperagent-web.service`；可用同一 Origin 对 `/api/web/v1/auth/login` 发 OPTIONS 预检，检查返回 200 和匹配的 `Access-Control-Allow-Origin`。调试请求期间不要记录或分享会话 Cookie、CSRF token 或登录凭据。
