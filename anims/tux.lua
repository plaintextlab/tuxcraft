-- Preset: springy open, gliding tiles, wobbly dragging (the default)
-- An animation preset for Hyprland, copied to ~/.config/hypr/anim.lua by "tux-theme anim".
-- tux.curve / tux.anim / tux.wobble: hyprland.lua. Your own preset: ~/.config/tuxcraft/anims/.
tux.curve("tux",    0.05, 0.9,  0.1,  1.05)   -- a little overshoot
tux.curve("smooth", 0.25, 1,    0.5,  1)
tux.curve("glide",  0.16, 1,    0.3,  1)      -- easeOutExpo-like
tux.anim("windows",          4, "tux",    "popin 85%")
tux.anim("windowsOut",       3, "smooth", "popin 85%")
tux.anim("windowsMove",      4, "glide")
tux.anim("fade",             4, "smooth")
tux.anim("border",           6, "smooth")
tux.anim("layers",           3, "glide",  "slide")
tux.anim("fadeLayers",       3, "smooth")
tux.anim("workspaces",       4, "glide",  "slidefade 15%")
tux.anim("specialWorkspace", 4, "glide",  "slidevert")
tux.wobble(true)
