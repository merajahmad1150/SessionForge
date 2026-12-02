#!/usr/bin/env python3
"""
secret_scan.py - safety net that runs before every publish.

Looks at exactly the files git WOULD upload (tracked + new, minus .gitignore) and stops the
publish (exit code 1) if it finds:
  * files that must never be uploaded (logins/cookies, .env, keys, logs, media, model weights, big files)
  * API keys / tokens / passwords / private keys written into text files
  * e-mail addresses (except obvious placeholders), phone numbers, personal user-profile paths
  * any word from your own private list in .personal-terms.txt (git-ignored; one term per line)

Usage:  python scripts/secret_scan.py            scan what would be uploaded
        python scripts/secret_scan.py --staged   scan what is staged right now
A line can opt out with a comment containing:  secretscan: ignore
Only the Python standard library is used.
"""

import fnmatch
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAX_FILE_MB = 5

FORBIDDEN_PATHS = [  # glob patterns, matched against the path with forward slashes
    "profiles/*", "data/*.json", "data/*.bak", "data/*.tmp", "data/*.corrupt_*", "logs/*", ".env", ".env.*",
    "*.key", "*.pem", "*.p12", "*.pfx", "credentials.json", "config.local.json", "secrets.*",
    "*.sqlite", "*.sqlite3", "*.db", "*.cookies", "Cookies", "Login Data", "Web Data",
    "*.mp4", "*.mov", "*.mkv", "*.avi", "*.webm", "*.wav", "*.mp3", "*.m4a", "*.flac",
    "*.safetensors", "*.ckpt", "*.pt", "*.pth", "*.onnx", "*.gguf", "*.zip", "*.rar", "*.7z",
    ".personal-terms.txt",
]
ALLOWED_PATHS = {"data/.gitkeep", "profiles/.gitkeep", "logs/.gitkeep", ".env.example"}

TEXT_SUFFIXES = {".py", ".md", ".txt", ".toml", ".json", ".bat", ".cmd", ".ps1", ".yml", ".yaml", ".ini", ".cfg",
                 ".svg", ".example", ".gitignore", ".gitattributes", ""}

PATTERNS = [
    ("Google API key", re.compile(r"AIza[0-9A-Za-z_\-]{30,}")),
    ("OpenAI-style key", re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}")),
    ("Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}")),
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Private key block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("Hard-coded secret", re.compile(
        r"""(?i)\b(api[_-]?key|secret|token|passw(or)?d|client[_-]?secret|auth)\b\s*[:=]\s*['"][^'"\s{}$%]{8,}['"]""")),
    ("E-mail address", re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")),
    ("Phone number", re.compile(r"(?<![\d.])\+?\d{1,3}[\s\-]?\(?\d{2,4}\)?[\s\-]?\d{3,4}[\s\-]?\d{3,4}(?![\d.])")),
    ("Personal user-profile path", re.compile(r"(?i)[A-Z]:\\Users\\(?!<|%|\{|USERNAME|YourName|Public|Default)[^\\\s'\"]+|/home/(?!user|runner|claude)[a-z0-9_.\-]+/")),
]
EMAIL_OK = re.compile(r"(?i)(example\.(com|org)|users\.noreply\.github\.com|noreply@|your[_.\-]?(name|email)|@email\.com)")
PHONE_MIN_DIGITS = 10


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=False)


def candidate_files(staged_only):
    if staged_only:
        out = git("diff", "--cached", "--name-only", "--diff-filter=ACMR")
    else:
        out = git("ls-files", "--cached", "--others", "--exclude-standard")
    if out.returncode != 0:
        print("secret_scan: could not ask git for the file list:", out.stderr.strip())
        sys.exit(2)
    return [line.strip().strip('"') for line in out.stdout.splitlines() if line.strip()]


def personal_terms():
    f = ROOT / ".personal-terms.txt"
    if not f.is_file():
        return []
    return [t.strip() for t in f.read_text(encoding="utf-8", errors="ignore").splitlines()
            if t.strip() and not t.startswith("#")]


def main():
    staged = "--staged" in sys.argv
    files = candidate_files(staged)
    terms = personal_terms()
    problems = []

    for rel in files:
        rel_posix = rel.replace("\\", "/")
        name = rel_posix.rsplit("/", 1)[-1]
        if rel_posix not in ALLOWED_PATHS:
            for pat in FORBIDDEN_PATHS:
                if fnmatch.fnmatch(rel_posix, pat) or fnmatch.fnmatch(name, pat):
                    problems.append((rel_posix, 0, "Forbidden file type/location", pat))
                    break
        path = ROOT / rel
        if not path.is_file():
            continue
        size_mb = path.stat().st_size / (1024 * 1024)
        if size_mb > MAX_FILE_MB and not rel_posix.startswith("assets/"):
            problems.append((rel_posix, 0, "File larger than %d MB" % MAX_FILE_MB, "%.1f MB" % size_mb))
            continue
        if path.suffix.lower() not in TEXT_SUFFIXES or rel_posix.endswith(("secret_scan.py",)):
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            continue
        for number, line in enumerate(lines, 1):
            if "secretscan: ignore" in line:
                continue
            for label, rx in PATTERNS:
                for m in rx.finditer(line):
                    hit = m.group(0)
                    if label == "E-mail address" and EMAIL_OK.search(hit):
                        continue
                    if label == "Phone number" and sum(c.isdigit() for c in hit) < PHONE_MIN_DIGITS:
                        continue
                    problems.append((rel_posix, number, label, hit[:60]))
            for term in terms:
                if term.lower() in line.lower():
                    problems.append((rel_posix, number, "Your private term", term))

    print("secret_scan: checked %d file(s) %s" % (len(files), "(staged)" if staged else "(everything git would upload)"))
    if not problems:
        print("secret_scan: OK - no secrets, personal data or forbidden files found.")
        return 0
    print("\nsecret_scan: STOP - %d problem(s) found. Nothing was uploaded:\n" % len(problems))
    for rel, number, label, hit in problems:
        where = "%s:%d" % (rel, number) if number else rel
        print("  - %-38s %-28s %s" % (where, label, hit))
    print("\nFix or remove these, add the file to .gitignore, or mark a harmless line with: secretscan: ignore")
    return 1


if __name__ == "__main__":
    sys.exit(main())
