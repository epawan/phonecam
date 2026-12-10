package com.phonecam.remote;

import android.content.Context;
import android.graphics.ImageFormat;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraManager;
import android.hardware.camera2.params.StreamConfigurationMap;
import android.media.MediaRecorder;
import android.util.Range;
import android.util.Size;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.TreeSet;

/** Cameras in the same shape as phonecam_core/adb.py query_cameras: [{id, facing, size, fps, label}]. */
public final class CameraList {
    private CameraList() { }

    public static JSONArray list(Context c) {
        JSONArray out = new JSONArray();
        try {
            CameraManager cm = (CameraManager) c.getSystemService(Context.CAMERA_SERVICE);
            int back = 0, front = 0, ext = 0;
            for (String id : cm.getCameraIdList()) {
                CameraCharacteristics ch = cm.getCameraCharacteristics(id);
                StreamConfigurationMap map = ch.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP);
                if (map == null) continue;
                Size[] sizes = map.getOutputSizes(MediaRecorder.class);
                if (sizes == null || sizes.length == 0) continue;
                Size best = sizes[0];
                for (Size s : sizes) if ((long) s.getWidth() * s.getHeight() > (long) best.getWidth() * best.getHeight()) best = s;
                Integer lf = ch.get(CameraCharacteristics.LENS_FACING);
                String facing;
                int n;
                if (lf != null && lf == CameraCharacteristics.LENS_FACING_FRONT) { facing = "front"; n = ++front; }
                else if (lf != null && lf == CameraCharacteristics.LENS_FACING_BACK) { facing = "back"; n = ++back; }
                else { facing = "external"; n = ++ext; }
                TreeSet<Integer> fps = new TreeSet<>();
                Range<Integer>[] ranges = ch.get(CameraCharacteristics.CONTROL_AE_AVAILABLE_TARGET_FPS_RANGES);
                if (ranges != null) for (Range<Integer> r : ranges) fps.add(r.getUpper());
                JSONArray fa = new JSONArray();
                for (int f : fps) fa.put(f);
                JSONObject o = new JSONObject();
                o.put("id", id).put("facing", facing).put("size", best.getWidth() + "x" + best.getHeight()).put("fps", fa)
                        .put("label", Character.toUpperCase(facing.charAt(0)) + facing.substring(1) + " " + n + " ("
                                + Math.round(best.getWidth() * (double) best.getHeight() / 1e6) + " MP)");
                out.put(o);
            }
        } catch (Exception ignored) { }
        return out;
    }

    static int unusedImageFormat() { return ImageFormat.PRIVATE; }
}
