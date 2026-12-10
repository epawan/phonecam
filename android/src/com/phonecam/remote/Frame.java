package com.phonecam.remote;

/** One framed message read from, or queued for, the TLS socket (see docs/WIFI_APP_DESIGN.md 4.1). */
public final class Frame {
    public final int type;
    public final byte[] payload;   // when queued for sending: the complete wire bytes (header included)
    public final boolean video;
    public final boolean key;
    public final boolean config;
    public final long queuedAt;

    public Frame(int type, byte[] payload, boolean video, boolean key, boolean config) {
        this.type = type;
        this.payload = payload;
        this.video = video;
        this.key = key;
        this.config = config;
        this.queuedAt = System.nanoTime();
    }
}
