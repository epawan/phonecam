package com.phonecam.remote;

import android.graphics.SurfaceTexture;
import android.view.TextureView;

/** TextureView callbacks for the on-phone preview (top-level: d8 34 cannot take inner classes). */
public final class PreviewCb implements TextureView.SurfaceTextureListener {
    private final MainActivity act;

    public PreviewCb(MainActivity act) { this.act = act; }

    @Override public void onSurfaceTextureAvailable(SurfaceTexture st, int w, int h) { act.refreshPreview(); }

    @Override public void onSurfaceTextureSizeChanged(SurfaceTexture st, int w, int h) { }

    @Override public boolean onSurfaceTextureDestroyed(SurfaceTexture st) {
        CamService s = CamService.instance;
        if (s != null) s.setPreview(null);
        return true;
    }

    @Override public void onSurfaceTextureUpdated(SurfaceTexture st) { }
}
