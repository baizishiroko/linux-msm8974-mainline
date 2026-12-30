"""Exercise missing, disabled and reusable firmware reservations in real DTBs."""
from pathlib import Path
import subprocess as sp
import tempfile
import unittest
from check_carveouts import inspect


class Reservations(unittest.TestCase):
    def check_tree(self, extra, error=None):
        source = '''/dts-v1/; / { #address-cells=<1>; #size-cells=<1>;
            reserved-memory { #address-cells=<1>; #size-cells=<1>; ranges;
            firmware@8000000 { reg=<0x08000000 0x07f00000>; no-map; };
            EXTRA }; };'''.replace('EXTRA', extra)
        with tempfile.TemporaryDirectory() as temp:
            dtb = Path(temp)/'test.dtb'
            sp.run(['dtc', '-I', 'dts', '-O', 'dtb', '-o', dtb, '-'],
                   input=source, text=True, capture_output=True, check=True)
            if error:
                with self.assertRaisesRegex(ValueError, error):
                    inspect(dtb)
            else:
                self.assertTrue(inspect(dtb)['coverage_passed'])

    def test_complete(self):
        self.check_tree('pil@5d00000 { reg=<0x05d00000 0x02300000>; no-map; };')

    def test_old_tree_gap(self):
        self.check_tree('', 'unreserved')

    def test_one_page_gap(self):
        self.check_tree('pil@5d00000 { reg=<0x05d00000 0x022ff000>; no-map; };', 'unreserved')

    def test_disabled_is_not_reserved(self):
        self.check_tree('pil@5d00000 { reg=<0x05d00000 0x02300000>; no-map; status="disabled"; };', 'unreserved')

    def test_reusable_rejected(self):
        self.check_tree('pil@5d00000 { reg=<0x05d00000 0x02300000>; no-map; reusable; };', 'non-reusable')

    def test_mapped_rejected(self):
        self.check_tree('pil@5d00000 { reg=<0x05d00000 0x02300000>; };', 'no-map')


if __name__ == '__main__':
    unittest.main()
