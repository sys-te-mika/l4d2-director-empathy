// Sadistic and Extreme Sadistic play a starved, busier game. Neutral, Merciful and the setup room
// are untouched.
//  * Scarcity: when the chapter starts, every healing item, throwable and upgrade pack spawn is
//    removed and health cabinets are emptied. The only supplies are the Director's grudging gifts:
//    one medkit (black and white or 10 health or less) or pain pills (20 health or less) dropped
//    at a survivor who carries nothing to heal with. Never more than one gift waiting at a time,
//    and each survivor waits two minutes between gifts. Guns and ammo are left alone.
//  * Pacing: the Director's own timers bring hordes and special infected more often, and a live
//    pressure pulse can bring a horde forward (at most every 90 s).
//  * Taunts: special infected grabs, empty supply spots, empty health cabinets, gifts, hordes.
// Valve's patterns: item spawns are removed by classname as in mutation14, spawned like
// combiner.nut, and the spawn options are the stock DirectorOptions names.

harshPacing <- {
    sadistic = { MobSpawnMinTime = 60, MobSpawnMaxTime = 120, SpecialRespawnInterval = 30 },
    extreme  = { MobSpawnMinTime = 45, MobSpawnMaxTime = 90,  SpecialRespawnInterval = 20, MaxSpecials = 5 }
}
supplySpawns <- ["weapon_first_aid_kit_spawn", "weapon_pain_pills_spawn", "weapon_adrenaline_spawn",
                 "weapon_defibrillator_spawn", "weapon_molotov_spawn", "weapon_pipe_bomb_spawn",
                 "weapon_vomitjar_spawn", "weapon_upgradepack_incendiary_spawn",
                 "weapon_upgradepack_explosive_spawn", "weapon_item_spawn"]
looseSupplies <- ["weapon_first_aid_kit", "weapon_pain_pills", "weapon_adrenaline", "weapon_defibrillator",
                  "weapon_molotov", "weapon_pipe_bomb", "weapon_vomitjar", "weapon_upgradepack_incendiary",
                  "weapon_upgradepack_explosive"]
healingItems <- ["weapon_first_aid_kit", "weapon_pain_pills", "weapon_adrenaline"]

const EMP_GIFT = "empathy_gift"
const EMP_SPOT_RADIUS = 90          // how close a survivor gets to a removed item before the taunt
const EMP_SPOT_CLUSTER = 300        // one taunt per table or shelf of removed items
const EMP_EMPTY_GAP = 30
const EMP_CAUGHT_GAP = 12

harshApplied <- null                // personality whose pacing is in SessionOptions
harshSwept <- false
harshNextTick <- 0.0
harshNextSweep <- 0.0
emptySpots <- []                    // [origin, taunted]
cabinets <- []                      // tables: ent, seq, opened, opener, cleanUntil
gift <- null                        // table: ent, who, time
giftReady <- {}                     // survivor entity index -> earliest next gift
lastEmpty <- -100.0
lastCaught <- -100.0
lastForcedHorde <- -1000.0
lastForcedSpecial <- -1000.0

function HarshPersonality()
{
    if (inSetup || !personalityLoaded) return null
    local p = personalities[selected]
    return (p == "sadistic" || p == "extreme") ? p : null
}

function Unowned(item)
{
    if (item.GetMoveParent() != null) return false
    try { if (NetProps.GetPropEntity(item, "m_hOwner") != null) return false } catch (e) {}
    return true
}

function CarriesHealing(s)
{
    local inv = {}
    GetInvTable(s, inv)
    if ("slot4" in inv) return true          // pain pills or adrenaline
    return ("slot3" in inv) && inv.slot3.GetClassname() == "weapon_first_aid_kit"
}

function ApplyPacing(p)
{
    if (p == harshApplied) return
    if (harshApplied != null)
        foreach (key, value in harshPacing[harshApplied])
            if (key in SessionOptions) delete SessionOptions[key]
    harshApplied = p
    if (p != null)
        foreach (key, value in harshPacing[p]) SessionOptions[key] <- value
    printl("[EMPATHY] pacing " + (p == null ? "stock" : p))
}

// Removes supply spawns. The first sweep of a chapter also removes loose supplies lying around
// and empties health cabinets; later sweeps only catch spawns created by map events, so an item
// a survivor drops for a teammate is never taken.
function SweepSupplies(first)
{
    local removed = 0
    foreach (cls in supplySpawns)
    {
        local e = null
        while ((e = Entities.FindByClassname(e, cls)) != null)
        {
            if (e.GetName() == EMP_GIFT) continue
            emptySpots.append([e.GetOrigin(), false])
            e.Kill()
            removed++
        }
    }
    if (!first) return removed
    foreach (cls in looseSupplies)
    {
        local e = null
        while ((e = Entities.FindByClassname(e, cls)) != null)
        {
            if (!Unowned(e)) continue
            emptySpots.append([e.GetOrigin(), false])
            e.Kill()
            removed++
        }
    }
    local c = null
    while ((c = Entities.FindByClassname(c, "prop_health_cabinet")) != null)
    {
        c.__KeyValueFromInt("HealthCount", 0)
        local seq = -1
        try { seq = NetProps.GetPropInt(c, "m_nSequence") } catch (e) {}
        cabinets.append({ ent = c, seq = seq, opened = false,
                          opener = null, cleanUntil = 0.0 })
    }
    printl("[EMPATHY] supplies removed: " + removed + ", cabinets emptied: " + cabinets.len())
    return removed
}

function HumanSurvivors()
{
    local list = [], s = null
    while ((s = Entities.FindByClassname(s, "player")) != null)
        if (s.IsSurvivor() && !IsPlayerABot(s) && !s.IsDead()) list.append(s)
    return list
}

function EmptySpotTick(p, now)
{
    foreach (s in HumanSurvivors())
    {
        local origin = s.GetOrigin()
        foreach (spot in emptySpots)
        {
            if (spot[1] || (spot[0] - origin).Length() > EMP_SPOT_RADIUS) continue
            foreach (other in emptySpots)              // the whole table counts as one find
                if ((other[0] - spot[0]).Length() <= EMP_SPOT_CLUSTER) other[1] = true
            if (now - lastEmpty >= EMP_EMPTY_GAP && TauntAbout(p, "empty", s.GetPlayerName())) lastEmpty = now
            return
        }
    }
}

function CabinetTick(p, now)
{
    foreach (cab in cabinets)
    {
        if (!cab.ent.IsValid()) continue
        if (!cab.opened && cab.seq >= 0 && NetProps.GetPropInt(cab.ent, "m_nSequence") != cab.seq)
            OpenedCabinet(cab, null)
        if (now < cab.cleanUntil)                      // in case the cabinet still hands something out
            foreach (cls in healingItems)
            {
                local e = null
                while ((e = Entities.FindByClassnameWithin(e, cls, cab.ent.GetOrigin(), 100)) != null)
                    if (Unowned(e) && e.GetName() != EMP_GIFT) e.Kill()
            }
    }
}

function OpenedCabinet(cab, opener)
{
    if (cab.opened) return
    cab.opened = true
    cab.cleanUntil = Time() + 3
    if (opener == null)
    {
        local best = 200.0
        foreach (s in HumanSurvivors())
        {
            local d = (s.GetOrigin() - cab.ent.GetOrigin()).Length()
            if (d < best) { best = d; opener = s }
        }
    }
    local p = HarshPersonality()
    if (p != null) TauntAbout(p, "cabinet", opener == null ? null : opener.GetPlayerName())
}

// Called by the player_use event.
function Used(userid, entindex)
{
    if (HarshPersonality() == null) return
    local target = EntIndexToHScript(entindex)
    if (target == null || target.GetClassname() != "prop_health_cabinet") return
    foreach (cab in cabinets)
        if (cab.ent == target) OpenedCabinet(cab, GetPlayerFromUserID(userid))
}

function GiftTick(p, now)
{
    if (gift != null)
    {
        local claimed = !gift.ent.IsValid() || (gift.who.IsValid() && CarriesHealing(gift.who))
        if (!claimed && now - gift.time < 60) return       // one gift waiting at a time
        if (!claimed && gift.ent.IsValid()) gift.ent.Kill()
        gift = null
    }
    local s = null
    while ((s = Entities.FindByClassname(s, "player")) != null)
    {
        if (!s.IsSurvivor() || s.IsDead() || s.IsDying() || s.IsIncapacitated() || s.IsHangingFromLedge()) continue
        local strike = NetProps.GetPropInt(s, "m_bIsOnThirdStrike") == 1
        local health = s.GetHealth() + s.GetHealthBuffer()
        if (health > 20 && !strike) continue
        local id = s.GetEntityIndex()
        if ((id in giftReady && now < giftReady[id]) || CarriesHealing(s)) continue
        local kind = (strike || health <= 10) ? "weapon_first_aid_kit_spawn" : "weapon_pain_pills_spawn"
        local item = SpawnEntityFromTable(kind, { targetname = EMP_GIFT, origin = s.GetOrigin() + Vector(0, 0, 16),
                                                  angles = Vector(0, RandomInt(0, 359), 90), solid = "6",
                                                  spawnflags = "3", count = 1, spawn_without_director = 1 })
        if (item == null) return
        gift = { ent = item, who = s, time = now }
        giftReady[id] <- now + 120
        printl("[EMPATHY] gift " + kind + " for " + s.GetPlayerName())
        TauntAbout(p, "gift", s.GetPlayerName())
        return
    }
}

// Called from PollDirector (every 0.25 s); the work runs once a second.
function HarshTick(now)
{
    local p = HarshPersonality()
    ApplyPacing(p)
    if (p == null || now < harshNextTick) return
    harshNextTick = now + 1
    try
    {
        if (!harshSwept) { harshSwept = true; harshNextSweep = now + 10; SweepSupplies(true) }   // once only
        else if (now >= harshNextSweep) { SweepSupplies(false); harshNextSweep = now + 10 }
        CabinetTick(p, now)
        EmptySpotTick(p, now)
        if (Director.HasAnySurvivorLeftSafeArea()) GiftTick(p, now)
    }
    catch (e) { printl("[EMPATHY] pressure tick: " + e) }
}

// A live pressure pulse just started: bring the next horde forward, or on Extreme a special.
function PressurePulse()
{
    local p = HarshPersonality()
    if (p == null || !Director.HasAnySurvivorLeftSafeArea() || Director.IsTankInPlay()) return
    local now = Time()
    if (now - lastForcedHorde >= 90)
    {
        lastForcedHorde = now
        Director.ResetMobTimer()
        TauntAbout(p, "horde", null)
    }
    else if (p == "extreme" && now - lastForcedSpecial >= 60)
    {
        lastForcedSpecial = now
        ZSpawn({ type = RandomInt(1, 6) })      // smoker, boomer, hunter, spitter, jockey, charger
    }
}

function Caught(kind, userid)
{
    local p = HarshPersonality()
    if (p == null || Time() - lastCaught < EMP_CAUGHT_GAP) return
    local who = GetPlayerFromUserID(userid)
    if (who == null || !who.IsSurvivor()) return
    if (TauntAbout(p, kind, who.GetPlayerName())) lastCaught = Time()
}

// Registered on our own table so the handlers run once even if the engine also collects the
// mode script's OnGameEvent_ functions.
EmpathyEvents <- {
    function OnGameEvent_tongue_grab(params)          { ::g_ModeScript.Caught("smoker", params.victim) }
    function OnGameEvent_lunge_pounce(params)         { ::g_ModeScript.Caught("hunter", params.victim) }
    function OnGameEvent_jockey_ride(params)          { ::g_ModeScript.Caught("jockey", params.victim) }
    function OnGameEvent_charger_carry_start(params)  { ::g_ModeScript.Caught("charger", params.victim) }
    function OnGameEvent_charger_pummel_start(params) { ::g_ModeScript.Caught("charger", params.victim) }
    function OnGameEvent_player_now_it(params)
    {
        if (("by_boomer" in params) && params.by_boomer) ::g_ModeScript.Caught("boomer", params.userid)
    }
    function OnGameEvent_player_use(params)           { ::g_ModeScript.Used(params.userid, params.targetid) }
}
__CollectEventCallbacks(EmpathyEvents, "OnGameEvent_", "GameEventCallbacks", RegisterScriptGameEventListener)
