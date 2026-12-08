"""Extend the installed Windows main menu while retaining the game's other entries."""
import io
import struct

MENU = "resource/ui/l4d360ui/mainmenu.res"
MOUNTS = ("update", "left4dead2_dlc3", "left4dead2_dlc2", "left4dead2_dlc1", "left4dead2")


def read_stock(game, wanted=MENU):
    """Return a file from the highest-priority stock archive that contains it."""
    directory, _, leaf = wanted.rpartition("/")
    stem, _, ext = leaf.rpartition(".")
    key = (directory.encode(), stem.encode(), ext.encode())
    for mount in MOUNTS:
        archive = game/mount/"pak01_dir.vpk"
        if not archive.exists():
            continue
        with archive.open("rb") as f:
            magic, version, size = struct.unpack("<III", f.read(12))
            if magic != 0x55aa1234 or version not in (1, 2):
                raise ValueError(f"Unsupported VPK in {archive}")
            offset = 28 if version == 2 else 12
            f.seek(offset)
            tree = io.BytesIO(f.read(size))

        def word():
            data = bytearray()
            while True:
                ch = tree.read(1)
                if ch == b"\0":
                    return bytes(data)
                if not ch:
                    raise ValueError("Truncated archive directory")
                data.extend(ch)
        while ext_ := word():
            while dir_ := word():
                while name := word():
                    _, pre, index, pos, length, _ = struct.unpack("<IHHIIH", tree.read(18))
                    prefix = tree.read(pre)
                    if (dir_, name, ext_) != key:
                        continue
                    src = archive if index == 0x7fff else archive.with_name(f"pak01_{index:03}.vpk")
                    with src.open("rb") as data:
                        data.seek(pos+(offset+size if index == 0x7fff else 0))
                        return prefix+data.read(length)
    raise FileNotFoundError(f"{wanted} missing from installed archives")


def main_menu(game, controls):
    """Append controls (KeyValues text) inside the stock main menu's root block."""
    original = read_stock(game).rstrip()
    if not original.endswith(b"}"):
        raise ValueError("Unexpected main menu layout")
    return original[:-1]+controls.encode("ascii")+b"\n}\n"
