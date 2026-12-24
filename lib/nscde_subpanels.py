#!/usr/bin/env python3
"""tux-nscde subpanels: fill NsCDE's front panel subpanels with the installed apps, by category.

Writes ~/.NsCDE/Subpanels.actions (NsCDE's own format: one block per subpanel, which replaces
NsCDE's example block for it) and 32 px icons for it in ~/.NsCDE/icons/tuxcraft-subpanels (the 90s ones of
nscde_retro_icons.py).
Apps come from the .desktop files a menu would show. Only installed apps are listed: NsCDE
hides a missing one but keeps its row, which leaves holes.

  python3 nscde_subpanels.py [--dry-run]
"""
import configparser
import glob
import os
import re
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from nscde_retro_icons import pixelate, retro_icon  # noqa: E402

HOME = os.path.expanduser("~")
USERDIR = os.environ.get("FVWM_USERDIR", os.path.join(HOME, ".NsCDE"))
ROOT = os.environ.get("NSCDE_ROOT", "/opt/NsCDE")
ICONDIR_NAME = "tuxcraft-subpanels"
ICONDIR = os.path.join(USERDIR, "icons", ICONDIR_NAME)
DEFAULTS = os.path.join(ROOT, "share/NsCDE/defaults/Subpanels.actions")
FALLBACK_ICON = "NsCDE/32x32/mimetypes/exec.png"

# Subpanel number = the front panel button it opens from (the small arrow above it).
#   1 browser  2 calendar  3 home  4 terminal  6 printer  7 style manager  9 multimedia  10 help
PANELS = {
    1: "Internet",
    2: "Games",
    3: "Office and Files",
    4: "Tools",
    6: "Hardware and Printing",
    7: "Desktop Settings",
    9: "Graphics and Multimedia",
}
# NsCDE's own tools kept at the top of a subpanel (their lines from its defaults, by title).
KEEP_FROM_DEFAULTS = {
    4: ["$[gt.Workstation Info]", "$[gt.Exec]"],
    7: ["$[gt.Style Manager]", "$[gt.NsCDE Process Manager]", "$[gt.GWM]",
        "$[gt.Screen Settings]", "$[gt.Watch Errors]"],
}
# Plumbing, not apps to start by hand.
SKIP = {"rofi.desktop", "rofi-theme-selector.desktop", "DaVinciResolveCaptureLogs.desktop",
        "DaVinciControlPanelsSetup.desktop", "davincibox-files-root.desktop",
        "xscreensaver.desktop", "gammastep.desktop"}
# Where the categories say too little (or the wrong thing): desktop file id (prefix) -> subpanel.
BY_ID = [("protontricks", 2), ("winetricks", 2), ("DaVinci", 9), ("davincibox", 9),
         ("blackmagicraw", 9), ("org.gnome.DiskUtility", 6), ("wiremix", 9),
         ("tux-settings", 7)]


def has(cats, *names):
    return any(n in cats for n in names)


def subpanel_for(fid, cats, console):
    for prefix, n in BY_ID:
        if fid.startswith(prefix):
            return n
    if has(cats, "Game"):
        return 2
    if has(cats, "Office", "FileManager", "FileTools", "Archiving", "Filesystem", "Viewer") or (
            has(cats, "TextEditor") and not console):
        return 3
    if has(cats, "AudioVideo", "Audio", "Video", "Graphics", "Player"):
        return 9
    if has(cats, "WebBrowser", "Network") and not has(cats, "Settings"):
        return 1
    if has(cats, "HardwareSettings", "Printing", "X-GNOME-NetworkSettings", "X-XFCE-HardwareSettings"):
        return 6
    if has(cats, "Security") and not has(cats, "Screensaver"):
        return 4
    if has(cats, "Settings", "DesktopSettings"):
        return 7
    return 4


def desktop_entries():
    dirs = [os.path.join(HOME, ".local/share/applications")]
    for d in (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":"):
        dirs.append(os.path.join(d, "applications"))
    dirs += ["/var/lib/flatpak/exports/share/applications",
             os.path.join(HOME, ".local/share/flatpak/exports/share/applications")]
    seen = set()
    for d in dirs:
        for f in sorted(glob.glob(os.path.join(d, "**", "*.desktop"), recursive=True)):
            fid = os.path.relpath(f, d).replace("/", "-")
            if fid in seen:
                continue
            cp = configparser.RawConfigParser(strict=False, interpolation=None)
            cp.optionxform = str
            try:
                cp.read(f, encoding="utf-8")
                e = cp["Desktop Entry"]
            except Exception:
                continue
            seen.add(fid)
            if e.get("Type", "Application") != "Application":
                continue
            if e.get("NoDisplay", "").lower() == "true" or e.get("Hidden", "").lower() == "true":
                continue
            only = [x for x in e.get("OnlyShowIn", "").split(";") if x]
            if only and "NsCDE" not in only:
                continue
            te = e.get("TryExec", "")
            if te and not shutil.which(te):
                continue
            if fid in SKIP or not e.get("Exec"):
                continue
            yield fid, e


def command(e):
    # The field codes (%f %U …) go: a launcher click passes no files.
    cmd = re.sub(r"\s*%[fFuUdDnNickvm]", "", e["Exec"]).replace("%%", "%").strip()
    if e.get("Terminal", "").lower() == "true":
        cmd = "tux-term -e " + cmd
    return cmd.replace(",", " ")   # the file is comma separated


def find_icon(name):
    """A 32 px icon for NAME: the path FVWM's ImagePath finds it under, made if need be.

    The session's 90s icons (nscde_retro_icons: SE98's own, else a pixel copy of the app's),
    copied to ~/.NsCDE/icons/tuxcraft-subpanels, where FVWM looks."""
    src = retro_icon(name, 32)
    if not src:
        return FALLBACK_ICON
    base = re.sub(r"[^A-Za-z0-9_.-]", "_", re.sub(r"\.(png|svg|xpm)$", "", os.path.basename(src)))
    out = os.path.join(ICONDIR, base + "-retro.png")  # apart from icons of earlier versions
    if not os.path.exists(out) or os.path.getmtime(out) < os.path.getmtime(src):
        os.makedirs(ICONDIR, exist_ok=True)
        if src.endswith(".png"):
            conv = shutil.which("magick") or shutil.which("convert")
            if not conv:
                return FALLBACK_ICON
            r = subprocess.run([conv, src, "-background", "none", "-gravity", "center",
                                "-extent", "32x32", out],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if r.returncode != 0 or not os.path.exists(out):
                return FALLBACK_ICON
        elif not pixelate(src, out, 32):
            return FALLBACK_ICON
    return f"{ICONDIR_NAME}/{base}-retro.png"


def kept_defaults(n):
    want = KEEP_FROM_DEFAULTS.get(n, [])
    lines = []
    try:
        with open(DEFAULTS, encoding="utf-8") as f:
            rows = [l.rstrip("\n") for l in f if l.startswith(f"S{n},ENTRY,")]
    except OSError:
        return lines
    for title in want:
        lines += [r for r in rows if r.split(",")[2] == title]
    return lines


def label(name):
    name = name.replace(",", " ").strip()
    return name if len(name) <= 30 else name[:28].rstrip() + "..."


def main():
    dry = "--dry-run" in sys.argv
    panels = {n: [] for n in PANELS}
    for fid, e in desktop_entries():
        cats = [c for c in e.get("Categories", "").split(";") if c]
        console = e.get("Terminal", "").lower() == "true" or "ConsoleOnly" in cats
        n = subpanel_for(fid, cats, console)
        panels[n].append((label(e.get("Name", fid)), e.get("Icon", ""), command(e)))

    out = ["# Written by tux-nscde subpanels (tuxcraft): your installed apps by category.",
           "# Run it again after installing apps. Your own changes here are kept until then;",
           "# to keep them for good, take a subpanel's lines out of tuxcraft's hands by",
           "# editing it in NsCDE (Install Icon / right click) after the last run.",
           "# S<n> = the front panel button it opens from. ENTRY: title,check,icon,command", ""]
    for n, name in PANELS.items():
        apps = sorted(panels[n], key=lambda a: a[0].lower())
        keep = kept_defaults(n)
        longest = max([len(a[0]) for a in apps] + [len(k.split(",")[2]) for k in keep] + [len(name)])
        out += [f"S{n},NAME,{name}", f"S{n},WIDTH,{min(300, max(170, 60 + 7 * longest))}",
                f"S{n},ENABLED,{1 if apps or keep else 0}"]
        out += keep
        for title, icon, cmd in apps:
            out.append(f"S{n},ENTRY,{title},NOCHK,{find_icon(icon) if not dry else icon},{cmd}")
        out.append("")
    # Help (10): NsCDE's, without the man page viewer when it is not installed (a hole otherwise).
    try:
        with open(DEFAULTS, encoding="utf-8") as f:
            helprows = [l.rstrip("\n") for l in f if l.startswith("S10,")]
        if not shutil.which("tkviewman"):
            helprows = [l for l in helprows if not l.endswith(",tkviewman")]
        out += helprows + [""]
    except OSError:
        pass

    text = "\n".join(out)
    if dry:
        print(text)
        return
    dest = os.path.join(USERDIR, "Subpanels.actions")
    if os.path.exists(dest):
        shutil.copy2(dest, dest + ".bak")
    with open(dest, "w", encoding="utf-8") as f:
        f.write(text)
    for n in PANELS:
        print(f"  {PANELS[n]}: {len(panels[n])} apps")


if __name__ == "__main__":
    main()
