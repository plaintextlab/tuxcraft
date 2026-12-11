-- Preset: quick and plain, no bounce, no wobble
-- An animation preset for Hyprland, copied to ~/.config/hypr/anim.lua by "tux-theme anim".
tux.curve("snap", 0.2, 1, 0.3, 1)
tux.anim("windows",          2, "snap", "popin 95%")
tux.anim("windowsOut",       1.5, "snap", "popin 95%")
tux.anim("windowsMove",      2, "snap")
tux.anim("fade",             2, "snap")
tux.anim("border",           3, "snap")
tux.anim("layers",           1.5, "snap", "fade")
tux.anim("fadeLayers",       1.5, "snap")
tux.anim("workspaces",       2, "snap", "slide")
tux.anim("specialWorkspace", 2, "snap", "fade")
tux.wobble(false)
