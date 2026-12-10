package com.phonecam.remote;

import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.os.BatteryManager;
import android.os.Build;
import android.os.PowerManager;

import org.json.JSONObject;

/** Battery and thermal state for the `status` message. No receiver class: the battery intent is sticky. */
public final class PhoneStatus {
    private PhoneStatus() { }

    public static JSONObject snapshot(Context c, boolean paused, int dropped, long bitrate) {
        JSONObject o = Proto.msg("status");
        try {
            Intent b = c.registerReceiver(null, new IntentFilter(Intent.ACTION_BATTERY_CHANGED));
            if (b != null) {
                int level = b.getIntExtra(BatteryManager.EXTRA_LEVEL, -1);
                int scale = b.getIntExtra(BatteryManager.EXTRA_SCALE, 100);
                o.put("battery_pct", level < 0 ? JSONObject.NULL : (Object) Integer.valueOf(level * 100 / Math.max(1, scale)));
                o.put("charging", b.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) != 0);
                int t = b.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, Integer.MIN_VALUE);
                o.put("battery_temp_c", t == Integer.MIN_VALUE ? JSONObject.NULL : (Object) Double.valueOf(t / 10.0));
            }
            Object th = JSONObject.NULL;
            if (Build.VERSION.SDK_INT >= 29) {
                PowerManager pm = (PowerManager) c.getSystemService(Context.POWER_SERVICE);
                if (pm != null) th = Integer.valueOf(pm.getCurrentThermalStatus());
            }
            o.put("thermal_status", th);
            o.put("paused", paused);
            o.put("dropped", dropped);
            o.put("bitrate", bitrate);
        } catch (Exception ignored) { }
        return o;
    }
}
