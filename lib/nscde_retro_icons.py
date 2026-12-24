#!/usr/bin/env python3
"""tux-nscde: a 90s icon for every installed app in the NsCDE session.

The session's icon theme is SE98 (Win98SE icons, /usr/share/icons/SE98-tuxcraft). For an app it
has no icon for, this makes one out of the app's own (hicolor, Papirus, pixmaps): 32 and 16 px,
few colours, hard edges, like the icons of the time. They go to ~/.local/share/icons/SE98-tuxcraft
(apps/32, apps/16), which GTK reads as part of the same theme, so Thunar, rofi and the rest show
them too. Made again only when the app's icon changes.

  python3 nscde_retro_icons.py     make the missing ones; prints how many
Also used by nscde_subpanels.py (retro_icon).
"""
import glob
import os
import re
import shutil
import subprocess

HOME = os.path.expanduser("~")
THEME = "SE98-tuxcraft"
SYSTEM = f"/usr/share/icons/{THEME}"
USER = os.path.join(os.environ.get("XDG_DATA_HOME", os.path.join(HOME, ".local/share")), "icons", THEME)
CONTEXTS = ("apps", "categories", "places", "devices", "mimes", "status", "actions")
SHARES = [os.path.join(HOME, ".local/share"), "/usr/local/share", "/usr/share",
          "/var/lib/flatpak/exports/share", os.path.join(HOME, ".local/share/flatpak/exports/share")]
APP_DIRS = [os.path.join(s, "applications") for s in SHARES]


def stem(name):
    return re.sub(r"\.(png|svg|xpm)$", "", os.path.basename(name))


def themed(base, size=32):
    """SE98's own icon for BASE at SIZE px (or the nearest size it has), else None."""
    for root in (SYSTEM,):
        for ctx in CONTEXTS:
            for s in (size, 48, 32, 24, 22, 16):
                for ext in ("png", "svg"):
                    p = f"{root}/{ctx}/{s}/{base}.{ext}"
                    if os.path.isfile(p):
                        return p
    return None


def source(name):
    """The app's own icon file (the biggest found), for NAME (an icon name or a path)."""
    if os.path.isabs(name):
        return name if os.path.isfile(name) else None
    base = stem(name)
    cands = []
    for s in SHARES:
        for size in ("scalable", "256x256", "128x128", "96x96", "64x64", "48x48", "32x32"):
            for ext in ("svg", "png"):
                cands.append(f"{s}/icons/hicolor/{size}/apps/{base}.{ext}")
    for size in ("64x64", "48x48", "32x32"):
        for ext in ("svg", "png"):
            cands.append(f"/usr/share/icons/Papirus/{size}/apps/{base}.{ext}")
    for ext in ("png", "svg", "xpm"):
        cands.append(f"/usr/share/pixmaps/{base}.{ext}")
    return next((c for c in cands if os.path.isfile(c)), None)


def pixelate(src, out, size):
    """SRC as a SIZE px 90s icon: few colours, no soft edges."""
    conv = shutil.which("magick") or shutil.which("convert")
    if not conv:
        return False
    os.makedirs(os.path.dirname(out), exist_ok=True)
    tmp = out + ".tmp.png"
    r = subprocess.run([conv, "-background", "none", "-density", "384", src + "[0]",
                        "-trim", "+repage", "-resize", f"{size - 2}x{size - 2}",
                        "-gravity", "center", "-extent", f"{size}x{size}",
                        "-channel", "A", "-threshold", "50%", "+channel",
                        "+dither", "-colors", "24" if size >= 32 else "16", tmp],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if r.returncode != 0 or not os.path.exists(tmp):
        return False
    os.replace(tmp, out)
    return True


def made(base, src, size):
    """The pixel icon for BASE at SIZE px, made from SRC if missing or older; its path or None."""
    out = f"{USER}/apps/{size}/{base}.png"
    if os.path.exists(out) and os.path.getmtime(out) >= os.path.getmtime(src):
        return out
    return out if pixelate(src, out, size) else None


def retro_icon(name, size=32):
    """A 90s icon file for NAME at SIZE px: SE98's own, else a pixel copy of the app's."""
    if not name:
        return None
    base = stem(name)
    if not os.path.isabs(name):
        p = themed(base, size)
        if p:
            return p
    src = source(name)
    if not src:
        return None
    if os.path.isabs(name):
        base = "tux-" + re.sub(r"[^A-Za-z0-9_.-]", "_", base)  # its own name, apart from themed ones
    return made(base, src, size)


def app_icon_names():
    """The Icon= of every app a menu shows."""
    names = set()
    for d in APP_DIRS:
        for f in glob.glob(os.path.join(d, "*.desktop")):
            icon, hidden = None, False
            try:
                with open(f, encoding="utf-8", errors="replace") as fh:
                    section = None
                    for line in fh:
                        line = line.strip()
                        if line.startswith("["):
                            section = line
                            continue
                        if section != "[Desktop Entry]":
                            continue
                        if line.startswith("Icon=") and icon is None:
                            icon = line[5:].strip()
                        elif line in ("NoDisplay=true", "Hidden=true"):
                            hidden = True
            except OSError:
                continue
            if icon and not hidden:
                names.add(icon)
    return names


def main():
    n_theme = n_made = n_none = 0
    for name in sorted(app_icon_names()):
        if os.path.isabs(name):
            continue  # a file path: GTK shows that file, whatever the theme (the subpanels redo it)
        if themed(stem(name)):
            n_theme += 1
            continue
        src = source(name)
        if src and made(stem(name), src, 32) and made(stem(name), src, 16):
            n_made += 1
        else:
            n_none += 1
    print(f"tux-nscde: app icons: {n_theme} from SE98, {n_made} made in its style, {n_none} without an icon")


if __name__ == "__main__":
    main()
