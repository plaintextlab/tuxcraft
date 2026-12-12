# shellcheck shell=bash
# The desktop: packages, tuxcraft runtime, dotfiles, login screen, theme.

desktop_packages() {
  step "Desktop packages ($TUX_SESSION)"
  local groups="core tui"
  # dwm+hyprland | dwm | hyprland. dwm's own build packages come from tux-dwm (desktop_stage);
  # Hyprland's from its repository (hyprland_repo).
  [[ $TUX_SESSION == *dwm* ]] && groups+=' x11'
  if [[ $TUX_SESSION == *hyprland* ]]; then
    hyprland_repo
    hyprland_packages
  fi
  local b
  for b in firewall music firefox chromium helium dev flatpak printing gaming office; do
    has_word "$TUX_BUNDLES" "$b" && groups+=" $b"
  done
  { [[ ${HAS_BT:-0} == 1 ]] || has_word "$TUX_BUNDLES" bluetooth; } && groups+=' bluetooth'
  # Vendor printer drivers only for the makes detected (driverless IPP covers the rest).
  local m
  if has_word "$TUX_BUNDLES" printing; then
    for m in ${PRINTER_MAKES:-}; do [[ $m == canon ]] || groups+=" printer-$m"; done
  fi
  [[ ${IS_LAPTOP:-0} == 1 ]] && groups+=' laptop'
  # Brightness: the panel's backlight, or the monitor itself over DDC/CI (desktops).
  if [[ ${HAS_BACKLIGHT:-0} == 1 ]]; then groups+=' backlight'; else groups+=' ddc'; fi
  # shellcheck disable=SC2086
  pkg_install_groups $groups
  # shellcheck disable=SC2086
  [[ -n ${TUX_EXTRA:-} ]] && pkg_install $TUX_EXTRA
  return 0
}

# Hyprland is newer than what some distros carry: Debian 13 has it in trixie-backports, Void
# only in a third-party repository (blackhole-vl, the one Hyprland's own wiki points to).
hyprland_repo() {
  case $DISTRO in
    debian)
      local suite; suite=$(. /etc/os-release; echo "${VERSION_CODENAME:-trixie}")
      # Debian 14 (forky) and later carry Hyprland themselves.
      [[ $suite == trixie ]] || return 0
      if ! apt-cache policy 2>/dev/null | grep -q "$suite-backports"; then
        info "Adding Debian $suite-backports (Hyprland)"
        cat >/etc/apt/sources.list.d/tuxcraft-backports.sources <<EOF
# Written by tuxcraft: Hyprland comes from here on Debian 13. Backports install only what is asked
# for (apt -t $suite-backports); nothing else is upgraded from it.
Types: deb
URIs: http://deb.debian.org/debian
Suites: $suite-backports
Components: main contrib non-free non-free-firmware
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg
EOF
        run apt-get update
      fi ;;
    void)
      local conf=/etc/xbps.d/20-tuxcraft-hyprland.conf
      if [[ ! -f $conf ]]; then
        info "Adding the blackhole-vl repository (Hyprland is not in Void's own)"
        echo "repository=https://mirror.black-hole.dev/$(xbps-uhelper arch)" >"$conf"
        # xbps asks before trusting the repository's signing key, -y or not, and the question
        # has no newline, so it never reaches the screen: answer it here.
        run bash -c 'yes | xbps-install -S' || warn "Could not reach the Hyprland repository (see $TUX_LOG)"
      fi ;;
  esac
}

# Hyprland's own packages (hyprland, hyprlock, hypridle, the portal) come together from one
# source: on Debian 13 all from backports, so their libraries match.
hyprland_packages() {
  local own=(hyprland hyprlock hypridle xdg-desktop-portal-hyprland) suite
  if [[ $DISTRO == debian ]]; then
    suite=$(. /etc/os-release; echo "${VERSION_CODENAME:-trixie}")
    if [[ $suite == trixie ]]; then
      # -t, not hyprland/$suite-backports: Hyprland needs newer libraries than trixie's (libxkbcommon)
      # and apt only upgrades those with -t.
      DEBIAN_FRONTEND=noninteractive run apt-get install -y -t "$suite-backports" "${own[@]}" ||
        warn "Hyprland from $suite-backports did not install (see $TUX_LOG)"
      # But -t also takes the portal's libpipewire from backports (1.6 there, 1.4 in trixie) when
      # PipeWire is not installed yet, and trixie's pipewire, wireplumber and waybar then cannot
      # install at all. So the rest of PipeWire follows it to backports.
      if [[ $(dpkg-query -W -f='${Version}' libpipewire-0.3-0t64 2>/dev/null) == *bpo* ]]; then
        info "PipeWire follows Hyprland to $suite-backports"
        DEBIAN_FRONTEND=noninteractive run apt-get install -y -t "$suite-backports" \
          pipewire pipewire-pulse pipewire-alsa pipewire-jack wireplumber ||
          warn "PipeWire from $suite-backports did not install (see $TUX_LOG)"
      fi
    fi
  fi
  pkg_install_groups hyprland
}

install_runtime() {
  step "Installing tuxcraft tools"
  if [[ $(readlink -f "$TUX_SRC") != "$TUX_SHARE" ]]; then
    rm -rf "$TUX_SHARE"; mkdir -p "$TUX_SHARE"
    cp -a "$TUX_SRC"/. "$TUX_SHARE"/
    rm -rf "$TUX_SHARE/.git"
  fi
  local f
  for f in "$TUX_SHARE"/bin/*; do install -m755 "$f" "/usr/local/bin/$(basename "$f")"; done
  # Commands tuxcraft no longer has: an update takes them out too (copying alone would leave them).
  for f in tux-easymode tux-xfce tux-warm tux-winslot tux-pointer tux-layout tux-sticky tux-windows tux-control; do
    rm -f "/usr/local/bin/$f"
  done
  mkdir -p "$TUX_ETC"
  cat >"$TUX_ETC/session.conf" <<EOF
# Written by tuxcraft. tux-session reads this at login.
SESSION=${TUX_SESSION%%+*}   # the first one: what the login screen starts until you pick another
NVIDIA=${TUX_NVIDIA:-no}
DISTRO=$DISTRO
BROWSER=${TUX_BROWSER:-firefox}
KEYMAP=$TUX_KEYMAP
EOF
  # Let wheel users re-theme the login screen/TTY without a password prompt.
  echo '%wheel ALL=(root) NOPASSWD: /usr/local/bin/tux-theme-system' >/etc/sudoers.d/20-tuxcraft-theme
  chmod 440 /etc/sudoers.d/20-tuxcraft-theme
  # …and pick which internal drives mount at boot (tux-drives checks every argument itself).
  echo '%wheel ALL=(root) NOPASSWD: /usr/local/bin/tux-drives internal *' >/etc/sudoers.d/21-tuxcraft-drives
  chmod 440 /etc/sudoers.d/21-tuxcraft-drives
}

void_pipewire() {
  [[ $DISTRO == void ]] || return 0
  # Void has no systemd user units: pipewire starts wireplumber + pulse shim itself.
  mkdir -p /etc/pipewire/pipewire.conf.d /etc/alsa/conf.d
  ln -sf /usr/share/examples/wireplumber/10-wireplumber.conf /etc/pipewire/pipewire.conf.d/
  ln -sf /usr/share/examples/pipewire/20-pipewire-pulse.conf /etc/pipewire/pipewire.conf.d/
  ln -sf /usr/share/alsa/alsa.conf.d/50-pipewire.conf /etc/alsa/conf.d/ 2>/dev/null || true
  ln -sf /usr/share/alsa/alsa.conf.d/99-pipewire-default.conf /etc/alsa/conf.d/ 2>/dev/null || true
}

# Printing: lp/lpadmin groups (lpadmin may add queues without sudo) and .local name lookup.
printing_setup() {
  local g
  for g in lp lpadmin; do getent group "$g" >/dev/null && usermod -aG "$g" "$TUX_USER"; done
  # Arch's nsswitch has no mDNS (Debian's libnss-mdns and Void's base-files set it up).
  if [[ $DISTRO == arch ]] && ! grep -q mdns /etc/nsswitch.conf; then
    sed -i 's/^\(hosts:.*\)\bresolve\b/\1mdns_minimal [NOTFOUND=return] resolve/' /etc/nsswitch.conf
  fi
}

# ddcutil (monitor brightness on desktops, tux-osd) talks to the monitor through /dev/i2c-*,
# which only exist with the i2c-dev module loaded: without it ddcutil finds no monitor at all.
# Access through the i2c group (ddcutil's own udev rule needs a logind seat, not always there).
ddc_setup() {
  command -v ddcutil >/dev/null || return 0
  mkdir -p /etc/modules-load.d /etc/udev/rules.d
  echo i2c-dev >/etc/modules-load.d/tuxcraft-i2c.conf
  modprobe i2c-dev 2>/dev/null || true
  getent group i2c >/dev/null || groupadd -r i2c
  printf '# tuxcraft: monitor control (ddcutil) for the i2c group\nKERNEL=="i2c-[0-9]*", GROUP="i2c", MODE="0660"\n' \
    >/etc/udev/rules.d/60-tuxcraft-i2c.rules
  usermod -aG i2c "$TUX_USER"
  udevadm trigger --subsystem-match=i2c-dev 2>/dev/null || true
}

desktop_services() {
  has_word "$TUX_BUNDLES" printing && printing_setup
  local g
  for g in docker lpadmin video input; do getent group "$g" >/dev/null && usermod -aG "$g" "$TUX_USER"; done
  ddc_setup
  if [[ $INIT == systemd ]]; then
    pkg_installed bluez && svc_enable bluetooth
    has_word "$TUX_BUNDLES" printing && svc_enable cups avahi-daemon
    has_word "$TUX_BUNDLES" dev && svc_enable docker
    [[ ${IS_LAPTOP:-0} == 1 ]] && svc_enable power-profiles-daemon
    # mpd runs per user (tux-music start at login); a system mpd would hold port 6600.
    run systemctl disable --now mpd.service mpd.socket || true
    # Debian's autorandr.service allows one start per 5 s; monitor hotplug events at boot (two
    # GPUs) start it more often, so it shows up as failed. tux-autostart runs autorandr at login.
    if [[ -f /usr/lib/systemd/system/autorandr.service || -f /lib/systemd/system/autorandr.service ]]; then
      mkdir -p /etc/systemd/system/autorandr.service.d
      printf '[Unit]\nStartLimitIntervalSec=0\n' >/etc/systemd/system/autorandr.service.d/tuxcraft.conf
    fi
  else
    pkg_installed bluez && svc_enable bluetoothd
    has_word "$TUX_BUNDLES" printing && svc_enable cupsd avahi-daemon && { [[ -d /etc/sv/ipp-usb ]] && svc_enable ipp-usb; true; }
    has_word "$TUX_BUNDLES" dev && svc_enable docker
    [[ ${IS_LAPTOP:-0} == 1 ]] && svc_enable power-profiles-daemon
  fi
  if has_word "$TUX_BUNDLES" firewall; then
    local fw=(on); [[ $TUX_MODE == install ]] && fw+=(--boot-only)
    run /usr/local/bin/tux-firewall "${fw[@]}" || warn "Could not set up the firewall"
  fi
  # Tap-to-click and natural behaviour on touchpads (from debi3n touchpad-setup.sh)
  if [[ ${IS_LAPTOP:-0} == 1 ]]; then
    mkdir -p /etc/X11/xorg.conf.d
    cat >/etc/X11/xorg.conf.d/30-touchpad.conf <<'EOF'
Section "InputClass"
    Identifier "libinput touchpad"
    MatchIsTouchpad "on"
    MatchDevicePath "/dev/input/event*"
    Driver "libinput"
    Option "Tapping" "on"
    Option "TappingButtonMap" "lrm"
    Option "DisableWhileTyping" "on"
EndSection
EOF
  fi
  return 0
}

greeter_user() {
  local u
  u=$(sed -n 's/^user *= *"\(.*\)"/\1/p' /etc/greetd/config.toml 2>/dev/null | head -n1)
  [[ -n $u ]] && { echo "$u"; return; }
  for u in greeter _greetd _greeter; do getent passwd "$u" >/dev/null && { echo "$u"; return; }; done
  useradd -r -M -s /usr/sbin/nologin -G video greeter 2>/dev/null; echo greeter
}

# session_entry x|wayland FILE NAME EXEC [WANTED]: the login screen entry FILE.desktop, written
# when WANTED (the desktop's binary) is non-empty, removed otherwise. Into tuxcraft's own folder
# (all tuigreet lists) and /usr/share (other display managers).
session_entry() {
  local sub d
  case $1 in x) sub=xsessions ;; wayland) sub=wayland-sessions ;; esac
  for d in "/etc/tuxcraft/$sub" "/usr/share/$sub"; do
    if [[ -n ${5-x} ]]; then
      mkdir -p "$d"
      printf '[Desktop Entry]\nName=%s\nExec=%s\nType=Application\n' "$3" "$4" >"$d/$2.desktop"
    else
      rm -f "$d/$2.desktop"
    fi
  done
}

greeter_stage() {
  step "Login screen"
  local dm
  for dm in lightdm gdm gdm3 sddm lxdm ly display-manager; do svc_disable "$dm"; done
  if command -v tuigreet >/dev/null; then
    local gu; gu=$(greeter_user)
    mkdir -p /etc/greetd /var/cache/tuigreet
    chown "$gu" /var/cache/tuigreet 2>/dev/null || true
    # Runs on its own VT so boot messages on tty1 never garble the prompt.
    cat >/etc/greetd/config.toml <<EOF
# tuxcraft: TUI login (tuigreet). Colours follow the system theme via the console palette.
# It remembers the last user and, for each user, the session they picked last (F3).
[terminal]
vt = 7

[default_session]
command = "tuigreet --time --remember --remember-user-session --asterisks --window-padding 2 --container-padding 2 --greeting 'Welcome to $TUX_HOSTNAME' --theme 'border=yellow;title=yellow;greet=white;text=white;prompt=yellow;input=white;time=bright-black;action=bright-black;button=yellow;container=black' --xsessions /etc/tuxcraft/xsessions --sessions /etc/tuxcraft/wayland-sessions --cmd tux-session"
user = "$gu"
EOF
    # Auto login (tux-autologin on) survives updates: put its [initial_session] back.
    /usr/local/bin/tux-autologin apply >/dev/null 2>&1 || true
    svc_enable greetd
    ok "greetd + tuigreet enabled (F2: commands, F3: pick session, F12: power)"
  else
    warn "tuigreet not available, falling back to LightDM"
    pkg_install lightdm lightdm-gtk-greeter
    svc_enable lightdm
  fi
  # Session entries. tuigreet's F3 menu lists only tuxcraft's own (/etc/tuxcraft/*sessions, see
  # --xsessions/--sessions above), not the plain "Hyprland" one the package puts in /usr/share.
  # Copies go there too, for other display managers (the LightDM fallback). dwm's: tux-dwm.
  local hypr=''
  [[ $TUX_SESSION == *hyprland* ]] && hypr=$(command -v Hyprland || command -v start-hyprland || true)
  session_entry wayland tuxcraft-hyprland "tuxcraft (Hyprland)" "tux-session hyprland" "$hypr"
  # The desktops tuxcraft no longer has (i3, sway, Xfce): out of the login screen.
  session_entry x tuxcraft-i3 '' '' ''
  session_entry x tuxcraft-xfce '' '' ''
  session_entry wayland tuxcraft-sway '' '' ''
  rm -f /etc/xdg/autostart/tuxcraft-xfce.desktop
  # Console palette and a font sized for the screen at boot (themed TTY + greeter), see tux-console
  if [[ $INIT == systemd ]]; then
    cat >/etc/systemd/system/tuxcraft-vtrgb.service <<'EOF'
[Unit]
Description=tuxcraft console colour palette and font
After=console-setup.service systemd-vconsole-setup.service
Before=greetd.service getty@tty1.service

[Service]
Type=oneshot
ExecStart=/usr/local/bin/tux-console

[Install]
WantedBy=multi-user.target
EOF
    svc_enable tuxcraft-vtrgb.service
  else
    touch /etc/rc.local
    sed -i '\|tuxcraft/vtrgb|d' /etc/rc.local   # older installs: palette only
    grep -q tux-console /etc/rc.local || echo '[ -x /usr/local/bin/tux-console ] && /usr/local/bin/tux-console' >>/etc/rc.local
  fi
}

# Copy dotfiles into $HOME. Anything already there that would be overwritten is
# moved to ~/.local/state/tuxcraft/backup-<date>/ first — nothing is silently lost.
deploy_dotfiles() {
  step "Placing configs in $TUX_HOME"
  local src="$TUX_SHARE/dotfiles" backup rel dst
  backup="$TUX_HOME/.local/state/tuxcraft/backup-$(date +%Y%m%d-%H%M%S)"
  while IFS= read -r -d '' f; do
    rel=${f#"$src"/}
    dst="$TUX_HOME/$rel"
    [[ $rel == */local.d/* && -e $dst ]] && continue   # user overrides are theirs
    if [[ -e $dst ]] && ! cmp -s "$f" "$dst"; then
      mkdir -p "$backup/$(dirname "$rel")"
      mv "$dst" "$backup/$rel"
    fi
    install -D -m "$(stat -c %a "$f")" "$f" "$dst"
  done < <(find "$src" -type f -print0)
  [[ -d $backup ]] && info "Previous configs saved in ${backup/#$TUX_HOME/\~}"

  # Keyboard layout for Hyprland (X11 reads /etc/X11/xorg.conf.d)
  mkdir -p "$TUX_HOME/.config/hypr"
  printf -- '-- Written by tuxcraft (keyboard layout from the installer). Your own changes: local.d/.\nhl.config({ input = { kb_layout = "%s" } })\n' \
    "$TUX_KEYMAP" >"$TUX_HOME/.config/hypr/input.lua"

  # Remember the choices so tux-theme/tux-font can re-render later.
  mkdir -p "$TUX_HOME/.config/tuxcraft"
  local fam term_fam
  fam=$(font_field "$TUX_FONT" 2)
  term_fam=$fam
  [[ $TUX_FONT == noto ]] && term_fam=$(font_field jetbrains 2)
  local st="$TUX_HOME/.config/tuxcraft/state" keep=''
  if [[ ${TUX_UPDATE:-} == 1 && -s $st ]]; then
    info "Keeping your theme, font and wallpaper (~/.config/tuxcraft/state)"
  else
  # Re-running the wizard: keep what was picked since (wallpaper, terminal).
  [[ -s $st ]] && keep=$(grep -E '^(WALLPAPER|TERMINAL)=' "$st" || true)
  cat >"$st" <<EOF
THEME=$TUX_THEME
FONT="$fam"
TERM_FONT="$term_fam"
FONT_SIZE=${TUX_FONT_SIZE:-11}
TERM_FONT_SIZE=${TUX_TERM_FONT_SIZE:-12}
BROWSER=${TUX_BROWSER:-firefox}
WALLPAPER=theme
EOF
  if [[ -n $keep ]]; then { grep -vE '^(WALLPAPER|TERMINAL)=' "$st"; echo "$keep"; } >"$st.new" && mv "$st.new" "$st"; fi
  fi
  # Hand back only what this (root) run created. Never a blanket chown -R: ~/.local holds the
  # rootless podman storage of every box, and chown strips setuid bits (sudo) and box owners.
  find "$TUX_HOME/.config" "$TUX_HOME/.local" "$TUX_HOME"/.[!.]* -xdev \
    -path "$TUX_HOME/.local/share/containers" -prune -o -user 0 -exec chown -h "$TUX_USER:" {} + 2>/dev/null || true
}

wallpapers_stage() {
  local dir="$TUX_HOME/Pictures/Wallpapers"
  mkdir -p "$dir"
  if has_word "$TUX_BUNDLES" wallpapers && [[ ${TUX_UPDATE:-} == 1 ]] && compgen -G "$dir/*" >/dev/null; then
    info "Wallpapers already there; not downloading them again"
  elif has_word "$TUX_BUNDLES" wallpapers; then
    info "Fetching the debi3n wallpaper pack (~320 MB)"
    local t; t=$(mktemp -d)
    if run git clone --depth 1 --filter=blob:none --sparse https://github.com/plaintextlab/debi3n "$t/d" &&
       run git -C "$t/d" sparse-checkout set dots/wallpapers; then
      cp -n "$t"/d/dots/wallpapers/Pictures/Wallpapers/* "$dir"/ 2>/dev/null || true
    else
      warn "Wallpaper download failed; theme wallpapers are still generated."
    fi
    rm -rf "$t"
  fi
  # Wallpapers for each colour theme, from the repo: ~/Pictures/Wallpapers/<theme>/. Files
  # copied once are listed, so one you deleted does not come back with the next update.
  local src="$TUX_SHARE/assets/wallpapers" seen="$TUX_HOME/.local/state/tuxcraft/wallpapers-copied" f rel
  if [[ -d $src ]]; then
    mkdir -p "${seen%/*}"; touch "$seen"
    while IFS= read -r -d '' f; do
      rel=${f#"$src"/}
      grep -qxF -- "$rel" "$seen" && continue
      [[ -e $dir/$rel ]] || install -D -m644 "$f" "$dir/$rel"
      echo "$rel" >>"$seen"
    done < <(find "$src" -mindepth 2 -type f -iname '*.jpg' -print0)
    chown "$TUX_USER:" "${seen%/*}" "$seen"
  fi
  chown -R "$TUX_USER:" "$TUX_HOME/Pictures"
}

default_apps() {
  local m b d
  b=${TUX_BROWSER:-firefox}
  case $b in firefox) b=$( [[ $DISTRO == debian ]] && echo firefox-esr || echo firefox ) ;; esac
  as_user xdg-user-dirs-update >/dev/null 2>&1 || true
  # imv-dir opens the whole folder at the clicked image, so Left/Right step through it.
  local iv=imv.desktop
  for d in /usr/share/applications /usr/local/share/applications; do [[ -f $d/imv-dir.desktop ]] && iv=imv-dir.desktop; done
  for m in image/png image/jpeg image/gif image/webp image/bmp image/tiff image/svg+xml image/avif image/heif image/jxl; do
    as_user xdg-mime default "$iv" "$m" 2>/dev/null || true
  done
  # mpv for every video and audio type its .desktop file lists (mov, avi, ts, m4v, wmv, flv, mpeg,
  # 3gp …), not just a handful: anything left out opened in VLC or whatever else claimed it.
  local mpv_types=(video/mp4 video/x-matroska video/webm video/quicktime audio/mpeg audio/flac audio/ogg)
  for d in /usr/share/applications /usr/local/share/applications; do
    [[ -f $d/mpv.desktop ]] || continue
    mapfile -t -O "${#mpv_types[@]}" mpv_types < <(sed -n 's/^MimeType=//p' "$d/mpv.desktop" | tr ';' '\n' |
      grep -E '^(video/|audio/|application/(ogg|x-ogg|x-matroska|mxf|vnd\.rn-realmedia))')
  done
  mapfile -t mpv_types < <(printf '%s\n' "${mpv_types[@]}" | sort -u)
  as_user xdg-mime default mpv.desktop "${mpv_types[@]}" 2>/dev/null || true
  if command -v zathura >/dev/null; then as_user xdg-mime default org.pwmt.zathura.desktop application/pdf 2>/dev/null || true; fi
  # Outside a desktop session xdg-settings often gives up (exit 4, which tripped the error trap
  # on every --update): then set the same MIME types it would have set.
  if [[ $b != none ]] && ! as_user xdg-settings set default-web-browser "$b.desktop" 2>/dev/null; then
    for m in text/html x-scheme-handler/http x-scheme-handler/https x-scheme-handler/about x-scheme-handler/unknown; do
      as_user xdg-mime default "$b.desktop" "$m" 2>/dev/null || true
    done
  fi
  as_user xdg-mime default thunar.desktop inode/directory 2>/dev/null || true
  return 0
}

theme_stage() {
  step "Applying theme '$TUX_THEME' system-wide"
  # Your own theme (the wallpaper colours "wal", ~/.config/tuxcraft/themes) goes in as a palette.
  local own_theme="$TUX_HOME/.config/tuxcraft/themes/$TUX_THEME.theme"
  if [[ ! -f /usr/share/tuxcraft/themes/$TUX_THEME.theme && -f $own_theme ]]; then
    /usr/local/bin/tux-theme-system --palette "$TUX_THEME" <"$own_theme" || warn "System theme step failed"
  else
    /usr/local/bin/tux-theme-system "$TUX_THEME" || warn "System theme step failed"
  fi
  as_user /usr/local/bin/tux-theme apply || warn "tux-theme apply failed (see $TUX_LOG)"
  # Login screen in the desktop font (best effort: needs python3-pillow and the font installed).
  as_user /usr/local/bin/tux-font login >/dev/null 2>&1 || true
}

# LazyVim: install the plugins now, so the first `nvim` opens ready (needs the theme file above).
nvim_stage() {
  command -v nvim >/dev/null && [[ -f $TUX_HOME/.config/nvim/init.lua ]] || return 0
  info "Setting up Neovim (LazyVim plugins, takes a minute)"
  run as_user timeout 900 nvim --headless "+Lazy! sync" +qa ||
    warn "Neovim plugins not fully installed yet; they finish on first start"
}

# Thunar's own "Set as wallpaper" (thunar-wallpaper-plugin) only talks to xfdesktop, which
# tuxcraft never runs, so it does nothing. Our custom action (tux-wallpaper set) replaces it:
# delete the plugin and tell the package manager not to bring it back on upgrades.
thunar_no_wallpaper_plugin() {
  case $DISTRO in
    void)
      mkdir -p /etc/xbps.d
      echo 'noextract=/usr/lib/thunarx-3/thunar-wallpaper-plugin.so' >/etc/xbps.d/30-tuxcraft-thunar.conf ;;
    debian)
      mkdir -p /etc/dpkg/dpkg.cfg.d
      echo 'path-exclude=/usr/lib/*/thunarx-3/thunar-wallpaper-plugin.so' >/etc/dpkg/dpkg.cfg.d/tuxcraft-thunar ;;
    arch)
      grep -q 'thunar-wallpaper-plugin' /etc/pacman.conf ||
        sed -i '/^\[options\]/a NoExtract = usr/lib/thunarx-3/thunar-wallpaper-plugin.so' /etc/pacman.conf ;;
  esac
  rm -f /usr/lib/thunarx-3/thunar-wallpaper-plugin.so /usr/lib/*/thunarx-3/thunar-wallpaper-plugin.so
}

desktop_stage() {
  desktop_packages
  extras_stage
  install_runtime
  # dwm (tux-dwm): built from src/. An update rebuilds it when its sources changed, also for a dwm
  # added later with tux-dwm install (the answers say dwm+hyprland then).
  if [[ $TUX_SESSION == *dwm* ]]; then
    step "dwm session"
    run /usr/local/bin/tux-dwm system || warn "dwm setup failed (see $TUX_LOG); later: tux-dwm install"
  fi
  # Allow / Deny admin prompts (tux-uac on): back into the PAM files a package update replaced.
  run /usr/local/bin/tux-uac apply || warn "Could not apply the admin prompt setting (tux-uac)"
  thunar_no_wallpaper_plugin
  void_pipewire
  desktop_services
  fonts_stage
  deploy_dotfiles
  wallpapers_stage
  greeter_stage
  theme_stage
  nvim_stage
  default_apps
}
