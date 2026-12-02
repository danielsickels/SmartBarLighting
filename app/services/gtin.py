"""Decode retail product identifiers without losing their leading zeroes."""
import re
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit


@dataclass(frozen=True)
class ProductCode:
    kind: Literal["product", "content", "unrecognized"]
    gtin: str | None = None


def _valid_gtin(value: str) -> bool:
    if len(value) not in (8, 12, 13, 14) or not value.isascii() or not value.isdigit():
        return False
    weighted_sum = sum(int(digit) * (3 if i % 2 == 0 else 1)
                       for i, digit in enumerate(reversed(value[:-1])))
    return int(value[-1]) == (-weighted_sum) % 10


def _expand_upce(value: str) -> str:
    if len(value) != 8 or value[0] not in "01" or not value.isascii() or not value.isdigit():
        return ""
    digits = value[1:7]
    last = digits[-1]
    if last in "012":
        body = digits[:2] + last + "0000" + digits[2:5]
    elif last == "3":
        body = digits[:3] + "00000" + digits[3:5]
    elif last == "4":
        body = digits[:4] + "00000" + digits[4]
    else:
        body = digits[:5] + "0000" + last
    return value[0] + body + value[-1]


def _digital_link_gtin(value: str) -> str | None:
    # Inspect a GS1 Digital Link path locally. A resolver may use its own domain
    # and path prefix. No request to the scanned URL is needed.
    try:
        url = urlsplit(value)
        if url.scheme.lower() not in ("https", "http") or not url.hostname:
            return None
    except ValueError:
        return None
    # GS1 GTIN path: optional variant (22), lot (10), serial (21), in order;
    # an alternative /235 component identifies a third-party serialized item.
    match = re.search(
        r"/01/([0-9]{14})(?:(?:/22/[^/]+)?(?:/10/[^/]+)?(?:/21/[^/]+)?|/235/[^/]+)/?$",
        url.path,
    )
    if match and _valid_gtin(match[1]):
        return match[1]
    return None


def classify_barcode(raw_value: str, barcode_format: str | None = None) -> ProductCode:
    value = raw_value.strip()
    symbol = (barcode_format or "").upper().replace("-", "").replace("_", "").replace(" ", "")

    if symbol == "QRCODE":
        gtin = _digital_link_gtin(value)
        return ProductCode("product", gtin) if gtin else ProductCode("content")
    if symbol == "UPCE":
        value = _expand_upce(value)
    elif symbol in {"UPCA", "EAN8", "EAN13", "GTIN14"}:
        lengths = {"UPCA": 12, "EAN8": 8, "EAN13": 13, "GTIN14": 14}
        if len(value) != lengths[symbol]:
            return ProductCode("unrecognized")
    elif symbol in {"", "UNKNOWN"}:
        # Without format metadata eight digits can represent either UPC-E
        # or EAN-8. Historical codes remain available by their exact text.
        if len(value) not in (12, 13, 14):
            return ProductCode("content")
    else:
        return ProductCode("content")

    if not _valid_gtin(value):
        return ProductCode("unrecognized")
    return ProductCode("product", value.zfill(14))
