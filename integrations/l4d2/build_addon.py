"""Build a self-contained Valve VPK v1 add-on for the EMPATHY Director."""
import argparse
import struct
import zlib
from pathlib import Path

from menu_resource import main_menu
from menu_ui import flyout, main_menu_controls

ROOT = Path(__file__).resolve().parent
ADDONINFO = (b'"AddonInfo"\n{\n "addonSteamAppID" "550"\n "addontitle" "EMPATHY Director"\n'
             b' "addonversion" "2"\n "addonContent_Script" "1"\n "addonDescription"'
             b' "Local affect-aware Director mutation with a main-menu setup entry."\n}\n')


def write_vpk(files, target):
    tree, body = bytearray(), bytearray()

    def string(value):
        tree.extend(value.encode("ascii")+b"\0")
    for ext in sorted({Path(p).suffix for p in files}):
        string(ext[1:])
        selected = [Path(p) for p in files if Path(p).suffix == ext]
        for folder in sorted({p.parent for p in selected}):
            string(" " if folder == Path(".") else folder.as_posix())
            for p in sorted(x for x in selected if x.parent == folder):
                string(p.stem)
                data = files[p.as_posix()]
                tree.extend(struct.pack("<IHHIIH", zlib.crc32(data), 0, 0x7fff, len(body), len(data), 0xffff))
                body.extend(data)
            string("")
        string("")
    string("")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(struct.pack("<III", 0x55aa1234, 1, len(tree))+tree+body)


def collect(game, devices, launcher, source=ROOT):
    panel, height = flyout(devices, launcher)
    files = {"addoninfo.txt": ADDONINFO,
             "resource/ui/l4d360ui/mainmenu.res": main_menu(game, main_menu_controls(height)),
             "resource/ui/l4d360ui/empathyflyout.res": panel.encode("ascii")}
    for folder in ("modes", "scripts", "cfg"):
        for p in (source/folder).rglob("*"):
            if p.is_file():
                files[p.relative_to(source).as_posix().lower()] = p.read_bytes()
    return files


