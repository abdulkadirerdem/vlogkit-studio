#!/bin/bash
# vlogkit kurulumu: Apple Silicon Mac (M1 ve sonrası), macOS 14 ya da sonrası.
#
# Terminal'e yapıştır ve Enter'a bas:
#   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/abdulkadirerdem/vlogkit-studio/main/install.sh)"
#
# Burada yalnız Stüdyo kurulur (uv, vlogkit ve Python; ~150 MB, bir iki dakika) ve tarayıcıda açılır.
# Video araçları, konuşma modeli, müzik kütüphanesi ve yapay zekâ ajanı Stüdyo'nun kurulum
# ekranından, boyutları görünerek kurulur. Tekrar çalıştırmak güvenli.
set -euo pipefail

REPO="${VLOGKIT_REPO_SLUG:-abdulkadirerdem/vlogkit-studio}"
ROOT="${VLOGKIT_ROOT:-$HOME/yt-vlogs}"   # videoların ve vlogkit burada durur
DEST="$ROOT/vlogkit"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:$PATH"

step() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
fail() { printf '\n\033[31mKurulum durdu: %s\033[0m\n' "$*" >&2; exit 1; }
trap 'fail "beklenmedik bir hata oldu (satır $LINENO). Aynı satırı tekrar çalıştırmayı dene."' ERR

# main, son sürümden ileride olabilir (birleşmiş ama yayınlanmamış değişiklikler): kopya son sürüm
# etiketinden (vX.Y.Z) başlar, güncellemeler de oradan devam eder. Okunamazsa boş (o zaman main).
newest_tag() {
  curl -fsSL "https://api.github.com/repos/$REPO/tags?per_page=100" 2>/dev/null \
    | sed -n 's/.*"name": *"v\([0-9]*\.[0-9]*\.[0-9]*\)".*/\1/p' \
    | sort -t. -k1,1n -k2,2n -k3,3n | tail -n 1 || true
}

[ "$(uname -s)" = "Darwin" ] || fail "vlogkit yalnız macOS'ta çalışır."
[ "$(uname -m)" = "arm64" ] || fail "vlogkit Apple Silicon (M1 ve sonrası) bir Mac ister."
major="$(sw_vers -productVersion | cut -d. -f1)"
[ "$major" -ge 14 ] || fail "macOS 14 (Sonoma) ya da sonrası gerekli: önce macOS'u güncelle."

# 1. uv: Python'u ve vlogkit'in ortamını kurar (~40 MB, şifre istemez)
if ! command -v uv >/dev/null 2>&1; then
  step "uv kuruluyor"
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi

# 2. vlogkit
mkdir -p "$ROOT"
if [ -f "$DEST/.release" ]; then
  step "vlogkit zaten kurulu (güncellemeler Stüdyo'nun sol altından gelir)"
elif [ -e "$DEST" ]; then
  fail "$DEST var ama bir vlogkit kurulumu değil. Başka bir yere taşı, sonra tekrar çalıştır."
elif xcode-select -p >/dev/null 2>&1; then
  step "vlogkit indiriliyor"
  git clone --quiet "https://github.com/$REPO.git" "$DEST"
  tag="$(git -C "$DEST" tag --list 'v*' --sort=-v:refname | head -n 1)"
  if [ -n "$tag" ]; then git -C "$DEST" checkout --quiet -B main "$tag"; fi
else
  # Apple geliştirici araçları henüz yok (git onlarla gelir): son sürümün arşivi. Stüdyo, araçlar
  # kurulunca kopyayı git'e bağlar; güncellemeler o zaman da aynı yerden gelir.
  step "vlogkit indiriliyor"
  tag="$(newest_tag)"
  ref="refs/heads/main"
  if [ -n "$tag" ]; then ref="refs/tags/v$tag"; fi
  mkdir -p "$DEST"
  curl -fsSL "https://github.com/$REPO/archive/$ref.tar.gz" | tar -xz -C "$DEST" --strip-components 1
fi
cd "$DEST"
step "Python ortamı hazırlanıyor"
uv sync --frozen --quiet

# 3. Uygulama (Masaüstü + Uygulamalar, Spotlight'ta) ve ilk açılış
step "Masaüstüne ve Uygulamalar'a 'vlogkit Stüdyo' ekleniyor"
uv run --frozen --quiet vlogkit shortcut >/dev/null \
  || echo "  Eski 'vlogkit Stüdyo' uygulaması değiştirilemedi: Masaüstündekini ve ~/Applications'takini çöpe at, sonra bu satırı tekrar çalıştır."
uv run --frozen --quiet vlogkit open >/dev/null
printf '\n\033[32mvlogkit Stüdyo kuruldu ve tarayıcıda açıldı.\033[0m Kalan parçaları oradaki kurulum ekranından kur.\n'
printf 'Sonraki seferlerde ⌘ + boşluk ile "vlogkit" yaz ya da masaüstündeki "vlogkit Stüdyo"ya çift tıkla. Videolarını %s içine koy.\n' "$ROOT"
