package com.phonecam.remote;

import android.media.MediaCodec;

import java.nio.ByteBuffer;

/** Synchronous output loop: encoder buffers -> VIDEO frames -> Sender. */
public final class EncoderDrain implements Runnable {
    private final Capture cap;
    private final MediaCodec codec;
    private final Sender sender;
    private long firstPts = -1;

    public EncoderDrain(Capture cap, MediaCodec codec, Sender sender) {
        this.cap = cap;
        this.codec = codec;
        this.sender = sender;
    }

    @Override public void run() {
        MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();
        try {
            while (cap.isRunning()) {
                int idx = codec.dequeueOutputBuffer(info, 10000);
                if (idx < 0) continue;
                try {
                    if (info.size > 0) {
                        ByteBuffer out = codec.getOutputBuffer(idx);
                        byte[] data = new byte[info.size];
                        out.position(info.offset);
                        out.get(data);
                        boolean config = (info.flags & MediaCodec.BUFFER_FLAG_CODEC_CONFIG) != 0;
                        boolean key = (info.flags & MediaCodec.BUFFER_FLAG_KEY_FRAME) != 0;
                        long pts = 0;
                        if (!config) {
                            if (firstPts < 0) firstPts = info.presentationTimeUs;
                            pts = Math.max(0, info.presentationTimeUs - firstPts);
                        }
                        cap.countBytes(info.size);
                        sender.offerVideo(Proto.video(config, key, pts, data, 0, data.length), key, config);
                    }
                } finally {
                    codec.releaseOutputBuffer(idx, false);
                }
            }
        } catch (Exception e) {
            if (cap.isRunning()) cap.onFatal("encoder_error", String.valueOf(e));
        }
    }
}
