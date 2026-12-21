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
# The archive is reproducible for a fixed ref: entries are sorted, owners are
# normalized to root, mtimes are fixed, and gzip is invoked with -n (no
# timestamp/filename header). Build from an annotated release tag (vX.Y.Z) and
# upload the exact resulting file as the GitHub release asset.
set -euo pipefail

version="${1:-1.0.0}"
ref="${2:-v${version}}"
output="${3:-dist/msi-center-${version}.tar.gz}"

repo_root="$(git rev-parse --show-toplevel)"
cd "$repo_root"

if ! git rev-parse --verify --quiet "${ref}^{commit}" >/dev/null; then
  echo "error: git ref not found: ${ref}" >&2
  exit 1
fi

tmp_dir="$(mktemp -d)"
trap 'rm -rf "$tmp_dir"' EXIT
top_dir="msi-center-${version}"
mkdir -p "${tmp_dir}/${top_dir}"

git archive --format=tar "$ref" -- . ':(exclude)packaging' \
  | tar -xf - -C "${tmp_dir}/${top_dir}"

mkdir -p "$(dirname "$output")"
LC_ALL=C TZ=UTC tar \
  --sort=name \
  --mtime='2026-12-21 00:00:00 UTC' \
  --owner=0 --group=0 --numeric-owner \
  --format=gnu \
  -C "$tmp_dir" -cf - "$top_dir" \
  | gzip -n -9 > "$output"

sha256sum "$output"
