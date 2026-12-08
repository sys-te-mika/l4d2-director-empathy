// Host panel for the EMPATHY Director. Only the listen-server host can use it.
personalities <- ["neutral", "merciful", "sadistic", "extreme"]
titles <- {neutral = "Neutral", merciful = "Merciful", sadistic = "Sadistic", extreme = "Extreme Sadistic"}
selected <- 0
personalityLoaded <- false
inSetup <- ("SetupRoom" in this)
menuOpen <- inSetup
menuRow <- 0
// "new": a freshly loaded chapter asks the companion whether live was enabled earlier this campaign.
requestMode <- inSetup ? "off" : "new"
newSince <- -1.0
requestId <- RandomInt(1, 100000000)
requestSeq <- 0
lastButtons <- 0
lastDraw <- -10.0
lastIO <- -10.0
testUntil <- 0.0
lastReply <- ""
replyTime <- -10.0
companionSeen <- false
camState <- "off"
micState <- "off"
micLevel <- -99
liveAction <- "baseline"
lastStatus <- ""
menuUsed <- false        // once the host used live/test, the panel reports the Director state

const EMP_IN_DUCK = 4
const EMP_IN_USE = 32
const EMP_IN_RELOAD = 8192

function Rows()
{
    if (inSetup) return ["Test camera + microphone (20 s)", "Stop test (devices off)",
                         "Personality: " + titles[personalities[selected]], "Start EMPATHY mutation"]
    return ["Enable live Director", "Stop live Director (devices off)",
            "Personality: " + titles[personalities[selected]], "Close panel"]
}

function HostPlayer()
{
    if (IsDedicatedServer()) return null
    local host = GetListenServerHost()
    return (host != null && host.IsValid()) ? host : null
}

// The main menu stores the choice as a user-info variable; the companion keeps a copy on disk.
function LoadPersonality(host)
{
    local value = Convars.GetClientConvarValue("empathy_personality", host.GetEntityIndex())
    if (value == null || personalities.find(value) == null)
    {
        local saved = FileToString("empathy_host_settings.txt")
        value = saved == null ? null : strip(saved)
    }
    if (value != null && personalities.find(value) != null) selected = personalities.find(value)
    personalityLoaded = true
    printl("[EMPATHY] personality " + personalities[selected])
    ClientPrint(host, 3, "EMPATHY Director personality: " + titles[personalities[selected]] +
        (inSetup ? ". Reload: next row, Use: select." :
                   ". Hold Crouch and tap Reload to open the host panel."))
}

function Request(mode)
{
    requestId = RandomInt(1, 100000000)
    requestMode = mode
    if (mode != "off") menuUsed = true
    requestSeq = 0
    liveAction = "baseline"
    camState = mode == "off" ? "off" : "opening"
    micState = camState
    micLevel = -99
    SetAction("baseline")
    lastDraw = -10.0
}

function Activate(row, now, host)
{
    if (row == 0)
    {
        if (inSetup) { Request("test"); testUntil = now + 20 }
        else { Request("live"); ClientPrint(host, 3, "EMPATHY live Director requested (" + titles[personalities[selected]] + ").") }
    }
    else if (row == 1)
    {
        Request("off")
        if (!inSetup) ClientPrint(host, 3, "EMPATHY live Director stopped. Camera and microphone released.")
    }
    else if (row == 2)
    {
        selected = (selected + 1) % personalities.len()
        StringToFile("empathy_host_settings.txt", personalities[selected])
        if (requestMode != "off") Request(requestMode)
    }
    else if (inSetup)
    {
        Request("off")
        SendToServerConsole("map c1m1_hotel empathy_director")
    }
    else menuOpen = false
    lastDraw = -10.0
}

// Called every server tick so that short key taps are not lost between polls.
function InputTick(now)
{
    local host = HostPlayer()
    if (host == null) return
    local buttons = host.GetButtonMask()
    local pressed = buttons & ~lastButtons
    lastButtons = buttons
    if (!inSetup && (buttons & EMP_IN_DUCK) && (pressed & EMP_IN_RELOAD))
    {
        menuOpen = !menuOpen
        lastDraw = -10.0
        if (!menuOpen) ClientPrint(host, 4, " ")
        return
    }
    if (!menuOpen) return
    if (pressed & EMP_IN_RELOAD) { menuRow = (menuRow + 1) % Rows().len(); lastDraw = -10.0 }
    if (pressed & EMP_IN_USE) Activate(menuRow, now, host)
}

function DeviceLines()
{
    if (!companionSeen || Time() - replyTime > 3)
        return "Companion: OFFLINE - double-click 'Start EMPATHY Host' on this PC"
    if (requestMode == "off") return "Companion: connected   Camera + mic: off"
    local camText = {off = "off", opening = "opening...", unavailable = "UNAVAILABLE",
                     noface = "on, no face detected", face = "on, face detected"}
    local micText = {off = "off", opening = "opening...", unavailable = "UNAVAILABLE",
                     quiet = "on, quiet (" + micLevel + " dB)", signal = "on, hears you (" + micLevel + " dB)"}
    return "Camera: " + (camState in camText ? camText[camState] : camState) +
           "\nMic: " + (micState in micText ? micText[micState] : micState)
}

// File bridge and display. Returns true while the panel owns the Director.
function MenuTick(now)
{
    local host = HostPlayer()
    if (host == null)
    {
        if (requestMode != "off" && requestMode != "new") Request("off")
        return inSetup
    }
    if (!personalityLoaded) LoadPersonality(host)
    if (requestMode == "test" && now >= testUntil) Request("off")
    if (requestMode == "new")
    {
        if (newSince < 0) newSince = now
        else if (now - newSince > 5) requestMode = "off"     // no companion answer: live stays off
    }
    requestSeq++
    StringToFile("empathy_host_request.txt", requestId + " " + requestSeq + " " + requestMode + " " + personalities[selected])
    local raw = FileToString("empathy_host_reply.txt")
    if (raw != null && raw != lastReply)
    {
        lastReply = raw
        local f = split(strip(raw), " ")
        if (f.len() == 7 && f[0] == requestId.tostring())
        {
            replyTime = now
            companionSeen = true
            camState = f[3]
            micState = f[4]
            micLevel = f[5].tointeger()
            if (["baseline", "pressure", "extreme_pressure", "relief", "taunt"].find(f[2]) != null) liveAction = f[2]
            if (requestMode == "new")
            {
                if (f[6] == "1")
                {
                    Request("live")
                    ClientPrint(host, 3, "EMPATHY live Director resumed (" + titles[personalities[selected]] +
                        "). Hold Crouch and tap Reload to stop it.")
                }
                else requestMode = "off"
            }
        }
    }
    local owns = inSetup || (requestMode != "off" && requestMode != "new")
    if (owns) SetAction(requestMode == "live" && now - replyTime <= 4 ? liveAction : "baseline")
    // Report the panel's effect, including the restore after Stop; replay reports its own status.
    local status = "menu-" + requestId + " " + currentAction + " " + CapStatus()
    if ((owns || menuUsed) && status != lastStatus)      // write only on change: fewer disk writes
    {
        StringToFile("empathy_director_status.txt", status)
        lastStatus = status
    }
    UpdateHud()
    if (menuOpen && now - lastDraw >= 1)
    {
        lastDraw = now
        local rows = Rows()
        ClientPrint(host, 4, "EMPATHY host panel   Reload: next   Use: select" + (inSetup ? "" : "   Crouch+Reload: close") +
            "\n> " + rows[menuRow] + "\nDirector: " + titles[personalities[selected]] +
            "   Live: " + (requestMode == "live" ? "ON" : "off") + "\n" + DeviceLines())
    }
    return owns
}

// A short shared status line for every player (no sensor details).
EmpathyHud <- null
function UpdateHud()
{
    try
    {
        if (EmpathyHud == null)
        {
            EmpathyHud = { Fields = { director = { slot = HUD_RIGHT_TOP, dataval = "", name = "empathy",
                                                   flags = HUD_FLAG_NOBG | HUD_FLAG_ALIGN_RIGHT } } }
            HUDSetLayout(EmpathyHud)
            HUDPlace(HUD_RIGHT_TOP, 0.55, 0.01, 0.44, 0.045)
        }
        EmpathyHud.Fields.director.dataval = "EMPATHY Director: " + titles[personalities[selected]] +
            (inSetup ? " (setup room)" : requestMode == "live" ? " - live" : requestMode == "new" ? "" : " - live off")
    }
    catch (e) {}
}
