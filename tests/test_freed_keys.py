"""Fixtures for check-freed-keys.py. Run: python3 -m unittest discover -s tests"""
import importlib.util
import os
import subprocess
import tempfile
import unittest

spec = importlib.util.spec_from_file_location(
    "fk", os.path.join(os.path.dirname(__file__), "..", "scripts", "check-freed-keys.py"))
fk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fk)


def found(path, scripts):
    classes = fk.Classes()
    for p, text in scripts.items():
        classes.add(p, text)
    return fk.problems(path, scripts[path], classes)


class FreedKeys(unittest.TestCase):
    def one(self, line, **more):
        scripts = {"game/a.gd": "extends Node\n" + line + "\n"}
        scripts.update({k.replace("__", "/") + ".gd": v for k, v in more.items()})
        return found("game/a.gd", scripts)

    def test_engine_node_and_object_fail(self):
        self.assertEqual(len(self.one("var d: Dictionary[Node3D, int] = {}")), 1)
        self.assertEqual(len(self.one("func f(d: Dictionary[Object, float]) -> void: pass")), 1)

    def test_script_class_extending_a_node_fails(self):
        self.assertEqual(len(self.one("var d: Dictionary[P, int] = {}", game__p="class_name P\nextends Q\n",
                                      game__q="class_name Q extends CharacterBody3D\n")), 1)

    def test_extends_by_path_and_preload_alias_fail(self):
        self.assertEqual(len(self.one('const B := preload("res://game/b.gd")\nvar d: Dictionary[B, int] = {}',
                                      game__b='extends "c.gd"\n', game__c="extends Node\n")), 1)

    def test_refcounted_resource_and_plain_keys_pass(self):
        for key in ("Mesh", "RefCounted", "String", "int", "Variant", "Script"):
            self.assertEqual(self.one(f"var d: Dictionary[{key}, Node] = {{}}"), [], key)
        self.assertEqual(self.one("var d: Dictionary[S, int] = {}", game__s="class_name S\nextends Resource\n"), [])
        self.assertEqual(self.one("var d: Dictionary[S, int] = {}", game__s="class_name S\n"), [])

    def test_inner_classes(self):
        self.assertEqual(self.one("class E:\n\tvar x := 1\nvar d: Dictionary[E, int] = {}"), [])
        self.assertEqual(len(self.one("class E extends Node:\n\tvar x := 1\nvar d: Dictionary[E, int] = {}")), 1)

    def test_enum_key_and_unknown_class_pass(self):
        self.assertEqual(self.one("var d: Dictionary[P.Kind, int] = {}", game__p="class_name P\nextends Node\n"), [])
        self.assertEqual(self.one("var d: Dictionary[NotLinkedHere, int] = {}"), [])

    def test_comment_untyped_and_allow_pass(self):
        self.assertEqual(self.one("# was Dictionary[Node, int]"), [])
        self.assertEqual(self.one("var d: Dictionary = {}"), [])
        self.assertEqual(self.one("var d: Dictionary[Node, int] = {}  # freed-key: allow own children"), [])

    def test_examples_pass(self):
        self.assertEqual(found("examples/t.gd", {"examples/t.gd": "extends Node\nvar d: Dictionary[Node, int]\n"}), [])

    def test_check_resolves_linked_addon_classes(self):
        with tempfile.TemporaryDirectory() as top:
            root, addon = os.path.join(top, "game"), os.path.join(top, "addon")
            os.makedirs(os.path.join(root, "addons"))
            os.makedirs(addon)
            with open(os.path.join(addon, "p.gd"), "w") as f:
                f.write("class_name P\nextends Node\nvar own: Dictionary[P, int]\n")
            with open(os.path.join(root, "a.gd"), "w") as f:
                f.write("extends Node\nvar d: Dictionary[P, int] = {}\n")
            os.symlink(addon, os.path.join(root, "addons", "x"))
            subprocess.run(["git", "init", "-q", root], check=True)
            subprocess.run(["git", "-C", root, "add", "a.gd"], check=True)
            bad = fk.check(root)
            self.assertEqual(len(bad), 1)
            self.assertTrue(bad[0].startswith("a.gd:2:"))


if __name__ == "__main__":
    unittest.main()
