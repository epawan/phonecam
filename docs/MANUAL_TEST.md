# Manual tests with a real phone

Connect the phone and start PhoneCam. Open a test call or camera preview in a video app,
then select **Phone Camera** on Linux or **OBS Virtual Camera** on Windows. Keep the
PhoneCam desktop app or web UI open to monitor the connection. Windows support is new and
has yet to be tested on real hardware.

| Check | Procedure | Expected result |
| --- | --- | --- |
| USB failover and recovery | Start on USB. Pair Wireless debugging and confirm Wi-Fi standby in `phonecam status`. Unplug USB, then plug it back in after Wi-Fi takes over. | The video app keeps the same virtual camera selected. The picture may hold or show a reconnecting screen, then resume over Wi-Fi. With USB preferred, PhoneCam returns to USB once it is stable. |
| Stream settings | During the call, turn off **Auto quality** and change resolution, frame rate, and bitrate. Turn **Auto quality** back on. | The video app keeps its virtual camera and output format while the stream restarts. |
| Wi-Fi interruption | Stream over Wi-Fi with USB disconnected. Turn the phone's Wi-Fi off, then on. Reconnect Wireless debugging if needed. Repeat with USB as the active connection. | With Wi-Fi active, PhoneCam shows a reconnecting state and recovers when the ADB connection returns. With USB active, the video continues. |
| Pause and resume | Pause the stream while watching the video app, then resume. | A status screen replaces the live picture when paused. The last live frame is cleared, and fresh video returns on resume. |
| Thermal limit | If the phone reports a thermal limit during normal use, watch the stream settings and events. Let the phone cool normally. | PhoneCam reports the thermal limit and caps stream quality. The cap clears after the phone cools and the release delay passes. |
| Low battery | On Wi-Fi, use a phone that is unplugged and at 20% charge or less. | PhoneCam reports a battery limit and caps stream quality. |
| Android remote recovery | Open the Android remote while streaming. Stop PhoneCam, then start it and reconnect the phone. | The remote reports that the computer is unreachable, then displays stream status again after reconnection. |

Record the PhoneCam version, desktop OS, Android version, connection, and video app.
Include any camera disappearance, repeated reconnects, or long gaps, with the observed gap
and relevant events from PhoneCam.
