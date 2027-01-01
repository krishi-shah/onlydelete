"""One sample per language. A line with CUT must go, and every other line must stay as it is."""

import json
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from onlydelete.cli import app

BOTH = "import { a, c } from './a';\nc(a);\n"
SAMPLES: dict[str, dict[str, str]] = {
    "javascript module": {
        "package.json": '{"private": true}\n',
        "src/main.js": """\
import { used, other } from './util.js';
import fs from 'node:fs'; // CUT
import './setup.js';
import $ from 'jquery';
import React from 'react';
import { helper } from './helper.js'; // CUT

used(other);
""",
        "src/helper.js": "export function helper2() {\n  return 1;\n}\nexport const z = 1;\n",
        "src/setup.js": "window.ready = true;\n",
        "src/util.js": """\
// The header of the file.
export function used() {}
export const other = 1;

// This comment belongs to the next function. CUT
export function unused() { // CUT
  return inner(); // CUT
} // CUT
function inner() { // CUT
  return 2; // CUT
} // CUT
const arrow = () => 3; // CUT
const LIMIT = { a: [1, 2] }; // CUT
const started = start();
let registered = class { static { go(); } };
class Plain { // CUT
  run() {} // CUT
} // CUT
class Active {
  static { go(); }
}
class Box {
  #gone() {} // CUT
  #used() {}
  open() { this.#used(); }
}
export { Box, started };
export default function Page() {}
""",
    },
    "javascript in a page": {
        "index.html": "<button onclick=\"save()\"></button>\n",
        "page.js": "function save() {}\nfunction maybe() {}\n",
    },
    # Found in Nikola and LNbits: a bundled library inside made the file look like a module.
    "javascript in a page with a bundle": {
        "page.js": "function show() {\n  require('x');\n  a.exports.b = 1;\n}\n",
        "page.tmpl": "show();\n",
        "node.js": "function gone() {} // CUT\nmodule.exports = { a };\n",
    },
    "javascript library": {
        "package.json": '{"name": "x", "main": "index.js"}\n',
        "index.js": "import './lib.js';\nfunction hidden() {} // CUT\nexport const a = b;\n",
        "lib.js": "export function api() {}\n",
    },
    "javascript imported as a whole": {
        "a.js": "import * as all from './b.js';\nall[name]();\n",
        "b.js": "export function one() {}\n",
    },
    "next.js page": {
        "app/page.tsx": "export const revalidate = 60;\nexport default () => null;\n",
        "app/store.ts": "export const state = 1;\nexport function gone() {} // CUT\n",
        "app/other.ts": "import { state } from '@/app/store';\nuse(state);\n",
    },
    "typescript": {
        "a.ts": """\
import type { Gone } from './b'; // CUT
import { Loaded } from './b'; // CUT
import { keep } from './b';
interface Unused { // CUT
  a: string; // CUT
} // CUT
type Alias = string; // CUT
enum Color { Red } // CUT
@Component({})
class Registered {}
export class Service {
  private unused(): void {} // CUT
  @HostListener('x')
  private heard(): void {}
  private used(): void {}
  public open(): void { this.used(); keep(); }
}
""",
        "b.ts": "export type Gone = 1;\nexport class Loaded {}\nexport const keep = start();\n",
        "c.ts": "import { Gone, Loaded, Service } from './b';\nuse<Gone>(Loaded, Service);\n",
    },
    "go": {
        "go.mod": "module example.com/x\n",
        "main.go": """\
package main

import (
\t"fmt"
\t"os" // CUT
\t_ "embed"
)

func main() { fmt.Println(used) }

// helper is not used by anything. CUT
func helper() { // CUT
\tos.Exit(1) // CUT
} // CUT

func Exported() {} // CUT

const used = 1
const unused = 2 // CUT

type gone struct{} // CUT

//go:linkname linked runtime.linked
func linked() {}

func init() {}
""",
        "lib/lib.go": "package lib\n\nfunc Public() {}\n\nfunc private() {} // CUT\n\n"
        "func (t T) String() string { return \"\" }\n",
    },
    # Found in Hugo: a tool runs these functions by name.
    "go build targets": {
        "magefile.go": "//go:build mage\n\npackage main\n\nfunc Build() {}\n\n"
        "func old() {} // CUT\n",
    },
    "rust": {
        "Cargo.toml": '[package]\nname = "x"\n',
        "src/main.rs": """\
mod other;

fn main() { used(); }
fn used() {}

/// Not used. CUT
#[inline] // CUT
fn unused() {} // CUT
pub fn open() {} // CUT
#[no_mangle]
pub extern "C" fn from_c() {}
#[test]
fn checks() {}
struct Point; // CUT
struct Shape;
impl Drop for Shape { fn drop(&mut self) {} }
impl Shape {
    fn area(&self) {} // CUT
}
""",
        "src/other.rs": "const MAX: u8 = 1; // CUT\n",
    },
    "rust library": {
        "Cargo.toml": '[package]\nname = "x"\n',
        "src/lib.rs": "pub fn open() {}\nfn hidden() {} // CUT\n",
    },
    "java": {
        "A.java": """\
import java.util.List; // CUT
import java.util.Map;
import java.util.*;

public class A {
    private static final int OLD = 1; // CUT
    private static final long serialVersionUID = 1L;
    private Map<String, String> map;
    private int field = 2;
    private void unused() {} // CUT
    @PostConstruct
    private void start() {}
    private void readObject(java.io.ObjectInputStream in) {}
    private void looked() {}
    private void called() {}
    public void open() { called(); }
    void near() {}
    private static class Inner {} // CUT
}
""",
        "ATest.java": 'class ATest { Object m = A.class.getDeclaredMethod("looked"); }\n',
    },
    "c": {
        "a.c": """\
#define HANDLER(x) handle_##x
#include "a.h"

static int unused(void) { // CUT
    return 1; // CUT
} // CUT
static char *pointer(void) { return 0; } // CUT
static int handle_open(void) { return 1; }
static int used(void) { return 1; }
static int in_header(void) { return 1; }
static void __attribute__((constructor)) before(void) {}
int open_to_all(void) { return used(); }
""",
        "a.h": "#define CALL() in_header()\nstatic int shared(void) { return 1; }\n",
    },
    "c++": {
        "a.cpp": """\
namespace {
int hidden() { return 1; } // CUT
int kept() { return 1; }
}
static void to_json(int a) {}
int A::method() { return kept(); }
int other() { return 1; }
""",
    },
    "c#": {
        "A.cs": """\
public class A {
    private void Unused() {} // CUT
    private void Used() {}
    private const int Old = 1; // CUT
    [Hook] private void Hooked() {}
    public void Open() { Used(); }
    void Near() {}
}
public class Player : MonoBehaviour {
    private void Update() {}
}
public partial class Half {
    private void Other() {}
}
""",
    },
    "ruby": {
        "a.rb": """\
class Plain
  def open
    used
  end

  private

  def used; end
  def unused; end # CUT
  def empty?; end # CUT
end
class Child < Parent
  private
  def hook; end
end
class Mixed
  include Thing
  private
  def hook2; end
end
def top; end
""",
    },
    "php": {
        "a.php": """\
<?php
namespace App;
use Lib\\Extra; // CUT
use Lib\\Used;
use Lib\\Gone; # CUT

class A {
    private function unused() {} // CUT
    private function MixedCase() {}
    public function open(Used $x) { $this->mixedcase(); }
    private const OLD = 1; // CUT
    public function other() {}
}
""",
        "b.php": "<?php\nclass B {\n    private function one() {}\n"
        "    function go($n) { $this->$n(); }\n}\n",
    },
    "kotlin": {
        "A.kt": """\
package a

import a.b.Gone // CUT
import a.b.getValue

class A {
    private fun unused() {} // CUT
    private fun used() {}
    @Hook
    private fun hooked() {}
    fun open() { used() }
}
private fun top() = 1 // CUT
""",
    },
    "swift": {
        "A.swift": """\
import UIKit
class A {
    private func unused() {} // CUT
    fileprivate func used() {}
    @objc private func tapped() {}
    func open() { used() }
}
""",
    },
    "scala": {
        "A.scala": """\
object A {
  private def unused = 1 // CUT
  private def used = 1
  private implicit def convert(a: Int): String = ""
  def open = used
}
""",
    },
    "bash": {
        "run.sh": "#!/bin/bash\nused() {\n  echo\n}\n"
        "unused() { # CUT\n  echo # CUT\n} # CUT\nused\n",
        "lib.sh": "helper() {\n  echo\n}\n",
    },
    "bash that builds names": {
        "run.sh": '#!/bin/bash\ncmd_start() {\n  echo\n}\n"cmd_$1"\n',
    },
    "lua": {
        "a.lua": "local M = {}\nlocal function unused() end -- CUT\n"
        "local function used() end\nfunction M.x() used() end\nreturn M\n",
    },
}  # fmt: skip


def git(root: Path, *args: str) -> str:
    config = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.autocrlf=false"]
    done = subprocess.run(["git", *config, *args], cwd=root, check=True, capture_output=True)
    return done.stdout.decode()


def make_repo(root: Path, files: dict[str, str], newline: str = "\n") -> Path:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8", newline=newline)
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "c")
    return root


def clean(root: Path, *args: str) -> str:
    result = CliRunner().invoke(app, ["clean", str(root), *args])
    assert result.exit_code == 0, result.output
    return result.output


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("name", SAMPLES)
def test_sample(name: str, newline: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    files = SAMPLES[name]
    make_repo(tmp_path, files, newline)
    clean(tmp_path)
    monkeypatch.chdir(tmp_path)
    checked = CliRunner().invoke(app, [])
    assert checked.exit_code == 0, checked.output
    for path, text in files.items():
        want = [line for line in text.splitlines() if "CUT" not in line and line.strip()]
        data = (tmp_path / path).read_bytes().decode()
        assert [line for line in data.splitlines() if line.strip()] == want, path
        assert newline == "\n" or "\n" not in data.replace("\r\n", "")


@pytest.mark.parametrize(
    ("line", "left"),
    [
        ("import { a, b, c } from 'x';", "import { a, c } from 'x';"),
        ("import { a, c, b } from 'x';", "import { a, c } from 'x';"),
        ("import { b, a, c } from 'x';", "import { a, c } from 'x';"),
        ("import a, { b } from 'x'; c;", "import a from 'x'; c;"),
        ("import a, { b, c } from 'x';", "import a, { c } from 'x';"),
        ("import { a, c, d as b } from 'x';", "import { a, c } from 'x';"),
        ("import {\n  a,\n  b,\n  c,\n} from 'x';", "import {\n  a,\n  c,\n} from 'x';"),
    ],
)
def test_one_name_of_an_import(line: str, left: str, tmp_path: Path) -> None:
    make_repo(tmp_path, {"a.js": f"{line}\nuse(a, c);\n"})
    clean(tmp_path)
    assert (tmp_path / "a.js").read_text() == f"{left}\nuse(a, c);\n"


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("a.ts", "// eslint-disable-next-line no-unused-vars\nimport a from 'x';\nexport {};\n"),
        ("a.ts", "import a from 'x'; // eslint-disable-line no-unused-vars\nexport {};\n"),
        ("a.ts", "export {};\n\n// Do not delete, the console needs it.\nfunction a() {}\n"),
        ("src/main.rs", "fn main() {}\n\n#[allow(dead_code)]\nfn a() {}\n"),
    ],
)
def test_code_that_is_there_on_purpose(name: str, text: str, tmp_path: Path) -> None:
    make_repo(tmp_path, {name: text})
    clean(tmp_path)
    assert (tmp_path / name).read_text() == text


@pytest.mark.parametrize("note", ["// eslint-disable-next-line max-len", "// prettier-ignore"])
def test_a_note_for_the_next_line_does_not_move_to_other_code(note: str, tmp_path: Path) -> None:
    start, end = "export const a = b;\n\n", "export function c() {\n  d();\n}\n"
    make_repo(tmp_path, {"a.ts": f"{start}{note}\nfunction gone() {{}}\n{end}", "b.ts": BOTH})
    clean(tmp_path)
    assert (tmp_path / "a.ts").read_text() == start + end


def test_keeps_code_in_a_file_that_the_check_cannot_read(tmp_path: Path) -> None:
    text = "int x = ;\nstatic int gone(void) { return 1; }\n"
    make_repo(tmp_path, {"a.c": text})
    clean(tmp_path)
    assert (tmp_path / "a.c").read_text() == text


@pytest.mark.parametrize("setting", ["verbatimModuleSyntax", "importsNotUsedAsValues"])
def test_typescript_that_keeps_its_imports(setting: str, tmp_path: Path) -> None:
    config = {"tsconfig.json": json.dumps({"compilerOptions": {setting: True}})}
    text = "import a from 'x';\nimport type b from 'x';\nexport const c = d;\n"
    make_repo(tmp_path, {**config, "a.ts": text})
    clean(tmp_path)
    assert (tmp_path / "a.ts").read_text() == text.replace("import type b from 'x';\n", "")


def test_go_keeps_code_if_an_import_has_an_unknown_name(tmp_path: Path) -> None:
    text = (
        'package main\n\nimport "example.com/strange-path"\n\n'
        "func main() {}\n\nfunc unused() { odd.Call() }\n"
    )
    make_repo(tmp_path, {"main.go": text})
    clean(tmp_path)
    assert (tmp_path / "main.go").read_text() == text


def test_app_option_cleans_public_names(tmp_path: Path) -> None:
    make_repo(tmp_path, {"lib/a.go": "package lib\n\nfunc Used() {}\n\nfunc Open() {}\n",
                         "b.go": "package b\n\nvar x = lib.Used()\n"})  # fmt: skip
    clean(tmp_path)
    assert "Open" in (tmp_path / "lib/a.go").read_text()
    clean(tmp_path, "--app")
    assert (tmp_path / "lib/a.go").read_text() == "package lib\n\nfunc Used() {}\n"


@pytest.mark.parametrize("name", ["a.test.ts", "vendor/a.ts", "a.min.js", "a.d.ts", "tests/a.go"])
def test_files_that_are_never_touched(name: str, tmp_path: Path) -> None:
    text = "package a\nfunc a() {}\n" if name.endswith("go") else "export {};\nfunction a() {}\n"
    make_repo(tmp_path, {name: text})
    assert "Found nothing" in clean(tmp_path)


def test_keep_setting_without_python(tmp_path: Path) -> None:
    text = "export {};\nfunction special() {}\n"
    make_repo(tmp_path, {"src/a.js": text, "onlydelete.toml": 'keep = ["src.a.spec*"]\n'})
    clean(tmp_path)
    assert (tmp_path / "src/a.js").read_text() == text


def test_names_languages_that_it_cannot_read(tmp_path: Path) -> None:
    make_repo(tmp_path, {"a.vue": "<script></script>\n", "b.dart": "void f() {}\n"})
    output = clean(tmp_path)
    assert "1 .vue" in output and "1 .dart" in output
