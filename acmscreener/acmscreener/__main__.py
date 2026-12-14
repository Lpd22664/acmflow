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
    args = parser.parse_args()
    Desk(public=args.public or args.offline, offline=args.offline).run()


if __name__ == "__main__":
    main()
