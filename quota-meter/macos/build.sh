#!/bin/zsh
set -eu

cd -- "${0:A:h}"
build_dir="${PWD:h}/build"
app="$build_dir/AI 额度.app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources" "$build_dir/module-cache"
/usr/bin/xcrun swiftc -O -parse-as-library \
    -target "$(/usr/bin/uname -m)-apple-macosx13.0" \
    -module-cache-path "$build_dir/module-cache" \
    Sources/*.swift -o "$app/Contents/MacOS/QuotaMeter"
/bin/cp Info.plist "$app/Contents/Info.plist"

if [[ -d Resources ]]; then
    for asset in AppIcon.icns AppIconDark.png AppIconLight.png; do
        [[ -f "Resources/$asset" ]] && /bin/cp "Resources/$asset" "$app/Contents/Resources/$asset"
    done
fi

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
    print -u2 'Warning: no local signing identity is available. macOS may request Accessibility again after rebuilding.'
    /usr/bin/codesign --force --sign - "$app"
fi
/usr/bin/codesign --verify --strict "$app"
print -r -- "$app"
