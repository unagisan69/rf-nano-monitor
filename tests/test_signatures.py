import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from signatures import SIGNATURES, get_signature


class SignatureRegistryTests(unittest.TestCase):
    def test_registry_has_initial_candidate_families(self):
        self.assertEqual(
            {signature.key for signature in SIGNATURES},
            {"pwnagotchi", "flipper-zero", "m5stick-s3", "flock-camera"},
        )

    def test_signatures_are_conservative_candidates(self):
        for signature in SIGNATURES:
            self.assertIn("candidate", signature.label.lower())
            self.assertGreaterEqual(signature.confidence_ceiling, 0.0)
            self.assertLessEqual(signature.confidence_ceiling, 1.0)
            self.assertTrue(signature.evidence)

    def test_unknown_signature_is_rejected(self):
        with self.assertRaises(KeyError):
            get_signature("not-a-real-device")
