//! Hands the crate the version of the Python package it is built into.
//!
//! `pyproject.toml` holds it and maturin does not pass it on; the crate's own
//! version says nothing about which `pyguara` a library belongs to.

fn main() {
    println!("cargo:rerun-if-changed=pyproject.toml");
    let manifest = std::fs::read_to_string("pyproject.toml").unwrap_or_default();
    let version = manifest
        .lines()
        .skip_while(|line| line.trim() != "[project]")
        .skip(1)
        .take_while(|line| !line.trim_start().starts_with('['))
        .find_map(|line| line.trim().strip_prefix("version")?.trim_start().strip_prefix('='))
        .map(|value| value.trim().trim_matches('"'))
        .unwrap_or("unknown");
    println!("cargo:rustc-env=PYGUARA_VERSION={version}");
}
