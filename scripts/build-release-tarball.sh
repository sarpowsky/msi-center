#!/usr/bin/env bash
# Build the reproducible release source tarball from a git ref.
#
# Usage: scripts/build-release-tarball.sh [VERSION [REF [OUTPUT]]]
#
# The archive name/content layout matches the GitHub release asset expected by
# packaging/arch/PKGBUILD: msi-center-<VERSION>.tar.gz with a top-level
# msi-center-<VERSION>/ directory. AUR packaging (packaging/) is intentionally
# excluded because PKGBUILD records this archive's own sha256sum; release
# tarballs therefore cannot contain their own checksum in packaging/.
#
# The archive is reproducible for a fixed source tree regardless of umask:
# entries are sorted, modes are normalized, owners are normalized to root,
# mtime is taken from the latest commit touching packaged files (excluding
# packaging/), and gzip is invoked with -n (no timestamp/filename header).
# Build from an annotated release tag (vX.Y.Z) and upload the exact resulting
# file as the GitHub release asset.
set -euo pipefail
umask 022

version="${1:-1.3.0}"
ref="${2:-v${version}}"
output="${3:-dist/msi-center-${version}.tar.gz}"

repo_root="$(git rev-parse --show-toplevel)"
cd "$repo_root"

if ! git rev-parse --verify --quiet "${ref}^{commit}" >/dev/null; then
  echo "error: git ref not found: ${ref}" >&2
  exit 1
fi

ref_type="$(git cat-file -t "$ref" 2>/dev/null || true)"
if [[ "$ref_type" != "tag" ]]; then
  echo "warning: ref '${ref}' is a ${ref_type:-unknown}, not an annotated tag" >&2
fi

pyproject_version="$(
  git show "${ref}:pyproject.toml" 2>/dev/null \
    | sed -n 's/^version = "\([^"]*\)"/\1/p' \
    | head -n 1
)"
if [[ -z "$pyproject_version" || "$pyproject_version" != "$version" ]]; then
  echo "error: version mismatch: requested '${version}' but ${ref}:pyproject.toml has '${pyproject_version:-<missing>}'" >&2
  exit 1
fi

commit_epoch="$(git log -1 --format=%ct "$ref" -- . ':(exclude)packaging')"
if [[ -z "$commit_epoch" ]]; then
  echo "error: could not determine commit timestamp for ${ref}" >&2
  exit 1
fi

tmp_dir="$(mktemp -d)"
trap 'rm -rf "$tmp_dir"' EXIT
top_dir="msi-center-${version}"
mkdir -p "${tmp_dir}/${top_dir}"

git -c core.autocrlf=false archive --format=tar "$ref" -- . ':(exclude)packaging' \
  | tar -xf - -C "${tmp_dir}/${top_dir}"

mkdir -p "$(dirname "$output")"
LC_ALL=C TZ=UTC tar \
  --sort=name \
  --mtime="@${commit_epoch}" \
  --mode='u+rwX,go+rX,go-w' \
  --owner=0 --group=0 --numeric-owner \
  --format=gnu \
  -C "$tmp_dir" -cf - "$top_dir" \
  | gzip -n -9 > "$output"

(cd "$(dirname "$output")" && sha256sum "$(basename "$output")")
