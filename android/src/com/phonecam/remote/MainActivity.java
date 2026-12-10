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
 * Main screen: one status line, the big actions (Wi-Fi camera, Pause, Switch, Rotate, Preview) and a
 * collapsible Details section with the numbers (link, phone, quality, events, pairing).
 *
 * No inner/anonymous classes, lambdas or R class: d8 34 + javac 21 crash on them. Resources are
 * looked up by name (see Ui.res); every callback is a top-level class (UiTask, UiPost, PreviewCb).
 */
public class MainActivity extends Activity implements Runnable, PairUi {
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

    private LinearLayout content, details;
    private TextView statusLine, subText, pauseLabel, camLabel, rotateLabel, previewLabel, detailsToggle;
    private View statusDot;
    private ImageView pauseIcon;
    private View pauseBtn, camBtn, rotateBtn, previewBtn;
    private FrameLayout previewBox;
    private android.view.TextureView previewView;
    private TextView previewNote;
    private boolean resumed;
    private TextView delayVal, fpsVal, stallVal, levelLine, reasonsText;
    private Sparkline spark;
    private TextView battText, tempText, thermBadge, capText;
    private ImageView boltIcon;
    private Switch autoSwitch;
    private LinearLayout manualBox;
    private TextView eventsText;

    @Override public void run() {
        if (!polling) return;
        poll();
        refreshWifiCard();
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

        Store.init(this);
        TextView title = Ui.text(this, "PhoneCam", 24, TEXT, true);
        title.setPadding(dp(4), 0, 0, dp(12));
        root.addView(title);

        buildHero(root);
        buildPreview(root);
        buildPrimary(root);
        buildActions(root);

        detailsToggle = Ui.text(this, "", 15, accent, true);
        detailsToggle.setGravity(Gravity.CENTER);
        detailsToggle.setMinimumHeight(dp(48));
        detailsToggle.setClickable(true);
        detailsToggle.setContentDescription("Show or hide details");
        detailsToggle.setOnClickListener(new UiTask(this, UiTask.DETAILS));
        root.addView(detailsToggle, new LinearLayout.LayoutParams(-1, -2));

        details = col();
        details.setPadding(0, dp(8), 0, 0);
        root.addView(details);
        buildWifiCard(details);
        content = col();
        details.addView(content);
        buildLink();
        buildPhone();
        buildQuality();
        buildEvents();
        showDetails(Store.flag("details"));

        setContentView(sv);
        showEmpty();
    }

    @Override protected void onResume() {
        super.onResume();
        resumed = true;
        polling = true;
        ui.post(this);
        Store.init(this);
        CamService s = CamService.instance;
        if (s != null) s.ui = this;
        refreshWifiCard();
    }

    @Override protected void onPause() {
        super.onPause();
        resumed = false;
        polling = false;
        ui.removeCallbacks(this);
        CamService s = CamService.instance;
        if (s != null) {
            s.setPreview(null);         // preview only while the app is visible
            if (s.ui == this) s.ui = null;
        }
    }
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

    private LinearLayout card() { return cardIn(content); }

    private LinearLayout cardIn(LinearLayout parent) {
        LinearLayout c = col();
        c.setBackground(Ui.shape(this, CARD, 16));
        c.setPadding(dp(16), dp(14), dp(16), dp(14));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.bottomMargin = dp(12);
        parent.addView(c, lp);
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

    private void buildHero(LinearLayout root) {
        LinearLayout c = cardIn(root);
        LinearLayout r = rowL();
        statusDot = new View(this);
        statusDot.setBackground(Ui.oval(MUTED));
        LinearLayout.LayoutParams dl = new LinearLayout.LayoutParams(dp(12), dp(12));
        dl.setMarginEnd(dp(10));
        r.addView(statusDot, dl);
        statusLine = Ui.text(this, "", 20, TEXT, true);
        r.addView(statusLine, new LinearLayout.LayoutParams(0, -2, 1f));
        c.addView(r);
        subText = Ui.text(this, "", 13, MUTED, false);
        subText.setPadding(dp(22), dp(6), 0, 0);
        c.addView(subText);
    }

    private void buildPreview(LinearLayout root) {
        previewBox = new FrameLayout(this);
        previewBox.setBackground(Ui.shape(this, CARD, 16));
        previewBox.setPadding(dp(12), dp(12), dp(12), dp(12));
        previewNote = Ui.text(this, "", 14, MUTED, false);
        previewNote.setGravity(Gravity.CENTER);
        previewNote.setMinimumHeight(dp(64));
        previewBox.addView(previewNote, new FrameLayout.LayoutParams(-1, -2, Gravity.CENTER));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.bottomMargin = dp(12);
        root.addView(previewBox, lp);
        previewBox.setVisibility(View.GONE);
    }

    private void buildPrimary(LinearLayout root) {
        wifiBtn = button("Start Wi-Fi camera", new UiTask(this, UiTask.WIFI_START_STOP));
        wifiBtn.setTextSize(16);
        wifiBtn.setMinimumHeight(dp(56));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.bottomMargin = dp(16);
        root.addView(wifiBtn, lp);
    }

    private void buildActions(LinearLayout root) {
        LinearLayout r = rowL();
        r.setGravity(Gravity.TOP);
        LinearLayout.LayoutParams rl = new LinearLayout.LayoutParams(-1, -2);
        rl.bottomMargin = dp(8);
        root.addView(r, rl);

        pauseBtn = circle();
        pauseIcon = Ui.icon(this, "ic_pause", 28, Color.WHITE);
        ((FrameLayout) pauseBtn).addView(pauseIcon, new FrameLayout.LayoutParams(dp(28), dp(28), Gravity.CENTER));
        pauseBtn.setContentDescription("Pause or resume camera");
        pauseBtn.setOnClickListener(new UiTask(this, UiTask.TOGGLE_PAUSE));
        pauseLabel = action(r, pauseBtn, "Pause");

        camBtn = circle();
        ((FrameLayout) camBtn).addView(Ui.icon(this, "ic_switch_camera", 26, TEXT),
                new FrameLayout.LayoutParams(dp(26), dp(26), Gravity.CENTER));
        camBtn.setBackground(Ui.oval(CARD_HI));
        camBtn.setContentDescription("Switch camera");
        camBtn.setOnClickListener(new UiTask(this, UiTask.SWITCH_CAMERA));
        camLabel = action(r, camBtn, "Switch");

        rotateBtn = circle();
        ((FrameLayout) rotateBtn).addView(Ui.icon(this, "ic_rotate", 26, TEXT),
                new FrameLayout.LayoutParams(dp(26), dp(26), Gravity.CENTER));
        rotateBtn.setBackground(Ui.oval(CARD_HI));
        rotateBtn.setContentDescription("Rotate the picture by 90 degrees");
        rotateBtn.setOnClickListener(new UiTask(this, UiTask.ROTATE));
        rotateLabel = action(r, rotateBtn, "Rotate");

        previewBtn = circle();
        ((FrameLayout) previewBtn).addView(Ui.icon(this, "ic_eye", 26, TEXT),
                new FrameLayout.LayoutParams(dp(26), dp(26), Gravity.CENTER));
        previewBtn.setContentDescription("Show or hide the camera preview");
        previewBtn.setOnClickListener(new UiTask(this, UiTask.PREVIEW));
        previewLabel = action(r, previewBtn, "Preview");
    }

    private TextView action(LinearLayout row, View btn, String label) {
        LinearLayout a = col();
        a.setGravity(Gravity.CENTER_HORIZONTAL);
        a.addView(btn, new LinearLayout.LayoutParams(dp(60), dp(60)));
        TextView t = Ui.text(this, label, 13, TEXT, false);
        t.setGravity(Gravity.CENTER);
        t.setPadding(0, dp(6), 0, 0);
        a.addView(t);
        row.addView(a, new LinearLayout.LayoutParams(0, -2, 1f));
        return t;
    }

    private FrameLayout circle() {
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
        autoSwitch.setOnCheckedChangeListener(new UiTask(this, UiTask.AUTO));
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
            t.setOnClickListener(new UiTask(this, UiTask.SEND, key, val));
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

    // ---------- Wi-Fi camera (PhoneCam app streams by itself) ----------

    private LinearLayout wifiBox, pairedBox;
    private TextView wifiState, wifiBtn, wifiPairBtn;
    private android.app.Dialog pairDialog;

    private TextView button(String label, UiTask t) {
        TextView b = Ui.text(this, label, 14, Color.BLACK, true);
        b.setGravity(Gravity.CENTER);
        b.setPadding(dp(14), 0, dp(14), 0);
        b.setMinimumHeight(dp(48));
        b.setBackground(Ui.shape(this, accent, 12));
        b.setClickable(true);
        b.setOnClickListener(t);
        return b;
    }

    private void buildWifiCard(LinearLayout root) {
        wifiBox = cardIn(root);
        cardTitle(wifiBox, "ic_wifi", "WI-FI CAMERA AND PAIRED COMPUTERS");
        wifiState = Ui.text(this, "", 14, TEXT, false);
        wifiState.setPadding(0, dp(10), 0, dp(8));
        wifiBox.addView(wifiState);
        wifiPairBtn = button("Pair new computer", new UiTask(this, UiTask.WIFI_PAIR));
        wifiBox.addView(wifiPairBtn, new LinearLayout.LayoutParams(-1, -2));
        pairedBox = col();
        pairedBox.setPadding(0, dp(10), 0, 0);
        wifiBox.addView(pairedBox);
    }

    void refreshWifiCard() {
        if (wifiBox == null) return;
        Store.init(this);
        CamService s = CamService.instance;
        boolean on = s != null;
        wifiBtn.setText(on ? "Stop Wi-Fi camera" : "Start Wi-Fi camera");
        wifiState.setText(on ? (s.pairOpen() ? "Pairing is open. Select Pair next to this phone on your computer."
                : s.stateText()) : "Off. Tap Start, then connect this phone in the desktop app.");
        wifiPairBtn.setAlpha(on ? 1f : 0.4f);
        wifiBtn.setBackground(Ui.shape(this, on ? CARD_HI : accent, 12));
        wifiBtn.setTextColor(on ? TEXT : Color.BLACK);
        renderTop();
        refreshPreview();
        String[][] paired = Store.pairedList();
        pairedBox.removeAllViews();
        for (String[] p : paired) {
            LinearLayout row = rowL();
            TextView n = Ui.text(this, p[1], 14, TEXT, false);
            row.addView(n, new LinearLayout.LayoutParams(0, dp(44), 1f));
            TextView f = Ui.text(this, "Forget", 13, accent, true);
            f.setClickable(true);
            f.setPadding(dp(12), 0, dp(4), 0);
            f.setOnClickListener(new UiTask(this, UiTask.WIFI_FORGET, p[0]));
            row.addView(f);
            pairedBox.addView(row);
        }
    }

    void wifiStartStop() {
        if (CamService.instance != null) {
            stopService(new android.content.Intent(this, CamService.class));
            ui.postDelayed(new UiTask(this, UiTask.REFRESH), 300);
            return;
        }
        java.util.ArrayList<String> need = new java.util.ArrayList<>();
        if (checkSelfPermission(android.Manifest.permission.CAMERA) != android.content.pm.PackageManager.PERMISSION_GRANTED)
            need.add(android.Manifest.permission.CAMERA);
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission("android.permission.POST_NOTIFICATIONS")
                != android.content.pm.PackageManager.PERMISSION_GRANTED)
            need.add("android.permission.POST_NOTIFICATIONS");
        if (need.isEmpty()) startWifiService();
        else requestPermissions(need.toArray(new String[0]), 77);
    }

    @Override public void onRequestPermissionsResult(int code, String[] perms, int[] results) {
        super.onRequestPermissionsResult(code, perms, results);
        if (code != 77) return;
        if (checkSelfPermission(android.Manifest.permission.CAMERA) == android.content.pm.PackageManager.PERMISSION_GRANTED) {
            startWifiService();
        } else {
            wifiState.setText("Camera permission is needed to stream over Wi-Fi.");
            subText.setText("Camera permission is needed to stream over Wi-Fi.");
        }
    }

    private void startWifiService() {
        startForegroundService(new android.content.Intent(this, CamService.class));
        ui.postDelayed(new UiTask(this, UiTask.REFRESH), 500);
        if (!Store.flag("battery_prompted")) {
            Store.setFlag("battery_prompted", true);
            android.os.PowerManager pm = (android.os.PowerManager) getSystemService(POWER_SERVICE);
            if (!pm.isIgnoringBatteryOptimizations(getPackageName())) {
                new android.app.AlertDialog.Builder(this)
                        .setTitle("Keep streaming with the screen off?")
                        .setMessage("Some phones stop background apps. Allow PhoneCam to ignore battery optimisation.")
                        .setPositiveButton("Open settings", new UiTask(this, UiTask.BATTERY_YES))
                        .setNegativeButton("Not now", null).show();
            }
        }
    }

    void openBatterySettings() {
        startActivity(new android.content.Intent(android.provider.Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS));
    }

    void wifiPair() {
        CamService s = CamService.instance;
        if (s == null) {
            wifiState.setText("Start Wi-Fi camera first, then tap Pair new computer.");
            showDetails(true);
            return;
        }
        s.ui = this;
        s.openPairing();
        refreshWifiCard();
    }

    void wifiPauseToggle() {
        CamService s = CamService.instance;
        if (s != null) s.setPaused(!s.isPaused());
        refreshWifiCard();
    }

    void wifiForget(String id) {
        Store.removeDesktop(id);
        refreshWifiCard();
    }

    void pairDecide(int d) {
        CamService s = CamService.instance;
        if (s != null) s.pairDecide(d);
        if (pairDialog != null) { pairDialog.dismiss(); pairDialog = null; }
    }

    @Override public void onPairRequest(String desktopName, String code, boolean compare) {
        UiPost.post(this, new UiPost(this, UiPost.PAIR_REQUEST, desktopName, code, compare));
    }

    @Override public void onPairDone(boolean ok) {
        UiPost.post(this, new UiPost(this, UiPost.PAIR_DONE, null, null, ok));
    }

    void showPairDialog(String name, String code, boolean compare) {
        if (isFinishing() || isDestroyed()) return;
        if (pairDialog != null) pairDialog.dismiss();
        pairDialog = new android.app.Dialog(this);
        pairDialog.requestWindowFeature(android.view.Window.FEATURE_NO_TITLE);
        pairDialog.setCancelable(false);

        LinearLayout sheet = col();
        sheet.setBackground(Ui.shape(this, CARD, 24));
        sheet.setPadding(dp(24), dp(22), dp(24), dp(20));
        sheet.addView(Ui.text(this, "Connect to " + (name.isEmpty() ? "your computer" : name) + "?", 22, TEXT, true));

        TextView hint = Ui.text(this, compare
                ? "Check that this number matches the one on your computer."
                : "Enter this number on your computer, then tap Allow.", 15, MUTED, false);
        hint.setPadding(0, dp(8), 0, dp(18));
        sheet.addView(hint);

        TextView digits = Ui.text(this, code, 32, TEXT, true);
        digits.setGravity(Gravity.CENTER);
        digits.setTypeface(android.graphics.Typeface.MONOSPACE, android.graphics.Typeface.BOLD);
        digits.setLetterSpacing(0.12f);
        digits.setPadding(dp(10), dp(12), dp(10), dp(12));
        digits.setBackground(Ui.shape(this, CARD_HI, 14));
        sheet.addView(digits, new LinearLayout.LayoutParams(-1, -2));

        LinearLayout actions = rowL();
        actions.setPadding(0, dp(20), 0, 0);
        TextView deny = button("Deny", new UiTask(this, UiTask.DENY));
        deny.setTextColor(TEXT);
        deny.setBackground(Ui.shape(this, CARD_HI, 12));
        actions.addView(deny, new LinearLayout.LayoutParams(0, -2, 1));
        LinearLayout.LayoutParams allowParams = new LinearLayout.LayoutParams(0, -2, 1);
        allowParams.setMarginStart(dp(10));
        actions.addView(button("Allow", new UiTask(this, UiTask.ALLOW)), allowParams);
        sheet.addView(actions);

        pairDialog.setContentView(sheet);
        android.view.Window window = pairDialog.getWindow();
        window.setBackgroundDrawableResource(android.R.color.transparent);
        pairDialog.show();
        window.setLayout(Math.min(dp(420), getResources().getDisplayMetrics().widthPixels - dp(32)), -2);
    }

    void pairDone(boolean ok) {
        if (pairDialog != null) { pairDialog.dismiss(); pairDialog = null; }
        wifiState.setText(ok ? "Paired." : "Pairing ended.");
        refreshWifiCard();
    }

    // ---------- networking ----------

    private void poll() {
        if (inFlight) return;
        inFlight = true;
        io.execute(new UiTask(this, UiTask.POLL_WORK));
    }

    void pollWork() {
        Api r = Api.call("GET", v1 ? "/status" : "/v2/status", null);
        if (!v1 && r.code == 404) {
            v1 = true;
            r = Api.call("GET", "/status", null);
        }
        ui.post(new UiTask(this, UiTask.POLL_DONE, r));
    }

    void pollDone(Api res) {
        inFlight = false;
        onStatus(res);
    }

    void onAuto(boolean on) {
        if (!updating) send("adaptive", on);
    }

    void sendSeg(String key, String val) {
        send(key, "fps".equals(key) ? (Object) Integer.valueOf(val) : val);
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
        io.execute(new UiTask(this, UiTask.POST_WORK, path, body.toString()));
    }

    void postWork(String path, String body) {
        ui.post(new UiTask(this, UiTask.POST_DONE, Api.call("POST", path, body)));
    }

    void postDone(Api r) {
        if (r.code == Api.UNREACHABLE) onStatus(r);
        else if (r.error != null) subText.setText(r.error);
        else poll();
    }

    /** Pause/Resume: the phone's own Wi-Fi stream when it has one, else the desktop (USB). */
    void togglePause() {
        CamService s = CamService.instance;
        if (s != null && (s.hasSession() || st == null)) {
            wifiPauseToggle();
            return;
        }
        if (st == null) return;
        action(st.optBoolean("paused") ? "resume" : "pause");
    }

    private int rotation() {
        int r = settings().optInt("rotation", 0);
        return r == 90 || r == 180 || r == 270 ? r : 0;
    }

    /** 0 -> 90 -> 180 -> 270: applied on the computer, so it works for USB and Wi-Fi alike. */
    void rotate() {
        if (st == null || v1) return;
        send("rotation", (rotation() + 90) % 360);
    }

    void togglePreview() {
        Store.setFlag("preview", !Store.flag("preview"));
        refreshPreview();
    }

    void toggleDetails() {
        boolean on = details.getVisibility() != View.VISIBLE;
        Store.setFlag("details", on);
        showDetails(on);
    }

    private void showDetails(boolean on) {
        details.setVisibility(on ? View.VISIBLE : View.GONE);
        detailsToggle.setText(on ? "Hide details  \u25B4" : "Details  \u25BE");
    }

    /** Live preview only for the phone's own Wi-Fi stream, only while visible; off by default (battery). */
    void refreshPreview() {
        if (previewBox == null) return;
        boolean on = Store.flag("preview");
        previewBtn.setBackground(Ui.oval(on ? accent : CARD_HI));
        previewLabel.setText(on ? "Preview on" : "Preview");
        CamService s = CamService.instance;
        int[] size = s == null ? null : s.captureSize();
        if (!on || size == null || !resumed) {
            if (s != null) s.setPreview(null);
            if (previewView != null) previewView.setVisibility(View.GONE);
        }
        if (!on) { previewBox.setVisibility(View.GONE); return; }
        previewBox.setVisibility(View.VISIBLE);
        if (size == null) {
            previewNote.setVisibility(View.VISIBLE);
            previewNote.setText(st != null && (s == null || !s.hasSession())
                    ? "Preview is available in the desktop app while using USB"
                    : "Preview shows here while the Wi-Fi camera is streaming");
            return;
        }
        previewNote.setVisibility(View.GONE);
        if (previewView == null) {
            previewView = new android.view.TextureView(this);
            previewView.setSurfaceTextureListener(new PreviewCb(this));
            previewView.setContentDescription("Camera preview");
            previewBox.addView(previewView, new FrameLayout.LayoutParams(1, 1, Gravity.CENTER));
        }
        // portrait activity: the camera's landscape buffer is shown upright, so the box is tall
        int boxW = Math.min(getResources().getDisplayMetrics().widthPixels - dp(56), dp(260));
        int lw = Math.max(size[0], size[1]), sh = Math.min(size[0], size[1]);
        FrameLayout.LayoutParams lp = (FrameLayout.LayoutParams) previewView.getLayoutParams();
        int want = boxW * lw / sh;
        if (lp.width != boxW || lp.height != want) {
            lp.width = boxW;
            lp.height = want;
            previewView.setLayoutParams(lp);
        }
        previewView.setVisibility(View.VISIBLE);
        if (resumed && previewView.isAvailable()) s.setPreview(previewView.getSurfaceTexture());
    }

    /** The one big status line, its dot, the hint under it and the action buttons. */
    private void renderTop() {
        if (statusLine == null) return;
        CamService s = CamService.instance;
        String line, sub = "";
        int color;
        boolean paused, canPause;
        if (s != null && s.hasSession()) {
            paused = s.isPaused();
            canPause = true;
            if (paused) { line = "Paused"; color = MUTED; sub = "Camera is off until you tap Resume"; }
            else if (s.busy()) { line = s.stateText(); color = GOOD; }
            else { line = "Connecting to computer"; color = WARN; }
        } else if (st != null) {
            JSONObject health = obj(st, "health"), stream = obj(st, "stream"), out = obj(st, "output"), tr = obj(st, "transport");
            String state = st.optString("state", st.optString("status"));
            String hs = health.optString("status", "");
            paused = st.optBoolean("paused") || "paused".equals(state);
            canPause = true;
            String kind = tr.optString("kind", "");
            if (kind.isEmpty() || "null".equals(kind)) kind = st.optString("via", "").toLowerCase(Locale.ROOT);
            String via = kind.equals("usb") ? "USB" : kind.isEmpty() ? "" : "Wi-Fi";
            if (paused) { line = "Paused"; color = MUTED; }
            else if ("waiting".equals(state) || "down".equals(hs)) { line = "Waiting for camera"; color = WARN; }
            else if ("reconnecting".equals(state) || "reconnecting".equals(hs)) { line = "Reconnecting"; color = ORANGE; }
            else if ("starting".equals(state)) { line = "Starting"; color = WARN; }
            else if ("hold".equals(out.optString("frame_source")) || "stalled".equals(hs)) { line = "Holding last picture"; color = ORANGE; }
            else {
                String size = stream.optString("size", "");
                int x = size.indexOf('x');
                String q = x > 0 ? size.substring(x + 1) + "p" + (stream.optInt("fps_target", 0) > 0 ? stream.optInt("fps_target") : "") : "";
                line = "Streaming to computer" + (via.isEmpty() ? "" : " \u00b7 " + via) + (q.isEmpty() ? "" : " \u00b7 " + q);
                color = "degraded".equals(hs) ? WARN : GOOD;
            }
            sub = cameraLabel();
            if (rotation() != 0) sub += "  |  rotated " + rotation() + "\u00b0";
            String why = reasons(health.optJSONArray("reasons"));
            if (!why.isEmpty()) sub += "\n" + why.split("\n")[0];
        } else {
            paused = false;
            canPause = false;
            line = "Waiting for computer";
            color = MUTED;
            if (s != null) sub = s.pairOpen() ? "Pairing is open. Select Pair next to this phone on your computer."
                    : s.stateText() + ". Connect this phone in the desktop app.";
            else sub = "Tap Start Wi-Fi camera, or plug in USB with PhoneCam running on the computer.";
        }
        statusLine.setText(line);
        statusDot.setBackground(Ui.oval(color));
        subText.setText(sub);
        subText.setVisibility(sub.isEmpty() ? View.GONE : View.VISIBLE);

        pauseBtn.setBackground(Ui.oval(paused ? GOOD : accent));
        pauseBtn.setAlpha(canPause ? 1f : 0.4f);
        Ui.setIcon(pauseIcon, this, paused ? "ic_play" : "ic_pause");
        pauseLabel.setText(paused ? "Resume" : "Pause");
        JSONArray cams = st == null ? null : st.optJSONArray("cameras");
        camBtn.setAlpha(cams != null && cams.length() > 1 ? 1f : 0.4f);
        boolean canRotate = st != null && !v1;
        rotateBtn.setAlpha(canRotate ? 1f : 0.4f);
        rotateLabel.setText(canRotate && rotation() != 0 ? "Rotate " + rotation() + "\u00b0" : "Rotate");
    }

    void switchCamera() {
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

    private void showEmpty() {
        content.setVisibility(View.GONE);
        renderTop();
    }

    private void onStatus(Api r) {
        if (r.json == null || r.code >= 400) {
            st = null;
            showEmpty();
            if (r.json != null && r.error != null) subText.setText(r.error);
            return;
        }
        st = r.json;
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
        renderTop();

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
