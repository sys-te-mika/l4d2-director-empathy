"""Build and install the EMPATHY Director add-on with its native main-menu setup screen.

Run with the game closed. Only files named empathy_* are written; any differing existing copy is
backed up first. addonlist.txt, Workshop add-ons and the player's configs are never touched.
"""
import argparse
import hashlib
import json
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO/"scripts"))
from build_addon import collect, write_vpk          # noqa: E402
from director_host import enumerate_devices, find_game, game_running   # noqa: E402

LOOSE = ["modes/empathy_director.txt", "modes/empathy_setup.txt",
         "scripts/vscripts/empathy_director.nut", "scripts/vscripts/empathy_setup.nut",
         "scripts/vscripts/empathy_menu.nut", "scripts/vscripts/empathy_taunts.nut",
         "scripts/vscripts/empathy_pressure.nut",
         "cfg/empathy_director_local.cfg", "cfg/empathy_setup.cfg", "cfg/empathy_start.cfg",
         "cfg/empathy_menu_boot.cfg"]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("content", nargs="?", help="left4dead2 folder; found through Steam when omitted")
    parser.add_argument("--devices", type=Path, help="device list JSON (default: enumerate now, without opening)")
    parser.add_argument("--build-only", action="store_true")
    args = parser.parse_args()
    content = find_game(args.content)
    devices = json.loads(args.devices.read_text()) if args.devices else enumerate_devices()
    launcher = str(REPO/"Start EMPATHY Host.cmd")
    vpk = REPO/"results/director/empathy_director.vpk"
    write_vpk(collect(content.parent, devices, launcher), vpk)
    print(f"Built {vpk}")
    print("Cameras:", ", ".join(c["name"] for c in devices["cameras"]))
    print("Microphones:", ", ".join(m["name"] for m in devices["microphones"]))
    if args.build_only:
        return
    if game_running():
        raise SystemExit("Close Left 4 Dead 2 first: the game keeps the add-on open.")
    plan = {f"addons/empathy_director.vpk": vpk.read_bytes()}
    plan |= {rel: (HERE/rel).read_bytes() for rel in LOOSE}
    plan["ems/empathy_devices.json"] = json.dumps(devices, indent=1).encode()
    live = content/"cfg/empathy_live.cfg"
    if not live.exists():
        plan["cfg/empathy_live.cfg"] = (HERE/"cfg/empathy_live.cfg").read_bytes()
    backup = REPO/f"results/director/install-backup-{time.strftime('%Y%m%d-%H%M%S')}"
    for rel, data in plan.items():
        assert Path(rel).name.startswith("empathy_"), rel
        dest = content/rel
        if dest.exists() and digest(dest.read_bytes()) == digest(data):
            continue
        if dest.exists():
            (backup/rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dest, backup/rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        print(f"Installed {dest}")
    if backup.exists():
        print(f"Previous versions saved in {backup}")


if __name__ == "__main__":
    main()
