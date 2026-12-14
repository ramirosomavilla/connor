#!/bin/sh
# Connor installer: curl -fsSL https://raw.githubusercontent.com/ramirosomavilla/connor/main/install.sh | sh
# Installs sox + whisper.cpp (+ espeak-ng on Linux), the app in ~/.local/share/connor/app,
# the `connor` command in ~/.local/bin, and the speech-to-text model.
set -eu

REPO="https://github.com/ramirosomavilla/connor.git"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}/connor"
APP="$DATA/app"
BIN="$HOME/.local/bin"

say() { printf '\033[1mconnor:\033[0m %s\n' "$*"; }
die() { printf '\033[31mconnor:\033[0m %s\n' "$*" >&2; exit 1; }
has() { command -v "$1" >/dev/null 2>&1; }

has git || die "git is required"
has python3 || die "python3 (3.9+) is required"
python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' || die "python3 must be 3.9 or newer"

case "$(uname -s)" in
  Darwin)
    has brew || die "Homebrew is required: https://brew.sh"
    for pkg in sox whisper-cpp; do
      brew list "$pkg" >/dev/null 2>&1 || { say "installing $pkg"; brew install "$pkg"; }
    done
    ;;
  Linux)
    SUDO=""; [ "$(id -u)" -eq 0 ] || SUDO="sudo"
    if has apt-get; then
      say "installing sox, espeak-ng and build tools"
      $SUDO apt-get update -qq
      $SUDO apt-get install -y -qq sox libsox-fmt-all espeak-ng git cmake build-essential curl
    elif has dnf; then
      $SUDO dnf install -y sox espeak-ng git cmake gcc-c++ make curl
    elif has pacman; then
      $SUDO pacman -S --needed --noconfirm sox espeak-ng git cmake base-devel curl
    else
      die "unsupported package manager: install sox and espeak-ng yourself, then rerun"
    fi
    if ! has whisper-cli && [ ! -x "$BIN/whisper-cli" ]; then
      say "building whisper.cpp (a few minutes)"
      rm -rf "$DATA/whisper.cpp"
      git clone -q --depth 1 https://github.com/ggml-org/whisper.cpp "$DATA/whisper.cpp"
      cmake -S "$DATA/whisper.cpp" -B "$DATA/whisper.cpp/build" -DCMAKE_BUILD_TYPE=Release >/dev/null
      cmake --build "$DATA/whisper.cpp/build" -j --config Release --target whisper-cli whisper-server >/dev/null
      mkdir -p "$BIN"
      ln -sf "$DATA/whisper.cpp/build/bin/whisper-cli" "$BIN/whisper-cli"
      ln -sf "$DATA/whisper.cpp/build/bin/whisper-server" "$BIN/whisper-server"
    fi
    ;;
  *) die "unsupported OS: $(uname -s)" ;;
esac

if [ -d "$APP/.git" ]; then
  say "updating"
  git -C "$APP" pull -q --ff-only
else
  say "downloading"
  mkdir -p "$DATA"
  git clone -q --depth 1 "$REPO" "$APP"
fi

mkdir -p "$BIN"
cat > "$BIN/connor" <<EOF
#!/bin/sh
PYTHONPATH="$APP\${PYTHONPATH:+:\$PYTHONPATH}" exec python3 -m connor "\$@"
EOF
chmod +x "$BIN/connor"

PYTHONPATH="$APP" python3 -m connor setup

case ":$PATH:" in
  *":$BIN:"*) say "done. Run \`connor\` in any project folder." ;;
  *) say "done. Add $BIN to your PATH (e.g. echo 'export PATH=\"\$HOME/.local/bin:\$PATH\"' >> ~/.zshrc), then run \`connor\`." ;;
esac
