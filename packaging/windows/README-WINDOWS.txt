PhoneCam for Windows
====================

Use your Android phone as a webcam over USB or Wi-Fi. Windows support is
new and has yet to be tested on real hardware.

1. Extract the entire zip and double-click PhoneCam.exe. The first time,
   Windows asks once for permission to install the "PhoneCam" virtual
   camera (the bundled Unity Capture filter, MIT license, see
   unitycapture\LICENSE-UnityCapture.txt). OBS Studio is not needed.
2. Your browser opens the PhoneCam control panel at http://127.0.0.1:7748/.
   There is no console window; double-click PhoneCam.exe again to reopen
   the panel. Quit from the panel's settings (gear) section.
3. Phone: install the PhoneCam app and tap Start Wi-Fi camera, then select
   Connect phone in the panel and pair (compare the number, tap Allow).
   USB also works: enable Developer options > USB debugging and plug in.
4. In Meet, Zoom or Teams, choose the camera named "PhoneCam".

If the camera could not be installed (permission declined), the panel shows
"Install PhoneCam camera". OBS Virtual Camera is used instead when it is
installed. phonecam-cli.exe vcam status shows which camera is available.

To remove the virtual camera, run Uninstall-camera.cmd (asks for permission),
then delete this folder.

From a terminal in this folder: phonecam-cli.exe status, phonecam-cli.exe
stop, phonecam-cli.exe start --help.

The scrcpy folder contains adb.exe and scrcpy-server (scrcpy 5.0.1).

https://github.com/epawan/phonecam
