#!/bin/zsh
set -eu
root="${0:A:h:h}"
source "$root/scripts/install-macos-lib.sh"
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
stage="$scratch/new"
dest="$scratch/My App"
mkdir "$stage" "$dest"
print old > "$dest/version"
print new > "$stage/version"
rollback_check() {
    [[ "$(<"$1/version")" == new ]]
    return 1
}
! replace_anticx_directory "$stage" "$dest" rollback_check
[[ "$(<"$dest/version")" == old ]]
[[ "$(<"$stage/version")" == new ]]
replace_anticx_directory "$stage" "$dest"
[[ "$(<"$dest/version")" == new ]]
backups=("$scratch"/.anticx-backup.*/previous/version(N))
[[ ${#backups} == 1 && "$(<"${backups[1]}")" == old ]]

# The build key changes with source or asset bytes and is independent of checkout path.
mkdir -p "$scratch/source/Sources" "$scratch/source/Resources"
print code > "$scratch/source/Sources/main.swift"
print data > "$scratch/source/Info.plist"
print script > "$scratch/source/build.sh"
print image > "$scratch/source/Resources/AppIcon.icns"
first=$(anticx_macos_build_key "$scratch/source")
cp -R "$scratch/source" "$scratch/elsewhere"
[[ "$first" == "$(anticx_macos_build_key "$scratch/elsewhere")" ]]
print changed >> "$scratch/source/Resources/AppIcon.icns"
[[ "$first" != "$(anticx_macos_build_key "$scratch/source")" ]]
