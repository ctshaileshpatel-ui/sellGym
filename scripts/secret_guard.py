"""Lightweight secret scanner ported from VEER's secret-guard.js (stdlib only).

Run before committing/pushing:
    .venv\\Scripts\\python.exe scripts\\secret_guard.py
Exits non-zero if any probable secret or private key is found in source files.
"""
from __future__ import annotations

import os
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "dist",
    "build",
    "__pycache__",
    ".pytest_cache",
    "Visoora CyberS",
    "backups",
}
SCAN_EXTS = {".py", ".js", ".jsx", ".ts", ".tsx", ".json", ".yml", ".yaml", ".toml", ".md", ".sh", ".ps1"}

PATTERNS = [
    ("Private Key Block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("Google API Key", re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b")),
    ("Stripe Live Secret", re.compile(r"\bsk_live_[0-9A-Za-z]{20,}\b")),
    ("Razorpay Live Secret", re.compile(r"\brzp_live_[0-9A-Za-z]{14,}\b")),
    ("AWS Access Key ID", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Hardcoded Postgres Password URL", re.compile(r"postgres(?:ql)?://[^:\s]+:(?!password|test|postgres|pass|<|\$)[A-Za-z0-9._~%-]{12,}@(?!localhost|127\.0\.0\.1|postgres|db)\S+")),
    ("Hardcoded Upstash Redis URL", re.compile(r"rediss://default:[A-Za-z0-9=_-]{20,}@")),
]


def scan_repo() -> list[tuple[str, int, str]]:
    findings: list[tuple[str, int, str]] = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fname in filenames:
            path = pathlib.Path(dirpath) / fname
            if fname.startswith(".env") and fname != ".env.example":
                continue
            if path.suffix.lower() not in SCAN_EXTS:
                continue
            if fname == "secret_guard.py":
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            rel = str(path.relative_to(ROOT))
            for lineno, line in enumerate(text.splitlines(), 1):
                for label, pat in PATTERNS:
                    if pat.search(line):
                        findings.append((rel, lineno, label))
    return findings


if __name__ == "__main__":
    hits = scan_repo()
    if hits:
        print(f"SECRET GUARD FAILED: {len(hits)} finding(s)")
        for rel, lineno, label in hits:
            print(f"  {rel}:{lineno} -> {label}")
        sys.exit(1)
    print("SECRET GUARD PASSED: 0 probable secrets found.")
