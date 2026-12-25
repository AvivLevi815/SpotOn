#!/usr/bin/env bash
# One-time setup of the `spoton` command. Run in Termux, not inside Ubuntu:
#   curl -fsSL https://raw.githubusercontent.com/AvivLevi815/SpotOn/main/phone/install.sh | bash
set -eu

if ! command -v proot-distro >/dev/null || [ -z "${PREFIX:-}" ]; then
    echo "Run this in Termux itself. If the line ends with #, type: exit"
    exit 1
fi

# </dev/null: this script arrives on stdin, and Ubuntu must not swallow it.
proot-distro login ubuntu -- git -C /root/SpotOn pull -q --ff-only origin main </dev/null
curl -fsSL https://raw.githubusercontent.com/AvivLevi815/SpotOn/main/phone/spoton -o "$PREFIX/bin/spoton.new"
chmod +x "$PREFIX/bin/spoton.new"
mv "$PREFIX/bin/spoton.new" "$PREFIX/bin/spoton"
echo "Done. Type: spoton"
