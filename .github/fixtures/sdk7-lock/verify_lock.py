"""Compare fresh pnpm 10.24 lock against exact original. Not an install/build gate."""
import argparse
import base64
import collections
import difflib
import hashlib
import json
import re
from pathlib import Path

import yaml

MAX_LOCK = 2 * 1024 * 1024
MAX_PACKAGES = 2000
MAX_DIFF_LINES = 1000
MAX_DIFF_BYTES = 128 * 1024
PACKAGE = re.compile(
    r"(?:@[a-zA-Z0-9._~-]+/)?[a-zA-Z0-9._~-]+@[0-9]+\.[0-9]+\.[0-9]+(?:[-+][a-zA-Z0-9.+-]+)?"
)
# Only these five actual direct versions may change. The two Composio roots
# retain their exact version but need peer-qualified snapshots recomputed.
EXPECTED = {
    "@ai-sdk/anthropic": "4.0.129",
    "@ai-sdk/openai": "4.0.145",
    "@composio/core": "0.35.0",
    "@composio/vercel": "0.14.1",
    "@supermemory/tools": "3.3.2",
    "ai": "7.1.23",
    "zod": "4.6.7",
}
RELATED_ROOTS = set(EXPECTED)
RETAIN_DIRECT_VERSIONS = {"@composio/core", "@composio/vercel"}
BASE_LIMIT = 100  # a reporting threshold, never an automatic merge criterion


class StrictYaml(yaml.SafeLoader):
    """Reject duplicate keys and aliases, neither needed by this lock schema."""

    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            raise ValueError("YAML aliases are not permitted in the lock fixture")
        return super().compose_node(parent, index)

    def construct_mapping(self, node, deep=False):
        result = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if key in result:
                raise ValueError("Duplicate YAML mapping key")
            result[key] = self.construct_object(value_node, deep=deep)
        return result


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def read_regular(path, limit):
    require(path.is_file() and not path.is_symlink(), "Expected regular input")
    require(path.stat().st_size <= limit, "Input exceeds byte limit")
    data = path.read_bytes()
    require(len(data) <= limit and data, "Invalid bounded input")
    return data


def parse_lock(path):
    raw = read_regular(path, MAX_LOCK)
    lock = yaml.load(raw.decode("utf-8", "strict"), Loader=StrictYaml)
    require(isinstance(lock, dict), "Lock must be a mapping")
    require(lock.get("lockfileVersion") == "9.0", "Lockfile schema mismatch")
    require(set(lock) == {"lockfileVersion", "settings", "overrides", "importers", "packages", "snapshots"},
            "Unexpected top-level lock sections")
    require(set(lock["importers"]) == {"."}, "Unexpected workspace importers")
    require(0 < len(lock["packages"]) <= MAX_PACKAGES, "Package bound")
    require(0 < len(lock["snapshots"]) <= 2 * MAX_PACKAGES, "Snapshot bound")
    for key, package in lock["packages"].items():
        require(isinstance(key, str) and PACKAGE.fullmatch(key), "Unexpected package key")
        resolution = package.get("resolution", {})
        # No tarball URLs, Git sources or file links accepted.
        require(set(resolution) == {"integrity"}, "Unexpected package source")
        integrity = resolution["integrity"]
        require(isinstance(integrity, str) and integrity.startswith("sha512-")
                and len(base64.b64decode(integrity[7:], validate=True)) == 64,
                "Invalid package integrity")
    for key, snap in lock["snapshots"].items():
        require(base_key(key) in lock["packages"] and isinstance(snap, dict),
                "Snapshot without package resolution")
        for field in ("dependencies", "optionalDependencies"):
            for name, version in snap.get(field, {}).items():
                require(f"{name}@{version}" in lock["snapshots"], "Unresolved snapshot edge")
    return raw, lock


def base_key(key):
    return key.split("(", 1)[0]


def pkg_name(key):
    return base_key(key).rsplit("@", 1)[0]


def direct_roots(lock, manifest):
    importer = lock["importers"]["."]
    require(set(importer) == {"dependencies", "devDependencies"}, "Root group mismatch")
    roots = {}
    for group in ("dependencies", "devDependencies"):
        require(set(importer[group]) == set(manifest[group]), "Direct package membership changed")
        for name, entry in importer[group].items():
            require(name not in roots and entry["specifier"] == manifest[group][name],
                    "Direct specifier mismatch")
            snap = f"{name}@{entry['version']}"
            require(snap in lock["snapshots"], "Direct version without snapshot")
            roots[name] = snap
    return roots


def closure(lock, roots):
    snapshots = lock["snapshots"]
    known, pending = set(), list(roots)
    while pending:
        key = pending.pop()
        if key in known:
            continue
        known.add(key)
        snap = snapshots[key]
        for field in ("dependencies", "optionalDependencies"):
            pending.extend(f"{name}@{ref}" for name, ref in snap.get(field, {}).items())
    return {base_key(k) for k in known}


def bounded_diff(old_raw, new_raw):
    stream = difflib.unified_diff(
        old_raw.decode("utf-8").splitlines(keepends=True),
        new_raw.decode("utf-8").splitlines(keepends=True),
        fromfile="original/pnpm-lock.yaml",
        tofile="candidate/pnpm-lock.yaml",
        n=2,
    )
    retained, bytes_used, total, plus, minus = [], 0, 0, 0, 0
    for line in stream:
        total += 1
        plus += int(line.startswith("+") and not line.startswith("+++"))
        minus += int(line.startswith("-") and not line.startswith("---"))
        encoded = line.encode("utf-8")
        if len(retained) == total - 1 and len(retained) < MAX_DIFF_LINES and bytes_used + len(encoded) <= MAX_DIFF_BYTES - 256:
            retained.append(line)
            bytes_used += len(encoded)
    omitted = total - len(retained)
    if omitted:
        retained.append(f"\n[Preview truncated: {omitted} diff lines omitted. Recompute from exact candidate and original lock.]\n")
    return "".join(retained), {"lines": total, "added": plus, "removed": minus, "omitted": omitted}


def compare(old_manifest, new_manifest, old, new):
    require({k: v for k, v in old_manifest.items() if k != "dependencies"}
            == {k: v for k, v in new_manifest.items() if k != "dependencies"},
            "Unexpected manifest field/override change")
    require(set(old_manifest["dependencies"]) == set(new_manifest["dependencies"]),
            "Unexpected direct dependency addition or removal")
    for name, value in new_manifest["dependencies"].items():
        require(value == EXPECTED.get(name, old_manifest["dependencies"][name]),
                "Unexpected candidate dependency specification")
    require(old["settings"] == new["settings"] and old["overrides"] == new["overrides"],
            "Lock settings or overrides changed")
    old_roots, new_roots = direct_roots(old, old_manifest), direct_roots(new, new_manifest)
    for name in old_roots:
        if name not in RELATED_ROOTS or name in RETAIN_DIRECT_VERSIONS:
            require(base_key(old_roots[name]) == base_key(new_roots[name]),
                    "Unrelated/preserved direct version changed: " + name)
        if name in RELATED_ROOTS:
            require(base_key(new_roots[name]) == f"{name}@{EXPECTED[name]}",
                    "SDK root not pinned to expected version: " + name)
    for key in set(old["packages"]) & set(new["packages"]):
        require(old["packages"][key]["resolution"] == new["packages"][key]["resolution"],
                "Integrity changed for identical package version: " + key)

    related_old = closure(old, (old_roots[k] for k in RELATED_ROOTS))
    related_new = closure(new, (new_roots[k] for k in RELATED_ROOTS))
    unrelated_old = closure(old, (v for k, v in old_roots.items() if k not in RELATED_ROOTS))
    unrelated_new = closure(new, (v for k, v in new_roots.items() if k not in RELATED_ROOTS))
    related_names = {pkg_name(k) for k in related_old | related_new}
    unrelated_removed = unrelated_old - unrelated_new
    unrelated_added = unrelated_new - unrelated_old
    exclusive_unrelated = sorted(k for k in unrelated_removed | unrelated_added if pkg_name(k) not in related_names)
    shared_unrelated = sorted(k for k in unrelated_removed | unrelated_added if pkg_name(k) in related_names)
    require(not exclusive_unrelated,
            "Exclusive unrelated transitive version drift (bounded): " + ", ".join(exclusive_unrelated[:32]))
    package_added = sorted(set(new["packages"]) - set(old["packages"]))
    package_removed = sorted(set(old["packages"]) - set(new["packages"]))
    snapshot_added = set(new["snapshots"]) - set(old["snapshots"])
    snapshot_removed = set(old["snapshots"]) - set(new["snapshots"])
    # Also reject orphan/unrelated package churn outside the proven SDK dependency graph.
    unrelated_package_churn = sorted(k for k in set(package_added + package_removed)
                                    if pkg_name(k) not in related_names)
    require(not unrelated_package_churn,
            "Package churn outside SDK closure (bounded): " + ", ".join(unrelated_package_churn[:32]))
    return {
        "original_package_count": len(old["packages"]),
        "candidate_package_count": len(new["packages"]),
        "original_snapshot_count": len(old["snapshots"]),
        "candidate_snapshot_count": len(new["snapshots"]),
        "direct_unchanged_versions_verified": True,
        "exclusive_unrelated_transitive_versions_preserved": True,
        "same_version_integrity_preserved": True,
        "lock_settings_and_overrides_unchanged": True,
        "shared_unrelated_version_drift_requires_review": shared_unrelated,
        "package_versions_added": package_added,
        "package_versions_removed": package_removed,
        "snapshot_keys_added_count": len(snapshot_added),
        "snapshot_keys_removed_count": len(snapshot_removed),
        "broad_version_diff_requires_review": len(package_added) + len(package_removed) > BASE_LIMIT,
        "direct_sdk_versions": {name: {"old": base_key(old_roots[name]), "new": base_key(new_roots[name])}
                                for name in sorted(RELATED_ROOTS)},
        "provider_utils_versions_for_advisory_review": sorted(
            k for k in new["packages"] if pkg_name(k) == "@ai-sdk/provider-utils"
        ),
        "not_merge_approval": True,
        "actual_application_install_build_provider_calls_verified": False,
    }


def main():
    parser = argparse.ArgumentParser()
    for name in ("original-package", "candidate-package", "original-lock", "candidate-lock", "out"):
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args()
    original_manifest = json.loads(read_regular(args.original_package, 65536))
    candidate_manifest = json.loads(read_regular(args.candidate_package, 65536))
    old_raw, old = parse_lock(args.original_lock)
    new_raw, new = parse_lock(args.candidate_lock)
    report = compare(original_manifest, candidate_manifest, old, new)
    diff, stats = bounded_diff(old_raw, new_raw)
    report["diff"] = stats
    report["original_lock_sha256"] = hashlib.sha256(old_raw).hexdigest()
    report["candidate_lock_sha256"] = hashlib.sha256(new_raw).hexdigest()
    report_text = json.dumps(report, indent=2, ensure_ascii=True) + "\n"
    require(len(report_text.encode("utf-8")) <= 128 * 1024, "Report byte bound")
    require(args.out.is_dir() and not args.out.is_symlink() and not any(args.out.iterdir()),
            "Fresh artifact directory required")
    files = {
        "pnpm-lock.yaml": new_raw,
        "lock-review.json": report_text.encode("utf-8"),
        "lock-diff.txt": diff.encode("utf-8"),
    }
    files["SHA256SUMS"] = "".join(hashlib.sha256(data).hexdigest() + "  " + name + "\n"
                                for name, data in files.items()).encode("utf-8")
    for name, data in files.items():
        with (args.out / name).open("xb") as output:
            output.write(data)
    print(json.dumps({
        "lock_generation_only": True,
        "candidate_lock_sha256": report["candidate_lock_sha256"],
        "candidate_package_count": report["candidate_package_count"],
        "version_additions": len(report["package_versions_added"]),
        "version_removals": len(report["package_versions_removed"]),
        "shared_unrelated_drift_count": len(report["shared_unrelated_version_drift_requires_review"]),
        "broad_version_diff_requires_review": report["broad_version_diff_requires_review"],
        "not_merge_approval": True,
    }, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, TypeError, OSError, yaml.YAMLError) as exc:
        raise SystemExit("Lock probe failed: " + str(exc)[:2048]) from exc
