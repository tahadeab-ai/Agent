"""Apply only an exact pre-reviewed source overlay to an isolated PR17 archive."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import stat
import subprocess

BASE = "0ece30d11fd77faa4e0110e2ccfd101f6f60a630"
TREE = "e1fff05a67162b8c580ecafb82e29d5ce8a7127a"
MAX_FILE = 2 * 1024 * 1024
EXPECTED_PARTS = [f"source-part{i}.json" for i in range(1, 6)]
LOCK_SHA = "796b5568ab80e748f99bf8a22f7041cbf6938e4bfa0f829dd3eccce28174df9a"


def need(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def git_blob(data):
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()


def clean_rel(value):
    need(isinstance(value, str) and value and "\\" not in value and "\0" not in value
         and "\n" not in value and "\r" not in value, "Invalid relative path")
    p = PurePosixPath(value)
    need(not p.is_absolute() and str(p) == value and all(x not in (".", "..") for x in p.parts),
         "Noncanonical path")
    return p


def safe_path(root, value):
    p = clean_rel(value)
    current = root
    for part in p.parts:
        current = current / part
        need(not current.is_symlink(), "Symlink in source path: " + value)
    return current


def read_regular(path, limit=MAX_FILE):
    need(path.is_file() and not path.is_symlink(), "Expected bounded regular file")
    need(path.stat().st_size <= limit, "Source file exceeds byte bound")
    data = path.read_bytes()
    need(len(data) <= limit, "Source file exceeds byte bound")
    return data


def reject_duplicates(pairs):
    out = {}
    for k, v in pairs:
        need(k not in out, "Duplicate JSON key")
        out[k] = v
    return out


def read_json(path):
    return json.loads(read_regular(path, 65536).decode("utf-8", "strict"),
                      object_pairs_hook=reject_duplicates)


def allowed_overlay(path):
    clean_rel(path)
    return path in {"package.json", "pnpm-lock.yaml", "README.md", ".env.local.example",
                    "tests/sdk-contract.test.mjs"} or (
                        path.startswith("src/") and path.endswith((".ts", ".tsx")))


def tree_entries(checkout):
    found = subprocess.check_output(["git", "rev-parse", BASE + "^{tree}"], cwd=checkout,
                                    text=True).strip()
    need(found == TREE, "PR17 source tree hash mismatch")
    raw = subprocess.check_output(["git", "ls-tree", "-r", "-z", BASE], cwd=checkout)
    entries = {}
    for record in raw.split(b"\0"):
        if not record:
            continue
        info, filename = record.split(b"\t", 1)
        mode, kind, blob = info.decode("ascii").split(" ")
        path = filename.decode("utf-8", "strict")
        clean_rel(path)
        need(kind == "blob" and mode in ("100644", "100755"), "Unexpected non-regular Git object")
        need(path not in entries, "Duplicate Git tree path")
        entries[path] = (blob, mode)
    need(len(entries) == 60, "Unexpected base tree path count")
    return entries


def verify_tree(root, expected, *, complete):
    for rel, (blob, mode) in expected.items():
        path = safe_path(root, rel)
        data = read_regular(path)
        need(git_blob(data) == blob, "Git source blob mismatch: " + rel)
        if mode is not None:
            actual_exec = bool(path.stat().st_mode & stat.S_IXUSR)
            need(actual_exec == (mode == "100755"), "Git executable mode mismatch: " + rel)
    if complete:
        actual = set()
        for path in root.rglob("*"):
            need(not path.is_symlink(), "Symlink in isolated base archive")
            if path.is_file():
                actual.add(path.relative_to(root).as_posix())
            else:
                need(path.is_dir(), "Unexpected archive entry")
        need(actual == set(expected), "Isolated base archive path set mismatch")


def load_overlay(fixture, base):
    manifest = read_json(safe_path(fixture, "manifest.json"))
    need(set(manifest) == {"base_commit", "base_tree", "expected_base_count",
                          "expected_path_count", "source_parts", "lock_file", "files"},
         "Manifest schema mismatch")
    need(manifest["base_commit"] == BASE and manifest["base_tree"] == TREE and
         manifest["expected_base_count"] == 60 and manifest["expected_path_count"] == 29 and
         manifest["source_parts"] == EXPECTED_PARTS and manifest["lock_file"] == "candidate.pnpm-lock.yaml",
         "Manifest base or schema mismatch")
    rows = {}
    for row in manifest["files"]:
        need(set(row) == {"path", "base_blob", "git_blob", "sha256", "bytes"}, "Overlay row schema")
        path = row["path"]
        need(allowed_overlay(path) and path not in rows, "Unexpected or duplicate overlay path")
        need(row["base_blob"] == (base[path][0] if path in base else None),
             "Manifest preimage blob mismatch: " + path)
        need(isinstance(row["bytes"], int) and 0 < row["bytes"] <= MAX_FILE, "Overlay byte bound")
        rows[path] = row
    need(len(rows) == 29 and sum(r["base_blob"] is None for r in rows.values()) == 4,
         "Unexpected overlay path count")
    payload = {}
    for part in EXPECTED_PARTS:
        doc = read_json(safe_path(fixture, part))
        need(set(doc) == {"files"} and isinstance(doc["files"], list), "Payload schema")
        for item in doc["files"]:
            need(set(item) == {"path", "content"} and isinstance(item["content"], str), "Payload row schema")
            p = item["path"]
            need(p in rows and p != "pnpm-lock.yaml" and p not in payload, "Unexpected payload path")
            payload[p] = item["content"].encode("utf-8", "strict")
    payload["pnpm-lock.yaml"] = read_regular(safe_path(fixture, manifest["lock_file"]))
    need(set(payload) == set(rows) and sha(payload["pnpm-lock.yaml"]) == LOCK_SHA,
         "Payload membership or lock hash mismatch")
    for p, data in payload.items():
        row = rows[p]
        need(len(data) == row["bytes"] and sha(data) == row["sha256"] and
             git_blob(data) == row["git_blob"], "Replacement payload hash mismatch: " + p)
    return payload, rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--checkout", type=Path, required=True)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--mode", choices=("apply", "verify"), required=True)
    args = parser.parse_args()
    need(not args.checkout.is_symlink() and not args.project.is_symlink(), "Unexpected root symlink")
    checkout, project = args.checkout.resolve(), args.project.resolve()
    need(checkout.is_dir() and project.is_dir() and checkout != project and checkout not in project.parents,
         "Project must be disposable and outside checkout")
    fixture = safe_path(checkout, ".github/fixtures/sdk7-source-overlay")
    base = tree_entries(checkout)
    # Original app/root files must still be exact before and after validation.
    verify_tree(checkout, base, complete=False)
    payload, rows = load_overlay(fixture, base)
    expected = dict(base)
    for path, row in rows.items():
        expected[path] = (row["git_blob"], base[path][1] if path in base else "100644")
    if args.mode == "apply":
        verify_tree(project, base, complete=True)
        # All payloads verified before modifying any ephemeral project file.
        for p, data in payload.items():
            dest = safe_path(project, p)
            if p not in base:
                need(not dest.exists() and not dest.is_symlink(), "New file already exists")
                dest.parent.mkdir(parents=True, exist_ok=True)
                with dest.open("xb") as f:
                    f.write(data)
                dest.chmod(0o644)
            else:
                with dest.open("wb") as f:
                    f.write(data)
        verify_tree(project, expected, complete=True)
    else:
        # After build, generated ignored files may exist. All original and
        # overlaid known source files must retain their exact content/mode.
        verify_tree(project, expected, complete=False)
    print(json.dumps({"mode": args.mode, "base_paths": len(base),
                      "verified_project_paths": len(expected), "overlay_paths": len(rows),
                      "lock_sha256": LOCK_SHA, "not_merge_approval": True}))


if __name__ == "__main__":
    main()
