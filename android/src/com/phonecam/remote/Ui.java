package com.phonecam.remote;

import android.content.Context;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.view.Gravity;
import android.widget.ImageView;
import android.widget.TextView;

import java.util.HashMap;

/** Small view helpers. Icons are looked up by name (no generated R class). */
public final class Ui {
    private static final HashMap<String, Integer> IDS = new HashMap<>();

    private Ui() { }

    public static int dp(Context c, float v) {
        return Math.round(v * c.getResources().getDisplayMetrics().density);
    }

    public static int res(Context c, String type, String name) {
        String key = type + "/" + name;
        Integer id = IDS.get(key);
        if (id == null) {
            id = c.getResources().getIdentifier(name, type, c.getPackageName());
            IDS.put(key, id);
        }
        return id;
    }

    public static ImageView icon(Context c, String name, int sizeDp, int color) {
        ImageView v = new ImageView(c);
        v.setImageResource(res(c, "drawable", name));
        v.setColorFilter(color);
        v.setScaleType(ImageView.ScaleType.FIT_CENTER);
        int s = dp(c, sizeDp);
        v.setLayoutParams(new android.widget.LinearLayout.LayoutParams(s, s));
        return v;
    }

    public static void setIcon(ImageView v, Context c, String name) {
        v.setImageResource(res(c, "drawable", name));
    }

    public static GradientDrawable shape(Context c, int color, float radiusDp) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(color);
        d.setCornerRadius(dp(c, radiusDp));
        return d;
    }

    public static GradientDrawable oval(int color) {
        GradientDrawable d = new GradientDrawable();
        d.setShape(GradientDrawable.OVAL);
        d.setColor(color);
        return d;
    }

    public static TextView text(Context c, String s, float sp, int color, boolean bold) {
        TextView t = new TextView(c);
        t.setText(s);
        t.setTextSize(sp);
        t.setTextColor(color);
        if (bold) t.setTypeface(android.graphics.Typeface.DEFAULT_BOLD);
        t.setGravity(Gravity.CENTER_VERTICAL);
        return t;
    }

    public static int alpha(int color, int a) {
        return Color.argb(a, Color.red(color), Color.green(color), Color.blue(color));
    }
}
