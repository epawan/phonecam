package com.phonecam.remote;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** Lets the desktop (via `adb shell am broadcast`) learn this phone's PhoneCam device id. */
public class IdReceiver extends BroadcastReceiver {
    @Override public void onReceive(Context c, Intent i) {
        Store.init(c);
        setResultData(Store.deviceId());
    }
}
