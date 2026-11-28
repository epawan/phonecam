package com.phonecam.remote;

import android.app.Activity;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Remote control for the laptop's `phonecam` app.
 * The laptop runs `adb reverse tcp:7748 tcp:7748`, so 127.0.0.1:7748 here reaches it
 * over USB or wireless adb without knowing the laptop's IP.
 */
public class MainActivity extends Activity implements Runnable {
    private static final String BASE = "http://127.0.0.1:7748";
    private static final int POLL_MS = 2000;

    private static final int BG = Color.parseColor("#121417");
    private static final int CARD = Color.parseColor("#1E2227");
    private static final int ACCENT = Color.parseColor("#3D8BFD");
    private static final int TEXT = Color.parseColor("#E8EAED");
    private static final int MUTED = Color.parseColor("#9AA0A6");

    private final ExecutorService io = Executors.newSingleThreadExecutor();
    private final Handler ui = new Handler(Looper.getMainLooper());

    private TextView statusText, detailText;
    private Button powerBtn, camBtn, r720Btn, r1080Btn, f24Btn, f30Btn;
    private JSONObject last;
    private boolean polling;

    // The activity is its own status poller (no inner classes: d8 34 + javac 21 crash on them).
    @Override public void run() {
        if (!polling) return;
        request("GET", "/status", null);
        ui.postDelayed(this, POLL_MS);
    }

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        getWindow().setStatusBarColor(BG);
        getWindow().setNavigationBarColor(BG);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(BG);
        int pad = dp(20);
        root.setPadding(pad, dp(32), pad, pad);

        TextView title = new TextView(this);
        title.setText("PhoneCam");
        title.setTextColor(TEXT);
        title.setTextSize(28);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        root.addView(title);

        statusText = new TextView(this);
        statusText.setTextSize(18);
        statusText.setPadding(0, dp(8), 0, 0);
        root.addView(statusText);

        detailText = new TextView(this);
        detailText.setTextColor(MUTED);
        detailText.setTextSize(14);
        detailText.setPadding(0, dp(4), 0, dp(24));
        root.addView(detailText);

        powerBtn = bigButton("");
        powerBtn.setOnClickListener(v -> {
            if (last == null) return;
            send("paused", !last.optBoolean("paused"));
        });
        root.addView(powerBtn, fullWidth(dp(64)));

        root.addView(label("Camera"));
        camBtn = chip("Switch camera");
        camBtn.setOnClickListener(v -> switchCamera());
        root.addView(camBtn, fullWidth(dp(52)));

        root.addView(label("Resolution"));
        r720Btn = chip("720p");
        r1080Btn = chip("1080p");
        r720Btn.setOnClickListener(v -> send("res", "720p"));
        r1080Btn.setOnClickListener(v -> send("res", "1080p"));
        root.addView(row(r720Btn, r1080Btn));

        root.addView(label("Frame rate"));
        f24Btn = chip("24 fps");
        f30Btn = chip("30 fps");
        f24Btn.setOnClickListener(v -> send("fps", 24));
        f30Btn.setOnClickListener(v -> send("fps", 30));
        root.addView(row(f24Btn, f30Btn));

        setContentView(root);
        render(null, "Connecting to laptop…");
    }

    @Override protected void onResume() { super.onResume(); polling = true; ui.post(this); }
    @Override protected void onPause() { super.onPause(); polling = false; ui.removeCallbacks(this); }
    @Override protected void onDestroy() { super.onDestroy(); io.shutdownNow(); }

    /** Move to the next camera the laptop reported for this phone. */
    private void switchCamera() {
        if (last == null) return;
        JSONArray cams = last.optJSONArray("cameras");
        if (cams == null || cams.length() < 2) return;
        String cur = last.optString("camera");
        int i = 0;
        for (int k = 0; k < cams.length(); k++) {
            if (cur.equals(cams.optJSONObject(k).optString("id"))) { i = k; break; }
        }
        send("camera", cams.optJSONObject((i + 1) % cams.length()).optString("id"));
    }

    private static String cameraLabel(JSONObject s) {
        JSONArray cams = s.optJSONArray("cameras");
        String cur = s.optString("camera");
        if (cams != null) {
            for (int k = 0; k < cams.length(); k++) {
                JSONObject c = cams.optJSONObject(k);
                if (cur.equals(c.optString("id"))) return c.optString("label");
            }
        }
        return "Camera " + cur;
    }

    // ---------- networking ----------

    private void send(String key, Object value) {
        try {
            JSONObject body = new JSONObject();
            body.put(key, value);
            setButtonsEnabled(false);
            request("POST", "/set", body.toString());
        } catch (Exception ignored) { }
    }

    private void request(String method, String path, String body) {
        io.execute(() -> {
            JSONObject result = null;
            String error = null;
            HttpURLConnection c = null;
            try {
                c = (HttpURLConnection) new URL(BASE + path).openConnection();
                c.setConnectTimeout(1500);
                c.setReadTimeout(4000);
                c.setRequestMethod(method);
                if (body != null) {
                    byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
                    c.setDoOutput(true);
                    c.setRequestProperty("Content-Type", "application/json");
                    c.setFixedLengthStreamingMode(bytes.length);
                    try (OutputStream os = c.getOutputStream()) { os.write(bytes); }
                }
                int code = c.getResponseCode();
                InputStream in = code < 400 ? c.getInputStream() : c.getErrorStream();
                JSONObject json = new JSONObject(readAll(in));
                if (code < 400) result = json; else error = json.optString("error", "Error " + code);
            } catch (Exception e) {
                error = "Laptop not reachable.\nStart PhoneCam on the laptop and keep USB or Wireless debugging on.";
            } finally {
                if (c != null) c.disconnect();
            }
            final JSONObject r = result;
            final String err = error;
            ui.post(() -> render(r, err));
        });
    }

    private static String readAll(InputStream in) throws Exception {
        if (in == null) return "{}";
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] buf = new byte[1024];
        int n;
        while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
        return out.toString("UTF-8");
    }

    // ---------- UI ----------

    private void render(JSONObject s, String error) {
        boolean unreachable = s == null && (last == null || (error != null && error.startsWith("Laptop")));
        if (unreachable) {
            last = null;
            statusText.setText("Not connected");
            statusText.setTextColor(Color.parseColor("#F28B82"));
            detailText.setText(error);
            powerBtn.setText("Waiting for laptop…");
            setButtonsEnabled(false);
            return;
        }
        if (s == null) {  // laptop rejected a change: keep last state, show why
            detailText.setText(error);
            setButtonsEnabled(true);
            return;
        }
        last = s;
        String status = s.optString("status");
        boolean paused = s.optBoolean("paused");
        String via = s.optString("via", "");
        switch (status) {
            case "streaming":
                statusText.setText("● Camera on");
                statusText.setTextColor(Color.parseColor("#81C995"));
                break;
            case "paused":
                statusText.setText("❚❚ Paused");
                statusText.setTextColor(MUTED);
                break;
            default:
                statusText.setText("… " + capitalize(status));
                statusText.setTextColor(Color.parseColor("#FDD663"));
        }
        detailText.setText(cameraLabel(s) + " · " + s.optString("res") + " · "
                + s.optInt("fps") + " fps" + (via.isEmpty() || "null".equals(via) ? "" : " · via " + via));
        powerBtn.setText(paused ? "Turn camera on" : "Pause camera");

        JSONArray cams = s.optJSONArray("cameras");
        camBtn.setText((cams != null && cams.length() > 1 ? "Switch camera · now " : "Camera · ") + cameraLabel(s));
        select(camBtn, false);
        select(r720Btn, "720p".equals(s.optString("res")));
        select(r1080Btn, "1080p".equals(s.optString("res")));
        select(f24Btn, s.optInt("fps") == 24);
        select(f30Btn, s.optInt("fps") == 30);
        setButtonsEnabled(true);
    }

    private void setButtonsEnabled(boolean on) {
        for (Button b : new Button[]{powerBtn, camBtn, r720Btn, r1080Btn, f24Btn, f30Btn}) {
            b.setEnabled(on);
            b.setAlpha(on ? 1f : 0.5f);
        }
    }

    private void select(Button b, boolean selected) {
        b.setBackground(rounded(selected ? ACCENT : CARD));
        b.setTextColor(selected ? Color.WHITE : TEXT);
    }

    private Button bigButton(String text) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextSize(18);
        b.setTextColor(Color.WHITE);
        b.setBackground(rounded(ACCENT));
        return b;
    }

    private Button chip(String text) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextSize(16);
        b.setTextColor(TEXT);
        b.setBackground(rounded(CARD));
        return b;
    }

    private TextView label(String text) {
        TextView t = new TextView(this);
        t.setText(text);
        t.setTextColor(MUTED);
        t.setTextSize(13);
        t.setPadding(0, dp(20), 0, dp(8));
        return t;
    }

    private LinearLayout row(View a, View b) {
        LinearLayout r = new LinearLayout(this);
        r.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, dp(52), 1f);
        lp.setMarginEnd(dp(6));
        r.addView(a, lp);
        LinearLayout.LayoutParams lp2 = new LinearLayout.LayoutParams(0, dp(52), 1f);
        lp2.setMarginStart(dp(6));
        r.addView(b, lp2);
        return r;
    }

    private LinearLayout.LayoutParams fullWidth(int height) {
        return new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, height);
    }

    private GradientDrawable rounded(int color) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(color);
        d.setCornerRadius(dp(14));
        return d;
    }

    private int dp(int v) { return Math.round(v * getResources().getDisplayMetrics().density); }

    private static String capitalize(String s) {
        return s == null || s.isEmpty() ? "" : Character.toUpperCase(s.charAt(0)) + s.substring(1);
    }
}
