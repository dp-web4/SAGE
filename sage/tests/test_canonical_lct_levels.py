#!/usr/bin/env python3
"""canonical_lct must not claim Level 5 for a binding it only simulates.

Session 161 reported "Sprout = TPM2, Level 5". What ran: the TPM2 provider noticed
/dev/tpm0, hashed the platform name, and returned capability_level=5. No key was
created in the TPM. The same held for TrustZone on Thor. These providers are the
fallbacks in sage/core/canonical_lct.py, and because the real
sage.core.lct_binding package does not exist in SAGE, they are what always runs.

stdlib unittest, like test_identity_provider_anchor.py: runs on bare python3.
"""

import contextlib
import io
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

with contextlib.redirect_stdout(io.StringIO()):
    from sage.core import canonical_lct as cl


class SimulatedBindingIsNotLevel5(unittest.TestCase):

    def test_the_fallbacks_are_what_runs(self):
        """If this fails, a real binding package was found and these tests no longer
        describe the running code -- re-derive the expectations from it."""
        self.assertFalse(cl.HAS_WEB4_IMPORTS)

    def test_simulated_hardware_providers_are_level_3_and_not_hardware_bound(self):
        for provider_cls, simulated in ((cl.TPM2Provider, 'tpm2_simulated'),
                                        (cl.TrustZoneProvider, 'trustzone_simulated')):
            with self.subTest(provider=provider_cls.__name__):
                lct = provider_cls(platform_name='test').create_lct(cl.EntityType.AI, name='t')
                self.assertEqual(lct.binding.hardware_type, simulated,
                                 'the label says simulated; keep it')
                self.assertEqual(lct.capability_level, 3,
                                 'no key lives in the device, so this is software binding')
                self.assertFalse(lct.binding.is_hardware_bound())

    def test_software_provider_is_unchanged(self):
        lct = cl.SoftwareProvider(platform_name='test').create_lct(cl.EntityType.AI, name='t')
        self.assertEqual(lct.capability_level, 3)
        self.assertFalse(lct.binding.is_hardware_bound())

    def test_a_real_hardware_label_would_still_count(self):
        """The control: the predicate rejects *_simulated, not every hardware label."""
        self.assertTrue(cl.LCTBinding(hardware_type='tpm2').is_hardware_bound())


if __name__ == '__main__':
    unittest.main()
