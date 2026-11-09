package com.hydroagent.mobile;

import android.Manifest;
import android.media.MediaRecorder;
import android.util.Base64;
import com.getcapacitor.JSObject;
import com.getcapacitor.PermissionState;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import com.getcapacitor.annotation.Permission;
import com.getcapacitor.annotation.PermissionCallback;
import java.io.File;
import java.io.FileInputStream;
import java.io.ByteArrayOutputStream;

/** Native recording also works when the bundled page uses an HTTP LAN origin. */
@CapacitorPlugin(name = "VoiceRecorder", permissions = {
    @Permission(alias = "microphone", strings = { Manifest.permission.RECORD_AUDIO })
})
public class VoiceRecorderPlugin extends Plugin {
    private MediaRecorder recorder;
    private File output;

    @PluginMethod
    public void start(PluginCall call) {
        if (getPermissionState("microphone") != PermissionState.GRANTED) {
            requestPermissionForAlias("microphone", call, "microphonePermissionResult");
            return;
        }
        beginRecording(call);
    }

    @PermissionCallback
    private void microphonePermissionResult(PluginCall call) {
        if (getPermissionState("microphone") != PermissionState.GRANTED) {
            call.reject("Microphone permission denied", "permission_denied");
            return;
        }
        beginRecording(call);
    }

    @SuppressWarnings("deprecation")
    private synchronized void beginRecording(PluginCall call) {
        if (recorder != null) {
            call.reject("Recording already active", "recording_active");
            return;
        }
        try {
            output = File.createTempFile("voice-", ".m4a", getContext().getCacheDir());
            recorder = new MediaRecorder();
            recorder.setAudioSource(MediaRecorder.AudioSource.MIC);
            recorder.setOutputFormat(MediaRecorder.OutputFormat.MPEG_4);
            recorder.setAudioEncoder(MediaRecorder.AudioEncoder.AAC);
            recorder.setAudioChannels(1);
            recorder.setAudioSamplingRate(44100);
            recorder.setAudioEncodingBitRate(128000);
            recorder.setMaxFileSize(16 * 1024 * 1024);
            recorder.setOutputFile(output.getAbsolutePath());
            recorder.prepare();
            recorder.start();
            call.resolve();
        } catch (Exception error) {
            cleanup();
            call.reject("Unable to start microphone recording", "recording_failed", error);
        }
    }

    @PluginMethod
    public synchronized void stop(PluginCall call) {
        try {
            if (recorder == null) {
                call.reject("Recording is no longer active", "recording_inactive");
                return;
            }
            if (Boolean.TRUE.equals(call.getBoolean("cancel", false))) {
                call.resolve();
                return;
            }
            recorder.stop();
            JSObject result = new JSObject();
            try (FileInputStream input = new FileInputStream(output); ByteArrayOutputStream bytes = new ByteArrayOutputStream()) {
                byte[] buffer = new byte[8192];
                int count;
                while ((count = input.read(buffer)) != -1) bytes.write(buffer, 0, count);
                result.put("base64", Base64.encodeToString(bytes.toByteArray(), Base64.NO_WRAP));
            }
            result.put("mimeType", "audio/mp4");
            call.resolve(result);
        } catch (Exception error) {
            call.reject("Unable to finish microphone recording", "recording_failed", error);
        } finally {
            cleanup();
        }
    }

    private synchronized void cleanup() {
        if (recorder != null) {
            try { recorder.reset(); } catch (RuntimeException ignored) { }
            recorder.release();
            recorder = null;
        }
        if (output != null) { output.delete(); output = null; }
    }

    @Override
    protected void handleOnPause() { cleanup(); }

    @Override
    protected void handleOnDestroy() { cleanup(); }
}
