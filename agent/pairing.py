"""Small local pairing-code store and QR generator helpers."""

from __future__ import annotations

import base64
import io
from pathlib import Path


def save_qr_png(value: str, output: Path) -> None:
    """Write a QR PNG locally for the admin pairing page."""
    try:
        import qrcode
    except ImportError as exc:
        raise RuntimeError("Install qrcode[pil] to generate the pairing QR code.") from exc
    image = qrcode.make(value)
    output.parent.mkdir(parents=True, exist_ok=True)
    image.save(output)


def qr_svg_data_url(value: str) -> str | None:
    """Render a self-contained SVG QR data URL without requiring Pillow."""
    try:
        import qrcode
        import qrcode.image.svg
    except ImportError:
        return None
    buffer = io.BytesIO()
    image = qrcode.make(value, image_factory=qrcode.image.svg.SvgPathImage)
    image.save(buffer)
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    return f"data:image/svg+xml;base64,{encoded}"