package com.phonecam.remote;

import android.app.Activity;

/** Carries one event to the UI thread (no lambda, no anonymous class). */
public final class UiPost implements Runnable {
    public static final int PAIR_REQUEST = 1;
    public static final int PAIR_DONE = 2;
    public static final int STATE = 3;

    private final MainActivity act;
    private final int kind;
    private final String a;
    private final String b;
    private final boolean ok;

    public UiPost(MainActivity act, int kind, String a, String b, boolean ok) {
        this.act = act;
        this.kind = kind;
        this.a = a;
        this.b = b;
        this.ok = ok;
    }

    public static void post(Activity act, UiPost p) {
        act.runOnUiThread(p);
    }

    @Override public void run() {
        if (kind == PAIR_REQUEST) act.showPairDialog(a, b, ok);
        else if (kind == PAIR_DONE) act.pairDone(ok);
        else act.refreshWifiCard();
    }
}
