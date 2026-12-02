#!/bin/sh
# Started by tux-session (via startx) for the dwm session.
[ -f "$HOME/.Xresources" ] && xrdb -merge "$HOME/.Xresources"
# Hand DISPLAY to D-Bus/systemd so portals, keyring and notifications find the session.
dbus-update-activation-environment --systemd DISPLAY XAUTHORITY XDG_CURRENT_DESKTOP 2>/dev/null ||
  dbus-update-activation-environment DISPLAY XAUTHORITY XDG_CURRENT_DESKTOP 2>/dev/null
# dwm runs nothing at start itself: the session services come from tux-autostart.
# tux-dwm session: dwm, started again if it crashes (the windows stay; no logout).
tux-autostart dwm &
exec tux-dwm session
