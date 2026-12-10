@echo off
rem Removes the PhoneCam virtual camera (Unity Capture filter). Windows asks for permission.
"%~dp0phonecam-cli.exe" stop >nul 2>&1
"%~dp0phonecam-cli.exe" vcam unregister
pause
