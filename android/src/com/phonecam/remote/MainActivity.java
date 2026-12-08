package com.phonecam.remote;

import android.app.Activity;
import android.graphics.Color;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.View;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Switch;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.HashMap;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Remote for the laptop's `phonecam` daemon. The laptop runs `adb reverse tcp:7748 tcp:7748`,
 * so 127.0.0.1:7748 here reaches it over USB or wireless adb. Talks control API v2 and falls
 * back to v1 (/status, /set) when the laptop is older.
 *
 * No inner/anonymous classes and no R class: d8 34 + javac 21 crash on them. Resources are
 * looked up by name (see Ui.res); click handlers are lambdas.
 */
public class MainActivity extends Activity implements Runnable {
    private static final int POLL_MS = 1000;

    private static final int BG = Color.parseColor("#121316");
    private static final int CARD = Color.parseColor("#1C1E22");
    private static final int CARD_HI = Color.parseColor("#2A2D33");
    private static final int TEXT = Color.parseColor("#E8EAED");
    private static final int MUTED = Color.parseColor("#A4A8B0");
    private static final int GOOD = Color.parseColor("#34C759");
    private static final int WARN = Color.parseColor("#FFB020");
    private static final int ORANGE = Color.parseColor("#FF8A3D");
    private static final int BAD = Color.parseColor("#FF5A5F");
    private int accent = Color.parseColor("#4C8DF6");

    private final ExecutorService io = Executors.newSingleThreadExecutor();
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final HashMap<String, TextView[]> segs = new HashMap<>();
    private final HashMap<String, String[]> segVals = new HashMap<>();

    private JSONObject st;
    private boolean v1, polling, inFlight, updating;

    private LinearLayout content, empty;
    private TextView chip, subText, transportText, pauseLabel, camLabel;
    private ImageView transportIcon, pauseIcon;
    private View pauseBtn, camBtn;
    private TextView delayVal, fpsVal, stallVal, levelLine, reasonsText;
    private Sparkline spark;
    private TextView battText, tempText, thermBadge, capText;
    private ImageView boltIcon;
    private Switch autoSwitch;
    private LinearLayout manualBox;
    private TextView eventsText;
    private TextView emptyText;

    @Override public void run() {
        if (!polling) return;
        poll();
        ui.postDelayed(this, POLL_MS);
    }

    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        if (Build.VERSION.SDK_INT >= 31) {
            try { accent = getColor(android.R.color.system_accent1_400); } catch (Exception ignored) { }
        }
        ScrollView sv = new ScrollView(this);
        sv.setFillViewport(true);
        sv.setBackgroundColor(BG);
        LinearLayout root = col();
        int p = dp(16);
        root.setPadding(p, dp(20), p, dp(24));
        sv.addView(root);

        TextView title = Ui.text(this, "PhoneCam", 24, TEXT, true);
        title.setPadding(dp(4), 0, 0, dp(12));
        root.addView(title);

        // Empty state (laptop unreachable)
        empty = col();
        empty.setGravity(Gravity.CENTER);
        empty.setPadding(dp(24), dp(80), dp(24), dp(24));
        empty.addView(Ui.icon(this, "ic_link_off", 56, MUTED));
        emptyText = Ui.text(this, "", 15, MUTED, false);
        emptyText.setGravity(Gravity.CENTER);
        emptyText.setPadding(0, dp(16), 0, 0);
        empty.addView(emptyText);
        root.addView(empty);

        content = col();
        root.addView(content);
        buildHeader();
        buildActions();
        buildLink();
        buildPhone();
        buildQuality();
        buildEvents();

        setContentView(sv);
        showEmpty("Connecting to laptop...");
    }

    @Override protected void onResume() { super.onResume(); polling = true; ui.post(this); }
    @Override protected void onPause() { super.onPause(); polling = false; ui.removeCallbacks(this); }
    @Override protected void onDestroy() { super.onDestroy(); io.shutdownNow(); }

    // ---------- layout ----------

    private int dp(float v) { return Ui.dp(this, v); }

    private LinearLayout col() {
        LinearLayout l = new LinearLayout(this);
        l.setOrientation(LinearLayout.VERTICAL);
        return l;
    }

    private LinearLayout rowL() {
        LinearLayout l = new LinearLayout(this);
        l.setOrientation(LinearLayout.HORIZONTAL);
        l.setGravity(Gravity.CENTER_VERTICAL);
        return l;
    }

    private LinearLayout card() {
        LinearLayout c = col();
        c.setBackground(Ui.shape(this, CARD, 16));
        c.setPadding(dp(16), dp(14), dp(16), dp(14));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.bottomMargin = dp(12);
        content.addView(c, lp);
        return c;
    }

    private LinearLayout cardTitle(LinearLayout card, String icon, String text) {
        LinearLayout r = rowL();
        r.addView(Ui.icon(this, icon, 20, MUTED));
        TextView t = Ui.text(this, text, 13, MUTED, true);
        t.setPadding(dp(8), 0, 0, 0);
        r.addView(t);
        card.addView(r);
        return r;
    }

    private void buildHeader() {
        LinearLayout c = card();
        LinearLayout r = rowL();
        chip = Ui.text(this, "", 16, Color.BLACK, true);
        chip.setPadding(dp(14), dp(7), dp(14), dp(7));
        r.addView(chip);
        View sp = new View(this);
        r.addView(sp, new LinearLayout.LayoutParams(0, 1, 1f));
        transportIcon = Ui.icon(this, "ic_usb", 20, TEXT);
        r.addView(transportIcon);
        transportText = Ui.text(this, "", 14, TEXT, true);
        transportText.setPadding(dp(6), 0, 0, 0);
        r.addView(transportText);
        c.addView(r);
        subText = Ui.text(this, "", 13, MUTED, false);
        subText.setPadding(dp(2), dp(10), 0, 0);
        c.addView(subText);
    }

    private void buildActions() {
        LinearLayout r = rowL();
        r.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams rl = new LinearLayout.LayoutParams(-1, -2);
        rl.bottomMargin = dp(12);
        content.addView(r, rl);

        LinearLayout a = col();
        a.setGravity(Gravity.CENTER_HORIZONTAL);
        pauseBtn = circle(72);
        pauseIcon = Ui.icon(this, "ic_pause", 32, Color.WHITE);
        ((FrameLayout) pauseBtn).addView(pauseIcon, new FrameLayout.LayoutParams(dp(32), dp(32), Gravity.CENTER));
        pauseBtn.setContentDescription("Pause or resume camera");
        pauseBtn.setOnClickListener(v -> togglePause());
        a.addView(pauseBtn, new LinearLayout.LayoutParams(dp(72), dp(72)));
        pauseLabel = Ui.text(this, "Pause", 13, TEXT, false);
        pauseLabel.setPadding(0, dp(6), 0, 0);
        a.addView(pauseLabel);
        r.addView(a, new LinearLayout.LayoutParams(0, -2, 1f));

        LinearLayout b = col();
        b.setGravity(Gravity.CENTER_HORIZONTAL);
        camBtn = circle(56);
        ((FrameLayout) camBtn).addView(Ui.icon(this, "ic_switch_camera", 26, TEXT),
                new FrameLayout.LayoutParams(dp(26), dp(26), Gravity.CENTER));
        camBtn.setBackground(Ui.oval(CARD_HI));
        camBtn.setContentDescription("Switch camera");
        camBtn.setOnClickListener(v -> switchCamera());
        LinearLayout.LayoutParams cp = new LinearLayout.LayoutParams(dp(56), dp(56));
        cp.topMargin = dp(8);
        b.addView(camBtn, cp);
        camLabel = Ui.text(this, "Switch camera", 13, TEXT, false);
        camLabel.setPadding(0, dp(14), 0, 0);
        b.addView(camLabel);
        r.addView(b, new LinearLayout.LayoutParams(0, -2, 1f));
    }

    private FrameLayout circle(int sizeDp) {
        FrameLayout f = new FrameLayout(this);
        f.setBackground(Ui.oval(accent));
        f.setClickable(true);
        f.setMinimumWidth(dp(48));
        f.setMinimumHeight(dp(48));
        return f;
    }

    private void buildLink() {
        LinearLayout c = card();
        cardTitle(c, "ic_health", "LINK");
        LinearLayout r = rowL();
        r.setPadding(0, dp(10), 0, dp(6));
        delayVal = metric(r, "Network delay");
        fpsVal = metric(r, "FPS src > out");
        stallVal = metric(r, "Stalls / 5 s");
        c.addView(r);
        spark = new Sparkline(this, accent);
        spark.setContentDescription("Network delay history");
        c.addView(spark, new LinearLayout.LayoutParams(-1, dp(56)));
        levelLine = Ui.text(this, "", 13, TEXT, false);
        levelLine.setPadding(0, dp(10), 0, 0);
        c.addView(levelLine);
        reasonsText = Ui.text(this, "", 13, WARN, false);
        reasonsText.setPadding(0, dp(4), 0, 0);
        c.addView(reasonsText);
    }

    private TextView metric(LinearLayout row, String label) {
        LinearLayout m = col();
        TextView v = Ui.text(this, "-", 20, TEXT, true);
        m.addView(v);
        m.addView(Ui.text(this, label, 11, MUTED, false));
        row.addView(m, new LinearLayout.LayoutParams(0, -2, 1f));
        return v;
    }

    private void buildPhone() {
        LinearLayout c = card();
        cardTitle(c, "ic_battery", "PHONE");
        LinearLayout r = rowL();
        r.setPadding(0, dp(10), 0, 0);
        r.addView(Ui.icon(this, "ic_battery", 22, TEXT));
        battText = Ui.text(this, "-", 18, TEXT, true);
        battText.setPadding(dp(6), 0, 0, 0);
        r.addView(battText);
        boltIcon = Ui.icon(this, "ic_bolt", 18, GOOD);
        boltIcon.setVisibility(View.GONE);
        r.addView(boltIcon);
        View sp = new View(this);
        r.addView(sp, new LinearLayout.LayoutParams(0, 1, 1f));
        r.addView(Ui.icon(this, "ic_thermo", 22, TEXT));
        tempText = Ui.text(this, "-", 18, TEXT, true);
        tempText.setPadding(dp(4), 0, dp(8), 0);
        r.addView(tempText);
        thermBadge = Ui.text(this, "", 12, Color.BLACK, true);
        thermBadge.setPadding(dp(8), dp(3), dp(8), dp(3));
        r.addView(thermBadge);
        c.addView(r);
        capText = Ui.text(this, "", 13, WARN, false);
        capText.setPadding(0, dp(8), 0, 0);
        c.addView(capText);
    }

    private void buildQuality() {
        LinearLayout c = card();
        cardTitle(c, "ic_hd", "QUALITY");
        LinearLayout r = rowL();
        r.setPadding(0, dp(8), 0, 0);
        LinearLayout t = col();
        t.addView(Ui.text(this, "Auto quality", 16, TEXT, false));
        t.addView(Ui.text(this, "Lowers quality on a weak link, restores it later", 12, MUTED, false));
        r.addView(t, new LinearLayout.LayoutParams(0, -2, 1f));
        autoSwitch = new Switch(this);
        autoSwitch.setContentDescription("Auto quality");
        autoSwitch.setMinimumHeight(dp(48));
        autoSwitch.setOnCheckedChangeListener((v, on) -> {
            if (!updating) send("adaptive", on);
        });
        r.addView(autoSwitch);
        c.addView(r);

        manualBox = col();
        manualBox.addView(segLabel("Resolution (ceiling when Auto is on)"));
        manualBox.addView(seg("res", new String[]{"720p", "1080p"}, new String[]{"720p", "1080p"}));
        manualBox.addView(segLabel("Frame rate"));
        manualBox.addView(seg("fps", new String[]{"15", "24", "30"}, new String[]{"15", "24", "30"}));
        manualBox.addView(segLabel("Bitrate"));
        manualBox.addView(seg("bitrate", new String[]{"4M", "6M", "8M", "12M"}, new String[]{"4M", "6M", "8M", "12M"}));
        c.addView(manualBox);
    }

    private TextView segLabel(String s) {
        TextView t = Ui.text(this, s, 12, MUTED, false);
        t.setPadding(0, dp(12), 0, dp(6));
        return t;
    }

    private LinearLayout seg(String key, String[] labels, String[] vals) {
        LinearLayout r = rowL();
        TextView[] tv = new TextView[labels.length];
        for (int i = 0; i < labels.length; i++) {
            TextView t = Ui.text(this, labels[i], 14, TEXT, true);
            t.setGravity(Gravity.CENTER);
            t.setClickable(true);
            t.setContentDescription(key + " " + labels[i]);
            final String val = vals[i];
            t.setOnClickListener(v -> send(key, "fps".equals(key) ? (Object) Integer.valueOf(val) : val));
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, dp(48), 1f);
            if (i > 0) lp.setMarginStart(dp(6));
            r.addView(t, lp);
            tv[i] = t;
        }
        segs.put(key, tv);
        segVals.put(key, vals);
        return r;
    }

    private void buildEvents() {
        LinearLayout c = card();
        cardTitle(c, "ic_speed", "RECENT EVENTS");
        eventsText = Ui.text(this, "", 12, MUTED, false);
        eventsText.setPadding(0, dp(8), 0, 0);
        c.addView(eventsText);
    }

    // ---------- networking ----------

    private void poll() {
        if (inFlight) return;
        inFlight = true;
        io.execute(() -> {
            Api r = Api.call("GET", v1 ? "/status" : "/v2/status", null);
            if (!v1 && r.code == 404) {
                v1 = true;
                r = Api.call("GET", "/status", null);
            }
            final Api res = r;
            ui.post(() -> { inFlight = false; onStatus(res); });
        });
    }

    private void send(String key, Object value) {
        try {
            JSONObject body = new JSONObject();
            body.put(key, value);
            post(v1 ? "/set" : "/v2/set", body);
        } catch (Exception ignored) { }
    }

    private void action(String name) {
        try {
            if (v1) {
                JSONObject body = new JSONObject();
                body.put("paused", "pause".equals(name));
                post("/set", body);
            } else {
                JSONObject body = new JSONObject();
                body.put("action", name);
                post("/v2/action", body);
            }
        } catch (Exception ignored) { }
    }

    private void post(String path, JSONObject body) {
        io.execute(() -> {
            Api r = Api.call("POST", path, body.toString());
            ui.post(() -> {
                if (r.code == Api.UNREACHABLE) onStatus(r);
                else if (r.error != null) subText.setText(r.error);
                else poll();
            });
        });
    }

    private void togglePause() {
        if (st == null) return;
        action(st.optBoolean("paused") ? "resume" : "pause");
    }

    private void switchCamera() {
        if (st == null) return;
        JSONArray cams = st.optJSONArray("cameras");
        if (cams == null || cams.length() < 2) return;
        String cur = settings().optString("camera");
        int i = 0;
        for (int k = 0; k < cams.length(); k++) {
            if (cur.equals(cams.optJSONObject(k).optString("id"))) { i = k; break; }
        }
        send("camera", cams.optJSONObject((i + 1) % cams.length()).optString("id"));
    }

    // ---------- render ----------

    private JSONObject settings() {
        JSONObject s = st == null ? null : st.optJSONObject("settings");
        return s != null ? s : (st != null ? st : new JSONObject());
    }

    private static JSONObject obj(JSONObject o, String k) {
        JSONObject r = o.optJSONObject(k);
        return r != null ? r : new JSONObject();
    }

    private void showEmpty(String msg) {
        content.setVisibility(View.GONE);
        empty.setVisibility(View.VISIBLE);
        emptyText.setText(msg);
    }

    private void onStatus(Api r) {
        if (r.json == null || r.code >= 400) {
            st = null;
            showEmpty(r.code == Api.UNREACHABLE || r.json == null
                    ? "Laptop not reachable.\nStart PhoneCam on the laptop and keep USB or Wireless debugging on."
                    : r.error);
            return;
        }
        st = r.json;
        empty.setVisibility(View.GONE);
        content.setVisibility(View.VISIBLE);
        updating = true;
        try {
            render();
        } finally {
            updating = false;
        }
    }

    private void render() {
        JSONObject s = st;
        JSONObject health = obj(s, "health"), stream = obj(s, "stream"), out = obj(s, "output");
        JSONObject phone = obj(s, "phone"), set = settings(), tr = obj(s, "transport");
        String state = s.optString("state", s.optString("status"));
        boolean paused = s.optBoolean("paused") || "paused".equals(state);
        String hs = health.optString("status", "");
        String chipText;
        int chipColor;
        if (paused) { chipText = "Paused"; chipColor = MUTED; }
        else if ("waiting".equals(state) || "down".equals(hs)) { chipText = "Not connected"; chipColor = BAD; }
        else if ("reconnecting".equals(state) || "reconnecting".equals(hs)) { chipText = "Reconnecting"; chipColor = ORANGE; }
        else if ("starting".equals(state)) { chipText = "Starting"; chipColor = WARN; }
        else if ("hold".equals(out.optString("frame_source")) || "stalled".equals(hs)) { chipText = "Holding"; chipColor = ORANGE; }
        else if ("degraded".equals(hs)) { chipText = "Live"; chipColor = WARN; }
        else { chipText = "Live"; chipColor = GOOD; }
        chip.setText(chipText);
        chip.setTextColor(Color.BLACK);
        chip.setBackground(Ui.shape(this, chipColor, 20));

        String kind = tr.optString("kind", "");
        if (kind.isEmpty() || "null".equals(kind)) kind = s.optString("via", "").toLowerCase(Locale.ROOT);
        boolean usb = kind.equals("usb");
        transportIcon.setVisibility(kind.isEmpty() ? View.GONE : View.VISIBLE);
        Ui.setIcon(transportIcon, this, usb ? "ic_usb" : "ic_wifi");
        transportText.setText(kind.isEmpty() ? "" : (usb ? "USB" : "Wi-Fi"));
        String sub = cameraLabel();
        if (!stream.isNull("since_s")) sub += "  |  up " + dur(stream.optDouble("since_s"));
        subText.setText(sub);

        pauseBtn.setBackground(Ui.oval(paused ? GOOD : accent));
        Ui.setIcon(pauseIcon, this, paused ? "ic_play" : "ic_pause");
        pauseLabel.setText(paused ? "Resume" : "Pause");
        JSONArray cams = s.optJSONArray("cameras");
        boolean multi = cams != null && cams.length() > 1;
        camBtn.setAlpha(multi ? 1f : 0.4f);

        // link
        boolean v2 = !v1 && s.optJSONObject("health") != null;
        double p95 = health.optDouble("latency_ms_p95", Double.NaN);
        delayVal.setText(Double.isNaN(p95) ? "-" : Math.round(p95) + " ms");
        fpsVal.setText(v2 ? fmt(health.optDouble("fps_src", 0)) + " > " + fmt(health.optDouble("fps_out", 0)) : "-");
        stallVal.setText(v2 ? String.valueOf(health.optInt("stalls_5s", 0)) : "-");
        if (v2 && !paused && !Double.isNaN(p95)) spark.push((float) p95);
        if (v2 && stream.isNull("size")) {
            levelLine.setText("-");
        } else if (v2) {
            levelLine.setText(stream.optString("size") + "  |  " + stream.optInt("fps_target") + " fps  |  "
                    + stream.optString("bitrate") + "  |  level " + stream.optInt("level", 0)
                    + (stream.isNull("decoder") ? "" : "  |  " + stream.optString("decoder")));
        } else {
            levelLine.setText(set.optString("res") + "  |  " + set.optInt("fps") + " fps  |  "
                    + set.optString("bitrate") + "  (old desktop: limited info)");
        }
        reasonsText.setText(reasons(health.optJSONArray("reasons")));

        // phone
        boolean haveBatt = !phone.isNull("battery_pct");
        battText.setText(haveBatt ? phone.optInt("battery_pct") + "%" : "-");
        boltIcon.setVisibility(phone.optBoolean("charging") ? View.VISIBLE : View.GONE);
        tempText.setText(!phone.isNull("battery_temp_c") ? fmt(phone.optDouble("battery_temp_c")) + "°C" : "-");
        int th = phone.optInt("thermal_status", 0);
        double bt = phone.optDouble("battery_temp_c", 0);
        String badge; int bc;
        if (phone.isNull("thermal_status") && phone.isNull("battery_temp_c")) { badge = ""; bc = GOOD; }
        else if (th >= 4 || bt >= 48) { badge = "Overheating"; bc = BAD; }
        else if (th >= 3 || bt >= 45) { badge = "Hot"; bc = ORANGE; }
        else if (th >= 2 || bt >= 42) { badge = "Warm"; bc = WARN; }
        else { badge = "Cool"; bc = GOOD; }
        thermBadge.setVisibility(badge.isEmpty() ? View.GONE : View.VISIBLE);
        thermBadge.setText(badge);
        thermBadge.setBackground(Ui.shape(this, bc, 10));
        String capReason = stream.optString("cap_reason", "");
        String cap = "";
        if (!capReason.isEmpty() && !"null".equals(capReason)) {
            cap = "Quality limited: " + ("thermal".equals(capReason) ? "phone warm"
                    : capReason.startsWith("batt") ? "battery low" : capReason.replace('_', ' '));
        }
        capText.setText(cap);
        capText.setVisibility(cap.isEmpty() ? View.GONE : View.VISIBLE);

        // quality
        boolean auto = set.optBoolean("adaptive", false);
        autoSwitch.setChecked(auto);
        autoSwitch.setEnabled(!v1);
        autoSwitch.setAlpha(v1 ? 0.4f : 1f);
        for (String key : segs.keySet()) {
            TextView[] tv = segs.get(key);
            String[] vals = segVals.get(key);
            String cur = set.optString(key, "");
            for (int i = 0; i < tv.length; i++) {
                boolean on = vals[i].equals(cur);
                tv[i].setBackground(Ui.shape(this, on ? accent : CARD_HI, 12));
                tv[i].setTextColor(on ? Color.BLACK : TEXT);
            }
        }

        // events
        JSONArray ev = health.optJSONArray("events");
        StringBuilder sb = new StringBuilder();
        if (ev != null) {
            for (int i = Math.max(0, ev.length() - 5); i < ev.length(); i++) {
                JSONObject e = ev.optJSONObject(i);
                if (e == null) continue;
                String m = e.optString("msg", e.optString("code"));
                sb.append(sb.length() > 0 ? "\n" : "").append(m);
            }
        }
        eventsText.setText(sb.length() == 0 ? "Nothing to report" : sb.toString());
    }

    private String cameraLabel() {
        JSONArray cams = st.optJSONArray("cameras");
        String cur = settings().optString("camera");
        if (cams != null) {
            for (int k = 0; k < cams.length(); k++) {
                JSONObject c = cams.optJSONObject(k);
                if (c != null && cur.equals(c.optString("id"))) return c.optString("label");
            }
        }
        return "Camera " + cur;
    }

    private static String reasons(JSONArray a) {
        if (a == null || a.length() == 0) return "";
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < a.length(); i++) {
            String c = a.optString(i);
            String t;
            switch (c) {
                case "usb_lost": t = "USB cable lost, using Wi-Fi"; break;
                case "wifi_stalls": t = "Wi-Fi is stalling: try USB or move closer"; break;
                case "high_latency": t = "High network delay"; break;
                case "decoder_drops": t = "Laptop is dropping frames"; break;
                case "low_light": t = "Low light: add light or lower fps"; break;
                case "thermal": t = "Phone is warm"; break;
                case "battery_low": t = "Phone battery is low"; break;
                case "camera_busy": t = "Phone camera is busy"; break;
                case "frozen": t = "Video froze"; break;
                case "output_error": t = "Virtual camera error"; break;
                default: t = c.replace('_', ' ');
            }
            sb.append(sb.length() > 0 ? "\n" : "").append(t);
        }
        return sb.toString();
    }

    private static String fmt(double v) {
        return Math.abs(v - Math.rint(v)) < 0.05 ? String.valueOf(Math.round(v)) : String.format(Locale.ROOT, "%.1f", v);
    }

    private static String dur(double s) {
        long t = (long) s;
        if (t < 60) return t + "s";
        if (t < 3600) return (t / 60) + "m " + (t % 60) + "s";
        return (t / 3600) + "h " + ((t % 3600) / 60) + "m";
    }
}
