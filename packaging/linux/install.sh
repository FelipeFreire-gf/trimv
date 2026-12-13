#!/bin/sh
# Adiciona o TrimV ao menu de aplicativos (e ao "Abrir com") do usuário atual.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$APPS"
sed "s|TRIMV_DIR|$DIR|g" "$DIR/trimv.desktop" > "$APPS/trimv.desktop"
chmod +x "$APPS/trimv.desktop" "$DIR/TrimV"
command -v update-desktop-database >/dev/null && update-desktop-database "$APPS" || true
echo "TrimV adicionado ao menu de aplicativos."

if ! ldconfig -p 2>/dev/null | grep -q "libmpv\.so"; then
    echo
    echo "ATENÇÃO: a libmpv não foi encontrada. Instale com:"
    echo "  Ubuntu/Debian/Mint:  sudo apt install libmpv2   (ou libmpv1 em versões antigas)"
    echo "  Fedora:              sudo dnf install mpv-libs"
    echo "  Arch/Manjaro:        sudo pacman -S mpv"
fi
