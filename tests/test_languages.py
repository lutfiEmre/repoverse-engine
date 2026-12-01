"""Tests for the multi-language parser.

Each case is a small but syntactically real file: the regexes are only useful
if they hold up against the shapes these languages are actually written in.
"""

from __future__ import annotations

from pathlib import Path

import pytest

try:
    from repoverse_engine import parser
except ImportError:  # pragma: no cover - fallback when run from the package directory
    import parser


SAMPLES: dict[str, tuple[str, str, list[str], list[str]]] = {
    # extension: (language, source, expected functions, expected classes)
    ".go": (
        "go",
        """package main

import (
    "fmt"
    "myapp/internal/store"
)

type Server struct {
    port int
}

type Handler interface {
    Serve()
}

func NewServer(port int) *Server {
    return &Server{port: port}
}

func (s *Server) Start() error {
    fmt.Println("up")
    return nil
}
""",
        ["NewServer", "Start"],
        ["Server", "Handler"],
    ),
    ".rs": (
        "rust",
        """mod config;
use crate::config::Settings;

pub struct Engine {
    name: String,
}

pub enum Mode { Fast, Slow }

impl Engine {
    pub fn new(name: String) -> Self {
        Engine { name }
    }
}

fn helper() -> u32 { 42 }
""",
        ["new", "helper"],
        ["Engine", "Mode"],
    ),
    ".java": (
        "java",
        """package com.example.app;

import com.example.app.util.Helper;

public class OrderService {
    private final Helper helper;

    public OrderService(Helper helper) {
        this.helper = helper;
    }

    public int total(int a, int b) {
        return a + b;
    }
}
""",
        ["total"],
        ["OrderService"],
    ),
    ".rb": (
        "ruby",
        """require_relative 'helpers/format'

module Billing
  class Invoice
    def initialize(total)
      @total = total
    end

    def self.build(total)
      new(total)
    end

    def paid?
      true
    end
  end
end
""",
        ["initialize", "build", "paid?"],
        ["Billing", "Invoice"],
    ),
    ".php": (
        "php",
        """<?php
require_once 'lib/database.php';

class UserRepository
{
    public function findById(int $id)
    {
        return null;
    }
}

function bootstrap()
{
    return new UserRepository();
}
""",
        ["findById", "bootstrap"],
        ["UserRepository"],
    ),
    ".swift": (
        "swift",
        """import Foundation

struct Point {
    var x: Double
}

class Renderer {
    func draw() {}
}

func makeRenderer() -> Renderer {
    return Renderer()
}
""",
        ["draw", "makeRenderer"],
        ["Point", "Renderer"],
    ),
    ".kt": (
        "kotlin",
        """package com.example

import com.example.util.Logger

class Repository {
    fun load(id: Int): String = "x"
}

object Registry

fun topLevel() {}
""",
        ["load", "topLevel"],
        ["Repository", "Registry"],
    ),
    ".cs": (
        "csharp",
        """using System;
using MyApp.Services;

namespace MyApp
{
    public class Calculator
    {
        public int Add(int a, int b)
        {
            return a + b;
        }
    }
}
""",
        ["Add"],
        ["Calculator"],
    ),
    ".cpp": (
        "cpp",
        """#include "engine.h"

class Widget {
public:
    int value;
};

int compute(int a, int b) {
    return a + b;
}
""",
        ["compute"],
        ["Widget"],
    ),
}


@pytest.mark.parametrize("extension", sorted(SAMPLES))
def test_language_symbols(tmp_path: Path, extension: str):
    language, source, functions, classes = SAMPLES[extension]
    (tmp_path / f"sample{extension}").write_text(source)

    result = parser.scan_repository(tmp_path)
    assert len(result["nodes"]) == 1, f"{extension} file was not picked up"

    node = result["nodes"][0]
    assert node["type"] == language

    for name in functions:
        assert name in node["functions"], f"{extension}: missing function {name} in {node['functions']}"
    for name in classes:
        assert name in node["classes"], f"{extension}: missing class {name} in {node['classes']}"
    assert node["loc"] > 0


def test_jsx_and_module_extensions_are_scanned(tmp_path: Path):
    """`.jsx`, `.mjs` and `.cjs` were previously skipped entirely."""

    (tmp_path / "a.jsx").write_text("export function Button() { return null; }\n")
    (tmp_path / "b.mjs").write_text("export const run = () => 1;\n")
    (tmp_path / "c.cjs").write_text("function boot() {}\nmodule.exports = { boot };\n")

    ids = {node["id"] for node in parser.scan_repository(tmp_path)["nodes"]}
    assert ids == {"a.jsx", "b.mjs", "c.cjs"}


def test_relative_include_becomes_an_edge(tmp_path: Path):
    (tmp_path / "engine.h").write_text("#pragma once\nstruct Engine { int id; };\n")
    (tmp_path / "main.cpp").write_text('#include "engine.h"\n\nint main() { return 0; }\n')

    edges = parser.scan_repository(tmp_path)["edges"]
    assert {"source": "main.cpp", "target": "engine.h"} in edges


def test_rust_mod_becomes_an_edge(tmp_path: Path):
    (tmp_path / "config.rs").write_text("pub struct Settings { pub debug: bool }\n")
    (tmp_path / "main.rs").write_text("mod config;\n\nfn main() {}\n")

    edges = parser.scan_repository(tmp_path)["edges"]
    assert {"source": "main.rs", "target": "config.rs"} in edges


def test_java_package_import_becomes_an_edge(tmp_path: Path):
    (tmp_path / "com" / "example" / "util").mkdir(parents=True)
    (tmp_path / "com" / "example" / "util" / "Helper.java").write_text(
        "package com.example.util;\npublic class Helper {}\n"
    )
    (tmp_path / "com" / "example" / "App.java").write_text(
        "package com.example;\nimport com.example.util.Helper;\npublic class App {}\n"
    )

    edges = parser.scan_repository(tmp_path)["edges"]
    assert {"source": "com/example/App.java", "target": "com/example/util/Helper.java"} in edges


def test_package_only_languages_produce_no_false_edges(tmp_path: Path):
    """Go imports name packages, not files — a guessed edge would be wrong."""

    (tmp_path / "store.go").write_text("package store\n\ntype Store struct{}\n")
    (tmp_path / "main.go").write_text('package main\n\nimport "myapp/store"\n\nfunc main() {}\n')

    result = parser.scan_repository(tmp_path)
    assert len(result["nodes"]) == 2
    assert result["edges"] == []
