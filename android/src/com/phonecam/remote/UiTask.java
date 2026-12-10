package com.phonecam.remote;

import android.content.DialogInterface;
import android.view.View;
import android.widget.CompoundButton;

/** One class for every callback MainActivity needs (d8 34 cannot handle lambdas or inner classes). */
public final class UiTask implements Runnable, View.OnClickListener, CompoundButton.OnCheckedChangeListener,
        DialogInterface.OnClickListener {
    public static final int TOGGLE_PAUSE = 1;
    public static final int SWITCH_CAMERA = 2;
    public static final int AUTO = 3;
    public static final int SEND = 4;
    public static final int POLL_WORK = 5;
    public static final int POLL_DONE = 6;
    public static final int POST_WORK = 7;
    public static final int POST_DONE = 8;
    public static final int WIFI_START_STOP = 20;
    public static final int WIFI_PAIR = 21;
    public static final int WIFI_FORGET = 22;
    public static final int ALLOW = 23;
    public static final int DENY = 24;
    public static final int BATTERY_YES = 25;
    public static final int PAUSE_WIFI = 26;
    public static final int REFRESH = 30;
    public static final int ROTATE = 31;
    public static final int PREVIEW = 32;
    public static final int DETAILS = 33;

    private final MainActivity act;
    private final int op;
    private final String s;
    private final String s2;
    private final Api res;

    public UiTask(MainActivity act, int op) { this(act, op, null, null, null); }

    public UiTask(MainActivity act, int op, String s) { this(act, op, s, null, null); }

    public UiTask(MainActivity act, int op, String s, String s2) { this(act, op, s, s2, null); }

    public UiTask(MainActivity act, int op, Api res) { this(act, op, null, null, res); }

    private UiTask(MainActivity act, int op, String s, String s2, Api res) {
        this.act = act;
        this.op = op;
        this.s = s;
        this.s2 = s2;
        this.res = res;
    }

    private void dispatch() {
        switch (op) {
            case TOGGLE_PAUSE: act.togglePause(); break;
            case SWITCH_CAMERA: act.switchCamera(); break;
            case SEND: act.sendSeg(s, s2); break;
            case POLL_WORK: act.pollWork(); break;
            case POLL_DONE: act.pollDone(res); break;
            case POST_WORK: act.postWork(s, s2); break;
            case POST_DONE: act.postDone(res); break;
            case WIFI_START_STOP: act.wifiStartStop(); break;
            case WIFI_PAIR: act.wifiPair(); break;
            case WIFI_FORGET: act.wifiForget(s); break;
            case ALLOW: act.pairDecide(1); break;
            case DENY: act.pairDecide(2); break;
            case BATTERY_YES: act.openBatterySettings(); break;
            case PAUSE_WIFI: act.wifiPauseToggle(); break;
            case REFRESH: act.refreshWifiCard(); break;
            case ROTATE: act.rotate(); break;
            case PREVIEW: act.togglePreview(); break;
            case DETAILS: act.toggleDetails(); break;
            default: break;
        }
    }

    @Override public void run() { dispatch(); }

    @Override public void onClick(View v) { dispatch(); }

    @Override public void onClick(DialogInterface d, int which) { dispatch(); }

    @Override public void onCheckedChanged(CompoundButton b, boolean on) { act.onAuto(on); }
}
