"""PyInstaller entry point for the PRINT OS engine (Tauri sidecar)."""
import os
import sys


def ensure_standard_streams() -> None:
    # Windowed PyInstaller builds have no console. Uvicorn checks isatty()
    # on both streams when configuring the desktop and phone listeners.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


if __name__ == "__main__":
    ensure_standard_streams()
    from printos.main import main
    main()
