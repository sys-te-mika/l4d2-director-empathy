// Only loaded in the empathy_director co-op mutation.
MutationOptions <- {}
lastPoll <- -1.0
lastPacket <- null
lastSeen <- -10.0
currentAction <- "baseline"
hadCap <- false
originalCap <- null
writtenCap <- null

function RestoreCap()
{
    if (writtenCap != null && ("CommonLimit" in SessionOptions) && SessionOptions.CommonLimit == writtenCap)
    {
        if (hadCap) SessionOptions.CommonLimit = originalCap
        else delete SessionOptions.CommonLimit
    }
    writtenCap = null
}

function SetAction(action)
{
    if (action == currentAction) return
    RestoreCap()
    if (action == "relief" || action == "pressure" || action == "extreme_pressure")
    {
        hadCap = "CommonLimit" in SessionOptions
        originalCap = hadCap ? SessionOptions.CommonLimit : Convars.GetFloat("z_common_limit")
        if (originalCap != null && originalCap > 0)
        {
            local step = originalCap.tointeger() / 5
            if (step > 6) step = 6
            if (action == "extreme_pressure") { step = originalCap.tointeger() / 2; if (step > 15) step = 15 }
            local cap = originalCap.tointeger() + (action == "relief" ? -step : step)
            SessionOptions.CommonLimit <- cap
            writtenCap = cap
        }
    }
    if (action == "taunt") Taunt(("selected" in this) ? personalities[selected] : "sadistic")
    if (action == "pressure" || action == "extreme_pressure")
        try { PressurePulse() } catch (e) { printl("[EMPATHY] pressure pulse: " + e) }
    currentAction = action
    printl("[EMPATHY] " + action)
}

function CapStatus()
{
    if ("CommonLimit" in SessionOptions) return SessionOptions.CommonLimit.tostring()
    return "inherited:" + Convars.GetFloat("z_common_limit").tointeger()
}

function OnActivate()
{
    printl("[EMPATHY] mutation activated")
    local timer = SpawnEntityFromTable("info_target", {targetname="empathy_director_timer"})
    timer.ValidateScriptScope()
    // Think every tick: input is sampled each time, file polling stays at 0.25 s.
    timer.GetScriptScope().Tick <- function() { g_ModeScript.InputTick(Time()); g_ModeScript.PollDirector(); return 0.01 }
    AddThinkToEnt(timer, "Tick")
}

function PollDirector()
{
    local now = Time()
    if (now - lastPoll < 0.25) return
    lastPoll = now
    try { HarshTick(now) } catch (e) { printl("[EMPATHY] pressure: " + e) }
    if (MenuTick(now)) return
    local raw = FileToString("empathy_director_command.txt")
    local packet = raw == null ? "" : strip(raw)
    // On map load ignore anything left over from an old host.
    if (lastPacket == null)
    {
        lastPacket = packet
        StringToFile("empathy_director_status.txt", "ready baseline " + CapStatus())
        return
    }
    if (packet != lastPacket)
    {
        lastPacket = packet
        local fields = split(packet, " ")
        local valid = fields.len() == 2 && ["baseline","relief","pressure","extreme_pressure","taunt"].find(fields[1]) != null
        if (valid)
        {
            lastSeen = now
            SetAction(fields[1])
            StringToFile("empathy_director_status.txt", fields[0] + " " + currentAction + " " + CapStatus())
        }
        else SetAction("baseline")
    }
    if (now - lastSeen >= 4.0 && currentAction != "baseline")
    {
        SetAction("baseline")
        StringToFile("empathy_director_status.txt", "expired baseline " + CapStatus())
    }
}

// The engine calls the mode's Update even before a survivor leaves the start area.
function Update() { PollDirector() }

IncludeScript("empathy_taunts", this)
IncludeScript("empathy_pressure", this)
IncludeScript("empathy_menu", this)
