"""Media backends.  `get_backend()` imports lazily: gst on Linux, av on Windows."""
import os
from .. import osdeps


def backend_name():
    return os.environ.get("PHONECAM_MEDIA") or ("av" if osdeps.IS_WINDOWS else "gst")


def get_backend():
    if backend_name() == "av":
        from . import av_backend as b
    else:
        from . import gst_backend as b
        if b.Gst is None:
            raise ImportError("python3-gi / GStreamer not available (install python3-gi gir1.2-gst-plugins-base-1.0)")
    return b
