#!/usr/bin/env bash
# Stage the official native CLI without running it. Run on the Linux VPS only.
set -euo pipefail
cd "$(dirname "$0")"
[[ $(uname -s) == Linux && $(uname -m) == x86_64 ]] || { echo 'Requires Linux x86_64' >&2; exit 1; }
umask 077
version=2.1.352
digest=8bc94a846d365351c589c3e249b3c15de0f4fa7b17e32b903ad137d9cfdfa2fa
size=319918768
binary=$(mktemp .claude-tmp.XXXXXXXX)
trap 'rm -- "$binary"' EXIT
curl --proto '=https' --proto-redir '=https' --fail --silent --show-error --location \
  --connect-timeout 15 --max-time 240 --retry 2 --max-filesize "$size" \
  "https://downloads.claude.ai/claude-code-releases/$version/linux-x64/claude" -o "$binary"
[[ $(wc -c < "$binary") == "$size" ]] || { echo 'Unexpected Claude binary size' >&2; exit 1; }
printf '%s  %s\n' "$digest" "$binary" | sha256sum --check -
chmod 0555 "$binary"
mv -T -- "$binary" claude
trap - EXIT
echo "Verified official Claude Code $version for Linux x86_64."
