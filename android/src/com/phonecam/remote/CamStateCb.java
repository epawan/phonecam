package com.phonecam.remote;

import android.hardware.camera2.CameraDevice;

/** CameraDevice callbacks forwarded to Capture. */
public final class CamStateCb extends CameraDevice.StateCallback {
    private final Capture cap;

    public CamStateCb(Capture cap) { this.cap = cap; }

    @Override public void onOpened(CameraDevice c) { cap.onCameraOpened(c); }

    @Override public void onDisconnected(CameraDevice c) { cap.onCameraFailed("camera_error", "camera disconnected", c); }

    @Override public void onError(CameraDevice c, int error) {
        String code = error == ERROR_CAMERA_IN_USE || error == ERROR_MAX_CAMERAS_IN_USE ? "camera_busy"
                : error == ERROR_CAMERA_DISABLED ? "camera_blocked" : "camera_error";
        cap.onCameraFailed(code, "camera error " + error, c);
    }
}
