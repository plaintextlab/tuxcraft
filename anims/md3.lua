-- Preset: Material-style easing, windows pop in from the middle
-- An animation preset for Hyprland, copied to ~/.config/hypr/anim.lua by "tux-theme anim".
-- Curves: the Material Design 3 emphasized decelerate / accelerate ones.
tux.curve("md3_decel",  0.05, 0.7,  0.1,  1)
tux.curve("md3_accel",  0.3,  0,    0.8,  0.15)
tux.curve("menu_decel", 0.1,  1,    0,    1)
tux.curve("menu_accel", 0.38, 0.04, 1,    0.07)
tux.anim("windowsIn",        3,   "md3_decel",  "popin 60%")
tux.anim("windowsOut",       3,   "md3_accel",  "popin 60%")
tux.anim("windowsMove",      3,   "md3_decel")
tux.anim("fade",             3,   "md3_decel")
tux.anim("border",           10,  "md3_decel")
tux.anim("layersIn",         3,   "menu_decel", "slide")
tux.anim("layersOut",        1.6, "menu_accel")
tux.anim("fadeLayersIn",     2,   "menu_decel")
tux.anim("fadeLayersOut",    4.5, "menu_accel")
tux.anim("workspaces",       7,   "menu_decel", "slide")
tux.anim("specialWorkspace", 3,   "md3_decel",  "slidevert")
tux.wobble(false)
