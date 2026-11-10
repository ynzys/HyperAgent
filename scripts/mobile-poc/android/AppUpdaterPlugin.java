package com.hydroagent.mobile;

import android.content.Intent;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageInfo;
import android.net.Uri;
import android.os.Build;
import android.provider.Settings;
import androidx.activity.result.ActivityResult;
import androidx.core.content.FileProvider;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.ActivityCallback;
import com.getcapacitor.annotation.CapacitorPlugin;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URI;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.json.JSONObject;

@CapacitorPlugin(name = "AppUpdater")
public class AppUpdaterPlugin extends Plugin {
    private static final String BASE_URL = "https://hdupdate.myseek.fun/hydroagent/app/android/";
    private static final String PACKAGE_ID = "com.hydroagent.mobile";
    private static final long MAX_APK_BYTES = 512L * 1024L * 1024L;
    private final ExecutorService executor = Executors.newSingleThreadExecutor();
    private volatile File pendingApk;

    @PluginMethod
    public void getAppInfo(PluginCall call) {
        try {
            call.resolve(appInfo());
        } catch (Exception error) {
            call.reject("Unable to read the installed app version", "app_info_failed", error);
        }
    }

    @PluginMethod
    public void checkForUpdate(PluginCall call) {
        call.setKeepAlive(true);
        executor.execute(() -> {
            try {
                JSONObject manifest = new JSONObject(new String(readUrl(BASE_URL + "latest.json", 1024 * 1024), StandardCharsets.UTF_8));
                if (!"android".equals(manifest.optString("channel"))) throw new IllegalStateException("Not an Android release manifest");
                JSONObject artifact = manifest.getJSONObject("artifact");
                if (!PACKAGE_ID.equals(artifact.optString("package"))) throw new IllegalStateException("The release package does not match this app");

                String latestVersion = artifact.getString("version");
                long latestVersionCode = artifact.getLong("versionCode");
                String downloadUrl = artifact.getString("downloadUrl");
                String sha256 = artifact.getString("sha256").toLowerCase(Locale.ROOT);
                long size = artifact.getLong("size");
                resolveDownloadUrl(downloadUrl);
                if (!sha256.matches("[0-9a-f]{64}") || size <= 0 || size > MAX_APK_BYTES) {
                    throw new IllegalStateException("The release metadata is invalid");
                }

                JSObject result = appInfo();
                long currentVersionCode = result.getLong("versionCode");
                result.put("available", !isDebugBuild() && latestVersionCode > currentVersionCode);
                result.put("latestVersion", latestVersion);
                result.put("latestVersionCode", latestVersionCode);
                result.put("downloadUrl", downloadUrl);
                result.put("sha256", sha256);
                result.put("size", size);
                call.setKeepAlive(false);
                call.resolve(result);
            } catch (Exception error) {
                call.setKeepAlive(false);
                call.reject("Unable to check Android updates. Check your network and try again.", "update_check_failed", error);
            }
        });
    }

    @PluginMethod
    public void downloadAndInstall(PluginCall call) {
        if (isDebugBuild()) {
            call.reject("In-app updates require an official release-signed build", "updates_disabled_for_debug");
            return;
        }
        String downloadUrl = call.getData().optString("downloadUrl", "");
        String expectedSha = call.getData().optString("sha256", "").toLowerCase(Locale.ROOT);
        long expectedSize = call.getData().optLong("size", -1L);
        if (!expectedSha.matches("[0-9a-f]{64}") || expectedSize <= 0 || expectedSize > MAX_APK_BYTES) {
            call.reject("The update metadata is invalid", "invalid_update_metadata");
            return;
        }
        final URL url;
        try {
            url = resolveDownloadUrl(downloadUrl);
        } catch (Exception error) {
            call.reject("The update download address is invalid", "invalid_update_url", error);
            return;
        }

        call.setKeepAlive(true);
        executor.execute(() -> {
            File apk = null;
            try {
                apk = downloadApk(url, expectedSha, expectedSize);
                pendingApk = apk;
                File verifiedApk = apk;
                getActivity().runOnUiThread(() -> requestInstallPermissionOrOpenInstaller(call, verifiedApk));
            } catch (Exception error) {
                if (apk != null) apk.delete();
                call.setKeepAlive(false);
                call.reject("The APK could not be downloaded or failed its integrity check.", "update_download_failed", error);
            }
        });
    }

    @ActivityCallback
    public void onInstallSourceSettingsResult(PluginCall call, ActivityResult result) {
        File apk = pendingApk;
        if (apk == null || !apk.isFile()) {
            reject(call, "The downloaded APK is no longer available", "update_file_missing");
            return;
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && !getContext().getPackageManager().canRequestPackageInstalls()) {
            reject(call, "Allow HydroAgent to install unknown apps, then try again", "install_permission_denied");
            return;
        }
        openInstaller(call, apk);
    }

    private JSObject appInfo() throws Exception {
        PackageInfo info = getContext().getPackageManager().getPackageInfo(getContext().getPackageName(), 0);
        long versionCode = Build.VERSION.SDK_INT >= Build.VERSION_CODES.P ? info.getLongVersionCode() : info.versionCode;
        JSObject result = new JSObject();
        result.put("version", info.versionName == null ? "0.0.0" : info.versionName);
        result.put("versionCode", versionCode);
        result.put("updatesEnabled", !isDebugBuild());
        return result;
    }

    private boolean isDebugBuild() {
        return (getContext().getApplicationInfo().flags & ApplicationInfo.FLAG_DEBUGGABLE) != 0;
    }

    private URL resolveDownloadUrl(String path) throws Exception {
        if (path == null || path.isBlank() || path.contains("\\")) throw new IllegalArgumentException("Invalid APK path");
        URI base = URI.create(BASE_URL);
        URI resolved = base.resolve(path);
        if (!"https".equalsIgnoreCase(resolved.getScheme())
                || !base.getHost().equalsIgnoreCase(resolved.getHost())
                || !resolved.getPath().startsWith(base.getPath())
                || resolved.getQuery() != null || resolved.getFragment() != null || resolved.getUserInfo() != null) {
            throw new IllegalArgumentException("APK URL must stay under the Android release path");
        }
        return resolved.toURL();
    }

    private byte[] readUrl(String address, int maxBytes) throws Exception {
        HttpURLConnection connection = (HttpURLConnection) new URL(address).openConnection();
        connection.setConnectTimeout(15000);
        connection.setReadTimeout(20000);
        connection.setInstanceFollowRedirects(true);
        try {
            int status = connection.getResponseCode();
            if (status < 200 || status >= 300 || !"https".equalsIgnoreCase(connection.getURL().getProtocol())) {
                throw new IllegalStateException("Update server returned HTTP " + status);
            }
            try (InputStream input = connection.getInputStream(); ByteArrayOutputStream output = new ByteArrayOutputStream()) {
                byte[] buffer = new byte[8192];
                int read;
                while ((read = input.read(buffer)) != -1) {
                    if (output.size() + read > maxBytes) throw new IllegalStateException("Update metadata is too large");
                    output.write(buffer, 0, read);
                }
                return output.toByteArray();
            }
        } finally {
            connection.disconnect();
        }
    }

    private File downloadApk(URL url, String expectedSha, long expectedSize) throws Exception {
        HttpURLConnection connection = (HttpURLConnection) url.openConnection();
        connection.setConnectTimeout(20000);
        connection.setReadTimeout(30000);
        connection.setInstanceFollowRedirects(true);
        File directory = new File(getContext().getCacheDir(), "updates");
        if (!directory.exists() && !directory.mkdirs()) throw new IllegalStateException("Cannot create update cache");
        File apk = new File(directory, "HydroAgentApp.apk");
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        try {
            int status = connection.getResponseCode();
            if (status < 200 || status >= 300 || !"https".equalsIgnoreCase(connection.getURL().getProtocol())) {
                throw new IllegalStateException("APK server returned HTTP " + status);
            }
            long downloaded = 0;
            try (InputStream input = connection.getInputStream(); FileOutputStream output = new FileOutputStream(apk)) {
                byte[] buffer = new byte[65536];
                int read;
                while ((read = input.read(buffer)) != -1) {
                    downloaded += read;
                    if (downloaded > expectedSize || downloaded > MAX_APK_BYTES) throw new IllegalStateException("APK size exceeds release metadata");
                    digest.update(buffer, 0, read);
                    output.write(buffer, 0, read);
                    JSObject progress = new JSObject();
                    progress.put("downloaded", downloaded);
                    progress.put("total", expectedSize);
                    notifyListeners("downloadProgress", progress);
                }
            }
            String actualSha = toHex(digest.digest());
            if (downloaded != expectedSize || !MessageDigest.isEqual(actualSha.getBytes(StandardCharsets.US_ASCII), expectedSha.getBytes(StandardCharsets.US_ASCII))) {
                throw new IllegalStateException("APK size or SHA-256 does not match release metadata");
            }
            return apk;
        } catch (Exception error) {
            apk.delete();
            throw error;
        } finally {
            connection.disconnect();
        }
    }

    private String toHex(byte[] bytes) {
        StringBuilder output = new StringBuilder(bytes.length * 2);
        for (byte value : bytes) output.append(String.format(Locale.ROOT, "%02x", value & 0xff));
        return output.toString();
    }

    private void requestInstallPermissionOrOpenInstaller(PluginCall call, File apk) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && !getContext().getPackageManager().canRequestPackageInstalls()) {
            Intent settings = new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + getContext().getPackageName()));
            startActivityForResult(call, settings, "onInstallSourceSettingsResult");
            return;
        }
        openInstaller(call, apk);
    }

    private void openInstaller(PluginCall call, File apk) {
        try {
            Uri apkUri = FileProvider.getUriForFile(getContext(), getContext().getPackageName() + ".fileprovider", apk);
            Intent install = new Intent(Intent.ACTION_VIEW);
            install.setDataAndType(apkUri, "application/vnd.android.package-archive");
            install.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_GRANT_READ_URI_PERMISSION);
            if (install.resolveActivity(getContext().getPackageManager()) == null) throw new IllegalStateException("No APK installer is available");
            getActivity().startActivity(install);
            call.setKeepAlive(false);
            JSObject result = new JSObject();
            result.put("installerOpened", true);
            call.resolve(result);
        } catch (Exception error) {
            reject(call, "Android could not open the package installer", "installer_unavailable", error);
        }
    }

    private void reject(PluginCall call, String message, String code) {
        reject(call, message, code, null);
    }

    private void reject(PluginCall call, String message, String code, Exception error) {
        call.setKeepAlive(false);
        if (error == null) call.reject(message, code);
        else call.reject(message, code, error);
    }
}
