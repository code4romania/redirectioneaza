import io

from django.test import SimpleTestCase

from donations.views.download_donations.byof import parse_file_data


class ExternalDataEncodingTests(SimpleTestCase):
    def setUp(self):
        # Windows-1250 only has the cedilla variants (ş, ţ) of the letters ș and ț
        self.csv_data = "cnp,prenume,nume,adresa\n1800101221144,Ştefan,Ţurcaş,Str. Mărăşeşti 10\n"

    def _check_encoding(self, encoding: str):
        donors = parse_file_data(io.BytesIO(self.csv_data.encode(encoding)))

        self.assertEqual(len(donors), 1)
        self.assertEqual(donors[0].first_name, "ŞTEFAN")
        self.assertEqual(donors[0].last_name, "ŢURCAŞ")
        self.assertEqual(donors[0].address, "Str. Mărăşeşti 10")

    def test_utf_8_file(self):
        self._check_encoding("utf-8")

    def test_utf_8_file_with_bom(self):
        self._check_encoding("utf-8-sig")

    def test_windows_1250_file(self):
        self._check_encoding("cp1250")
