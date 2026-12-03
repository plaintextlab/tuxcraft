# shellcheck shell=bash
# Desktop apps that no distro repository carries, installed from their own GitHub releases into
# /opt/NAME (version in /opt/NAME/.tux-version), with a command in /usr/local/bin and a launcher.
#
# Two ways in, one way of installing:
#   - the installer and tux-update (lib/extras.sh) fetch the version pinned in data/downloads.tsv,
#     checked against the SHA-256 recorded there (lib/pins.sh);
#   - sysup (through tux-upstream update) moves to the newest release, checked against the
#     SHA-256 GitHub records for the release file. Neither ever goes back to an older version.
#
# Standalone (bash, curl, tar, python3), like pins.sh: sourced from lib/ by the installer and from
# /usr/share/tuxcraft/lib/ by tux-upstream on the installed system.

UP_ROOT=${UP_ROOT:-/opt}
UP_BIN=${UP_BIN:-/usr/local/bin}
UP_SHARE=${UP_SHARE:-/usr/local/share}
UP_APPS="helium localsend"

# up_meta NAME -> "repo|asset (with {V})|tar levels to strip|program inside the folder"
up_meta() {
  case $1 in
    helium)    echo 'imputnet/helium-linux|helium-{V}-x86_64_linux.tar.xz|1|helium-wrapper' ;;
    localsend) echo 'localsend/localsend|LocalSend-{V}-linux-x86-64.tar.gz|0|localsend_app' ;;
    *) return 1 ;;
  esac
}
_up_f() { local m; m=$(up_meta "$1") || return 1; cut -d'|' -f"$2" <<<"$m"; }

up_installed() { cat "$UP_ROOT/$1/.tux-version" 2>/dev/null || true; }

# up_newer A B : true when version A is newer than B (a leading "v" is ignored)
up_newer() {
  local a=${1#v} b=${2#v}
  [[ $a != "$b" && $(printf '%s\n%s\n' "$a" "$b" | sort -V | tail -n1) == "$a" ]]
}

# up_latest NAME -> "TAG URL SHA256" of the newest release (fails when GitHub gives no checksum)
up_latest() {
  local repo asset
  repo=$(_up_f "$1" 1) && asset=$(_up_f "$1" 2) || return 1
  curl -fsSL --retry 2 --connect-timeout 15 ${GITHUB_TOKEN:+-H "Authorization: Bearer $GITHUB_TOKEN"} \
    "https://api.github.com/repos/$repo/releases/latest" | python3 -c '
import json, sys
d = json.load(sys.stdin); tag = d["tag_name"]
want = sys.argv[1].replace("{V}", tag.lstrip("v"))
for a in d.get("assets", []):
    if a["name"] == want and (a.get("digest") or "").startswith("sha256:"):
        print(tag, a["browser_download_url"], a["digest"][7:]); break
else:
    sys.exit(1)
' "$asset"
}

# up_put NAME VERSION ARCHIVE : unpack ARCHIVE as /opt/NAME (replacing it only once it unpacked
# cleanly), then put the command and the launcher in place.
up_put() {
  local name=$1 ver=$2 arc=$3 strip exe t dir=$UP_ROOT/$1
  strip=$(_up_f "$name" 3) && exe=$(_up_f "$name" 4) || return 1
  t=$(mktemp -d "$UP_ROOT/.$name.XXXXXX" 2>/dev/null) || { mkdir -p "$UP_ROOT" && t=$(mktemp -d "$UP_ROOT/.$name.XXXXXX"); } || return 1
  if tar -xf "$arc" -C "$t" --strip-components="$strip" && [[ -x $t/$exe ]]; then
    echo "$ver" >"$t/.tux-version"
    chown -R root:root "$t" 2>/dev/null; chmod 755 "$t"
    rm -rf "$dir.old"; [[ -e $dir ]] && mv "$dir" "$dir.old"
    mv "$t" "$dir" && rm -rf "$dir.old"
    up_links "$name"
  else
    rm -rf "$t"; echo "upstream: $name: the download did not unpack to a working program" >&2; return 1
  fi
}

# up_links NAME : command, icon and launcher (re-run after every install; cheap)
up_links() {
  local name=$1 dir=$UP_ROOT/$1 exe
  exe=$(_up_f "$name" 4) || return 1
  [[ -x $dir/$exe ]] || return 0
  mkdir -p "$UP_BIN" "$UP_SHARE/applications" "$UP_SHARE/icons/hicolor/256x256/apps"
  case $name in
    helium)
      # Through tux-helium, which starts it in the tuxcraft theme and fonts.
      rm -f "$UP_BIN/helium"
      cat >"$UP_BIN/helium" <<EOF
#!/bin/sh
# tuxcraft: Helium ($dir) in the system theme; HELIUM_THEME=no in ~/.config/tuxcraft/state turns that off.
command -v tux-helium >/dev/null 2>&1 && exec tux-helium run "\$@"
exec "$dir/$exe" "\$@"
EOF
      chmod 755 "$UP_BIN/helium"
      install -m644 "$dir/product_logo_256.png" "$UP_SHARE/icons/hicolor/256x256/apps/helium.png"
      # Its own launcher says Exec=helium, which $UP_BIN provides.
      install -m644 "$dir/helium.desktop" "$UP_SHARE/applications/helium.desktop" ;;
    localsend)
      ln -sfn "$dir/$exe" "$UP_BIN/$name"
      install -m644 "$dir/data/flutter_assets/assets/img/logo-256.png" "$UP_SHARE/icons/hicolor/256x256/apps/localsend.png"
      cat >"$UP_SHARE/applications/localsend.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=LocalSend
GenericName=File sharing
Comment=Share files with devices on your local network
Exec=localsend
Icon=localsend
Terminal=false
StartupWMClass=localsend_app
Categories=Network;FileTransfer;Utility;
Keywords=share;send;transfer;airdrop;
EOF
      ;;
  esac
  command -v update-desktop-database >/dev/null && update-desktop-database -q "$UP_SHARE/applications" 2>/dev/null
  command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -qtf "$UP_SHARE/icons/hicolor" 2>/dev/null
  return 0
}

# up_fetch_latest NAME DEST -> prints the tag; DEST verified against GitHub's SHA-256
up_fetch_latest() {
  local name=$1 dest=$2 tag url sum got
  read -r tag url sum < <(up_latest "$name") && [[ $sum =~ ^[0-9a-f]{64}$ ]] ||
    { echo "upstream: $name: no release with a checksum found on GitHub" >&2; return 1; }
  curl -fL --retry 3 --connect-timeout 15 --no-progress-meter -o "$dest" "$url" || return 1
  got=$(sha256sum "$dest" | awk '{ print $1 }')
  [[ $got == "$sum" ]] || { rm -f "$dest"; echo "upstream: CHECKSUM MISMATCH for $name ($url)" >&2; return 1; }
  echo "$tag"
}
