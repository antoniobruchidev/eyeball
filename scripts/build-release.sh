#!/usr/bin/env bash
# Makes the files that a release of Eyeball carries for scripts/install.sh, from the commit that is
# checked out:
#
#   scripts/build-release.sh X.Y.Z
#
#   dist-release/eyeball-X.Y.Z-py3-none-any.whl   the server, with the web page built into it
#   dist-release/constraints.txt                  the versions of its libraries, from uv.lock
#   dist-release/SHA256SUMS                       the checksums of the two
#   dist-release/release-notes.md                 what CHANGELOG.md says about X.Y.Z
#
# So CHANGELOG.md needs its section for X.Y.Z before this runs. It uploads and tags nothing: it ends
# with the commands that do, for a person to decide on. It needs git, Node with npm, uv, python3, and
# the network for npm, for uv.lock and for what builds the wheel.
set -euo pipefail
unset CDPATH NODE_ENV # with NODE_ENV=production npm would leave out what builds the page
umask 022

die() { printf '%s\n' "$*" >&2; exit 1; }

[ $# -eq 1 ] && [[ "$1" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "usage: scripts/build-release.sh X.Y.Z"
version="$1"
repository="antoniobruchidev/eyeball"
cd "$(dirname "${BASH_SOURCE[0]}")/.."
for program in git npm uv python3; do
  command -v "$program" >/dev/null || die "Making a release needs $program, which is not on the PATH."
done

# same_version FILE PATTERN: the file must name the version that is being released.
same_version() {
  local found
  found="$(sed -n "s/$2/\\1/p" "$1")"
  [ "$found" = "$version" ] || die "$1 has version ${found:-none}, not $version. Nothing was built."
}

same_version scripts/install.sh '^VERSION="\([^"]*\)"$'
same_version pyproject.toml '^version = "\([^"]*\)"$'
same_version web/package.json '^  "version": "\([^"]*\)",\{0,1\}$'
changes="$(git status --porcelain --untracked-files=all)"
[ -z "$changes" ] || die "The checkout has changes. Commit them or remove them first:
$changes"

# The text under "## [X.Y.Z]", up to the next heading of that size.
notes="$(awk -v heading="## [$version]" '
  /^## / { inside = index($0, heading) == 1; next }
  inside && (started || /[^ ]/) { started = 1; print }' CHANGELOG.md)"
[ -n "$notes" ] || die "CHANGELOG.md says nothing about $version. Move what is new from [Unreleased] to a section that begins with ## [$version], commit that, and run this again. Nothing was built."

# The tag may come after the build. One that is there already must be on what is built.
commit="$(git rev-parse --verify 'HEAD^{commit}')"
tag="v$version"
tagged=no
if git rev-parse -q --verify "refs/tags/$tag" >/dev/null; then
  [ "$(git rev-parse -q --verify "refs/tags/$tag^{commit}")" = "$commit" ] ||
    die "The tag $tag is on another commit than the one that is checked out. Nothing was built."
  tagged=yes
fi

out="$PWD/dist-release"
wheel="eyeball-$version-py3-none-any.whl"
mkdir -p "$out"
# What an earlier run made goes first: after a failure nothing is left that could be published.
rm -f -- "$out/$wheel" "$out/constraints.txt" "$out/SHA256SUMS" "$out/release-notes.md"
work="$(mktemp -d "$out/.build.XXXXXX")"
trap 'rm -rf -- "$work"' EXIT

# A copy of the commit alone: nothing that is untracked or ignored here, such as an earlier build of
# the page or a local settings file, can get into the release.
mkdir "$work/source" "$work/built" "$work/files"
git archive "$commit" | tar -x -C "$work/source"
SOURCE_DATE_EPOCH="$(git log -1 --format=%ct "$commit")" # the dates inside the wheel
export SOURCE_DATE_EPOCH

# --frozen below takes uv.lock as it is, also one from before a library changed in pyproject.toml.
(cd "$work/source" && uv lock --check) ||
  die "uv.lock does not fit pyproject.toml, or could not be checked. The reason is above. If it does not fit, run uv lock and commit it. Nothing was released."

# The page goes to src/eyeball/static, from where the wheel takes it.
(cd "$work/source/web" && npm ci --include=dev && npm run build) ||
  die "The web page could not be built. The reason is above. Nothing was released."
(cd "$work/source" && uv build --wheel --out-dir "$work/built" "$work/source") ||
  die "The wheel could not be built. The reason is above. Nothing was released."
[ -f "$work/built/$wheel" ] || die "uv built no $wheel. Nothing was released."
python3 -I - "$work/built/$wheel" <<'END' || die "Nothing was released."
import sys, zipfile
names = set(zipfile.ZipFile(sys.argv[1]).namelist())
missing = [n for n in ("eyeball/static/index.html", "eyeball/static/manager.html") if n not in names]
if missing:
    sys.exit(f"The wheel holds no web page: {', '.join(missing)} is not in it.")
END

mv -- "$work/built/$wheel" "$work/files/"
(cd "$work/source" && uv export --frozen --no-dev --no-emit-project --no-hashes) >"$work/files/constraints.txt" ||
  die "The versions of the libraries could not be read from uv.lock. Nothing was released."
(cd "$work/files" && sha256sum "$wheel" constraints.txt >SHA256SUMS)
printf '%s\n' "$notes" >"$work/files/release-notes.md"
chmod 644 "$work/files/"*
mv -- "$work/files/$wheel" "$work/files/constraints.txt" "$work/files/SHA256SUMS" \
  "$work/files/release-notes.md" "$out/"

printf '\nMade these files from commit %s:\n' "$commit"
printf '  %s\n' "$out/$wheel" "$out/constraints.txt" "$out/SHA256SUMS" "$out/release-notes.md"
printf '\nNothing was tagged or uploaded.'
if [ "$tagged" = no ]; then printf ' There is no tag %s yet: it must go on that commit.' "$tag"; fi
# One command: where the tag cannot be pushed, as another one is there, nothing is released on that one.
printf '\nTo publish, run this in %s, all of it at once:\n' "$PWD"
if [ "$tagged" = no ]; then printf "  git tag -a %s -m 'Eyeball %s' %s &&\n" "$tag" "$version" "$commit"; fi
printf '  git push https://github.com/%s.git refs/tags/%s &&\n' "$repository" "$tag"
printf "  gh release create %s --verify-tag --repo %s --title 'Eyeball %s' --notes-file dist-release/release-notes.md dist-release/%s dist-release/constraints.txt dist-release/SHA256SUMS\n" \
  "$tag" "$repository" "$version" "$wheel"
