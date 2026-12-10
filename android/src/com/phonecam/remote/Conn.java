package com.phonecam.remote;

import org.json.JSONObject;

import java.io.BufferedInputStream;
import java.io.DataInputStream;
import java.security.SecureRandom;
import javax.net.ssl.SSLSocket;

/** One desktop connection: handshake, pairing, authenticated session and its control messages. */
public final class Conn implements Runnable {
    private final CamService svc;
    private final Server server;
    private final SSLSocket sock;
    private final String ip;
    private DataInputStream in;
    public Sender sender;
    public volatile String desktopId = "";
    public volatile String desktopName = "";
    private boolean handshakeCounted = true;
    private long lastStatus;
    private final Object apiLock = new Object();
    private String apiId;
    private JSONObject apiRes;

    public Conn(CamService svc, Server server, SSLSocket sock, String ip) {
        this.svc = svc;
        this.server = server;
        this.sock = sock;
        this.ip = ip;
    }

    private void handshakeDone() {
        if (handshakeCounted) {
            handshakeCounted = false;
            server.handshakeDone();
        }
    }

    public void close() {
        try { sock.close(); } catch (Exception ignored) { }
        if (sender != null) sender.close();
    }

    private JSONObject readCtrl() throws Exception {
        Frame f = Proto.read(in);
        if (f == null) throw new java.io.EOFException();
        if (f.type != Proto.T_CTRL) throw new java.io.IOException("unexpected video");
        return Proto.parseCtrl(f.payload);
    }

    private void err(String code, String msg) {
        sender.sendCtrl(Proto.error(code, msg));
        try { Thread.sleep(150); } catch (InterruptedException ignored) { }
    }

    @Override public void run() {
        boolean session = false;
        try {
            sock.setSoTimeout(3000);
            sock.startHandshake();
            in = new DataInputStream(new BufferedInputStream(sock.getInputStream()));
            sender = new Sender(sock.getOutputStream());
            new Thread(sender, "sender").start();
            JSONObject hello = readCtrl();
            if (!"hello".equals(hello.optString("t")) || hello.optInt("proto") != Proto.PROTO) {
                err("proto", "bad hello");
                return;
            }
            desktopId = hello.optString("desktop_id");
            desktopName = hello.optString("name");
            String nonceD = hello.optString("nonce");
            if (desktopId.length() < 8 || desktopId.length() > 64 || nonceD.isEmpty() || nonceD.length() > 64) {
                err("proto", "bad ids");
                return;
            }
            byte[] nb = new byte[16];
            new SecureRandom().nextBytes(nb);
            String nonceP = Proto.hex(nb);
            JSONObject h = Proto.msg("hello");
            h.put("proto", Proto.PROTO).put("device_id", Store.deviceId()).put("name", Store.name())
                    .put("model", android.os.Build.MODEL).put("app", CamService.APP_VERSION).put("nonce", nonceP)
                    .put("cameras", CameraList.list(svc))
                    .put("caps", new JSONObject().put("encoder", Capture.encoderName())
                            .put("low_latency", true).put("pair_compare", true));
            sender.sendCtrl(h);
            if ("pair".equals(hello.optString("mode"))) {
                pair();
                return;
            }
            byte[] secret = Store.secretFor(desktopId);
            if (secret == null) {
                err("unpaired", "");
                return;
            }
            JSONObject auth = readCtrl();
            String fp = Tls.fingerprintHex();
            String want = Proto.macD(secret, desktopId, Store.deviceId(), nonceD, nonceP, fp);
            if (!"auth".equals(auth.optString("t")) || !Proto.macEquals(auth.optString("mac"), want)) {
                Server.noteAuthFailure(ip);
                err("auth", "");
                return;
            }
            if (!svc.registerSession(this)) {
                err("busy", "another computer is using this phone");
                return;
            }
            session = true;
            handshakeDone();
            sender.sendCtrl(Proto.msg("auth_ok").put("mac", Proto.macP(secret, desktopId, Store.deviceId(), nonceD, nonceP, fp)));
            sock.setSoTimeout(5000);          // the desktop pings every second
            loop();
        } catch (Exception e) {
            android.util.Log.i("PhoneCam", "conn ended: " + e);
        } finally {
            handshakeDone();
            if (session) svc.sessionEnded(this);
            close();
        }
    }

    private void loop() throws Exception {
        lastStatus = 0;
        while (true) {
            JSONObject m = readCtrl();
            String t = m.optString("t");
            if ("ping".equals(t)) {
                JSONObject p = Proto.msg("pong");
                p.put("id", m.opt("id")).put("t0", m.opt("t0")).put("ts", m.opt("ts"));
                sender.sendCtrl(p);
            } else if ("start".equals(t)) {
                String code = svc.startStream(this, m.optString("camera", "0"), m.optString("size", "1280x720"),
                        m.optInt("fps", 30), m.optLong("bitrate", 4000000));
                if (code != null) err(code, svc.lastCaptureError());
            } else if ("set".equals(t)) {
                if (m.length() == 2 && m.has("bitrate")) svc.setBitrate(m.optLong("bitrate"));
                else err("bad_request", "only bitrate can be set live");
            } else if ("keyframe".equals(t)) {
                svc.requestKeyframe();
            } else if ("stop".equals(t)) {
                svc.stopStream(this);
            } else if ("api_res".equals(t)) {
                synchronized (apiLock) {
                    if (m.optString("id").equals(apiId)) { apiRes = m; apiLock.notifyAll(); }
                }
            }
            long now = System.currentTimeMillis();
            if (now - lastStatus >= 5000) sendStatus();
        }
    }

    public void sendStatus() {
        lastStatus = System.currentTimeMillis();
        sender.sendCtrl(svc.statusMessage(this));
    }

    /** Remote-UI tunnel: phone -> desktop request. Blocks up to timeoutMs. Returns the api_res or null. */
    public JSONObject apiCall(String method, String path, String body, long timeoutMs) {
        synchronized (apiLock) {
            try {
                apiId = Long.toHexString(System.nanoTime());
                apiRes = null;
                JSONObject o = Proto.msg("api");
                o.put("id", apiId).put("method", method).put("path", path);
                o.put("body", body == null ? JSONObject.NULL : new JSONObject(body));
                sender.sendCtrl(o);
                long end = System.currentTimeMillis() + timeoutMs;
                while (apiRes == null && System.currentTimeMillis() < end) apiLock.wait(Math.max(1, end - System.currentTimeMillis()));
                return apiRes;
            } catch (Exception e) {
                return null;
            }
        }
    }

    private void pair() throws Exception {
        if (!svc.pairAttempt()) {
            err("pair_closed", "");
            return;
        }
        try {
            pairLocked();
        } finally {
            svc.pairEnd();
        }
    }

    private void pairLocked() throws Exception {
        JSONObject req = readCtrl();
        if (!"pair_req".equals(req.optString("t"))) { err("proto", ""); return; }
        String commit = req.optString("commit");
        byte[] np = new byte[32];
        new SecureRandom().nextBytes(np);
        sender.sendCtrl(Proto.msg("pair_nonce").put("np", Proto.hex(np)));
        JSONObject rev = readCtrl();
        if (!"pair_reveal".equals(rev.optString("t"))) { err("proto", ""); return; }
        byte[] nd = Proto.unhex(rev.optString("nd"));
        if (nd.length != 32 || !Proto.macEquals(Proto.hex(Proto.sha256(nd)), commit)) {
            err("proto", "commitment mismatch");
            return;
        }
        String code = Proto.sas(Tls.fingerprint(), np, nd);
        svc.pairRequest(desktopName, code, req.optBoolean("compare"));
        handshakeDone();
        sock.setSoTimeout(120000);
        boolean allowed = false;
        try {
            JSONObject ok = readCtrl();
            if ("pair_ok".equals(ok.optString("t"))) {
                allowed = awaitPairApproval();
                if (!allowed) err("pair_denied", "");
            }
        } finally {
            svc.pairFinished(allowed);
        }
        if (allowed) {
            byte[] secret = Proto.deriveSecret(Tls.fingerprint(), np, nd, desktopId, Store.deviceId());
            Store.addDesktop(desktopId, desktopName, secret);
            sender.sendCtrl(Proto.msg("paired").put("device_id", Store.deviceId()));
            try { Thread.sleep(200); } catch (InterruptedException ignored) { }
        }
    }

    private boolean awaitPairApproval() throws java.io.IOException {
        long deadline = android.os.SystemClock.elapsedRealtime() + 60000;
        sock.setSoTimeout(250);
        while (android.os.SystemClock.elapsedRealtime() < deadline) {
            int decision = svc.awaitPairDecision(10);
            if (decision != 0) return decision == 1;
            try {
                // No further input is part of this exchange. EOF or data ends a cancelled request.
                in.read();
                return false;
            } catch (java.net.SocketTimeoutException ignored) { }
        }
        return false;
    }
}
