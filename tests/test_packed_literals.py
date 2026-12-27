"""Fixtures for check-packed-literals.py. Run: python3 -m unittest discover -s tests"""
import importlib.util
import os
import unittest

_spec = importlib.util.spec_from_file_location(
    "pl", os.path.join(os.path.dirname(__file__), "..", "scripts", "check-packed-literals.py"))
pl = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pl)


class PackedLiterals(unittest.TestCase):
    def test_nested_const_fails(self):
        for src in ['const V: Array[PackedStringArray] = [["a"], ["b"]]\n',
                    'const V: Array[PackedInt32Array] = [\n\t# rows\n\t[1, 2],\n]\n']:
            self.assertEqual(len(pl.problems("a.gd", src)), 1, src)

    def test_other_forms_pass(self):
        for src in ['const V: Array[Array] = [["a"]]\n',
                    'var v: Array[PackedStringArray] = [["a"]]\n',
                    'const V: Array[PackedStringArray] = [PackedStringArray(["a"]), B[0]]\n',
                    'const V: Array[PackedStringArray] = []\n',
                    '## const V: Array[PackedStringArray] = [["a"]]\n']:
            self.assertEqual(pl.problems("a.gd", src), [], src)


if __name__ == "__main__":
    unittest.main()
