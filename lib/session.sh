# shellcheck shell=bash
# Adding or taking out one desktop after the install: tux-dwm / tux-hypr install | uninstall.
# Sourced by them as root, after lib/ui.sh, lib/pkg.sh and lib/desktop.sh (session_load does it).
#
# What "taking out" does, so nothing else breaks:
#   - the login screen's entry goes, so it is no longer offered (F3)
#   - packages: only those data/packages.tsv lists for that desktop and for nothing else, that
#     are installed, and that no other installed package needs (each one is checked first;
#     their own leftover dependencies go with them). Never forced.
#   - /etc/tuxcraft/answers.conf (TUX_SESSION) and session.conf (SESSION) follow, so tux-update
#     does not bring it back and the login screen starts the one that is left.
#   - your configs (~/.config/hypr, the dwm config.h, the theme) stay: adding it again later
#     gives the same desktop back.
# With neither desktop left, logging in opens a shell with tips (tux-session).

SESSION_CONF=/etc/tuxcraft/session.conf
ANSWERS=/etc/tuxcraft/answers.conf

# session_load TOOL: everything below needs this first (as root).
session_load() {
  SHARE=${TUX_SHARE:-/usr/share/tuxcraft}
  # shellcheck source=/dev/null
  . "$SESSION_CONF" 2>/dev/null
  DISTRO=${DISTRO:-$(command -v xbps-install >/dev/null && echo void || { command -v pacman >/dev/null && echo arch || echo debian; })}
  TUX_SRC=$SHARE PKG_TABLE=$SHARE/data/packages.tsv TUX_LOG=${TUX_LOG:-/var/log/tuxcraft.log}
  # Packages left out or added by name at install time (TUX_EXCLUDE, TUX_EXTRA) still count.
  # shellcheck source=/dev/null
  [[ -f $ANSWERS ]] && . "$ANSWERS"
  local f
  for f in ui pkg desktop; do
    # shellcheck source=/dev/null
    . "$SHARE/lib/$f.sh" || { echo "$1: $SHARE/lib/$f.sh is missing (tux-update brings it)" >&2; exit 1; }
  done
  # The installer's run() shows the output dimmed under the command; here plainly, and into the
  # log as well (so "Failed to install" there comes with the reason).
  run() {
    _log "RUN   $*"; printf '%s  $ %s%s\n' "$C_DIM" "$*" "$C_RESET"
    "$@" 2>&1 | tee -a "$TUX_LOG"; return "${PIPESTATUS[0]}"
  }
}

# session_uptodate PKG...: Void is rolling and installs nothing onto an out-of-date system when the
# new packages need newer libraries than the installed ones were built against (updating those
# would break the rest: "unresolvable shlib"). A dry run finds that before anything changes, and
# says what to do instead of a bare "failed to install".
session_uptodate() {
  [[ $DISTRO == void ]] || return 0
  local out
  out=$(xbps-install -n "$@" 2>&1) && return 0
  grep -qE 'unresolvable shlib|Transaction aborted' <<<"$out" || return 0
  _log "DRYRUN xbps-install -n $*"; printf '%s\n' "$out" >>"$TUX_LOG"
  printf '%s\n' "$out" | tail -6 >&2
  die "This system is behind on its updates: what you are adding needs newer libraries than it has (above). Bring it up to date first with: sysup   (then run this again)"
}

# What is installed now: dwm | hyprland | dwm+hyprland | none
sessions_now() {
  local d='' h=''
  [[ -x /usr/local/bin/dwm ]] && d=dwm
  command -v Hyprland >/dev/null && h=hyprland
  local s=$d${d:+${h:++}}$h
  echo "${s:-none}"
}

# session_record add|del dwm|hyprland: the saved answers and the login screen's default follow.
session_record() {
  local cur d='' h='' new def
  cur=$(TUX_SESSION=''; . "$ANSWERS" 2>/dev/null; echo "$TUX_SESSION")
  [[ -n $cur ]] || cur=$(sessions_now)
  [[ $cur == *dwm* ]] && d=1
  [[ $cur == *hyprland* ]] && h=1
  case $1:$2 in
    add:dwm) d=1 ;;  del:dwm) d='' ;;
    add:hyprland) h=1 ;;  del:hyprland) h='' ;;
  esac
  new=${d:+dwm}${d:+${h:++}}${h:+hyprland}
  new=${new:-none}
  if [[ -f $ANSWERS ]]; then
    if grep -q '^TUX_SESSION=' "$ANSWERS"; then sed -i "s/^TUX_SESSION=.*/TUX_SESSION=$new/" "$ANSWERS"
    else echo "TUX_SESSION=$new" >>"$ANSWERS"; fi
  fi
  # The one the login screen starts until you pick another (F3).
  def=$(SESSION=''; . "$SESSION_CONF" 2>/dev/null; echo "$SESSION")
  if [[ $new == none ]]; then def=none
  elif [[ $1 == add && ( -z $def || $def == none ) ]]; then def=$2
  elif [[ $1 == del && $def == "$2" ]]; then def=${new%%+*}
  fi
  if [[ -f $SESSION_CONF ]]; then
    if grep -q '^SESSION=' "$SESSION_CONF"; then sed -i "s/^SESSION=[^ ]*/SESSION=$def/" "$SESSION_CONF"
    else echo "SESSION=$def" >>"$SESSION_CONF"; fi
  fi
  # tuigreet remembers each user's last session: forget one that is gone.
  if [[ $1 == del ]]; then
    grep -rlE "tuxcraft-$2|tux-session $2" /var/cache/tuigreet 2>/dev/null | xargs -r rm -f
  fi
  info "Desktops now: $new (the login screen starts: $def)"
}

# Nothing else installed needs it (so taking it out breaks nothing).
pkg_unneeded() {
  case $DISTRO in
    arch) [[ $(LC_ALL=C pacman -Qi "$1" 2>/dev/null | sed -n 's/^Required By *: //p') == None ]] ;;
    void) [[ -z $(xbps-query -X "$1" 2>/dev/null) ]] ;;
    # apt would take the packages that need it out too: only when it would take nothing else.
    debian) local r
            for r in $(apt-get -s remove "$1" 2>/dev/null | awk '/^Remv /{print $2}'); do
              [[ $r == "$1" ]] || return 1
            done ;;
  esac
}

# session_pkgs_remove GROUP...: take out the packages only these groups list (see the top).
session_pkgs_remove() {
  local col keep p take=() left=() done=() again=1
  col=$(pkg_col)
  # Every package any other group lists stays (rofi and dex are in both desktops' lists, say).
  keep=" $(awk -F'\t' -v c="$col" -v g=" $* " '$1 !~ /^#/ && NF > 1 && index(g, " " $1 " ") == 0 && $c != "-" { print $c }' "$PKG_TABLE" | tr '\n' ' ') "
  for p in $(pkgs_for "$@"); do
    [[ $keep == *" $p "* ]] && continue
    has_word "${TUX_EXTRA:-}" "$p" && continue
    pkg_installed "$p" && take+=("$p")
  done
  ((${#take[@]})) || { info "No packages to take out"; return 0; }
  # In rounds: one that another of these needs can go once that one has.
  while ((again && ${#take[@]})); do
    again=0 left=()
    for p in "${take[@]}"; do
      pkg_installed "$p" || { again=1; continue; }   # went with another one
      if pkg_unneeded "$p"; then
        case $DISTRO in
          arch)   run pacman -Rns --noconfirm "$p" ;;
          void)   run xbps-remove -Ry "$p" ;;
          debian) DEBIAN_FRONTEND=noninteractive run apt-get remove -y "$p" ;;
        esac && { done+=("$p"); again=1; continue; }
      fi
      left+=("$p")
    done
    take=(${left[@]+"${left[@]}"})
  done
  ((${#done[@]})) && ok "Taken out: ${done[*]}"
  ((${#take[@]})) && info "Kept (other installed packages need them): ${take[*]}"
  [[ $DISTRO == debian ]] && info "Libraries nothing needs any more: sudo apt autoremove"
  return 0
}
