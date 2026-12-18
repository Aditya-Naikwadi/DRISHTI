import unittest
from tests.fixtures.offline_sos.verify_offline_sos import run_offline_sos_acceptance


class OfflineSosPwaTests(unittest.TestCase):
    def test_offline_sos_pwa_end_to_end(self):
        out = run_offline_sos_acceptance()
        self.assertIn("report_id", out)
        self.assertGreaterEqual(out["geo_cache_sites"], 1)
        self.assertGreaterEqual(out["notifications"], 1)


if __name__ == "__main__":
    unittest.main()
