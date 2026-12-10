package com.phonecam.remote;

import org.json.JSONObject;

import java.io.DataInputStream;
import java.io.EOFException;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

/**
 * Wire format, HMAC, pairing-code and secret derivation. The constants and byte layouts are the same as
 * phonecam_core/app_proto.py (docs/WIFI_APP_DESIGN.md section 4). The crypto helpers use only java.* so they
 * can be cross-checked against tests/fixtures/app_vectors.json on a plain JVM.
 */
public final class Proto {
    public static final int T_VIDEO = 1;
    public static final int T_CTRL = 2;
    public static final int MAX_FRAME = 8 * 1024 * 1024;
    public static final int MAX_CTRL = 64 * 1024;
    public static final int PROTO = 1;
    public static final int DISCOVERY_PORT = 47480;
    public static final int APP_PORT = 47481;
    public static final byte[] PROBE = "PCAM?1\n".getBytes(StandardCharsets.US_ASCII);
    public static final byte[] BEACON_MAGIC = "PCAM!1\n".getBytes(StandardCharsets.US_ASCII);
    public static final long FLAG_CONFIG = 1L << 63;
    public static final long FLAG_KEY = 1L << 62;
    public static final long PTS_MASK = (1L << 62) - 1;

    private Proto() { }

    // ---------- hex / hashing ----------

    public static String hex(byte[] b) {
        char[] d = "0123456789abcdef".toCharArray();
        char[] o = new char[b.length * 2];
        for (int i = 0; i < b.length; i++) {
            o[i * 2] = d[(b[i] >> 4) & 15];
            o[i * 2 + 1] = d[b[i] & 15];
        }
        return new String(o);
    }

    public static byte[] unhex(String s) {
        if (s == null || (s.length() & 1) != 0) throw new IllegalArgumentException("bad hex");
        byte[] o = new byte[s.length() / 2];
        for (int i = 0; i < o.length; i++) {
            int hi = Character.digit(s.charAt(i * 2), 16), lo = Character.digit(s.charAt(i * 2 + 1), 16);
            if (hi < 0 || lo < 0) throw new IllegalArgumentException("bad hex");
            o[i] = (byte) (hi * 16 + lo);
        }
        return o;
    }

    public static byte[] sha256(byte[]... parts) {
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            for (byte[] p : parts) md.update(p);
            return md.digest();
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }

    private static byte[] utf8(String s) { return s.getBytes(StandardCharsets.UTF_8); }

    // ---------- authentication ----------

    private static String mac(byte[] secret, String tag, String desktopId, String deviceId,
                              String nonceD, String nonceP, String fp) {
        try {
            Mac m = Mac.getInstance("HmacSHA256");
            m.init(new SecretKeySpec(secret, "HmacSHA256"));
            return hex(m.doFinal(utf8(tag + desktopId + deviceId + nonceD + nonceP + fp)));
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }

    public static String macD(byte[] secret, String desktopId, String deviceId, String nonceD, String nonceP, String fp) {
        return mac(secret, "pcam1-d", desktopId, deviceId, nonceD, nonceP, fp);
    }

    public static String macP(byte[] secret, String desktopId, String deviceId, String nonceD, String nonceP, String fp) {
        return mac(secret, "pcam1-p", desktopId, deviceId, nonceD, nonceP, fp);
    }

    public static boolean macEquals(String a, String b) {
        if (a == null || b == null) return false;
        return MessageDigest.isEqual(utf8(a), utf8(b));
    }

    /** 6-digit pairing code: first 4 bytes of SHA256("pcam1-sas" || fp || np || nd), mod 10^6. */
    public static String sas(byte[] fpRaw, byte[] np, byte[] nd) {
        byte[] h = sha256(utf8("pcam1-sas"), fpRaw, np, nd);
        long v = ((h[0] & 0xFFL) << 24) | ((h[1] & 0xFFL) << 16) | ((h[2] & 0xFFL) << 8) | (h[3] & 0xFFL);
        return String.format(java.util.Locale.ROOT, "%06d", v % 1000000L);
    }

    public static byte[] deriveSecret(byte[] fpRaw, byte[] np, byte[] nd, String desktopId, String deviceId) {
        return sha256(utf8("pcam1-secret"), fpRaw, np, nd, utf8(desktopId), utf8(deviceId));
    }

    // ---------- framing ----------

    private static void putInt(byte[] b, int off, int v) {
        b[off] = (byte) (v >>> 24);
        b[off + 1] = (byte) (v >>> 16);
        b[off + 2] = (byte) (v >>> 8);
        b[off + 3] = (byte) v;
    }

    /** Complete wire bytes of a control frame. */
    public static byte[] ctrl(JSONObject o) {
        byte[] j = utf8(o.toString());
        byte[] f = new byte[5 + j.length];
        f[0] = (byte) T_CTRL;
        putInt(f, 1, j.length);
        System.arraycopy(j, 0, f, 5, j.length);
        return f;
    }

    /** Complete wire bytes of a VIDEO frame: type, length, pts_flags (u64), Annex-B payload. */
    public static byte[] video(boolean config, boolean key, long ptsUs, byte[] data, int off, int len) {
        byte[] f = new byte[13 + len];
        f[0] = (byte) T_VIDEO;
        putInt(f, 1, 8 + len);
        long flags = ptsUs & PTS_MASK;
        if (config) flags |= FLAG_CONFIG;
        if (key) flags |= FLAG_KEY;
        for (int i = 0; i < 8; i++) f[5 + i] = (byte) (flags >>> (56 - 8 * i));
        System.arraycopy(data, off, f, 13, len);
        return f;
    }

    /** Next frame of a known type (unknown types are skipped). Returns null at a clean EOF. */
    public static Frame read(DataInputStream in) throws IOException {
        while (true) {
            int t;
            try {
                t = in.readUnsignedByte();
            } catch (EOFException e) {
                return null;
            }
            int len = in.readInt();
            int limit = t == T_CTRL ? MAX_CTRL : MAX_FRAME;
            if (len < 0 || len > limit) throw new IOException("frame too large");
            byte[] p = new byte[len];
            in.readFully(p);
            if (t == T_CTRL || t == T_VIDEO) return new Frame(t, p, t == T_VIDEO, false, false);
        }
    }

    public static JSONObject parseCtrl(byte[] payload) throws IOException {
        try {
            JSONObject o = new JSONObject(new String(payload, StandardCharsets.UTF_8));
            if (!(o.opt("t") instanceof String)) throw new IOException("no t");
            return o;
        } catch (org.json.JSONException e) {
            throw new IOException("bad json");
        }
    }

    public static JSONObject msg(String t) {
        JSONObject o = new JSONObject();
        try { o.put("t", t); } catch (org.json.JSONException ignored) { }
        return o;
    }

    public static JSONObject error(String code, String text) {
        JSONObject o = msg("error");
        try { o.put("code", code).put("msg", text); } catch (org.json.JSONException ignored) { }
        return o;
    }

    /** Logs the fixed test vectors (same inputs as tests/fixtures/app_vectors.json) for a manual cross-check. */
    public static void logVectors() {
        byte[] fp = new byte[32], np = new byte[32], nd = new byte[32];
        for (int i = 0; i < 32; i++) { fp[i] = (byte) i; np[i] = (byte) (32 + i); nd[i] = (byte) (64 + i); }
        String did = "dddddddddddddddddddddddddddddddd", dev = "0123456789abcdef0123456789abcdef";
        byte[] sec = deriveSecret(fp, np, nd, did, dev);
        android.util.Log.i("PhoneCamProto", "commit=" + hex(sha256(nd)) + " sas=" + sas(fp, np, nd) + " secret=" + hex(sec)
                + " mac_d=" + macD(sec, did, dev, "11111111111111111111111111111111", "22222222222222222222222222222222", hex(fp))
                + " mac_p=" + macP(sec, did, dev, "11111111111111111111111111111111", "22222222222222222222222222222222", hex(fp)));
    }
}
