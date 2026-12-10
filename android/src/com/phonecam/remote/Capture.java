package com.phonecam.remote;

import android.content.Context;
import android.hardware.camera2.CameraAccessException;
import android.hardware.camera2.CameraCaptureSession;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraDevice;
import android.hardware.camera2.CameraManager;
import android.hardware.camera2.CaptureRequest;
import android.hardware.camera2.params.StreamConfigurationMap;
import android.media.MediaCodec;
import android.media.MediaCodecInfo;
import android.media.MediaCodecList;
import android.media.MediaFormat;
import android.media.MediaRecorder;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.HandlerThread;
import android.util.Range;
import android.util.Size;
import android.view.Surface;

import java.util.ArrayList;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/**
 * Camera2 -> MediaCodec input Surface -> EncoderDrain -> Sender. All camera callbacks run on HandlerThread "cam".
 * Optional on-phone preview: a second output (TextureView's SurfaceTexture). Adding it reconfigures the session
 * (the encoder keeps running; a key frame is requested after); removing it only retargets the repeating request.
 */
public final class Capture {
    private static String cachedEncoder;

    private final CamService svc;
    private final Sender sender;
    private HandlerThread ht;
    private Handler handler;
    private MediaCodec codec;
    private Surface surface;
    private CameraDevice cam;
    private CameraCaptureSession session;
    private Thread drainThread;
    private String camId;
    private int fps;
    public volatile int width, height;
    public volatile long bitrate;
    private volatile boolean running, paused;
    private volatile CountDownLatch ready;
    private volatile String failCode, failMsg;
    private long bytesWindow;
    private android.graphics.SurfaceTexture previewTex;   // wanted preview (null = off)
    private Surface previewSurface;                       // Surface made for previewTex
    private Surface sessionPreview;                       // preview Surface the current/pending session was built with
    private boolean configuredOnce;

    public Capture(CamService svc, Sender sender) {
        this.svc = svc;
        this.sender = sender;
    }

    public boolean isRunning() { return running; }

    public boolean isPaused() { return paused; }

    public String failMessage() { return failMsg == null ? "" : failMsg; }

    public void countBytes(int n) { bytesWindow += n; }

    // ---------- encoder choice ----------

    private static MediaCodecInfo pickEncoder() {
        MediaCodecInfo fallback = null;
        for (MediaCodecInfo ci : new MediaCodecList(MediaCodecList.REGULAR_CODECS).getCodecInfos()) {
            if (!ci.isEncoder()) continue;
            boolean avc = false;
            for (String t : ci.getSupportedTypes()) if ("video/avc".equalsIgnoreCase(t)) avc = true;
            if (!avc) continue;
            if (fallback == null) fallback = ci;
            boolean hw;
            if (Build.VERSION.SDK_INT >= 29) hw = ci.isHardwareAccelerated();
            else hw = !ci.getName().startsWith("OMX.google.") && !ci.getName().startsWith("c2.android.");
            if (hw) return ci;
        }
        return fallback;
    }

    public static synchronized String encoderName() {
        if (cachedEncoder == null) {
            try {
                MediaCodecInfo ci = pickEncoder();
                cachedEncoder = ci == null ? "none" : ci.getName();
            } catch (Exception e) {
                cachedEncoder = "unknown";
            }
        }
        return cachedEncoder;
    }

    private MediaCodec createCodec() throws Exception {
        MediaCodecInfo ci = pickEncoder();
        return ci != null ? MediaCodec.createByCodecName(ci.getName()) : MediaCodec.createEncoderByType("video/avc");
    }

    private MediaFormat format(int w, int h, boolean optional) {
        MediaFormat f = MediaFormat.createVideoFormat("video/avc", w, h);
        f.setInteger(MediaFormat.KEY_COLOR_FORMAT, MediaCodecInfo.CodecCapabilities.COLOR_FormatSurface);
        f.setInteger(MediaFormat.KEY_BIT_RATE, (int) bitrate);
        f.setInteger(MediaFormat.KEY_FRAME_RATE, fps);
        f.setInteger(MediaFormat.KEY_I_FRAME_INTERVAL, 2);
        if (!optional) return f;
        try { f.setInteger(MediaFormat.KEY_PROFILE, MediaCodecInfo.CodecProfileLevel.AVCProfileBaseline); } catch (Exception ignored) { }
        try { f.setInteger(MediaFormat.KEY_BITRATE_MODE, MediaCodecInfo.EncoderCapabilities.BITRATE_MODE_CBR); } catch (Exception ignored) { }
        try { f.setInteger(MediaFormat.KEY_PRIORITY, 0); } catch (Exception ignored) { }
        try { f.setLong(MediaFormat.KEY_REPEAT_PREVIOUS_FRAME_AFTER, 100000L); } catch (Exception ignored) { }
        if (Build.VERSION.SDK_INT >= 30) {
            try { f.setInteger(MediaFormat.KEY_LOW_LATENCY, 1); } catch (Exception ignored) { }
        }
        if (Build.VERSION.SDK_INT >= 29) {
            try { f.setInteger(MediaFormat.KEY_MAX_B_FRAMES, 0); } catch (Exception ignored) { }
        }
        try { f.setInteger("prepend-sps-pps-to-idr-frames", 1); } catch (Exception ignored) { }
        try { f.setInteger("vendor.qti-ext-enc-low-latency.enable", 1); } catch (Exception ignored) { }
        return f;
    }

    private Size pickSize(CameraManager cm, int rw, int rh) throws Exception {
        StreamConfigurationMap map = cm.getCameraCharacteristics(camId).get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP);
        Size[] sizes = map == null ? null : map.getOutputSizes(MediaRecorder.class);
        if (sizes == null || sizes.length == 0) throw new IllegalStateException("camera has no video sizes");
        MediaCodecInfo ci = pickEncoder();
        MediaCodecInfo.VideoCapabilities vc = null;
        try { vc = ci.getCapabilitiesForType("video/avc").getVideoCapabilities(); } catch (Exception ignored) { }
        Size best = null;
        for (Size s : sizes) {
            if (vc != null && !vc.isSizeSupported(s.getWidth(), s.getHeight())) continue;
            if (s.getWidth() == rw && s.getHeight() == rh) return s;
            boolean wide = s.getWidth() * 9 == s.getHeight() * 16;
            if (wide && s.getWidth() <= rw && s.getHeight() <= rh
                    && (best == null || s.getWidth() > best.getWidth())) best = s;
        }
        if (best != null) return best;
        for (Size s : sizes) {
            if (vc != null && !vc.isSizeSupported(s.getWidth(), s.getHeight())) continue;
            if (s.getWidth() <= rw && s.getHeight() <= rh && (best == null || s.getWidth() * s.getHeight() > best.getWidth() * best.getHeight())) best = s;
        }
        if (best == null) throw new IllegalStateException("no supported size <= " + rw + "x" + rh);
        return best;
    }

    // ---------- lifecycle ----------

    /** Opens the camera and the encoder. Returns null on success or an error code (camera_busy, ...). */
    public String start(String id, int reqW, int reqH, int fps, long bps) {
        this.camId = id;
        this.fps = fps;
        this.bitrate = bps;
        ht = new HandlerThread("cam");
        ht.start();
        handler = new Handler(ht.getLooper());
        try {
            CameraManager cm = (CameraManager) svc.getSystemService(Context.CAMERA_SERVICE);
            Size sz = pickSize(cm, reqW, reqH);
            width = sz.getWidth();
            height = sz.getHeight();
            codec = createCodec();
            try {
                codec.configure(format(width, height, true), null, null, MediaCodec.CONFIGURE_FLAG_ENCODE);
            } catch (Exception e) {
                try { codec.release(); } catch (Exception ignored) { }
                codec = createCodec();
                codec.configure(format(width, height, false), null, null, MediaCodec.CONFIGURE_FLAG_ENCODE);
            }
            surface = codec.createInputSurface();
            codec.start();
            running = true;
            drainThread = new Thread(new EncoderDrain(this, codec, sender), "drain");
            drainThread.start();
            ready = new CountDownLatch(1);
            openCamera(cm);
            if (!ready.await(4, TimeUnit.SECONDS) && failCode == null) { failCode = "camera_error"; failMsg = "camera did not open in time"; }
            if (failCode != null) {
                String c = failCode;
                stop();
                return c;
            }
            return null;
        } catch (SecurityException e) {
            failMsg = "camera permission missing";
            stop();
            return "camera_blocked";
        } catch (CameraAccessException e) {
            failMsg = e.toString();
            stop();
            return e.getReason() == CameraAccessException.CAMERA_DISABLED ? "camera_blocked"
                    : e.getReason() == CameraAccessException.CAMERA_IN_USE || e.getReason() == CameraAccessException.MAX_CAMERAS_IN_USE
                    ? "camera_busy" : "camera_error";
        } catch (Exception e) {
            failMsg = e.toString();
            stop();
            return "encoder_error";
        }
    }

    private void openCamera(CameraManager cm) throws Exception {
        cm.openCamera(camId, new CamStateCb(this), handler);
    }

    public void onCameraOpened(CameraDevice c) {
        synchronized (this) {
            if (!running || paused) {       // stopped (or paused) while the camera was still opening: do not leak it
                try { c.close(); } catch (Exception ignored) { }
                return;
            }
            cam = c;
        }
        try {
            createSession();
        } catch (Exception e) {
            onCameraFailed("camera_error", e.toString(), c);
        }
    }

    /** New session with the encoder surface (+ the preview surface when one is wanted). */
    private synchronized void createSession() throws Exception {
        if (cam == null) return;
        ArrayList<Surface> out = new ArrayList<>();
        out.add(surface);
        sessionPreview = null;
        if (previewTex != null) {
            if (previewSurface == null) {
                previewTex.setDefaultBufferSize(width, height);
                previewSurface = new Surface(previewTex);
            }
            sessionPreview = previewSurface;
            out.add(sessionPreview);
        }
        cam.createCaptureSession(out, new SessionStateCb(this), handler);
    }

    public void onSessionConfigured(CameraCaptureSession s) {
        boolean again;
        synchronized (this) {
            if (!running || paused || cam == null) {
                try { s.close(); } catch (Exception ignored) { }
                return;
            }
            session = s;
            again = configuredOnce;
            configuredOnce = true;
        }
        try {
            repeat(sessionPreview != null && sessionPreview == previewSurface);
            CountDownLatch r = ready;
            if (r != null) r.countDown();
            if (again) { requestKeyframe(); sender.resendConfig(); }     // session rebuilt for the preview
        } catch (Exception e) {
            onCameraFailed("camera_error", e.toString(), cam);
        }
    }

    /** A preview-only configuration failure must not end the stream: rebuild without the preview. */
    public void onSessionConfigureFailed() {
        boolean retry;
        synchronized (this) {
            retry = sessionPreview != null && running && !paused;
            if (retry) { previewTex = null; releasePreviewSurface(); }
        }
        if (retry) {
            try { createSession(); return; } catch (Exception ignored) { }
        }
        onCameraFailed("camera_error", "camera session configure failed", null);
    }

    private synchronized void repeat(boolean withPreview) throws Exception {
        if (session == null || cam == null) return;
        CaptureRequest.Builder b = cam.createCaptureRequest(CameraDevice.TEMPLATE_RECORD);
        b.addTarget(surface);
        if (withPreview && sessionPreview != null) b.addTarget(sessionPreview);
        b.set(CaptureRequest.CONTROL_AE_TARGET_FPS_RANGE, fpsRange());
        b.set(CaptureRequest.CONTROL_AF_MODE, CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_VIDEO);
        b.set(CaptureRequest.CONTROL_VIDEO_STABILIZATION_MODE, CaptureRequest.CONTROL_VIDEO_STABILIZATION_MODE_OFF);
        session.setRepeatingRequest(b.build(), null, handler);
    }

    private void releasePreviewSurface() {
        try { if (previewSurface != null) previewSurface.release(); } catch (Exception ignored) { }
        previewSurface = null;
    }

    /**
     * Phone preview on/off (UI thread). Off: the repeating request drops the preview target right away, no
     * reconfigure. On: the session is rebuilt with the extra output (the encoder and its surface stay).
     */
    public synchronized void setPreview(android.graphics.SurfaceTexture tex) {
        if (tex == previewTex) return;
        if (tex == null) {
            previewTex = null;
            try { repeat(false); } catch (Exception ignored) { }
            sessionPreview = null;
            releasePreviewSurface();
            return;
        }
        previewTex = tex;
        releasePreviewSurface();
        if (!running || paused || cam == null) return;      // the next session picks it up
        try {
            createSession();
        } catch (Exception e) {
            previewTex = null;
            releasePreviewSurface();
        }
    }

    private Range<Integer> fpsRange() {
        Range<Integer> best = null;
        try {
            CameraManager cm = (CameraManager) svc.getSystemService(Context.CAMERA_SERVICE);
            Range<Integer>[] rs = cm.getCameraCharacteristics(camId).get(CameraCharacteristics.CONTROL_AE_AVAILABLE_TARGET_FPS_RANGES);
            if (rs != null) {
                for (Range<Integer> r : rs) {
                    if (r.getLower() == fps && r.getUpper() == fps) return r;
                    if (r.getLower() <= fps && r.getUpper() >= fps
                            && (best == null || r.getUpper() - r.getLower() < best.getUpper() - best.getLower())) best = r;
                }
            }
        } catch (Exception ignored) { }
        return best != null ? best : new Range<>(fps, fps);
    }

    /** Camera/session failure on the camera thread. Before `started` the start() caller reports it. */
    public void onCameraFailed(String code, String msg, CameraDevice dev) {
        failCode = code;
        failMsg = msg;
        CountDownLatch r = ready;
        if (r != null && r.getCount() > 0) {
            r.countDown();
            return;
        }
        if (running && !paused) onFatal(code, msg);
    }

    public void onFatal(String code, String msg) {
        sender.sendCtrl(Proto.error(code, msg));
        svc.captureDied(this);
    }

    // ---------- runtime ----------

    public void setBitrate(long bps) {
        bitrate = bps;
        try {
            Bundle b = new Bundle();
            b.putInt(MediaCodec.PARAMETER_KEY_VIDEO_BITRATE, (int) bps);
            codec.setParameters(b);
        } catch (Exception ignored) { }
    }

    public void requestKeyframe() {
        try {
            Bundle b = new Bundle();
            b.putInt(MediaCodec.PARAMETER_KEY_REQUEST_SYNC_FRAME, 0);
            if (codec != null) codec.setParameters(b);
        } catch (Exception ignored) { }
    }

    /** Privacy pause: closes the camera (the system camera indicator goes off); the encoder stays configured. */
    public void pause() {
        if (!running || paused) return;
        paused = true;
        closeCamera();
    }

    public void resume() {
        if (!running || !paused) return;
        paused = false;
        failCode = null;
        try {
            openCamera((CameraManager) svc.getSystemService(Context.CAMERA_SERVICE));
            requestKeyframe();
            sender.resendConfig();
        } catch (Exception e) {
            onFatal("camera_error", e.toString());
        }
    }

    private synchronized void closeCamera() {
        try { if (session != null) { session.stopRepeating(); session.close(); } } catch (Exception ignored) { }
        session = null;
        try { if (cam != null) cam.close(); } catch (Exception ignored) { }
        cam = null;
        sessionPreview = null;
        configuredOnce = false;
    }

    public void stop() {
        running = false;
        closeCamera();
        try { if (drainThread != null && drainThread != Thread.currentThread()) drainThread.join(1000); } catch (Exception ignored) { }
        try { if (codec != null) { codec.stop(); } } catch (Exception ignored) { }
        try { if (codec != null) codec.release(); } catch (Exception ignored) { }
        codec = null;
        try { if (surface != null) surface.release(); } catch (Exception ignored) { }
        surface = null;
        synchronized (this) { previewTex = null; releasePreviewSurface(); }
        if (ht != null) ht.quitSafely();
        ht = null;
    }
}
