"""PyInstaller entry point.  PhoneCam.exe (no args) = start the daemon and open the web UI; the web UI is the
interface, there is no console window.  First run: install the bundled PhoneCam virtual camera (one UAC prompt).
A second double-click while PhoneCam runs just opens the web UI again."""
import multiprocessing
import os
import sys


def _ensure_streams():
    # The windowed exe has no console: send output to a log file so print() never crashes.
    if sys.stdout is None or sys.stderr is None:
        from phonecam_core import osdeps
        osdeps.runtime_dir().mkdir(parents=True, exist_ok=True)
        log = open(osdeps.log_path(), "a", buffering=1, encoding="utf-8")
        sys.stdout = sys.stdout or log
        sys.stderr = sys.stderr or log


def launch(argv, main, read_pid, open_url, first_run, port):
    """Testable core: -> exit code."""
    if argv:
        return main(argv)
    if read_pid():
        open_url(f"http://127.0.0.1:{port}/")
        return 0
    try:
        res = first_run()
        if res is not None:
            print(f"[phonecam] virtual camera: {res[1]}", flush=True)
    except Exception as e:      # noqa: BLE001 - never block startup; the web UI explains a missing camera
        print(f"[phonecam] virtual camera setup failed: {e}", flush=True)
    return main(["start", "--open-ui"])


if __name__ == "__main__":
    multiprocessing.freeze_support()
    _ensure_streams()
    import webbrowser
    from phonecam_core import osdeps, winvcam
    from phonecam_core.cli import main
    from phonecam_core.cli import read_pid
    sys.exit(launch(sys.argv[1:], main, read_pid, webbrowser.open, winvcam.first_run, osdeps.control_port()))
