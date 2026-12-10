PhoneCam 0.2.0 for Windows
========================

Use your Android phone as a webcam over USB or Wi-Fi. Windows support is
new and has yet to be tested on real hardware.

1. Install OBS Studio 30 or later from https://obsproject.com/. Open OBS,
   click Start Virtual Camera once, then close OBS.
2. On Android, enable Developer options and USB debugging. Connect the phone
   by USB and accept the debugging prompt.
3. Extract the entire zip and double-click PhoneCam.exe. The browser opens
   the local control panel at http://127.0.0.1:7748/.
4. In your video app, choose OBS Virtual Camera.

From a terminal in the extracted PhoneCam folder, use phonecam-cli.exe
status to check the connection or phonecam-cli.exe stop to stop PhoneCam.
For startup options, run phonecam-cli.exe start --help.

The scrcpy folder contains adb.exe and scrcpy-server (scrcpy 5.0.1).
See the project README for Wi-Fi pairing and the optional Android remote.

https://github.com/epawan/phonecam
