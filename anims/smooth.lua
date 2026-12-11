-- Preset: slow and soft with a gentle overshoot, everything drifts and settles (the default)
-- An animation preset for Hyprland, copied to ~/.config/hypr/anim.lua by "tux-theme anim".
-- Overshoot: a curve whose second point goes above 1 runs past the end and comes back.
-- More bounce: raise those (1.15 → 1.3); none: set them to 1.
tux.curve("drift",  0.22, 1,    0.36, 1)      -- easeOutQuint-like, no overshoot (fades)
tux.curve("easeio", 0.65, 0,    0.35, 1)      -- ease in and out (closing)
tux.curve("settle", 0.34, 1.22, 0.64, 1)      -- easeOutBack-like: past the end, then back
tux.curve("nudge",  0.3,  1.12, 0.5,  1)      -- a smaller overshoot for moves and menus
tux.anim("windowsIn",        4,  "settle", "popin 70%")
tux.anim("windowsOut",       3.5,  "easeio", "popin 70%")
tux.anim("windowsMove",      4,  "nudge")
tux.anim("fade",             4,  "drift")
tux.anim("border",           7, "drift")
tux.anim("layersIn",         3,  "nudge",  "slide")
tux.anim("layersOut",        2,  "easeio", "slide")
tux.anim("fadeLayers",       3,  "drift")
tux.anim("workspaces",       4,  "nudge",  "slidefade 20%")
tux.anim("specialWorkspace", 4,  "settle", "slidefadevert 20%")
tux.wobble(true)
