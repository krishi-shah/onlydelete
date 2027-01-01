# ruff: noqa: E501
"""The check has to see through the same tricks in every language that it reads."""

import subprocess
import sys
import time

import pytest

from onlydelete.verifier import verify_file


def check(path: str, before: str, after: str) -> tuple[str, ...]:
    return verify_file(path, before.encode(), after.encode()).problems


def test_loads_neither_the_engine_nor_the_finder() -> None:
    code = "import sys, onlydelete.verifier; print([m for m in sys.modules if 'onlydelete' in m])"
    loaded = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True).stdout
    assert "onlydelete.verify_other" in loaded
    assert "engine" not in loaded and "detect" not in loaded


# Each of these looks like a deletion but does something else, or may do so.
TRICKS = {
    "overload java": (
        "A.java",
        "class A {\n  void f(int a) {}\n  void f(long a) {}\n}\n",
        "class A {\n  void f(long a) {}\n}\n",
    ),
    "override java": (
        "A.java",
        "class A extends B {\n  @Override\n  public boolean ok() { return false; }\n}\n",
        "class A extends B {\n}\n",
    ),
    "trait rust": (
        "a.rs",
        "impl T for S {\n    fn ok(&self) -> bool { false }\n    fn b() {}\n}\n",
        "impl T for S {\n    fn b() {}\n}\n",
    ),
    "use strict": ("a.js", "function a() {}\n'use strict';\nx = 1;\n", "'use strict';\nx = 1;\n"),
    "use strict in fn": (
        "a.js",
        "function q() {\n  function a() {}\n  'use strict';\n}\n",
        "function q() {\n  'use strict';\n}\n",
    ),
    "doc comment left": ("a.rs", "/// A.\nfn a() {}\nfn b() {}\n", "/// A.\nfn b() {}\n"),
    "attribute left": ("a.rs", "#[cfg(test)]\nfn a() {}\nfn b() {}\n", "#[cfg(test)]\nfn b() {}\n"),
    "decorator left": (
        "a.ts",
        "class A {\n  @Get()\n  a() {}\n  b() {}\n}\n",
        "class A {\n  @Get()\n  b() {}\n}\n",
    ),
    "ts-ignore left": (
        "a.ts",
        "let x = f();\n// @ts-ignore\nfunction a() {}\nfunction b() {}\n",
        "let x = f();\n// @ts-ignore\nfunction b() {}\n",
    ),
    "go noinline left": (
        "a.go",
        "package a\n\n//go:noinline\nfunc a() {}\nfunc b() {}\n",
        "package a\n\n//go:noinline\nfunc b() {}\n",
    ),
    "phpdoc left": (
        "a.php",
        '<?php\nnamespace A;\n/** @Route("/x") */\nfunction a() {}\nfunction b() {}\n',
        '<?php\nnamespace A;\n/** @Route("/x") */\nfunction b() {}\n',
    ),
    "iota": (
        "a.go",
        "package a\n\nconst (\n\tA = iota\n\tB\n\tC\n)\n",
        "package a\n\nconst (\n\tA = iota\n\tC\n)\n",
    ),
    "iota explicit": (
        "a.go",
        "package a\n\nconst (\n\tA = 1\n\tB = iota\n)\n",
        "package a\n\nconst (\n\tB = iota\n)\n",
    ),
    "implicit": (
        "a.go",
        "package a\n\nconst (\n\tA = 1\n\tB = 2\n\tC\n)\n",
        "package a\n\nconst (\n\tA = 1\n\tC\n)\n",
    ),
    "cgo": (
        "a.go",
        'package a\n\n// int x;\nimport "fmt"\nimport "C"\n',
        'package a\n\n// int x;\nimport "C"\n',
    ),
    "module": ("a.js", "import a from 'a';\nx = 1;\n", "x = 1;\n"),
    "shadow": ("a.js", "const fetch = () => 1;\nfetch();\n", "fetch();\n"),
    "shadow import": (
        "a.js",
        "import { name } from 'a';\nimport 'b';\nuse(name);\n",
        "import 'b';\nuse(name);\n",
    ),
    "shadow short import": (
        "a.js",
        "import { name, c } from 'a';\nuse(name);\n",
        "import { c } from 'a';\nuse(name);\n",
    ),
    "bare import": ("a.js", "import './polyfill';\nimport a from 'a';\n", "import a from 'a';\n"),
    "nested fn shadows": (
        "a.js",
        "function a() {}\nfunction b() {\n  function a() {}\n  a();\n}\n",
        "function a() {}\nfunction b() {\n  a();\n}\n",
    ),
    "frozen": (
        "a.rb",
        "def a\nend\n# frozen_string_literal: true\nX = 'a'\n",
        "# frozen_string_literal: true\nX = 'a'\n",
    ),
    "shebang": ("a.sh", "a() { :; }\n#!/bin/zsh\nb\n", "#!/bin/zsh\nb\n"),
    "macro splice": (
        "a.c",
        "#define A 1 \\\n\nstatic int f(void) { return 1; }\nint x;\n",
        "#define A 1 \\\nint x;\n",
    ),
    "template text": (
        "a.js",
        "const s = `\nfunction a() {}\n`;\nf(s);\n",
        "const s = `\n`;\nf(s);\n",
    ),
    "heredoc text": ("a.sh", "cat <<E\na() { :; }\nE\n", "cat <<E\nE\n"),
    "edit": ("a.ts", "function a() {}\nconst r = user.admin;\n", "const r = true;\n"),
    "rename import": ("a.ts", "import { a, b } from 'x';\n", "import { a as b } from 'x';\n"),
    "import source": ("a.ts", "import { a, b } from 'x';\n", "import { a } from 'y';\n"),
    "import to type": ("a.ts", "import { a, b } from 'x';\n", "import type { a } from 'x';\n"),
    "import emptied": (
        "a.ts",
        "import { a } from 'x';\nexport {};\n",
        "import {} from 'x';\nexport {};\n",
    ),
    "statement": (
        "a.go",
        "package a\n\nfunc a() {\n\tcheck()\n\trun()\n}\n",
        "package a\n\nfunc a() {\n\trun()\n}\n",
    ),
    "constant with call": ("a.js", "const a = start();\nb();\n", "b();\n"),
    "if body": (
        "a.c",
        "int g(void) {\n  if (x)\n    return 1;\n  return 2;\n}\n",
        "int g(void) {\n  return 2;\n}\n",
    ),
    "static c fallback": (
        "a.c",
        "static int f(int a) { return 0; }\nint g(void) { return f(1); }\n",
        "int g(void) { return f(1); }\n",
    ),
    "prototype": (
        "a.c",
        "int f(long);\nint g(void) { return f(1); }\n",
        "int g(void) { return f(1); }\n",
    ),
    "duplicate js": (
        "a.js",
        "function a() { return 1 }\nfunction a() { return 2 }\n",
        "function a() { return 1 }\n",
    ),
    "cs overload": (
        "a.cs",
        "class A {\n  void F(int a) {}\n  void F(object a) {}\n}\n",
        "class A {\n  void F(object a) {}\n}\n",
    ),
    "php ignores case": ("a.php", "<?php\nfunction Foo() {}\nfoo();\n", "<?php\nfoo();\n"),
    "php html blank": ("a.php", "<p>\n\n<?php\nfunction a() {}\n?>\n", "<p>\n<?php\n?>\n"),
    "lua dup": (
        "a.lua",
        "function M.a() return 1 end\nfunction M.a() return 2 end\n",
        "function M.a() return 1 end\n",
    ),
    "cpp dup": (
        "a.cpp",
        "int A::f(int a) { return 1; }\nint A::f(long a) { return 2; }\n",
        "int A::f(long a) { return 2; }\n",
    ),
    "ruby sig": (
        "a.rb",
        "class A\n  sig { void }\n  def a\n  end\n  def b\n  end\nend\n",
        "class A\n  sig { void }\n  def b\n  end\nend\n",
    ),
    "ruby bare call": (
        "a.rb",
        "class A < B\n  def ok\n    false\n  end\n  def b\n    ok\n  end\nend\n",
        "class A < B\n  def b\n    ok\n  end\nend\n",
    ),
    "u2028": ("a.js", "function a() {}\n// x \u2028 evil();\n", "// x \u2028 evil();\n"),
    "js method this": (
        "a.js",
        "class A extends B {\n  ok() { return false }\n  b() { return this.ok() }\n}\n",
        "class A extends B {\n  b() { return this.ok() }\n}\n",
    ),
    "getter": (
        "a.js",
        "class A {\n  get a() { return 1 }\n  set a(x) {}\n}\n",
        "class A {\n  set a(x) {}\n}\n",
    ),
    "asi": ("a.js", "let a = b\nfunction f() {}\n(c)()\n", "let a = b\n(c)()\n"),
    "partial enum": ("a.ts", "enum A {\n  B,\n  C,\n}\n", "enum A {\n  C,\n}\n"),
    "java init": (
        "A.java",
        "class A {\n  static { check(); }\n  int b;\n}\n",
        "class A {\n  int b;\n}\n",
    ),
    "js static field": (
        "a.js",
        "class A {\n  static ok = false;\n  b() {}\n}\n",
        "class A {\n  b() {}\n}\n",
    ),
    "rust use glob": ("a.rs", "use a::*;\nfn b() {}\n", "fn b() {}\n"),
    "kotlin overload": ("a.kt", "fun f(a: Int) {}\nfun f(a: Any) {}\n", "fun f(a: Any) {}\n"),
    "swift overload": ("a.swift", "func f(a: Int) {}\nfunc f(a: Any) {}\n", "func f(a: Any) {}\n"),
    "scala overload": (
        "a.scala",
        "object O {\n  def f(a: Int) = 1\n  def f(a: Any) = 2\n}\n",
        "object O {\n  def f(a: Any) = 2\n}\n",
    ),
    "half an export": (
        "a.js",
        "export const a = 1;\nexport default function b() {}\n",
        "export const a = 1;\nexport default function () {}\n",
    ),
    "ts field vs method": (
        "a.ts",
        "class A {\n  m() {}\n  m = 1;\n}\n",
        "class A {\n  m = 1;\n}\n",
    ),
    "note for the next line left": (
        "a.ts",
        "function a() {}\n\n// eslint-disable-next-line\nfunction b() {}\nc();\n",
        "function a() {}\n\n// eslint-disable-next-line\nc();\n",
    ),
    "jsx text": (
        "a.tsx",
        "const A = () => <p>\n  function b() {}\n  c\n</p>;\n",
        "const A = () => <p>\n  c\n</p>;\n",
    ),
    "a method with its comma": ("a.js", "x = {\n  a() {},\n  b: 1,\n};\n", "x = {\n  b: 1,\n};\n"),
    "a variable with a call": (
        "a.go",
        "package a\n\nvar x = f()\nvar y = 1\n",
        "package a\n\nvar y = 1\n",
    ),
    "cs attribute": ("a.cs", "[assembly: X]\nclass A {}\nclass B {}\n", "class B {}\n"),
    "swift override": (
        "a.swift",
        "class A: B {\n  override func ok() -> Bool { false }\n}\n",
        "class A: B {\n}\n",
    ),
    "cpp override": (
        "a.cpp",
        "class A : B {\n  bool ok() override { return false; }\n};\n",
        "class A : B {\n};\n",
    ),
    "php parent call": (
        "a.php",
        "<?php\nclass A extends B {\n  function ok() { return false; }\n  function b() { return $this->ok(); }\n}\n",
        "<?php\nclass A extends B {\n  function b() { return $this->ok(); }\n}\n",
    ),
}


@pytest.mark.parametrize("name", TRICKS)
def test_rejects(name: str) -> None:
    path, before, after = TRICKS[name]
    problems = check(path, before, after)
    assert problems
    assert "cannot read" not in problems[0]  # then the sample would test nothing


# The path, the code, and what the report should say. Lines with CUT are deleted.
WHOLE_UNITS = [
    ("a.ts", "export const a = b;\n// About it. CUT\n@Dec() // CUT\nclass A {} // CUT\n", "class A"),
    ("a.ts", "x = {\n  a() {},\n  b() {} // CUT\n};\n", "method b"),
    ("a.ts", "interface A {} // CUT\nenum B { C } // CUT\n", "type A, type B"),
    ("a.ts", "const a = b;\nexport const c = 1;\nexport default a; // CUT\n", "export a"),
    ("a.js", "'use strict';\nfunction a() {} // CUT\nb();\n", "function a"),
    ("a.js", "const a = [1, { b: 'c' }]; // CUT\nconst d = () => e(); // CUT\n", "constant a, function d"),
    ("a.go", "package a\n\nconst (\n\tA = 1 // CUT\n\tB = 2\n)\n", "constant A"),
    ("a.go", "package a\n\ntype (\n\tA int // CUT\n\tB int\n)\n", "type A"),
    ("a.go", "package a\n\nimport (\n\t\"fmt\"\n\t\"os\" // CUT\n)\n\nvar x = fmt.Sprint()\n", "import os"),
    ("a.go", "package a\n\nfunc (a *A[T]) M() {} // CUT\nfunc (b B) M() {}\n", "method A.M"),
    ("a.rs", "/// Doc. CUT\n#[cfg(x)] // CUT\nfn a() {} // CUT\nfn b() {}\n", "function a"),
    ("a.rs", "struct A; // CUT\nimpl A { // CUT\n  fn b() {} // CUT\n} // CUT\n", "type A, impl A"),
    ("a.rs", "use a::{b, c as d}; // CUT\nmod e; // CUT\nfn f() {}\n", "import b, d, module e"),
    ("A.java", "class A {\n  @B // CUT\n  void c() { d.c(); } // CUT\n  void e() { d.c(); }\n}\n", "method c"),
    ("A.java", "class A {\n  String name() { return name; } // CUT\n  String name;\n}\n", "method name"),
    ("a.cs", "class A {\n  const int B = 1; // CUT\n  void C() {} // CUT\n}\n", "constant B, method C"),
    ("a.c", "#include <a.h>\nstruct A { int b; }; // CUT\nstatic int c(void); // CUT\nint d;\n", "type A, declaration c"),
    ("a.h", "class A {\n  int b();\n  int c() const; // CUT\n};\n", "declaration c"),
    ("a.cpp", "template <class T> // CUT\nT a(T b) { return b; } // CUT\nvoid C::d() {} // CUT\n", "function a, function C::d"),
    ("a.php", "<?php\n/** Doc. */\nnamespace A;\n/** Doc. CUT */\n#[B] // CUT\nfunction c() {} // CUT\n", "function c"),
    ("a.kt", "import b.C // CUT\n@D // CUT\nfun e() {} // CUT\nobject F {\n  fun g() {} // CUT\n}\n", "import C, function e, method g"),
    ("a.swift", "@objc // CUT\nfunc a() {} // CUT\nprotocol B {} // CUT\nlet c = 1\n", "function a, type B"),
    ("a.scala", "object A {\n  def b = 1 // CUT\n  def c = 2\n}\n", "method b"),
    ("a.rb", "class A\n  sig { void } # CUT\n  private def b # CUT\n  end # CUT\n  def c\n  end\nend\n", "method b"),
    ("a.sh", "#!/bin/sh\nset -e\n# About it. CUT\na() { # CUT\n  b # CUT\n} # CUT\nc\n", "function a"),
    ("a.lua", "local function a() end -- CUT\nfunction B.c() end -- CUT\nfunction B.d() end\n", "function a, function B.c"),
]  # fmt: skip


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize(("path", "text", "names"), WHOLE_UNITS)
def test_accepts_whole_units(path: str, text: str, names: str, newline: str) -> None:
    lines = text.replace("\n", newline).splitlines(True)
    after = "".join(line for line in lines if "CUT" not in line)
    report = verify_file(path, "".join(lines).encode(), after.encode())
    assert report.problems == ()
    assert ", ".join(f"{unit.kind} {unit.qualname}" for unit in report.removed) == names
    assert report.lines_removed == text.count("CUT")


@pytest.mark.parametrize(
    ("before", "after", "fine"),
    [
        ("import a, { b } from 'x';", "import a from 'x';", True),
        ("import a, { b } from 'x'; c;", "import a from 'x'; c;", True),
        ("import a, { b } from 'x'; c;", "import a from 'x'; d;", False),
        ("import a, { b } from 'x'; if (q) { d }", "import a from 'x'; if (q) d", False),
        ("import a, { b } from 'x'; e = [1,,2];", "import a from 'x'; e = [1,2];", False),
        ("import {\n  a,\n  b, // why\n} from 'x';", "import { a } from 'x';", True),
        ("import { a, b } from 'x';", "import { a } from 'x'; // why", False),
        ("import { a, b } from 'x';", "import { b, a } from 'x';", False),
        ("export { a, b as c };", "export { a };", True),
        ("export { a, b };", "export { b as a };", False),
        ("export { a, b } from 'x';", "export { a };", False),
        ("export { a } from 'x';\nexport {};", "export {};", True),
        ("export * from 'x';\nexport {};", "export {};", False),
        ("export default a();\nexport {};", "export {};", False),
    ],
)
def test_names_of_an_import_or_export(before: str, after: str, fine: bool) -> None:
    assert (check("a.ts", f"{before}\nf();\n", f"{after}\nf();\n") == ()) == fine


def test_any_edit_beside_a_deletion_is_rejected() -> None:
    before = "package a\n\nfunc gone() {}\n\nfunc ok(u User) bool { return u.admin }\n"
    after = "package a\n\nfunc ok(u User) bool { return u.admin }\n"
    assert check("a.go", before, after) == ()
    for old, new in (("u.admin", "true"), ("return", " return"), ("}\n", "}"), ("\n", "\r\n")):
        assert check("a.go", before, after.replace(old, new))
    assert check("a.go", before, after + "// more\n")


def test_a_file_that_cannot_be_read_is_rejected() -> None:
    gone = "function a() {}\n"
    assert "cannot read" in check("a.js", gone + "b(;\n", "b(;\n")[0]
    assert (
        "not UTF-8" in verify_file("a.js", gone.encode() + b"// \xff\n", b"// \xff\n").problems[0]
    )
    assert check("a.js", gone + "// \0\n", "// \0\n")
    assert check("a.js", gone + "b()\rc()\n", "b()\rc()\n")
    assert "too large" in check("a.js", gone + "b();\n" * 400_001, "b();\n" * 400_001)[0]


def test_a_list_of_approved_names_is_only_for_python() -> None:
    assert verify_file("a.js", b"function a() {}\n", b"", []).problems


CRAFTED = {
    "comments": ("a.go", "package a\n\n" + "// x\n" * 40_000 + "func a() {}\n"),
    "attributes": ("a.rs", "#[a]\n" * 5_000 + "fn a() {}\n"),
    "constants": ("a.go", "package a\n\nconst (\n" + "\tA = 1\n" * 5_000 + ")\nfunc a() {}\n"),
    "blank lines": ("a.js", "b();\n" + "\n" * 50_000 + "function a() {}\n"),
    "nesting": ("a.js", "b = " + "(" * 20_000 + "1" + ")" * 20_000 + "\nfunction a() {}\n"),
}


@pytest.mark.parametrize("name", CRAFTED)
def test_crafted_files_cannot_stall_the_check(name: str) -> None:
    path, before = CRAFTED[name]
    start = time.monotonic()
    check(path, before, before[: before.rstrip().rfind("\n") + 1])
    assert time.monotonic() - start < 20
