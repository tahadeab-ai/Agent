"""Verify that resolver removes only the unused Supermemory dependency closure."""
import argparse
import hashlib
import importlib.util
import json
import re
from pathlib import Path

import yaml

# The exact previous fixture verifier is preserved and separately hash-checked.
prev_path = Path(__file__).resolve().parent.parent / "sdk7-lock" / "verify_lock.py"
spec = importlib.util.spec_from_file_location("previous_lock_verifier", prev_path)
prev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prev)

EXPECTED_REMOVED = {
    "@supermemory/tools@3.3.2",
    "supermemory@5.1.8",
    "lru-cache@11.5.2",
}
EXPECTED_REMOVED_SNAPSHOTS = {
    "@supermemory/tools@3.3.2(@ai-sdk/provider@4.0.43)(ai@7.1.23(zod@4.6.7))(undici@8.14.1)",
    "supermemory@5.1.8",
    "lru-cache@11.5.2",
}
BASE_SHA = "768bf51bd8334b7641ade7cc7f73fe261fbf30ac08d98bc169adea573b0dabbd"
OLD_MANIFEST_SHA = "8757fcf196f8f49bddb8246312b689d8bfdf6e7ab01d38a268efaedeb95dbd36"
NEW_MANIFEST_SHA = "3ab75287d648f979d2fcc4214b672aec5930b9b692ead15edfbb5346a619fa15"
REMOVE_ROOT = "@supermemory/tools"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def snapshot_closure(lock, roots):
    known, pending = set(), list(roots)
    while pending:
        key = pending.pop()
        if key in known:
            continue
        prev.require(key in lock["snapshots"], "Unresolved snapshot")
        known.add(key)
        snap = lock["snapshots"][key]
        for group in ("dependencies", "optionalDependencies"):
            pending.extend(f"{name}@{ref}" for name, ref in snap.get(group, {}).items())
    return known


def verify_graph(old_manifest, new_manifest, old, new):
    expected_manifest = dict(old_manifest)
    expected_manifest["dependencies"] = dict(old_manifest["dependencies"])
    prev.require(expected_manifest["dependencies"].pop(REMOVE_ROOT) == "3.3.2",
                 "Unexpected original SM root")
    prev.require(expected_manifest == new_manifest, "Manifest change is not solely the SM root removal")
    prev.require(old["settings"] == new["settings"] and old["overrides"] == new["overrides"],
                 "Lock settings or overrides drift")
    old_roots = prev.direct_roots(old, old_manifest)
    new_roots = prev.direct_roots(new, new_manifest)
    expected_roots = {k: v for k, v in old_roots.items() if k != REMOVE_ROOT}
    prev.require(new_roots == expected_roots, "Retained direct snapshot/version drift")
    all_old = snapshot_closure(old, old_roots.values())
    retained = snapshot_closure(old, expected_roots.values())
    prev.require(len(all_old) == 577 and all_old == set(old["snapshots"]),
                 "Original snapshot count or reachability changed")
    prev.require(len(retained) == 574 and all_old - retained == EXPECTED_REMOVED_SNAPSHOTS,
                 "Exclusive original snapshot closure differs")
    old_packages = {prev.base_key(k) for k in all_old}
    retained_packages = {prev.base_key(k) for k in retained}
    prev.require(old_packages == set(old["packages"]) and len(old_packages) == 577,
                 "Original package count or reachability changed")
    prev.require(len(retained_packages) == 574 and old_packages - retained_packages == EXPECTED_REMOVED,
                 "Exclusive original package closure differs")
    # No new versions, peer reassignment, optional-flag toggles, orphan entries,
    # shared transitive drift or retained snapshot-edge changes allowed.
    prev.require(set(new["packages"]) == retained_packages, "Unexpected package addition/removal")
    prev.require(set(new["snapshots"]) == retained, "Unexpected retained snapshot addition/removal")
    prev.require(snapshot_closure(new, new_roots.values()) == retained, "Unreachable candidate snapshots")
    # Ordinary snapshot edges are already checked. Peer qualifiers embedded
    # in keys/references must not refer to an exact pruned package/version.
    qualified_refs = set(new["snapshots"]) | set(new_roots.values())
    for snap in new["snapshots"].values():
        for group in ("dependencies", "optionalDependencies"):
            qualified_refs.update(f"{name}@{ref}" for name, ref in snap.get(group, {}).items())
    for ref in qualified_refs:
        prev.require(not any(re.search(r"\(" + re.escape(pruned) + r"(?=[()])", ref)
                             for pruned in EXPECTED_REMOVED),
                     "Retained peer qualifier refers to pruned package: " + ref)
    prev.require(all(new["snapshots"][k] == old["snapshots"][k] for k in retained),
                 "Retained snapshot metadata or dependency edge changed")
    # Exact importer entries, not only the specifier/version projection.
    expected_importer = {
        "dependencies": {k: v for k, v in old["importers"]["."]["dependencies"].items() if k != REMOVE_ROOT},
        "devDependencies": old["importers"]["."]["devDependencies"],
    }
    prev.require(new["importers"] == {".": expected_importer}, "Unexpected importer metadata")
    missing = {}
    for k in retained_packages:
        a, b = old["packages"][k], new["packages"][k]
        if a == b:
            continue
        # pnpm 10.24 may drop libc when registry metadata is abbreviated.
        # Only restore original known libc on the identical package/version
        # and integrity, with every other metadata field already exact.
        prev.require("libc" in a and "libc" not in b and
                     {key: value for key, value in a.items() if key != "libc"} == b
                     and a["libc"] in (["glibc"], ["musl"]),
                     "Retained package metadata/integrity drift: " + k)
        missing[k] = a["libc"][0]
    prev.require(len(missing) <= 43, "Unexpected libc reconciliation count")
    return missing


def reconcile(raw_old, raw_new, missing):
    old_text = raw_old.decode("utf-8", "strict")
    new_text = raw_new.decode("utf-8", "strict")
    _, old_section = old_text.split("\npackages:\n", 1)
    old_packages, _ = old_section.split("\nsnapshots:\n", 1)
    prefix, section = new_text.split("\npackages:\n", 1)
    new_packages, suffix = section.split("\nsnapshots:\n", 1)
    for key, lib in sorted(missing.items()):
        pattern = r"(?m)^  (?:" + re.escape("'" + key + "'") + "|" + re.escape(key) + r"):\n(?:(?:    [^\n]*)\n)+"
        a, b = re.findall(pattern, old_packages), re.findall(pattern, new_packages)
        line = f"    libc: [{lib}]\n"
        prev.require(len(a) == len(b) == 1 and a[0].count(line) == 1 and a[0].replace(line, "") == b[0]
                     and new_packages.count(b[0]) == 1, "Ambiguous or non-exact libc normalization: " + key)
        new_packages = new_packages.replace(b[0], a[0], 1)
    normalized = (prefix + "\npackages:\n" + new_packages + "\nsnapshots:\n" + suffix).encode()
    prev.require(len(normalized) - len(raw_new) == sum(len(f"    libc: [{v}]\n") for v in missing.values()),
                 "Unexpected normalized byte delta")
    # Reversibility proves there was no textual change outside these exact lines.
    for key, lib in sorted(missing.items()):
        pattern = r"(?m)^  (?:" + re.escape("'" + key + "'") + "|" + re.escape(key) + r"):\n(?:(?:    [^\n]*)\n)+"
        b = re.findall(pattern, new_packages)
        line = f"    libc: [{lib}]\n"
        prev.require(len(b) == 1 and b[0].count(line) == 1, "Ambiguous libc reverse reconciliation")
        new_packages = new_packages.replace(b[0], b[0].replace(line, ""), 1)
    prev.require((prefix + "\npackages:\n" + new_packages + "\nsnapshots:\n" + suffix).encode() == raw_new,
                 "Reconciliation not exactly reversible")
    return normalized


def main():
    parser = argparse.ArgumentParser()
    for opt in ("old-package", "new-package", "old-lock", "generated-lock", "out"):
        parser.add_argument("--" + opt, required=True, type=Path)
    args = parser.parse_args()
    old_manifest_raw = prev.read_regular(args.old_package, 65536)
    new_manifest_raw = prev.read_regular(args.new_package, 65536)
    prev.require(sha(old_manifest_raw) == OLD_MANIFEST_SHA and sha(new_manifest_raw) == NEW_MANIFEST_SHA,
                 "Exact manifest hash mismatch")
    raw_old, old = prev.parse_lock(args.old_lock)
    raw_new, new = prev.parse_lock(args.generated_lock)
    prev.require(sha(raw_old) == BASE_SHA, "Exact normalized baseline hash mismatch")
    missing = verify_graph(json.loads(old_manifest_raw), json.loads(new_manifest_raw), old, new)
    normalized = reconcile(raw_old, raw_new, missing)
    prev.require(len(normalized) <= prev.MAX_LOCK, "Normalized lock exceeds byte bound")
    normalized_tree = yaml.load(normalized.decode(), Loader=prev.StrictYaml)
    prev.require(all(normalized_tree[k] == new[k] for k in new if k != "packages"),
                 "Non-package lock sections changed during reconciliation")
    prev.require(normalized_tree["packages"] == {k: old["packages"][k] for k in new["packages"]},
                 "Retained metadata not exactly restored")
    # Verify complete graph again after reconciliation.
    prev.require(verify_graph(json.loads(old_manifest_raw), json.loads(new_manifest_raw), old, normalized_tree) == {},
                 "Reconciliation incomplete")
    diff, stats = prev.bounded_diff(raw_old, normalized)
    report = {
        "scope": "lock-only removal of unused Supermemory dependency; no build or merge approval",
        "baseline_sha256": sha(raw_old),
        "resolver_raw_sha256": sha(raw_new),
        "candidate_sha256": sha(normalized),
        "original_packages": 577,
        "candidate_packages": 574,
        "removed_versions": sorted(EXPECTED_REMOVED),
        "removed_snapshots": sorted(EXPECTED_REMOVED_SNAPSHOTS),
        "added_versions": [],
        "retained_snapshot_graph_exact": True,
        "retained_package_metadata_exact": True,
        "retained_direct_roots_exact": True,
        "restored_libc": dict(sorted(missing.items())),
        "provider_utils_versions": sorted(k for k in normalized_tree["packages"] if prev.pkg_name(k) == "@ai-sdk/provider-utils"),
        "diff": stats,
        "not_merge_approval": True,
    }
    prev.require(report["provider_utils_versions"] == ["@ai-sdk/provider-utils@5.0.99"],
                 "Provider SDK advisory target changed")
    report_bytes = (json.dumps(report, indent=2, ensure_ascii=True) + "\n").encode()
    prev.require(len(report_bytes) <= 128 * 1024, "Review report exceeds bound")
    prev.require(args.out.is_dir() and not args.out.is_symlink() and not any(args.out.iterdir()),
                 "Fresh artifact directory required")
    files = {
        "pnpm-lock.yaml": normalized,
        "lock-review.json": report_bytes,
        "lock-diff.txt": diff.encode(),
    }
    files["SHA256SUMS"] = "".join(sha(data) + "  " + name + "\n" for name, data in files.items()).encode()
    for name, data in files.items():
        with (args.out / name).open("xb") as f:
            f.write(data)
    print(json.dumps({"candidate_sha256": report["candidate_sha256"], "removed_versions": sorted(EXPECTED_REMOVED),
                      "retained_snapshots": 574, "restored_libc_count": len(missing), "not_merge_approval": True}))


if __name__ == "__main__":
    main()
