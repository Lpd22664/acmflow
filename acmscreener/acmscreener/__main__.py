import argparse

from .app import Desk


def main():
    parser = argparse.ArgumentParser(description="ACMScreener · US equities research terminal")
    parser.add_argument(
        "--public", action="store_true", help="Use public data only, without reading Alpaca credentials"
    )
    parser.add_argument(
        "--offline", action="store_true", help="Browse cached market data and saved reviews"
    )
    parser.add_argument(
        "--demo", action="store_true", help="Simulate First Break offline, R steps one minute"
    )
    args = parser.parse_args()
    if args.demo:
        from pathlib import Path
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as folder:
            Desk(home=Path(folder), vault=Path(folder) / "vault", demo=True).run()
        return
    Desk(public=args.public or args.offline, offline=args.offline).run()


if __name__ == "__main__":
    main()
