"""Resource discovery is not an authorization to queue a mode."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from tools.build_coop_navigation_overlay import PARTS,build,discover


def names(*spaces):
    return {f'spaces/{space}/{file}' for file in PARTS for space in spaces}


class CoopNavigationOverlayTests(TestCase):
    def test_coop_only_and_event_spaces_have_separate_identity(self):
        candidates=names('58_RidgeNew','37_Ridge','05_Ring')
        found=discover(candidates,{'spaces/05_ring':{}})
        self.assertEqual(found,{'spaces/58_ridgenew':'spaces/58_RidgeNew',
                                'spaces/37_ridge':'spaces/37_Ridge'})

    def test_no_partial_pack_or_non_surface_space(self):
        for name in PARTS:
            items=names('58_RidgeNew','s07_Advance','Dock_Shipyard','Exterior')
            items.remove('spaces/58_RidgeNew/'+name)
            self.assertEqual(discover(items,{}),{})

    def test_conflicting_resource_case_fails(self):
        with self.assertRaises(ValueError):
            discover(names('58_RidgeNew','58_ridgenew'),{})

    def test_never_overwrite_an_existing_supplement_or_client(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            for p in (root,root/'client'/'bin'):
                with self.assertRaises(ValueError):build(root,p,root/'client',None)
            self.assertFalse((root/'client').exists())
