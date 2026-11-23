import argparse
import sys
import tempfile

from .app import SMStackerApp


def main(argv=None):
    parser = argparse.ArgumentParser(prog="smstacker")
    parser.add_argument(
        "--smoke", action="store_true",
        help="прогнать headless-проверки без окна и выйти (0 = успех)",
    )
    parser.add_argument(
        "--smoke-out", default=tempfile.gettempdir() + "/sm-stacker-smoke",
        help="куда сохранять PNG из smoke-теста (по умолчанию системный tmp)",
    )
    args = parser.parse_args(argv)

    if args.smoke:
        from pathlib import Path
        from .smoke import run_smoke
        return run_smoke(Path(args.smoke_out))

    app = SMStackerApp()
    app.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
