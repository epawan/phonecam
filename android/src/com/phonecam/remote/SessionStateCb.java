package com.phonecam.remote;

import android.hardware.camera2.CameraCaptureSession;

/** CameraCaptureSession callbacks forwarded to Capture. */
public final class SessionStateCb extends CameraCaptureSession.StateCallback {
    private final Capture cap;

    public SessionStateCb(Capture cap) { this.cap = cap; }

    @Override public void onConfigured(CameraCaptureSession s) { cap.onSessionConfigured(s); }

    @Override public void onConfigureFailed(CameraCaptureSession s) { cap.onSessionConfigureFailed(); }
}
