import unittest

from app.services.gtin import classify_barcode


class ProductCodeTests(unittest.TestCase):
    def test_equivalent_product_identifiers(self):
        examples = (
            ("01234558", "UPC_E"),
            ("012345000058", "UPC_A"),
            ("0012345000058", "EAN_13"),
            ("00012345000058", None),
            ("https://brand.example/link/01/00012345000058/21/ABC", "QR_CODE"),
        )
        for value, symbol in examples:
            with self.subTest(symbol=symbol):
                self.assertEqual(classify_barcode(value, symbol).gtin, "00012345000058")

    def test_eight_digits_depend_on_symbology(self):
        text = "01000009"
        self.assertEqual(classify_barcode(text, "EAN_8").gtin, "00000001000009")
        self.assertEqual(classify_barcode(text, "UPC_E").gtin, "00010000000009")
        self.assertIsNone(classify_barcode(text).gtin)

    def test_nonproducts_and_invalid_symbols(self):
        for value, symbol in [
            ("https://brand.example/news", "QR_CODE"),
            ("https://brand.example/01/00012345000058/marketing", "QR_CODE"),
            ("https://brand.example/01/00012345000058/21/ABC/22/variant", "QR_CODE"),
            ("https://brand.example/?next=/01/00012345000058", "QR_CODE"),
            ("https://[broken", "QR_CODE"),
            ("https://brand.example/01/00012345000059", "QR_CODE"),
            ("00012345000058", "CODE_39"),
            ("012345000059", "UPC_A"),
            ("012345000058", "EAN_8"),
            ("２３４５６７８９", "EAN_8"),
        ]:
            with self.subTest(value=value, symbol=symbol):
                self.assertIsNone(classify_barcode(value, symbol).gtin)
