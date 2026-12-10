package com.phonecam.remote;

import java.io.OutputStream;
import java.util.ArrayDeque;
import java.util.Iterator;

/**
 * Socket writer with a bounded queue. Video is dropped (non-key frames until the next key frame) when more than
 * 300 ms or 512 KiB is queued; the encoder is asked for a key frame. Control frames are never dropped.
 */
public final class Sender implements Runnable {
    private static final long MAX_AGE_NS = 300_000_000L;
    private static final int MAX_BYTES = 512 * 1024;

    private final OutputStream out;
    private final ArrayDeque<Frame> q = new ArrayDeque<>();
    private int videoBytes;
    private boolean dropping;
    private volatile boolean closed;
    public volatile int dropped;
    private volatile Capture capture;
    private byte[] lastConfig;

    public Sender(OutputStream out) { this.out = out; }

    public void setCapture(Capture c) { capture = c; }

    public void sendCtrl(org.json.JSONObject o) {
        byte[] b = Proto.ctrl(o);
        synchronized (q) {
            q.addLast(new Frame(Proto.T_CTRL, b, false, false, false));
            q.notifyAll();
        }
    }

    /** Re-sends the cached config packet (after a resume or a drop) so the decoder can restart. */
    public void resendConfig() {
        byte[] c;
        synchronized (q) { c = lastConfig; }
        if (c != null) offerVideo(c, false, true);
    }

    public void offerVideo(byte[] wire, boolean key, boolean config) {
        boolean askKey = false;
        synchronized (q) {
            if (closed) return;
            if (config) lastConfig = wire;
            if (!config) {
                Frame head = firstVideo();
                boolean tooOld = head != null && System.nanoTime() - head.queuedAt > MAX_AGE_NS;
                if (!dropping && (videoBytes > MAX_BYTES || tooOld)) {
                    dropping = true;
                    askKey = true;
                    purgeVideo();
                }
                if (dropping) {
                    if (!key) { dropped++; }
                    else { dropping = false; purgeVideo(); }
                }
                if (dropping) {
                    if (askKey && capture != null) capture.requestKeyframe();
                    return;
                }
            }
            q.addLast(new Frame(Proto.T_VIDEO, wire, true, key, config));
            videoBytes += wire.length;
            q.notifyAll();
        }
    }

    private Frame firstVideo() {
        for (Frame f : q) if (f.video && !f.config) return f;
        return null;
    }

    private void purgeVideo() {
        Iterator<Frame> it = q.iterator();
        while (it.hasNext()) {
            Frame f = it.next();
            if (f.video && !f.config) { videoBytes -= f.payload.length; it.remove(); dropped++; }
        }
    }

    public void close() {
        synchronized (q) { closed = true; q.clear(); q.notifyAll(); }
    }

    @Override public void run() {
        try {
            while (true) {
                Frame f;
                synchronized (q) {
                    while (q.isEmpty() && !closed) q.wait();
                    if (closed && q.isEmpty()) return;
                    f = q.pollFirst();
                    if (f != null && f.video) videoBytes -= f.payload.length;
                }
                if (f != null) { out.write(f.payload); out.flush(); }
            }
        } catch (Exception e) {
            close();
        }
    }
}
