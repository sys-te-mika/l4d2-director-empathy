"""Native main-menu entry and pre-match settings fly-out for the EMPATHY Director.

What the installed L4D2 front end can do (verified in the running game, see README):
 * a main-menu button can open a custom FlyoutMenu loaded from our res file;
 * '#'-prefixed button commands run console commands, including ';' chains;
 * CvarToggleCheckButton repaints live when its variable changes, so status lights and a
   segmented level meter can update while the fly-out stays open;
 * no menu control shows changing text, sliders do not repaint, and checkbox clicks do not
   write their variable, so selections are buttons and device names are fixed at install time.
"""
import re

PERSONALITIES = [
    ("neutral", "Neutral", "Watches only. The Director plays as normal."),
    ("merciful", "Merciful", "Fewer commons (30 to 24) when frustrated."),
    ("sadistic", "Sadistic", "More commons (30 to 36) when calm, taunts."),
    ("extreme", "Extreme Sadistic", "Many more commons (30 to 45) when calm."),
]
METER = 10
ROW = 16          # row pitch in fly-out units
# Inside a FlyoutMenu, buttons, checkboxes and panels are placed about 1.42x tighter vertically
# than Label/URLLabel (measured in the running game: 1.58 vs 2.23 px per unit at 1080p).
# Layout is in button units; label y and height are converted.
LABEL_Y = 0.708
COL_A, COL_B, WIDE_A, WIDE_B = 0, 262, 252, 290


def clean(text, limit=44):
    text = re.sub(r"[^A-Za-z0-9 ()\-_.,:+/]", "", text)
    return text if len(text) <= limit else text[:limit-3]+"..."


def kv(name, fields, children=""):
    body = " ".join(f'"{k}" "{v}"' for k, v in fields.items())
    return f'\t"{name}"\n\t{{\n\t\t{body}\n{children}\t}}\n'


def light(name, x, y, wide, label, cvar, tall=ROW, enabled=1):
    # Display only: the checkbox follows the variable, it never writes it.
    return kv(name, {"ControlName": "CvarToggleCheckButton", "fieldName": name, "xpos": x, "ypos": y,
                     "wide": wide, "tall": tall, "visible": 1, "enabled": enabled, "zpos": 1,
                     "labelText": label, "cvar_name": cvar, "cvar_value": 1, "textAlignment": "west"})


def button(name, x, y, wide, label, command, tip="", tall=ROW):
    return kv(name, {"ControlName": "L4D360HybridButton", "fieldName": name, "xpos": x, "ypos": y,
                     "wide": wide, "tall": tall, "autoResize": 0, "visible": 1, "enabled": 1, "zpos": 2,
                     "tooltiptext": tip, "labelText": label, "style": "FlyoutMenuButton", "command": command})


def label(name, x, y, wide, text, tall=ROW, font="Default", color="200 200 200 255"):
    return kv(name, {"ControlName": "Label", "fieldName": name, "xpos": x, "ypos": round(y*LABEL_Y),
                     "wide": wide, "tall": round(tall*LABEL_Y), "visible": 1, "enabled": 1, "wrap": 0, "labelText": text, "font": font,
                     "fgcolor_override": color})


def header(name, x, y, wide, text):
    return label(name, x, y, wide, text, tall=14, font="DefaultMedium", color="235 190 60 255")


def radio(prefix, cvar_prefix, items, index, value_cmd, verb):
    """Command for a radio row: set the indicator lights locally, then tell the companion."""
    lights = ";".join(f"setinfo {cvar_prefix}{key} {1 if key == items[index] else 0}" for key in items)
    return f"#{value_cmd}{lights};echo EMPATHY_CMD {verb} {items[index]};condump"


def flyout(devices, launcher):
    out, y = [], 0
    add = out.append
    add(kv("PnlBackground", {"ControlName": "Panel", "fieldName": "PnlBackground", "xpos": 0, "ypos": 0,
                             "zpos": -1, "wide": WIDE_A+WIDE_B+20, "tall": 0, "visible": 1, "enabled": 1,
                             "paintbackground": 1, "paintborder": 1}))
    # Column A: live status, devices.
    add(header("LblStatus", COL_A+4, y, WIDE_A, "LIVE STATUS")); y += 15
    for name, text, cvar in [("Companion", "EMPATHY companion connected", "empathy_ok"),
                             ("Testing", "Device test running", "empathy_testing"),
                             ("CamOn", "Camera opened", "empathy_cam_on"),
                             ("CamFail", "Camera unavailable", "empathy_cam_fail"),
                             ("Face", "Face detected", "empathy_face"),
                             ("MicOn", "Microphone opened", "empathy_mic_on"),
                             ("MicFail", "Microphone unavailable", "empathy_mic_fail"),
                             ("MicHear", "Microphone hears you", "empathy_mic_hear")]:
        add(light(f"Chk{name}", COL_A+4, y, WIDE_A, text, cvar)); y += ROW
    add(label("LblMeter", COL_A+4, y, 60, "Mic level"));
    for i in range(1, METER+1):
        add(light(f"ChkMeter{i}", COL_A+60+(i-1)*17, y, 17, "", f"empathy_meter_{i}"))
    y += ROW+2
    add(kv("LnkCompanion", {"ControlName": "URLLabel", "fieldName": "LnkCompanion", "xpos": COL_A+4,
                            "ypos": round(y*LABEL_Y), "wide": WIDE_A, "tall": round(14*LABEL_Y), "visible": 1, "enabled": 1, "zpos": 2,
                            "labelText": "Not connected? Click to start companion",
                            "URLText": launcher, "font": "Default"})); y += 17
    cams = [str(i) for i in range(len(devices["cameras"]))]
    add(header("LblCamera", COL_A+4, y, WIDE_A, "CAMERA")); y += 15
    for i, cam in enumerate(devices["cameras"]):
        add(light(f"ChkCam{i}", COL_A+4, y, 16, "", f"empathy_cam_sel_{i}", enabled=0))
        add(button(f"BtnCam{i}", COL_A+20, y, WIDE_A-20, clean(cam["name"]),
                   radio("Cam", "empathy_cam_sel_", cams, i, "", "camera"), "Use this camera")); y += ROW
    mics = [str(i) for i in range(len(devices["microphones"]))]
    add(header("LblMic", COL_A+4, y, WIDE_A, "MICROPHONE")); y += 15
    for i, mic in enumerate(devices["microphones"]):
        add(light(f"ChkMic{i}", COL_A+4, y, 16, "", f"empathy_mic_sel_{i}", enabled=0))
        add(button(f"BtnMic{i}", COL_A+20, y, WIDE_A-20, clean(mic["name"]),
                   radio("Mic", "empathy_mic_sel_", mics, i, "", "microphone"), "Use this microphone")); y += ROW
    height = y
    # Column B: personality, actions.
    x, y = COL_B, 0
    add(header("LblPersonality", x+4, y, WIDE_B, "DIRECTOR PERSONALITY")); y += 15
    keys = [p[0] for p in PERSONALITIES]
    for i, (key, title, text) in enumerate(PERSONALITIES):
        add(light(f"ChkP{key}", x+4, y, 16, "", f"empathy_p_{key}", enabled=0))
        add(button(f"BtnP{key}", x+20, y, WIDE_B-20, title,
                   radio("P", "empathy_p_", keys, i, f"setinfo empathy_personality {key};", "personality"), text))
        y += ROW
        add(label(f"LblP{key}", x+26, y-1, WIDE_B-26, text, tall=14, font="Default", color="170 170 170 255"))
        y += 15
    y += 6
    add(header("LblActions", x+4, y, WIDE_B, "DEVICE TEST AND START")); y += 15
    add(button("BtnTest", x, y, WIDE_B, "Test camera and microphone",
               "#echo EMPATHY_CMD test;condump", "Opens the selected camera and microphone for 30 seconds")); y += ROW
    add(button("BtnStop", x, y, WIDE_B, "Stop test",
               "#echo EMPATHY_CMD stop;condump", "Releases the camera and microphone now")); y += ROW
    add(button("BtnStart", x, y, WIDE_B, "Start EMPATHY Mutation",
               "#echo EMPATHY_CMD start;condump;exec empathy_start",
               "Dead Center, LAN co-op listen server, with the selected personality")); y += ROW
    add(button("BtnSetupRoom", x, y, WIDE_B, "In-game setup room (fallback)",
               "#echo EMPATHY_CMD start;condump;exec empathy_setup", "Loads a quiet Dead Center room")); y += ROW+8
    add(label("LblHelp1", x+4, y, WIDE_B-4, "In the match, capture stays OFF until you", color="170 170 170 255"))
    y += 15
    add(label("LblHelp2", x+4, y, WIDE_B-4, "hold Crouch + tap Reload: Enable live Director.",
              color="170 170 170 255"))
    y += 16
    height = max(height, y)+4
    out[0] = out[0].replace('"tall" "0"', f'"tall" "{height}"')
    return '"Resource/UI/EmpathyFlyout.res"\n{\n'+"".join(out)+"}\n", height


def main_menu_controls(height, first_focus="BtnPneutral"):
    return (kv("BtnEmpathyDirector", {
        "ControlName": "L4D360HybridButton", "fieldName": "BtnEmpathyDirector", "xpos": 100, "ypos": 376,
        "wide": 180, "tall": 20, "autoResize": 1, "visible": 1, "enabled": 1, "zpos": 8,
        "labelText": "EMPATHY Director", "tooltiptext": "Test your camera and microphone, choose a Director "
        "personality and start the EMPATHY mutation", "style": "MainMenuButton",
        "command": "FlmEmpathyFlyout", "ActivationType": 1, "navUp": "BtnQuit"})
        + kv("FlmEmpathyFlyout", {
            "ControlName": "FlyoutMenu", "fieldName": "FlmEmpathyFlyout", "visible": 0,
            "wide": WIDE_A+WIDE_B+20, "tall": height,
            "zpos": 3, "ExpandUp": 1, "InitialFocus": first_focus,
            "ResourceFile": "resource/UI/L4D360UI/EmpathyFlyout.res"}))
