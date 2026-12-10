# PyInstaller spec: one-folder build with two exes (PhoneCam.exe windowed, phonecam-cli.exe console).
# Run from the repo root:  pyinstaller packaging/windows/PhoneCam.spec
from PyInstaller.utils.hooks import collect_all
import os

root = os.path.abspath(os.getcwd())
datas = [(os.path.join(root, "phonecam_core", "web"), "phonecam_core/web")]
binaries, hidden = [], ["phonecam_core.media.av_backend", "phonecam_core.fake"]
for pkg in ("av", "pyvirtualcam"):
    d, b, h = collect_all(pkg)
    datas += d; binaries += b; hidden += h
icon = os.path.join(root, "packaging", "windows", "phonecam.ico")
icon = icon if os.path.exists(icon) else None

a = Analysis([os.path.join(root, "packaging", "windows", "phonecam_win.py")], pathex=[root],
             datas=datas, binaries=binaries, hiddenimports=hidden,
             excludes=["gi", "tkinter", "matplotlib", "scipy", "PIL"])
pyz = PYZ(a.pure)
gui = EXE(pyz, a.scripts, [], exclude_binaries=True, name="PhoneCam", console=False, icon=icon)
cli = EXE(pyz, a.scripts, [], exclude_binaries=True, name="phonecam-cli", console=True, icon=icon)
coll = COLLECT(gui, cli, a.binaries, a.datas, name="PhoneCam")
