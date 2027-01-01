import os
import sys


def main() -> int:
    if os.environ.get("PORTWARREN_ASKPASS"):  # ssh is asking for a password
        from portwarren.passwords import askpass

        return askpass(sys.argv[1] if len(sys.argv) > 1 else "")
    from portwarren.app import main as run

    return run()


if __name__ == "__main__":
    raise SystemExit(main())
