package com.phonecam.remote;

/** Pairing events for the UI. Called from network threads; implementers must post to the UI thread. */
public interface PairUi {
    void onPairRequest(String desktopName, String code, boolean compare);

    void onPairDone(boolean ok);
}
