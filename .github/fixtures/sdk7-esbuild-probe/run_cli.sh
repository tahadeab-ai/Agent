#!/usr/bin/env bash
set -euo pipefail
umask 077
test "$#" -eq 2
project="$(realpath "$1")"
proof="$(realpath "$2")"
test "${project##*/}" = project
test "$(id -u)" != 0
test "$(ip -o link show | wc -l)" = 1
ip -o link show | grep -q '^[0-9]\+: lo:'
test -z "${POSTGRES_URL:-}${DATABASE_URL:-}${AUTH_SECRET:-}${CRON_SECRET:-}${OPENAI_API_KEY:-}${ANTHROPIC_API_KEY:-}${COMPOSIO_API_KEY:-}${AI_GATEWAY_API_KEY:-}${TELEGRAM_BOT_TOKEN:-}${TELEGRAM_WEBHOOK_SECRET:-}"
test "$(node --version)" = v24.24.0
test "$(pnpm --version)" = 10.24.0
cd "$project"
test -d node_modules/.pnpm
test -z "$(find node_modules/.pnpm -maxdepth 1 \( -name '@esbuild-kit+*' -o -name 'esbuild@0.18.20*' -o -name '@esbuild+*@0.18.20*' \) -print)"
package_dir="$(dirname "$(node -p 'require.resolve("drizzle-kit")')")"
python -IB - "$project" "$package_dir" <<'PY'
import hashlib, json, sys
from pathlib import Path
project,package=map(lambda p:Path(p).resolve(strict=True),sys.argv[1:])
assert package.is_relative_to((project/"node_modules").resolve(strict=True))
expected={
 "bin.cjs":"b4165b8d47e66b2279e9c8f835748fdc2e56e0a54d3ee191896af51ce95d77e1",
 "api.js":"5c39a62e2e5fc1554b8e423b1ffe453ccc975e0ccca0090f0cf3210aeb6c49fc",
 "index.js":"8ef5913ff14e559ca9f69bb0bceb5124c58b899bb815dd6d13d41947ff224243",
 "utils.js":"737a7cdb15eb4fb63f86c383beb5c7103c1ab405d4cf93222c060b6743d92991",
 "api.mjs":"680719eabea08e3e7155c822adcaf9343b3d9b30a9baea935be8de8069bcee4e",
 "index.mjs":"07d86d9a7471eda5875af5cbf8f64eb503ed507344179b0d71b3c4dacab41d1a",
 "utils.mjs":"a0d465633177734dddf895bf5df28db110d2187f9274572367db35a3e8f792d7",
 "package.json":"7e2f9e78650d4d55f2fd40e273a68e0bf8c6dc3eee7ab386e09a608628fe097a",
}
runtime={p.name for p in package.iterdir() if p.suffix in {".js",".mjs",".cjs"}}
assert runtime == set(expected)-{"package.json"}
for filename,digest in expected.items():
    file=package/filename
    assert file.is_file() and not file.is_symlink()
    data=file.read_bytes()
    assert hashlib.sha256(data).hexdigest()==digest, filename
    if filename!="package.json":
        assert not any(marker in data for marker in (b"@esbuild-kit",b"esm-loader",b"esbuild-kit/core-utils")), filename
    if filename=="bin.cjs":
        assert data.startswith(b"#!/usr/bin/env node\n")
meta=json.loads((package/"package.json").read_bytes())
assert meta["name"]=="drizzle-kit" and meta["version"]=="0.31.11"
assert meta["bin"]["drizzle-kit"] in ("bin.cjs","./bin.cjs")
assert meta["dependencies"]["@esbuild-kit/esm-loader"]=="^2.5.5"
print("Published archive runtime identities and absent legacy runtime references verified")
PY

# Fresh disposable copy of public schema and existing SQL/snapshot metadata. No credentials or DB.
# Neither check nor generate executes any history or migration SQL.
test -f .fixture-cli/schema.ts
test -f .fixture-cli/drizzle/meta/0000_snapshot.json
test -f .fixture-cli/drizzle/meta/_journal.json
test -f .fixture-cli/drizzle/0000_wakeful_famine.sql
test ! -e .fixture-cli/config.ts
cat > .fixture-cli/config.ts <<'TS'
import { defineConfig } from 'drizzle-kit';
export default defineConfig({
  dialect: 'postgresql',
  schema: './.fixture-cli/schema.ts',
  out: './.fixture-cli/drizzle',
});
TS
# Compare even metadata, config and schema; a CLI unexpectedly creating files is a failure.
snapshot() {
  test -z "$(find .fixture-cli -type l -print)"
  find .fixture-cli -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum
}
snapshot > "$proof/cli.before"
test "$(wc -l < "$proof/cli.before")" -eq 5
pnpm exec drizzle-kit check --config .fixture-cli/config.ts > "$proof/cli.check.log" 2>&1
cat "$proof/cli.check.log"
grep -F "Everything's fine" "$proof/cli.check.log"
pnpm exec drizzle-kit generate --config .fixture-cli/config.ts --name qualification_no_change > "$proof/cli.generate.log" 2>&1
cat "$proof/cli.generate.log"
grep -F "No schema changes, nothing to migrate" "$proof/cli.generate.log"
snapshot > "$proof/cli.after"
cmp "$proof/cli.before" "$proof/cli.after"
printf '%s\n' '{"archive_runtime_hashes_exact":true,"legacy_loader_runtime_references":0,"legacy_loader_installed":false,"check_passed":true,"generate_no_change":true,"fixture_hashes_unchanged":true,"database_connected":false,"migration_executed":false,"not_merge_approval":true}' > "$proof/cli-proof.json"
