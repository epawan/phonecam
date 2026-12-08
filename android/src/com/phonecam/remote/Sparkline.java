package com.phonecam.remote;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Path;
import android.view.View;

/** Tiny line chart of the last N samples (network delay p95). Top-level class on purpose. */
public class Sparkline extends View {
    private final float[] data = new float[60];
    private int count;
    private final Paint line = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint fill = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint grid = new Paint();
    private final Path path = new Path();
    private final float dp;

    public Sparkline(Context c, int color) {
        super(c);
        dp = c.getResources().getDisplayMetrics().density;
        line.setStyle(Paint.Style.STROKE);
        line.setStrokeWidth(2 * dp);
        line.setStrokeJoin(Paint.Join.ROUND);
        line.setColor(color);
        fill.setStyle(Paint.Style.FILL);
        fill.setColor((color & 0x00FFFFFF) | 0x30000000);
        grid.setColor(0x22FFFFFF);
        grid.setStrokeWidth(dp);
    }

    public void push(float v) {
        if (count == data.length) {
            System.arraycopy(data, 1, data, 0, count - 1);
            count--;
        }
        data[count++] = v;
        invalidate();
    }

    @Override protected void onDraw(Canvas cv) {
        float w = getWidth(), h = getHeight(), pad = 3 * dp;
        cv.drawLine(0, h - 1, w, h - 1, grid);
        cv.drawLine(0, h / 2, w, h / 2, grid);
        if (count < 2) return;
        float max = 100;
        for (int i = 0; i < count; i++) if (data[i] > max) max = data[i];
        max *= 1.1f;
        float step = w / (data.length - 1);
        float x0 = w - (count - 1) * step;
        path.rewind();
        for (int i = 0; i < count; i++) {
            float x = x0 + i * step;
            float y = h - pad - (h - 2 * pad) * (data[i] / max);
            if (i == 0) path.moveTo(x, y); else path.lineTo(x, y);
        }
        cv.drawPath(path, line);
        path.lineTo(w, h);
        path.lineTo(x0, h);
        path.close();
        cv.drawPath(path, fill);
    }
}
