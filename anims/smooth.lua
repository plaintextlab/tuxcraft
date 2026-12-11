-- Preset: slow and soft, everything fades and drifts
-- An animation preset for Hyprland, copied to ~/.config/hypr/anim.lua by "tux-theme anim".
tux.curve("drift",  0.22, 1,   0.36, 1)      -- easeOutQuint-like
tux.curve("easeio", 0.65, 0,   0.35, 1)      -- ease in and out
tux.anim("windows",          6, "drift",  "popin 70%")
tux.anim("windowsOut",       5, "easeio", "popin 70%")
tux.anim("windowsMove",      6, "drift")
tux.anim("fade",             6, "drift")
tux.anim("border",           10, "drift")
tux.anim("layers",           4, "drift",  "slide")
tux.anim("fadeLayers",       4, "drift")
tux.anim("workspaces",       6, "easeio", "slidefade 20%")
tux.anim("specialWorkspace", 6, "drift",  "slidefadevert 20%")
tux.wobble(true)
