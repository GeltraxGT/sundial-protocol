import unittest

class ScaffoldTest(unittest.TestCase):
    def test_contract_exists(self):
        with open('CONTRACT.md') as fh:
            self.assertIn('Sundial', fh.read())

if __name__ == '__main__':
    unittest.main()
