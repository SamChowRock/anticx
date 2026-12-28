#!/bin/zsh
set -eu

cd -- "${0:A:h}"
build_dir="${PWD:h}/build"
source "${PWD:h:h}/scripts/install-macos-lib.sh"
output="$build_dir/AI 额度.app"
mkdir -p "$build_dir/module-cache"
gemini_web_runner="../../agentbridge-kit/current/gemini_web.mjs"
key=$(anticx_macos_build_key "$PWD" "$gemini_web_runner")
if [[ "${1:-}" == "--if-needed" ]] && anticx_macos_app_current "$output" "$key"; then
    print -r -- "$output"
    exit 0
fi

stage=$(mktemp -d "$build_dir/.anticx-build.XXXXXXXX")
trap '/bin/rm -rf -- "$stage"' EXIT
app="$stage/AI 额度.app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
print -r -- "$key" > "$app/Contents/Resources/BuildInputs.sha256"
/usr/bin/xcrun swiftc -O -parse-as-library \
    -target "$(/usr/bin/uname -m)-apple-macosx13.0" \
    -module-cache-path "$build_dir/module-cache" \
    Sources/*.swift -o "$app/Contents/MacOS/QuotaMeter"
/bin/cp Info.plist "$app/Contents/Info.plist"
/bin/cp "$gemini_web_runner" "$app/Contents/Resources/gemini_web.mjs"

# The bundle icon is required for macOS notification banners.
/bin/cp Resources/AppIcon.icns "$app/Contents/Resources/AppIcon.icns"
for asset in AppIconDark.png AppIconLight.png; do
    [[ -f "Resources/$asset" ]] && /bin/cp "Resources/$asset" "$app/Contents/Resources/$asset"
done

sign_with_local_identity() (
    umask 077
    local signing_dir="$HOME/Library/Application Support/AI Quota Meter/signing"
    local scratch password keychain identity_name="AntiCX AI Quota Meter Local Signing"
    /bin/mkdir -p "$signing_dir" || return 1
    /bin/chmod 700 "$signing_dir" || return 1
    zmodload zsh/system || return 1
    : >> "$signing_dir/lock" || return 1
    zsystem flock -t 10 "$signing_dir/lock" || return 1

    scratch=$(/usr/bin/mktemp -d "${TMPDIR:-/tmp}/anticx-signing.XXXXXXXX") || return 1
    keychain="$scratch/signing.keychain-db"
    trap '[[ ! -f "$keychain" ]] || /usr/bin/security delete-keychain "$keychain" >/dev/null 2>&1; /bin/rm -rf -- "$scratch"' EXIT

    if [[ ! -f "$signing_dir/identity.p12" ]]; then
        if [[ ! -s "$signing_dir/password" ]]; then
            /usr/bin/openssl rand -hex 24 > "$signing_dir/password" || return 1
        fi
        /bin/cat > "$scratch/openssl.cnf" <<EOF
[req]
distinguished_name = subject
prompt = no
x509_extensions = signing
[subject]
CN = $identity_name
[signing]
basicConstraints = critical,CA:false
keyUsage = critical,digitalSignature
extendedKeyUsage = codeSigning
EOF
        /usr/bin/openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 3650 \
            -config "$scratch/openssl.cnf" -keyout "$scratch/key.pem" -out "$scratch/cert.pem" 2>/dev/null &&
        /usr/bin/openssl pkcs12 -export -inkey "$scratch/key.pem" -in "$scratch/cert.pem" \
            -out "$signing_dir/identity.new" -passout "file:$signing_dir/password" &&
        /bin/mv -f "$signing_dir/identity.new" "$signing_dir/identity.p12" || return 1
    fi

    # A temporary keychain lets codesign use the same local certificate in each build session.
    password=$(<"$signing_dir/password")
    [[ -n "$password" ]] &&
    /usr/bin/security create-keychain -p "$password" "$keychain" &&
    /usr/bin/security unlock-keychain -p "$password" "$keychain" &&
    /usr/bin/security import "$signing_dir/identity.p12" -k "$keychain" -f pkcs12 \
        -P "$password" -T /usr/bin/codesign >&2 &&
    /usr/bin/codesign --force --timestamp=none --keychain "$keychain" --sign "$identity_name" "$app"
)

if [[ -n "${QUOTA_METER_SIGN_IDENTITY:-}" ]]; then
    /usr/bin/codesign --force --sign "$QUOTA_METER_SIGN_IDENTITY" "$app"
elif ! sign_with_local_identity; then
    print -u2 'Could not sign with the AI Quota Meter local identity. The previous build was kept.'
    print -u2 'Set QUOTA_METER_SIGN_IDENTITY=- explicitly to produce an ad hoc build.'
    exit 1
fi
/usr/bin/codesign --verify --strict "$app"
if [[ "$key" != "$(anticx_macos_build_key "$PWD" "$gemini_web_runner")" ]]; then
    print -u2 "Build inputs changed during compilation."
    exit 1
fi
replace_anticx_directory "$app" "$output"
print -r -- "$output"
