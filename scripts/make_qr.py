"""Regenerate app/static/qr-start.svg: a QR code that opens Messages with START to Kinnect.

    pip install -r requirements-dev.txt
    python scripts/make_qr.py                 # default number
    python scripts/make_qr.py +14155550123    # another number

The SVG is committed, so the app needs no QR library and calls no external API.
"""

import sys
from pathlib import Path

import segno

DEFAULT_NUMBER = "+14152945508"
OUT = Path(__file__).resolve().parent.parent / "app" / "static" / "qr-start.svg"


def main() -> None:
    number = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_NUMBER
    payload = f"sms:{number}?&body=START"
    qr = segno.make(payload, error="m", micro=False)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    # Dark modules on white with a quiet zone: scans reliably even on a dark page.
    qr.save(
        str(OUT), kind="svg", scale=1, border=4, dark="#0a0b10", light="#ffffff",
        xmldecl=False, svgns=True, title="QR code: text START to Kinnect", svgclass="qr", lineclass=None,
        omitsize=True,
    )
    print(f"Wrote {OUT} for {payload!r} (version {qr.version}, {qr.symbol_size(scale=1, border=4)[0]} modules)")


if __name__ == "__main__":
    main()
