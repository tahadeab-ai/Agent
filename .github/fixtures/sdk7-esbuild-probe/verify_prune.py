"""Qualify only removal of the unused stable Drizzle loader via version-scoped pnpm override."""
import argparse
import hashlib
import importlib.util
import json
import re
from pathlib import Path
import yaml

root = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("stage2", root / "sdk7-lock-stage2" / "verify_prune.py")
stage2 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stage2)
prev = stage2.prev

SELECTOR = "drizzle-kit@0.31.11>@esbuild-kit/esm-loader"
TARGET = "drizzle-kit@0.31.11"
REMOVED = {
  "@esbuild-kit/core-utils@3.3.2",
  "@esbuild-kit/esm-loader@2.6.5",
  "@esbuild/android-arm64@0.18.20",
  "@esbuild/android-arm@0.18.20",
  "@esbuild/android-x64@0.18.20",
  "@esbuild/darwin-arm64@0.18.20",
  "@esbuild/darwin-x64@0.18.20",
  "@esbuild/freebsd-arm64@0.18.20",
  "@esbuild/freebsd-x64@0.18.20",
  "@esbuild/linux-arm64@0.18.20",
  "@esbuild/linux-arm@0.18.20",
  "@esbuild/linux-ia32@0.18.20",
  "@esbuild/linux-loong64@0.18.20",
  "@esbuild/linux-mips64el@0.18.20",
  "@esbuild/linux-ppc64@0.18.20",
  "@esbuild/linux-riscv64@0.18.20",
  "@esbuild/linux-s390x@0.18.20",
  "@esbuild/linux-x64@0.18.20",
  "@esbuild/netbsd-x64@0.18.20",
  "@esbuild/openbsd-x64@0.18.20",
  "@esbuild/sunos-x64@0.18.20",
  "@esbuild/win32-arm64@0.18.20",
  "@esbuild/win32-ia32@0.18.20",
  "@esbuild/win32-x64@0.18.20",
  "buffer-from@1.1.2",
  "esbuild@0.18.20",
  "source-map-support@0.5.21",
  "source-map@0.6.1"
}
BASE_SHA = "796b5568ab80e748f99bf8a22f7041cbf6938e4bfa0f829dd3eccce28174df9a"
OLD_MANIFEST_SHA = "3ab75287d648f979d2fcc4214b672aec5930b9b692ead15edfbb5346a619fa15"

def sha(data):
    return hashlib.sha256(data).hexdigest()

def reachable(snapshots, roots):
    known, pending = set(), list(roots)
    while pending:
        key = pending.pop()
        if key in known:
            continue
        prev.require(key in snapshots, f"Unresolved snapshot {key}")
        known.add(key)
        for group in ("dependencies", "optionalDependencies"):
            pending.extend(f"{name}@{ref}" for name, ref in snapshots[key].get(group, {}).items())
    return known

def verify(old_manifest, new_manifest, old, new):
    expected_manifest = json.loads(json.dumps(old_manifest))
    prev.require(SELECTOR not in expected_manifest["pnpm"]["overrides"], "Override already present")
    expected_manifest["pnpm"]["overrides"][SELECTOR] = "-"
    prev.require(expected_manifest == new_manifest, "Unexpected manifest modification")
    prev.require(old["lockfileVersion"] == new["lockfileVersion"] and old["settings"] == new["settings"], "Lock settings drift")
    prev.require(new["overrides"] == {**old["overrides"], SELECTOR: "-"}, "Unexpected override drift")
    prev.require(new["importers"] == old["importers"], "Direct versions or importer metadata changed")
    old_roots = prev.direct_roots(old, old_manifest)
    new_roots = prev.direct_roots(new, new_manifest)
    prev.require(old_roots == new_roots, "Direct roots drift")
    all_old = reachable(old["snapshots"], old_roots.values())
    prev.require(len(all_old) == 574 and all_old == set(old["snapshots"]), "Unexpected original graph")
    altered = {k: json.loads(json.dumps(v)) for k,v in old["snapshots"].items()}
    prev.require(altered[TARGET]["dependencies"].pop("@esbuild-kit/esm-loader") == "2.6.5", "Unexpected target loader edge")
    retained = reachable(altered, old_roots.values())
    retained_packages = {prev.base_key(k) for k in retained}
    prev.require(all_old - retained == REMOVED and len(retained) == 546, "Exclusive closure differs")
    prev.require(set(old["packages"]) == {prev.base_key(k) for k in all_old}, "Original package reachability drift")
    prev.require(set(old["packages"]) - retained_packages == REMOVED and len(retained_packages) == 546, "Expected package closure differs")
    prev.require(set(new["packages"]) == retained_packages and set(new["snapshots"]) == retained, "Unexpected retained versions or additions")
    prev.require(reachable(new["snapshots"], new_roots.values()) == retained, "Candidate reachability differs")
    prev.require(new["snapshots"] == {k: altered[k] for k in retained}, "Unexpected retained dependency/metadata drift")
    refs = set(new["snapshots"]) | set(new_roots.values())
    for snap in new["snapshots"].values():
        for group in ("dependencies", "optionalDependencies"):
            refs.update(f"{name}@{ref}" for name,ref in snap.get(group, {}).items())
    for ref in refs:
        prev.require(not any(re.search(r"\(" + re.escape(pruned) + r"(?=[()])", ref) for pruned in REMOVED), "Pruned peer qualifier survives")
    missing = {}
    for k in retained_packages:
        a,b = old["packages"][k],new["packages"][k]
        if a == b:
            continue
        prev.require("libc" in a and "libc" not in b and {key:value for key,value in a.items() if key!="libc"} == b
                     and a["libc"] in (["glibc"],["musl"]), "Retained package metadata/integrity changed: "+k)
        missing[k]=a["libc"][0]
    prev.require(len(missing) <= 43, "Too many libc reconciliations")
    return missing

def main():
    parser = argparse.ArgumentParser()
    for k in ("old-package","new-package","old-lock","generated-lock","out"):
        parser.add_argument("--"+k, required=True, type=Path)
    args=parser.parse_args()
    old_m=prev.read_regular(args.old_package,65536); new_m=prev.read_regular(args.new_package,65536)
    prev.require(sha(old_m)==OLD_MANIFEST_SHA, "Exact original package mismatch")
    raw_old,old=prev.parse_lock(args.old_lock)
    raw_new,new=prev.parse_lock(args.generated_lock)
    prev.require(sha(raw_old)==BASE_SHA, "Exact original lock mismatch")
    a,b=json.loads(old_m),json.loads(new_m)
    missing=verify(a,b,old,new)
    normalized=stage2.reconcile(raw_old,raw_new,missing)
    normal_tree=yaml.load(normalized.decode("utf-8"),Loader=prev.StrictYaml)
    prev.require(verify(a,b,old,normal_tree)=={}, "Retained metadata not restored")
    prev.require(normal_tree["packages"]=={k:old["packages"][k] for k in normal_tree["packages"]}, "Retained package metadata mismatch")
    prev.require(all(normal_tree[k]==new[k] for k in new if k!="packages"), "Normalization changed non-package section")
    diff,stats=prev.bounded_diff(raw_old,normalized)
    report={"scope":"scoped unused loader removal; qualification only", "baseline_sha256":sha(raw_old),"resolver_raw_sha256":sha(raw_new),
            "candidate_sha256":sha(normalized),"candidate_package_sha256":sha(new_m),"original_packages":574,"candidate_packages":546,
            "removed_versions":sorted(REMOVED),"added_versions":[],"retained_package_metadata_exact":True,
            "retained_graph_exact_except_target_edge":True,"retained_importers_exact":True,
            "restored_libc":dict(sorted(missing.items())),"diff":stats,"not_merge_approval":True}
    prev.require(args.out.is_dir() and not args.out.is_symlink() and not any(args.out.iterdir()), "Fresh output required")
    files={"pnpm-lock.yaml":normalized,"lock-review.json":(json.dumps(report,indent=2)+"\n").encode(),"lock-diff.txt":diff.encode()}
    files["SHA256SUMS"]="".join(sha(data)+"  "+name+"\n" for name,data in files.items()).encode()
    for name,data in files.items():
        with (args.out/name).open("xb") as f:f.write(data)
    print(json.dumps({"candidate_sha256":report["candidate_sha256"],"retained":546,"removed":28,"not_merge_approval":True}))

if __name__=="__main__":
    main()
