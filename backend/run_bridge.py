"""PyInstaller entry point of the PRINT OS Bridge on its own, for a workshop computer without the application."""
import sys

if __name__ == "__main__":
    from printos.bridge.__main__ import main
    sys.exit(main())
