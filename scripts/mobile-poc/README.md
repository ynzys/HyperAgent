# Android Mobile PoC

当前状态（2026-11-08）：本目录已用于“HydroAgent”Android MVP 的构建与真机内测，不再仅是空壳 PoC。Android 选用 Capacitor，iOS 尚未交付。当前默认开发路线为局域网直连；Cloudflare 与 USB reverse 是可选测试路线，不能与已构建 APK 的地址混用。

- [中文使用手册](../../docs/HydroAgent-移动App使用手册.md)：登录、项目/会话、设置、附件、文件、手势及故障处理。
- [当前设计与验收记录](../../docs/HydroAgent-移动App实施方案与PoC计划.md)：第 11.1 节为设计基线，第 12 节为历史验证记录。

## 局域网开发速查

1. 确认电脑的实际 `192.168.*` 地址；以下 `192.168.1.3` 仅是开发示例。
2. 按下文 LAN 命令启动后端、配置防火墙，再用 `-LanApiUrl` 构建。
3. 手机连接能访问电脑的 Wi-Fi。USB 安装时运行 `adb devices`，确保设备为 `device`，并在手机确认调试/安装授权；多设备时使用 `adb -s <serial> install -r <apk>`。
4. 覆盖安装后打开“HydroAgent”，以 Web 同一账号登录；核对“设置 → 账号”的服务地址，发送测试消息并确认真实回复。
5. LAN 模式可拔掉 USB 继续使用。服务地址随 APK 构建，页面没有地址编辑功能；电脑 IP 改变后需重新构建并覆盖安装。

开发验证包括聊天、项目/会话管理、预览、手势和目录同步；主分支前端全量 753 项、后端 151 项测试、前端和 APK 构建已通过。物理键盘/系统手势、客户设备与网络仍按验收清单验证。这里只记录已完成的开发验证，不代表客户生产环境验收。

## 安装、更新与回退边界

包名为 `com.hydroagent.mobile`，APK 路径见下文。使用同一签名的兼容版本覆盖安装，保留本地状态；不要遇到安装失败就卸载。卸载会清除 App 本地数据，服务端项目和消息仍保留。debug 包可能因不同开发机签名冲突而无法覆盖，需由维护人员确认签名与数据保留方案。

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

The default debug APK endpoint is the local Web development service at `http://10.0.2.2:8768`. Debug HTTP is restricted to the emulator, explicit USB reverse mode, or the exact LAN host selected below. The main manifest and release network policy remain HTTPS-only. The Web development launcher allows exact mobile origins for CORS and CSRF while keeping the normal browser origin unchanged. Launcher resources in `android/res` use the branch T icon from `frontend/src/assets/transformer-design-icon.svg`, including adaptive and legacy Android launchers.

For a phone on the same LAN, start the backend on the LAN interface and build with its actual address:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start-web.ps1 -ListenOnLan -LanAddress 192.168.1.3
powershell -ExecutionPolicy Bypass -File scripts\mobile-poc\build-android.ps1 -LanApiUrl http://192.168.1.3:8768
adb install -r .build\mobile-master\android\app\build\outputs\apk\debug\app-debug.apk
```

Stop the existing Web development service before starting it with a different listener. `-ListenOnLan` selects a `192.168.*` address on an interface with a default gateway; specify `-LanAddress` if multiple interfaces qualify. The API binds to `0.0.0.0:8768` with exact host and origin allowlists. Vite stays on loopback. The phone must share a reachable network with the PC. If Windows Firewall blocks the port, run this in an administrator PowerShell (adjust the subnet to match the actual LAN):

```powershell
New-NetFirewallRule -DisplayName 'Transformer Mobile API LAN' -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8768 -LocalAddress 192.168.1.3 -RemoteAddress 192.168.1.0/24 -Profile Any
```

The rule includes Public profiles because Wi-Fi may be classified as Public. It restricts access to the specified local interface and LAN subnet. LAN mode needs USB only for installing the APK; API traffic uses Wi-Fi and does not need ADB reverse. Changing the PC's LAN address requires rebuilding the APK and updating the listener/firewall settings.

For a stable public HTTPS hostname using the existing named Cloudflare Tunnel, route `app.example.com` to the loopback Web API. Keep the existing tunnel ingress rules and append this rule before the final `http_status:404` entry in `%USERPROFILE%\.cloudflared\config.yml`:

```yaml
  - hostname: app.example.com
    service: http://127.0.0.1:8768
```

Create its proxied DNS route (this fails rather than overwriting an existing record):

```powershell
cloudflared tunnel route dns hydroagent-tunnel app.example.com
```

Start the backend with its exact public Host/Origin allowlist and HTTPS-only cookies, then run the tunnel:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start-web.ps1 -TunnelHostname app.example.com
cloudflared tunnel run hydroagent-tunnel
```

Build an APK pointed at the stable URL:

```powershell
$env:HYDROAGENT_POC_API_URL = "https://app.example.com"
powershell -ExecutionPolicy Bypass -File scripts\mobile-poc\build-android.ps1 -Clean
```

For HTTPS URLs on port 443, the APK keeps Capacitor's local asset origin at `https://mobile.<api-host>` while API requests use the configured API host. This avoids Capacitor treating API paths as local assets and preserves same-site session cookies. `start-web.ps1 -TunnelHostname` adds that exact local origin to the development CORS/CSRF allowlist; no DNS record is needed for the local asset origin.

The Cloudflare hostname is publicly reachable; the tunnel avoids inbound router ports but does not make the app private. Use test data and strong account authentication, and do not put Cloudflare Access service tokens in the APK. The tunnel only forwards the API port; Vite remains loopback-only.

For a USB-connected phone, enable USB debugging and USB installation, connect and authorize the device, then forward the local Web API over ADB:

```powershell
adb reverse tcp:8768 tcp:8768
powershell -ExecutionPolicy Bypass -File scripts\mobile-poc\build-android.ps1 -UsbReverse
adb install -r .build\mobile-master\android\app\build\outputs\apk\debug\app-debug.apk
```

USB reverse mode uses `http://127.0.0.1:8768` on the phone and forwards it only over the authorized USB debugging connection. It does not expose the backend on the Wi-Fi interface or require a firewall rule. Remove the mapping with `adb reverse --remove tcp:8768` when the device test ends.

To point the debug APK to another environment, use an HTTPS URL:

```powershell
$env:HYDROAGENT_POC_API_URL = "https://hydroagent.example.test"
powershell -ExecutionPolicy Bypass -File scripts\mobile-poc\build-android.ps1 -Clean
```

The output is `.build/mobile-master/android/app/build/outputs/apk/debug/app-debug.apk`. `-Clean` clears Gradle build outputs before compiling. The generated debug APK trusts user-installed CA certificates to support isolated emulator tests; release builds trust system CAs only. Never install test CA keys or use the debug signing key for customer distribution.

The mobile build emits a legacy-only bundle targeting Chromium 53. This allows older Android System WebView releases to load the React UI without probing an incompatible modern bundle; it does not establish that every browser API used by the application is available on Android 7 devices. Verify login and Run behavior on the target WebView version.

For a separate generated workspace, pass `-PocRoot` to both scripts. Keep it under `.build` so local credentials, generated projects, and test certificates remain ignored.

## Scope

The scaffold supports Android emulator, USB reverse, and explicit LAN-address debug builds for local/manual testing. Formal HTTPS release builds use `-Release -Version X.Y.Z -ApiUrl https://ha.myseek.fun`, a dedicated signing keystore, and the independent `android-app-release.yml` workflow. The release APK is copied to `.build/android-release/HydroAgent-Android-X.Y.Z.apk`; OSS publishing and installation steps are documented in [`docs/ANDROID-DISTRIBUTION.md`](../../docs/ANDROID-DISTRIBUTION.md). Real backend chat and cross-client management have been exercised on a Xiaomi device. See the design document sections 11.1 and 12.32 for the current baseline and review validation; customer acceptance and physical IME/back/network-transition checks remain separate.

Android back handling is versioned in android/MainActivity.java and copied by prepare-android.ps1. It delegates to the mobile page hierarchy before moving the task to the background at the root. Verify the physical back button/edge gesture and keyboard dismissal on the target device.

Main-branch migration verification uses a fresh `-PocRoot .build/mobile-master`. If an older generated workspace uses another application ID, choose a fresh directory; Capacitor does not rewrite an existing native project package when only its JSON config changes.

Android 按住录音通过 VoiceRecorder 原生插件实现，不依赖 HTTP LAN 页面不可用的 getUserMedia。首次使用需允许麦克风权限；切到后台会丢弃录音并释放麦克风。桌面与 Web 继续使用浏览器录音 API。主线生成目录默认是 .build/mobile-master，prepare 会拒绝 applicationId 不为 com.hydroagent.mobile 的旧工程。
