package com.phonecam.remote;

import android.content.Context;
import android.content.SharedPreferences;
import android.os.Build;

import org.json.JSONObject;

import java.security.SecureRandom;

/** SharedPreferences "phonecam_wifi": device id, display name, paired desktops and their secrets. */
public final class Store {
    private static SharedPreferences prefs;

    private Store() { }

    public static synchronized void init(Context c) {
        if (prefs == null) prefs = c.getApplicationContext().getSharedPreferences("phonecam_wifi", Context.MODE_PRIVATE);
    }

    public static synchronized String deviceId() {
        String id = prefs.getString("device_id", null);
        if (id == null) {
            byte[] b = new byte[16];
            new SecureRandom().nextBytes(b);
            id = Proto.hex(b);
            prefs.edit().putString("device_id", id).apply();
        }
        return id;
    }

    public static synchronized String name() {
        String n = prefs.getString("name", null);
        return n != null ? n : (Build.MODEL == null ? "Android" : Build.MODEL);
    }

    private static JSONObject desktops() {
        try {
            return new JSONObject(prefs.getString("desktops", "{}"));
        } catch (Exception e) {
            return new JSONObject();
        }
    }

    public static synchronized byte[] secretFor(String desktopId) {
        JSONObject d = desktops().optJSONObject(desktopId);
        if (d == null) return null;
        try {
            return Proto.unhex(d.optString("secret"));
        } catch (Exception e) {
            return null;
        }
    }

    public static synchronized void addDesktop(String desktopId, String name, byte[] secret) {
        JSONObject all = desktops();
        try {
            JSONObject d = new JSONObject();
            d.put("name", name).put("secret", Proto.hex(secret)).put("paired_at", System.currentTimeMillis() / 1000);
            all.put(desktopId, d);
            prefs.edit().putString("desktops", all.toString()).apply();
        } catch (Exception ignored) { }
    }

    public static synchronized void removeDesktop(String desktopId) {
        JSONObject all = desktops();
        all.remove(desktopId);
        prefs.edit().putString("desktops", all.toString()).apply();
    }

    /** [{id, name}] of paired desktops, for the UI. */
    public static synchronized String[][] pairedList() {
        JSONObject all = desktops();
        java.util.ArrayList<String[]> out = new java.util.ArrayList<>();
        java.util.Iterator<String> it = all.keys();
        while (it.hasNext()) {
            String id = it.next();
            JSONObject d = all.optJSONObject(id);
            out.add(new String[]{id, d == null ? id : d.optString("name", id)});
        }
        return out.toArray(new String[0][]);
    }

    public static synchronized boolean flag(String key) { return prefs.getBoolean(key, false); }

    public static synchronized void setFlag(String key, boolean v) { prefs.edit().putBoolean(key, v).apply(); }
}
