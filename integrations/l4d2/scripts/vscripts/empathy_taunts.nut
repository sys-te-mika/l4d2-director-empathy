// Director taunts for Sadistic and Extreme Sadistic.
//  * The live policy asks for a taunt when the host looks frustrated; the line is picked from what
//    is happening in the match right now (Taunt).
//  * Game events taunt on their own (TauntAbout): a special infected catching a survivor, an empty
//    supply spot or health cabinet, the Director's grudging gift, a forced horde.
// Each pool is shuffled and played through before a line repeats. "%s" is a survivor's name.
tauntLines <- {
    sadistic = {
        down    = ["%s is on the floor. Take your time.", "Someone help %s up. Or don't.",
                   "%s found the ground. Again.", "Down goes %s. I barely tried."],
        ledge   = ["%s is hanging around.", "Hold on, %s. Or let go. Your call.",
                   "Fingers getting tired, %s?"],
        dead    = ["One fewer, %s. I'll send flowers.", "%s won't be needing that medkit.",
                   "Was %s important?"],
        hurt    = ["%s is limping. I noticed.", "That health bar looks nervous, %s.",
                   "%s, you might want to look at that wound."],
        tank    = ["Do you like my big friend?", "He's been waiting all level for you.",
                   "Run. It's funnier when you run."],
        general = ["The horde likes a rematch.", "Breathe. I'll wait.", "This is the easy part.",
                   "You looked tense. I'll help.", "I can do this all day.",
                   "Something to take your mind off things."]
    },
    extreme = {
        down    = ["%s is down. Everyone stop and look.", "Stay down, %s. It's easier.",
                   "%s, the floor suits you.", "Leave %s. Save yourselves. Oh wait."],
        ledge   = ["%s is about to learn about gravity.", "Let go, %s. I'll catch you. Not really.",
                   "Nobody's coming for you, %s."],
        dead    = ["%s is done. Who's next?", "%s didn't make it. Shocking.",
                   "Pour one out for %s. Then run."],
        hurt    = ["%s is bleeding everywhere. They can smell it.", "%s is one scratch from the floor.",
                   "Count your pills, %s. I am."],
        tank    = ["I brought the big one. For you.", "Tank's here. Try not to cry.",
                   "Tank, meet dinner."],
        general = ["You're frustrated. Good.", "More? More.", "I can hear you getting angry.",
                   "This is what calm looks like to me.", "I'm only getting started.",
                   "Every one of you is going to hate this next part."]
    },
    // Event lines, shared by both personalities.
    common = {
        smoker  = ["%s, you look tied up.", "Hang in there, %s. Literally.",
                   "Reel 'em in. %s first.", "%s is going for a little walk."],
        hunter  = ["%s, you've got a new friend.", "Pounced. Nice reflexes, %s.",
                   "%s forgot to look up.", "Somebody get this off %s. Eventually."],
        jockey  = ["Giddy up, %s.", "%s is taking the scenic route.",
                   "Enjoy the ride, %s.", "%s has a passenger."],
        charger = ["%s just got rearranged.", "Express delivery for %s.",
                   "%s is leaving. Against their will.", "Hope you're insured, %s."],
        boomer  = ["%s smells wonderful.", "Everybody wave at %s. The horde already is.",
                   "Dinner bell's ringing, %s.", "Fresh coat for %s."],
        empty   = ["Looking for something, %s?", "Nothing there, %s. I checked first.",
                   "I took it, %s. Sorry. Not sorry.", "Empty. Like your chances, %s.",
                   "Supplies? In this economy, %s?"],
        cabinet = ["Empty, %s. Imagine that.", "%s opened it. Nothing. Shocking.",
                   "Did you think I'd leave that stocked, %s?", "Nice cabinet, %s. Shame about the contents."],
        gift    = ["Fine, %s. One. Don't get used to it.", "Here, %s. You're no fun dead.",
                   "Charity for %s. Just this once.", "Take it, %s, before I change my mind."],
        horde   = ["Here they come.", "I made some calls.", "Company's here.", "You looked lonely."]
    }
}
tauntBags <- {}
tauntLast <- -100.0                     // no two taunts closer than this many seconds
const EMP_TAUNT_GAP = 6

function TauntPick(personality, situation)
{
    local pool = (personality in tauntLines && situation in tauntLines[personality])
        ? tauntLines[personality][situation] : tauntLines.common[situation]
    local key = personality + ":" + situation
    if (!(key in tauntBags) || tauntBags[key].len() == 0)
    {
        local bag = clone pool
        for (local i = bag.len() - 1; i > 0; i--)
        {
            local j = RandomInt(0, i)
            local t = bag[i]; bag[i] = bag[j]; bag[j] = t
        }
        tauntBags[key] <- bag
    }
    return tauntBags[key].pop()
}

// The most taunt-worthy thing happening now, as [situation, survivor name or null].
function TauntSituation()
{
    local down = null, ledge = null, dead = null, hurt = null, lowest = 1000
    local p = null
    while ((p = Entities.FindByClassname(p, "player")) != null)
    {
        if (!p.IsSurvivor()) continue
        local name = p.GetPlayerName()
        if (p.IsDead() || p.IsDying()) { if (dead == null) dead = name; continue }
        if (p.IsHangingFromLedge()) { if (ledge == null) ledge = name; continue }
        if (p.IsIncapacitated()) { if (down == null) down = name; continue }
        local health = p.GetHealth() + p.GetHealthBuffer()
        if (health < 40 && health < lowest) { lowest = health; hurt = name }
    }
    if (ledge != null) return ["ledge", ledge]
    if (down != null) return ["down", down]
    if (Director.IsTankInPlay()) return ["tank", null]
    if (dead != null) return ["dead", dead]
    if (hurt != null) return ["hurt", hurt]
    return ["general", null]
}

function TauntSay(personality, situation, name)
{
    local line = TauntPick(personality, situation)
    local at = line.find("%s")
    if (at != null) line = line.slice(0, at) + (name == null ? "you" : name) + line.slice(at + 2)
    tauntLast = Time()
    // \x04 orange "Director:", \x01 default text.
    ClientPrint(null, 3, "\x04Director: \x01" + line)
}

// Asked for by the live policy (sustained frustration).
function Taunt(personality)
{
    if (!(personality in tauntLines)) personality = "sadistic"
    try
    {
        local found = TauntSituation()
        TauntSay(personality, found[0], found[1])
    }
    catch (e)
    {
        printl("[EMPATHY] taunt fallback: " + e)
        ClientPrint(null, 3, "\x04Director: \x01The horde likes a rematch.")
    }
}

// Event taunts. Returns true if a line was shown (false while the chat gap is still running).
function TauntAbout(personality, situation, name)
{
    if (Time() - tauntLast < EMP_TAUNT_GAP) return false
    try { TauntSay(personality, situation, name); return true }
    catch (e) { printl("[EMPATHY] event taunt failed: " + e) }
    return false
}
