package com.phonecam.remote;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;

/** Blocking JSON calls to the laptop control server. Call from a worker thread. */
public final class Api {
    public static final String BASE = "http://127.0.0.1:7748";
    public static final int UNREACHABLE = -1;

    public int code;          // HTTP status, or UNREACHABLE
    public JSONObject json;   // parsed body, may be null
    public String error;      // human text for failures

    private Api() { }

    /** 127.0.0.1 first (USB / adb reverse); over Wi-Fi the request goes through the authenticated app session. */
    public static Api call(String method, String path, String body) {
        Api r = direct(method, path, body);
        CamService s = CamService.instance;
        if (r.code == UNREACHABLE && s != null) {
            JSONObject res = s.tunnel(method, path, body);
            if (res != null) {
                Api t = new Api();
                t.code = res.optInt("code", 200);
                t.json = res.optJSONObject("body");
                if (t.code >= 400) t.error = t.json != null ? t.json.optString("error", "Error " + t.code) : "Error " + t.code;
                return t;
            }
        }
        return r;
    }

    private static Api direct(String method, String path, String body) {
        Api r = new Api();
        HttpURLConnection c = null;
        try {
            c = (HttpURLConnection) new URL(BASE + path).openConnection();
            c.setConnectTimeout(1200);
            c.setReadTimeout(4000);
            c.setRequestMethod(method);
            if (body != null) {
                byte[] b = body.getBytes(StandardCharsets.UTF_8);
                c.setDoOutput(true);
                c.setRequestProperty("Content-Type", "application/json");
                c.setFixedLengthStreamingMode(b.length);
                try (OutputStream os = c.getOutputStream()) { os.write(b); }
            }
            r.code = c.getResponseCode();
            InputStream in = r.code < 400 ? c.getInputStream() : c.getErrorStream();
            try {
                r.json = new JSONObject(readAll(in));
            } catch (Exception ignored) { }
            if (r.code >= 400) {
                r.error = r.json != null ? r.json.optString("error", "Error " + r.code) : "Error " + r.code;
            }
        } catch (Exception e) {
            r.code = UNREACHABLE;
            r.error = "unreachable";
        } finally {
            if (c != null) c.disconnect();
        }
        return r;
    }

    private static String readAll(InputStream in) throws Exception {
        if (in == null) return "{}";
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] buf = new byte[2048];
        int n;
        while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
        return out.toString("UTF-8");
    }
}
