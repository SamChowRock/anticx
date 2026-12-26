# Source from zsh. A staging directory must be on the destination volume.
replace_anticx_directory() (
    setopt localoptions pipefail
    local staged="$1" dest="$2" validate="${3:-}" prepare="${4:-}" backup=""
    [[ -d "$staged" && ! -L "$staged" && ! -L "$dest" ]] || return 1
    [[ ! -e "$dest" || -d "$dest" ]] || return 1
    zmodload zsh/system || return 1
    : >> "$dest.install-lock" || return 1
    zsystem flock -t 10 "$dest.install-lock" || return 1
    if [[ -n "$prepare" ]]; then
        "$prepare" "$dest" || return 1
    fi
    if [[ -d "$dest" ]]; then
        backup=$(mktemp -d "${dest:h}/.anticx-backup.XXXXXXXX") || return 1
        if ! mv -- "$dest" "$backup/previous"; then
            rmdir -- "$backup"
            return 1
        fi
    fi
    if ! mv -- "$staged" "$dest"; then
        if [[ -n "$backup" ]]; then
            mv -- "$backup/previous" "$dest" && rmdir -- "$backup"
        fi
        return 1
    fi
    if [[ -n "$validate" ]] && ! "$validate" "$dest"; then
        if mv -- "$dest" "$staged" && [[ -n "$backup" ]]; then
            mv -- "$backup/previous" "$dest" && rmdir -- "$backup"
        fi
        [[ ! -d "$backup" ]] || print -u2 "Backup retained at $backup/previous"
        return 1
    fi
    if [[ -n "$backup" ]]; then
        print -r -- "Backup: $backup/previous"
        local old_backups=("${dest:h}"/.anticx-backup.*(N/Om))
        if (( ${#old_backups[@]} > 2 )); then
            local stale
            for stale in "${old_backups[@]:2}"; do
                [[ "$stale" == "$backup" ]] && continue
                rm -rf -- "$stale" 2>/dev/null || true
            done
        fi
    fi
)

anticx_macos_build_key() (
    setopt localoptions pipefail
    cd -- "$1" || return 1
    # Check only build inputs and toolchain, with stable paths across checkouts.
    {
        uname -m || return 1
        xcrun --show-sdk-version || return 1
        xcrun swiftc --version 2>&1 || return 1
        print -r -- "${QUOTA_METER_SIGN_IDENTITY:-local}"
        shasum -a 256 build.sh Sources/*.swift Info.plist Resources/*(N) || return 1
    } | shasum -a 256 | cut -d ' ' -f 1
)

anticx_macos_app_current() {
    local app="$1" key="$2"
    [[ -x "$app/Contents/MacOS/QuotaMeter" && -f "$app/Contents/Resources/BuildInputs.sha256" ]] &&
        [[ "$(<"$app/Contents/Resources/BuildInputs.sha256")" == "$key" ]] &&
        /usr/bin/codesign --verify --strict "$app"
}
