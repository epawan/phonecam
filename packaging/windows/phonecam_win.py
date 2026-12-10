"""PyInstaller entry point.  PhoneCam.exe (no args) = start the daemon and open the web UI."""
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


if __name__ == "__main__":
    multiprocessing.freeze_support()
    _ensure_streams()
    from phonecam_core.cli import main
    argv = sys.argv[1:] or ["start", "--open-ui"]
    sys.exit(main(argv))
