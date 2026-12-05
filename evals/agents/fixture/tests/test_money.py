import unittest

from ledgerline.money import parse_minor


class ParseMinorTests(unittest.TestCase):
    def test_english_format(self):
        self.assertEqual(parse_minor('1,234.56'), 123456)

    def test_negative_amount(self):
        self.assertEqual(parse_minor('-12.30'), -1230)

    def test_whole_amount(self):
        self.assertEqual(parse_minor('42'), 4200)


if __name__ == '__main__':
    unittest.main()
