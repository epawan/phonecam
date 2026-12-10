package com.phonecam.remote;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.IBinder;
import android.os.PowerManager;

import org.json.JSONObject;

/**
 * Camera foreground service. Armed = discovery beacon + TLS server running, camera closed. The camera opens only
 * while an authenticated desktop streams, and closes the moment the session ends.
 * Must be started while an Activity is visible (Android 14/15 camera-FGS rule); START_NOT_STICKY.
 */
public class CamService extends Service {
    public static final String APP_VERSION = "0.3.0";
    public static final String ACT_STOP = "com.phonecam.remote.STOP";
    public static final String ACT_PAUSE = "com.phonecam.remote.PAUSE";
    public static final String ACT_RESUME = "com.phonecam.remote.RESUME";
    private static final String CHANNEL = "phonecam_cam";
    private static final int NOTE_ID = 1;

    public static volatile CamService instance;
    public volatile PairUi ui;

    private Beacon beacon;
    private Server server;
    private WifiManager.MulticastLock mlock;
    private WifiManager.WifiLock wlock;
    private PowerManager.WakeLock wake;
    private Conn active;
    private Capture capture;
    private String streamLine = "";
    private volatile boolean paused;
    private volatile String error = "";
    private String captureError = "";
    private android.graphics.SurfaceTexture previewTex;   // on-phone preview target while the app is visible

    // pairing window
    private volatile long pairUntil;
    private volatile int pairAttempts;
    private boolean pairBusy;       // one pairing conversation at a time: the Allow decision is shared
    private int pairDecision;       // 0 waiting, 1 allow, 2 deny
    private final Object pairLock = new Object();

    @Override public IBinder onBind(Intent i) { return null; }

    @Override public void onCreate() {
        super.onCreate();
        Store.init(this);
        instance = this;
        try {
            startFg("Starting...");
        } catch (Exception e) {      // e.g. camera permission revoked: a camera-type FGS then throws
            android.util.Log.e("PhoneCam", "cannot start foreground: " + e);
            instance = null;
            stopSelf();
            return;
        }
        WifiManager wm = (WifiManager) getApplicationContext().getSystemService(Context.WIFI_SERVICE);
        try {
            mlock = wm.createMulticastLock("phonecam");
            mlock.acquire();
            wlock = wm.createWifiLock(Build.VERSION.SDK_INT >= 29 ? WifiManager.WIFI_MODE_FULL_LOW_LATENCY
                    : WifiManager.WIFI_MODE_FULL_HIGH_PERF, "phonecam");
            wlock.acquire();
        } catch (Exception ignored) { }
        beacon = new Beacon(this);
        server = new Server(this);
        new Thread(beacon, "beacon").start();
        new Thread(server, "server").start();
        updateNote();
    }

    @Override public int onStartCommand(Intent i, int flags, int startId) {
        String a = i == null ? null : i.getAction();
        if (ACT_STOP.equals(a)) {
            stopSelf();
        } else if (ACT_PAUSE.equals(a)) {
            setPaused(true);
        } else if (ACT_RESUME.equals(a)) {
            setPaused(false);
        }
        return START_NOT_STICKY;
    }

    @Override public void onDestroy() {
        if (server == null) { super.onDestroy(); return; }      // onCreate bailed out
        instance = null;
        synchronized (this) {
            if (capture != null) { capture.stop(); capture = null; }
            if (active != null) active.close();
        }
        if (beacon != null) beacon.stop();
        if (server != null) server.stop();
        try { if (mlock != null && mlock.isHeld()) mlock.release(); } catch (Exception ignored) { }
        try { if (wlock != null && wlock.isHeld()) wlock.release(); } catch (Exception ignored) { }
        releaseWake();
        stopForeground(true);
        notifyUi();
        super.onDestroy();
    }

    // ---------- notification ----------

    private void startFg(String text) {
        NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
        nm.createNotificationChannel(new NotificationChannel(CHANNEL, "PhoneCam Wi-Fi camera", NotificationManager.IMPORTANCE_LOW));
        Notification n = buildNote(text);
        if (Build.VERSION.SDK_INT >= 29) startForeground(NOTE_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_CAMERA);
        else startForeground(NOTE_ID, n);
    }

    private PendingIntent action(String a, int req) {
        Intent i = new Intent(this, CamService.class).setAction(a);
        return PendingIntent.getService(this, req, i, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
    }

    private Notification buildNote(String text) {
        Notification.Builder b = new Notification.Builder(this, CHANNEL)
                .setSmallIcon(Ui.res(this, "drawable", "ic_wifi"))
                .setContentTitle("PhoneCam")
                .setContentText(text)
                .setOngoing(true)
                .setContentIntent(PendingIntent.getActivity(this, 0, new Intent(this, MainActivity.class),
                        PendingIntent.FLAG_IMMUTABLE));
        b.addAction(new Notification.Action.Builder(null, paused ? "Resume" : "Pause",
                action(paused ? ACT_RESUME : ACT_PAUSE, 1)).build());
        b.addAction(new Notification.Action.Builder(null, "Stop", action(ACT_STOP, 2)).build());
        return b.build();
    }

    private String ipText() {
        try {
            WifiManager wm = (WifiManager) getApplicationContext().getSystemService(Context.WIFI_SERVICE);
            int ip = wm.getConnectionInfo().getIpAddress();
            if (ip == 0) return "no Wi-Fi";
            return (ip & 255) + "." + ((ip >> 8) & 255) + "." + ((ip >> 16) & 255) + "." + ((ip >> 24) & 255);
        } catch (Exception e) {
            return "";
        }
    }

    public String stateText() {
        if (!error.isEmpty()) return "Error: " + error;
        if (paused) return "Paused";
        synchronized (this) {
            if (active != null && capture != null) return streamLine;
        }
        return "Ready on Wi-Fi (" + ipText() + ")";
    }

    private void updateNote() {
        NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
        nm.notify(NOTE_ID, buildNote(stateText()));
        notifyUi();
    }

    private void notifyUi() {
        PairUi u = ui;
        if (u instanceof MainActivity) UiPost.post((MainActivity) u, new UiPost((MainActivity) u, UiPost.STATE, null, null, false));
    }

    // ---------- locks ----------

    private void acquireWake() {
        if (wake == null) {
            PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
            wake = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "phonecam:stream");
        }
        if (!wake.isHeld()) wake.acquire(12 * 60 * 60 * 1000L);
    }

    private void releaseWake() {
        try { if (wake != null && wake.isHeld()) wake.release(); } catch (Exception ignored) { }
    }

    // ---------- sessions ----------

    public synchronized boolean busy() { return active != null && capture != null; }

    public synchronized boolean hasSession() { return active != null; }

    public synchronized Conn activeConn() { return active; }

    /** An authenticated desktop connection. The same desktop preempts a stale one; another desktop is refused. */
    public synchronized boolean registerSession(Conn c) {
        if (active != null && !active.desktopId.equals(c.desktopId)) return false;
        Conn old = active;
        active = c;
        if (old != null) {
            if (capture != null) { capture.stop(); capture = null; }
            old.close();
        }
        updateNote();
        return true;
    }

    public void sessionEnded(Conn c) {
        synchronized (this) {
            if (active != c) return;
            if (capture != null) { capture.stop(); capture = null; }
            active = null;
        }
        releaseWake();
        updateNote();
    }

    public String startStream(Conn c, String camera, String size, int fps, long bps) {
        int w, h;
        try {
            String[] p = size.split("x");
            w = Integer.parseInt(p[0]);
            h = Integer.parseInt(p[1]);
            if (w < 160 || h < 90 || w > 4096 || h > 4096 || fps < 5 || fps > 60 || bps < 100000 || bps > 50000000L) throw new Exception();
        } catch (Exception e) {
            captureError = "bad start parameters";
            return "bad_request";
        }
        Capture cap;
        synchronized (this) {
            if (active != c) return "proto";
            if (capture != null) { capture.stop(); capture = null; }
            cap = new Capture(this, c.sender);
            c.sender.setCapture(cap);
            if (previewTex != null) cap.setPreview(previewTex);
        }
        acquireWake();
        String err = cap.start(camera, w, h, fps, bps);
        if (err != null) {
            captureError = cap.failMessage();
            releaseWake();
            return err;
        }
        synchronized (this) {
            capture = cap;
            streamLine = "Streaming to " + c.desktopName + " \u00b7 Wi-Fi \u00b7 " + cap.height + "p" + fps;
        }
        if (paused) cap.pause();
        try {
            JSONObject st = Proto.msg("started");
            st.put("width", cap.width).put("height", cap.height).put("fps", fps).put("camera", camera);
            c.sender.sendCtrl(st);
        } catch (Exception ignored) { }
        c.sendStatus();
        updateNote();
        return null;
    }

    public String lastCaptureError() { return captureError; }

    public synchronized void stopStream(Conn c) {
        if (capture != null && active == c) { capture.stop(); capture = null; }
        releaseWake();
        updateNote();
    }

    public void captureDied(Capture cap) {
        synchronized (this) {
            if (capture == cap) { capture.stop(); capture = null; }
        }
        releaseWake();
        updateNote();
    }

    /** Preview surface from the visible activity, or null. Never restarts the encoder. */
    public void setPreview(android.graphics.SurfaceTexture tex) {
        Capture cap;
        synchronized (this) { previewTex = tex; cap = capture; }
        if (cap != null) cap.setPreview(tex);
    }

    /** {width, height} of the running capture, or null. */
    public synchronized int[] captureSize() {
        return capture == null ? null : new int[]{capture.width, capture.height};
    }

    public synchronized void setBitrate(long bps) { if (capture != null) capture.setBitrate(bps); }

    public synchronized void requestKeyframe() { if (capture != null) capture.requestKeyframe(); }

    public JSONObject statusMessage(Conn c) {
        long br = 0;
        int dropped = c.sender == null ? 0 : c.sender.dropped;
        synchronized (this) { if (capture != null) br = capture.bitrate; }
        return PhoneStatus.snapshot(this, paused, dropped, br);
    }

    public void setPaused(boolean p) {
        paused = p;
        Capture cap;
        Conn c;
        synchronized (this) { cap = capture; c = active; }
        if (cap != null) { if (p) cap.pause(); else cap.resume(); }
        if (c != null) c.sendStatus();
        updateNote();
    }

    public boolean isPaused() { return paused; }

    public void serverFailed(String msg) {
        error = "cannot listen (" + msg + ")";
        updateNote();
    }

    // ---------- remote-UI tunnel ----------

    public JSONObject tunnel(String method, String path, String body) {
        Conn c = activeConn();
        return c == null ? null : c.apiCall(method, path, body, 4000);
    }

    // ---------- pairing ----------

    public boolean pairOpen() { return System.currentTimeMillis() < pairUntil && pairAttempts > 0; }

    public void openPairing() {
        synchronized (pairLock) { pairUntil = System.currentTimeMillis() + 120000; pairAttempts = 3; }
        notifyUi();
    }

    public boolean pairAttempt() {
        synchronized (pairLock) {
            if (!pairOpen() || pairBusy) return false;
            pairAttempts--;
            pairBusy = true;
            return true;
        }
    }

    /** Ends the conversation started by a successful pairAttempt(). */
    public void pairEnd() {
        synchronized (pairLock) { pairBusy = false; }
    }

    public void pairRequest(String desktopName, String code, boolean compare) {
        synchronized (pairLock) { pairDecision = 0; }
        PairUi u = ui;
        if (u != null) u.onPairRequest(desktopName, code, compare);
    }

    /** UI -> 1 allow, 2 deny. */
    public void pairDecide(int d) {
        synchronized (pairLock) { pairDecision = d; pairLock.notifyAll(); }
    }

    public int awaitPairDecision(long ms) {
        long end = System.currentTimeMillis() + ms;
        synchronized (pairLock) {
            while (pairDecision == 0 && System.currentTimeMillis() < end) {
                try { pairLock.wait(Math.max(1, end - System.currentTimeMillis())); } catch (InterruptedException e) { break; }
            }
            return pairDecision;
        }
    }

    public void pairFinished(boolean ok) {
        synchronized (pairLock) { if (ok) pairUntil = 0; pairDecision = 0; }
        PairUi u = ui;
        if (u != null) u.onPairDone(ok);
        notifyUi();
    }
}
