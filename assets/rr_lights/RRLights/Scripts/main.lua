-- rrlights: live light controller for retro rewind (rr_edit0r)

local VERSION = "13"
local DIR = debug.getinfo(1, "S").source:match("^@?(.*[\\/])") .. "..\\"
local CONTROL = DIR .. "control.txt"
local STATUS = DIR .. "status.txt"
local INVENTORY = DIR .. "inventory.txt"
local SURVEY = DIR .. "survey.txt"
local TICK_MS = 33
local INSIDE_PAD = 150       -- store-sublevel lights this close to the fixtures count as inside (uu = cm)
local OUTSIDE_PAD = 360      -- outdoor lights this close to the store are the store's own exterior
local ENV_GROUPS = { DirectionalLight = true, ["Fake-Skylight_C"] = true, DirectionalFill_C = true,
                     SkyLight = true, SkyAtmosphere = true }
local NEVER = { BP_Television_BASE_C = true }   -- the TVs set these every frame from the video

local AREA_IDS = { "main", "counter", "a", "b", "c", "d", "e", "f", "g", "xs", "back", "out", "street", "sky" }
-- the checkout + the staff side behind it, below the ceiling
local COUNTER = { 1600, -1630, 2000, -1190 }
local ROOM_PAD = 250         -- a store fixture this close to a room (stuck in its wall) belongs to it
local WALL_PAD = 30          -- any light this close (below the roof) is mounted on that room's wall
local OUT_PAD = 340         -- a loose light this close to the rooms lights this building's exterior
-- inside the outer walls: a light here lights a room, even between room outlines
local FOOTPRINT = { -180, -3060, 2490, -1100 }
-- the electronics store next door + the boarded-up shop front: never this building
local NEIGHBORS = { { -1200, -2100, -180, -900 }, { -180, -1100, 660, -700 } }

-- store rooms {x0, y0, x1, y1} in uu, from a save with nothing unlocked
local ROOMS = {
    { id = "main", rects = { {1211,-1894,1259,-1134}, {1707,-1894,1931,-1534}, {1203,-1886,1211,-1134}, {1259,-1830,1707,-1134}, {1195,-1822,1203,-1142}, {1931,-1614,1947,-1534}, {1707,-1534,1867,-1118}, {1867,-1446,1963,-1430}, {1867,-1430,1947,-1118}, {1371,-1134,1707,-1118}, {1371,-1118,1563,-1102} } },
    { id = "a", rects = { {1507,-2414,1651,-1966}, {1203,-2406,1371,-1966}, {1427,-2406,1507,-1966}, {1651,-2406,1739,-1966}, {1787,-2406,1955,-2070}, {1371,-2390,1427,-1966}, {1739,-2390,1787,-1950}, {1787,-2070,1947,-1950}, {1707,-1966,1739,-1950} } },
    { id = "b", rects = { {795,-1894,1035,-1838}, {1099,-1894,1139,-1134}, {1091,-1886,1099,-1134}, {843,-1838,1035,-1726}, {1035,-1822,1091,-1134}, {891,-1726,1035,-1134}, {843,-1662,891,-1134}, {795,-1382,843,-1134} } },
    { id = "c", rects = { {1115,-3054,1371,-2870}, {1435,-3054,1731,-2582}, {1795,-3054,1851,-2894}, {1371,-3046,1435,-2606}, {1731,-3046,1795,-2606}, {1851,-3046,1859,-2894}, {1795,-2894,1827,-2582}, {1131,-2870,1371,-2582}, {1827,-2838,1859,-2590}, {1499,-2582,1715,-2470}, {1115,-2534,1371,-2486}, {1435,-2534,1499,-2470}, {1715,-2534,1731,-2470}, {1107,-2526,1115,-2470}, {1427,-2526,1435,-2470}, {1731,-2526,1739,-2470}, {1115,-2486,1155,-2470}, {1203,-2486,1371,-2470} } },
    { id = "d", rects = { {387,-2438,915,-2366}, {915,-2430,923,-2374}, {1091,-2406,1155,-2366}, {387,-2366,899,-2054}, {1115,-2366,1155,-2022}, {899,-2318,915,-1966}, {979,-2318,1027,-1966}, {1091,-2318,1115,-1966}, {915,-2310,923,-1966}, {1027,-2302,1035,-1966}, {923,-2294,979,-1966}, {371,-2150,387,-1966}, {387,-2054,731,-1966}, {795,-2054,899,-1966}, {1115,-2022,1139,-1966} } },
    { id = "e", rects = { {371,-2958,915,-2870}, {363,-2950,371,-2606}, {915,-2950,923,-2870}, {371,-2870,899,-2486}, {899,-2574,923,-2494}, {923,-2958,1100,-2486} } },   -- last one: E's east ceiling spots, in the gap before C
    { id = "f", rects = { {-165,-2534,-109,-2070}, {-173,-2526,-165,-2070}, {-109,-2526,195,-2446}, {-109,-2446,171,-2406}, {-109,-2406,123,-2070}, {123,-2190,171,-2070}, {171,-2150,195,-2070}, {131,-2070,187,-2062} } },
    { id = "g", rects = { {499,-1894,731,-1838}, {571,-1838,715,-1830}, {579,-1830,715,-1726}, {3,-1782,435,-1262}, {571,-1782,579,-1726}, {-5,-1774,3,-1270}, {435,-1774,443,-1726}, {435,-1662,443,-1414}, {571,-1662,715,-1614}, {571,-1614,667,-1550}, {571,-1550,659,-1262}, {659,-1486,667,-1278}, {499,-1358,507,-1262}, {435,-1350,443,-1262}, {507,-1350,515,-1262}, {563,-1350,571,-1262}, {515,-1334,563,-1262}, {443,-1286,499,-1262} } },
    { id = "xs", rects = { {1907,-2838,2051,-2646}, {2051,-2798,2075,-2646}, {1907,-2646,1995,-2590}, {1915,-2590,1995,-2582}, {1931,-2582,1995,-2486}, {1795,-2534,1851,-2470}, {1915,-2534,1931,-2470}, {1787,-2526,1795,-2470}, {1851,-2526,1859,-2470}, {1907,-2526,1915,-2470}, {1859,-2510,1907,-2470}, {1931,-2486,1955,-2470} } },
    -- back rooms + the staff corridor (not sealed by walls in the survey)
    { id = "back", rects = { {2123,-1990,2483,-1950}, {2403,-1950,2483,-1646}, {2147,-1910,2403,-1534}, {2403,-1646,2467,-1534}, {2123,-1614,2147,-1534}, {2000,-3050,2950,-1900} } },
}

-- light types the editor can switch per area
local function category(group)
    if group == "Player_Character_C" then return "player" end
    if group:find("^LightFixature") or group:find("Ceilling%-Light") or group:find("Ceiling") then return "ceiling" end
    if group:find("Sign") or group:find("Neon") or group:find("StoreName") or group:find("AdPanel") then return "signs" end
    if group:find("^Shelf") then return "shelves" end
    if group:find("Machine") or group:find("Arcade") or group:find("Fridge") or group:find("DrinkBox")
            or group:find("SnackBox") or group:find("ToysBox") or group:find("Scanner") or group:find("ConsoleRental") then
        return "machines"
    end
    if group:find("^Deco") then return "deco" end
    if group == "SpotLight" or group == "PointLight" or group == "RectLight" then return "lamps" end
    return "other"
end

local lights = {}        -- { c, key, group, sub, idx, x, y, z, area }
local by_addr = {}       -- component address -> light (for the setter hooks)
local base = {}          -- key -> the game's own values { r, g, b (0..1 sRGB), i }
local wrote = {}         -- key -> what we last set { r, g, b, i }  (nil = untouched)
local state = nil
local last_text = nil
local dirty = true
local level = "?"
local groups_line, areas_line = "", ""
local box = nil          -- interior bounds { x0, y0, x1, y1 }
local t = 0.0
local music = 0.0
local errors, last_error = 0, ""
local applied = 0
local game_writes, game_writes_shown = 0, 0
local changed_by = {}    -- "area/group" -> game changes since the last status (diagnostics)
local scans = 0
local hooks_ok = 0

local function safe(fn, default)
    local ok, v = pcall(fn)
    if ok and v ~= nil then return v end
    return default
end

local function note(err)
    errors = errors + 1
    last_error = tostring(err):gsub("[\r\n]", " ")
end

-- ----- color helpers -----

local function rgb2hsv(r, g, b)
    local mx, mn = math.max(r, g, b), math.min(r, g, b)
    local d = mx - mn
    local h = 0
    if d > 0 then
        if mx == r then h = ((g - b) / d) % 6
        elseif mx == g then h = (b - r) / d + 2
        else h = (r - g) / d + 4 end
        h = h / 6
    end
    return h, (mx > 0) and d / mx or 0, mx
end

local function hsv2rgb(h, s, v)
    h = (h % 1.0) * 6
    local c = v * s
    local x = c * (1 - math.abs(h % 2 - 1))
    local m = v - c
    local r, g, b
    if h < 1 then r, g, b = c, x, 0
    elseif h < 2 then r, g, b = x, c, 0
    elseif h < 3 then r, g, b = 0, c, x
    elseif h < 4 then r, g, b = 0, x, c
    elseif h < 5 then r, g, b = x, 0, c
    else r, g, b = c, 0, x end
    return r + m, g + m, b + m
end

-- LightColor = srgb bytes: pass srgb floats with bSRGB=false (true encodes them twice)
local function srgb_encode(x)
    if x <= 0.0031308 then return 12.92 * x end
    return 1.055 * x ^ (1 / 2.4) - 0.055
end

local function set_color(c, r, g, b)
    c:SetLightColor({ R = r, G = g, B = b, A = 1.0 }, false)
end

local function read_color(c)
    local col = safe(function() return c.LightColor end)
    if not col then return nil end
    return safe(function() return col.R end, 255) / 255, safe(function() return col.G end, 255) / 255,
           safe(function() return col.B end, 255) / 255
end

-- ----- control file -----

-- one area's look: get(key) reads that area's value
local function read_look(get)
    local look = { on = get("on") == "1", mode = get("mode") or "static", beat = get("beat") or "fixed",
                   skip = {}, skipg = {} }
    for _, k in ipairs({ "r", "g", "b", "mix", "bright", "speed", "spread" }) do
        look[k] = tonumber(get(k) or "") or ({ r = 1, g = 1, b = 1, mix = 1, bright = 1, speed = 0.3, spread = 0 })[k]
    end
    for c in (get("types_off") or ""):gmatch("[^,]+") do look.skip[c] = true end
    look.mix = math.max(0, math.min(1, look.mix))
    look.bright = math.max(0, math.min(20, look.bright))
    return look
end

local function parse(text)
    local flat = {}
    for k, v in text:gmatch("([%w_]+)=([^\r\n]*)") do flat[k] = v end
    local s = { on = flat.on == "1", lvl = tonumber(flat.lvl or "") or 0, hue = tonumber(flat.hue or "") or 0,
                survey = flat.survey == "1", looks = {} }
    if flat.a_main_on then                                      -- v9 editor: a look per area
        for _, id in ipairs(AREA_IDS) do
            s.looks[id] = read_look(function(k) return flat["a_" .. id .. "_" .. k] end)
        end
    else                                                        -- older editor: one look, area switches
        local look = read_look(function(k) return flat[k] end)
        for g in (flat.skip or ""):gmatch("[^,]+") do look.skipg[g] = true end
        for _, id in ipairs(AREA_IDS) do
            local key = (id == "out" or id == "street" or id == "sky") and (id == "out" and "outside" or id) or "inside"
            local l2 = {}
            for k, v in pairs(look) do l2[k] = v end
            l2.on = (flat[key] or "0") == "1"
            s.looks[id] = l2
        end
    end
    return s
end

local function poll()
    local f = io.open(CONTROL, "r")
    if not f then return end
    local text = f:read("a")
    f:close()
    if text and text ~= "" and text ~= last_text then
        last_text = text
        state = parse(text)
        dirty = true
    end
end

-- ----- finding + sorting lights -----

local function rect_dist(x, y, r)
    local dx = math.max(0, r[1] - x, x - r[3])
    local dy = math.max(0, r[2] - y, y - r[4])
    return math.sqrt(dx * dx + dy * dy)
end

-- a light's area: its room, else the nearest room, else the exterior, else the street
local function classify(l)
    if ENV_GROUPS[l.group] or l.sub:find("Light_24H", 1, true) or l.sub:find("Sky", 1, true) then
        return "sky"
    end
    if not l.x or not l.sub:find("Store", 1, true) then return "other" end
    local k = COUNTER
    if l.x >= k[1] and l.x <= k[3] and l.y >= k[2] and l.y <= k[4] and (l.z or 0) < 350 then return "counter" end
    local best, best_d = nil, math.huge
    for _, room in ipairs(ROOMS) do
        for _, r in ipairs(room.rects) do
            local d = rect_dist(l.x, l.y, r)
            if d == 0 then return room.id end
            if d < best_d then best, best_d = room.id, d end
        end
    end
    for _, n in ipairs(NEIGHBORS) do
        if l.x >= n[1] and l.x <= n[3] and l.y >= n[2] and l.y <= n[4] then return "street" end
    end
    local fp = FOOTPRINT
    if l.x >= fp[1] and l.x <= fp[3] and l.y >= fp[2] and l.y <= fp[4] and (l.z or 0) < 1300 then return best end
    if best_d <= WALL_PAD and (l.z or 0) < 450 then return best end
    if best_d <= ROOM_PAD and l.group:find("_C$") and category(l.group) ~= "signs" then return best end
    if best_d <= OUT_PAD then return "out" end
    return "street"
end

-- live light objects by address, only touched in the same tick (gc runs between ticks)
local function live()
    local m = {}
    local all = FindAllOf("LightComponent")
    if all then
        for _, c in ipairs(all) do
            if safe(function() return c:IsValid() end, false) then
                local a = safe(function() return c:GetAddress() end)
                if a then m[a] = c end
            end
        end
    end
    return m
end

-- point remembered lights at this tick's objects (nil = gone)
local function refresh()
    local m = live()
    for _, l in ipairs(lights) do l.c = m[l.addr] end
end

local function valid(o)
    return o ~= nil and safe(function() return o:IsValid() end, false)
end

-- expansions this store bought, live: A:1,B:0,... (the game's labels)
local expansions_line = ""
local function scan_expansions()
    local seen = {}
    for _, cn in ipairs({ "StoreExpansion_C", "StoreExpansion_MagicScoop_C", "StoreExpansion_ExtraStorage_C" }) do
        for _, e in ipairs(FindAllOf(cn) or {}) do
            if valid(e) then
                local id = safe(function() return e.ID:ToString() end)
                local un = safe(function() return e.Unlocked end)
                if id and id ~= "" and un ~= nil then seen[id] = un and 1 or 0 end
            end
        end
    end
    local parts = {}
    for id, u in pairs(seen) do parts[#parts + 1] = id .. ":" .. u end
    table.sort(parts)
    expansions_line = table.concat(parts, ",")
end

local function rescan()
    local found, counts, inv = {}, {}, {}
    local all = FindAllOf("LightComponent")       -- includes spot / point / rect / directional
    if all then
        for _, c in ipairs(all) do
            if safe(function() return c:IsValid() end, false) then
                local key = safe(function() return c:GetFullName() end)
                if key and not key:find("Default__", 1, true) then
                    local r, g, b = read_color(c)
                    local i = safe(function() return c.Intensity end)
                    -- an empty owner isn't nil in lua, touching it crashes the game. empty objects can eat a dick
                    local owner = safe(function() return c:GetOwner() end)
                    local has_owner = owner ~= nil and safe(function() return owner:IsValid() end, false)
                    if r and i and has_owner then
                        if not wrote[key] then                           -- untouched: track the game's values
                            local ob = base[key]
                            local lw, lb = ob and ob.last_w, ob and ob.last_b
                            if lw and math.abs(i - lw) <= 0.01 * math.max(1, lw) then i = lb end   -- see adopt()
                            base[key] = { r = r, g = g, b = b, i = i, last_w = lw, last_b = lb }
                        end
                        local cls = safe(function() return owner:GetClass() end)
                        local group = (cls and safe(function() return cls:IsValid() end, false))
                            and safe(function() return cls:GetFName():ToString() end) or "?"
                        local loc = safe(function() return c:K2_GetComponentLocation() end)
                        local sub = key:match("/([%w_%-]+)%.[%w_%-]+:PersistentLevel") or "?"
                        found[#found + 1] = { c = c, addr = safe(function() return c:GetAddress() end), key = key,
                                              group = group, sub = sub, idx = #found, cur = i,
                                              vis = safe(function() return c:IsVisible() end),
                                              x = loc and safe(function() return loc.X end),
                                              y = loc and safe(function() return loc.Y end),
                                              z = loc and safe(function() return loc.Z end) }
                        counts[group] = (counts[group] or 0) + 1
                        if sub ~= "?" and sub ~= "L_Boot" then level = sub end
                    end
                end
            end
        end
    end
    scan_expansions()
    local areas = {}
    for _, l in ipairs(found) do
        l.area = classify(l)
        areas[l.area] = (areas[l.area] or 0) + 1
    end
    local changed = #found ~= #lights
    lights = found
    local addrs = {}
    for _, l in ipairs(found) do
        local a = safe(function() return l.c:GetAddress() end)
        if a then addrs[a] = l end
    end
    by_addr = addrs
    scans = scans + 1
    local parts = {}
    for g, n in pairs(counts) do parts[#parts + 1] = g .. ":" .. n end
    table.sort(parts)
    groups_line = table.concat(parts, ",")
    parts = {}
    for a, n in pairs(areas) do parts[#parts + 1] = a .. ":" .. n end
    table.sort(parts)
    areas_line = table.concat(parts, ",")
    if changed then dirty = true end
    if changed or scans % 10 == 0 then
        for _, l in ipairs(found) do
            local o = base[l.key]
            local w = wrote[l.key]
            inv[#inv + 1] = string.format("%s\t%s\t%s\t%.0f\t%.0f\t%.0f\t%.2f\t%s\t%.2f\t%.2f\t%s",
                l.area, l.group, l.sub, l.x or 0, l.y or 0, l.z or 0, o and o.i or -1, l.key,
                l.cur or -1, w and w.i or -1, tostring(l.vis))
        end
        local f = io.open(INVENTORY, "w")
        if f then
            f:write("level=", level, "\n# area\tgroup\tsublevel\tx\ty\tz\tintensity\tkey\tnow\twritten\tvisible\n")
            f:write(table.concat(inv, "\n"), "\n")
            f:close()
        end
    end
end

-- ----- applying -----

local in_apply = false   -- true while WE call the setters, so our own hooks ignore those calls
local cur_bright, cur_mix = 1.0, 1.0
local hooked = 0

-- ----- fixture glow: the lit disc / panel on ceiling fixtures -----
-- the game copies the glow material on BeginPlay + only switches it, we recolor that copy
local em_base, em_wrote = {}, {}   -- fixture -> game's value / what we set (base false = no glow param)
local EMIS = nil

local function emis_name()
    if EMIS == nil then EMIS = safe(function() return FName("Emissive Color") end, false) end
    return EMIS or nil
end

local function glow(l, target, m, bright, seen)
    if not l.group:find("^LightFixature") or not l.c then return end
    local nm = emis_name()
    if not nm then return end
    local o = safe(function() return l.c:GetOwner() end)
    if not valid(o) then return end
    local okey = safe(function() return o:GetFullName() end)
    if not okey or (seen and seen[okey]) then return end
    if seen then seen[okey] = true end
    local b = em_base[okey]
    if b == false then return end
    local mid = safe(function() return o["Material Instance"] end)
    if not valid(mid) then return end
    if b == nil then
        local c = safe(function() return mid:K2_GetVectorParameterValue(nm) end)
        if not c then return end
        b = { r = safe(function() return c.R end, 0), g = safe(function() return c.G end, 0),
              b = safe(function() return c.B end, 0), a = safe(function() return c.A end, 0) }
        if b.r + b.g + b.b <= 0 then em_base[okey] = false; return end
        em_base[okey] = b
    end
    local col
    if target then
        -- full color at ~40% of the stock strength, or the hdr glow blows out to white
        local k = math.max(b.r, b.g, b.b)
        col = { R = b.r * (1 - m) + target[1] * k * m, G = b.g * (1 - m) + target[2] * k * m,
                B = b.b * (1 - m) + target[3] * k * m, A = b.a * bright * (1 - 0.6 * m) }
    elseif em_wrote[okey] then
        col = { R = b.r, G = b.g, B = b.b, A = b.a }
    else
        return
    end
    local p = em_wrote[okey]
    if target and p and math.abs(p.R - col.R) + math.abs(p.G - col.G) + math.abs(p.B - col.B) < 0.004
            and math.abs(p.A - col.A) < 0.01 * math.max(1, col.A) then
        return
    end
    local ok, err = pcall(function() mid:SetVectorParameterValue(nm, col) end)
    if not ok then note("glow: " .. tostring(err)) end
    em_wrote[okey] = target and col or nil
end

local function restore(l)
    local o = base[l.key]
    if o and l.c then
        in_apply = true
        pcall(function() set_color(l.c, o.r, o.g, o.b) end)
        pcall(function() l.c:SetIntensity(o.i) end)
        in_apply = false
        glow(l, nil, 0, 1, nil)
    end
    wrote[l.key] = nil
end

local function wanted(l, s)
    local look = s.looks[l.area]
    return s.on and look ~= nil and look.on and not NEVER[l.group] and not look.skip[category(l.group)]
        and not look.skipg[l.group]
end

-- the game changed a light we color (day / night): that's the new baseline
local function adopt(l, check_color)
    local w = wrote[l.key]
    if not w or not l.c then return end
    local o = base[l.key]
    local i = safe(function() return l.c.Intensity end)
    local changed = false
    if i and math.abs(i - w.i) > 0.002 * math.max(1, math.abs(w.i)) then
        -- a switch puts back what it turned off: if that's our boost, boost from the game's value
        if o.last_w and math.abs(i - o.last_w) <= 0.01 * math.max(1, o.last_w) then
            o.i = o.last_b
        else
            o.i = i
        end
        changed = true
    end
    if check_color then
        local r, g, b = read_color(l.c)
        if r and (math.abs(r - w.r) > 0.02 or math.abs(g - w.g) > 0.02 or math.abs(b - w.b) > 0.02) then
            o.r, o.g, o.b = r, g, b
            changed = true
        end
    end
    if changed then
        game_writes = game_writes + 1
        local k = l.area .. "/" .. l.group
        changed_by[k] = (changed_by[k] or 0) + 1
    end
    return changed
end

local function frame_color(s, beat_hue)
    s.hue = beat_hue or 0
    local h, sat, v = rgb2hsv(s.r, s.g, s.b)
    local bright, spread = s.bright, 0
    local cyc = 0.02 + s.speed * s.speed * 1.2          -- cycles per second
    if s.mode == "rainbow" then
        h, sat, v = h + t * cyc, math.max(sat, 0.6), math.max(v, 0.8)
        spread = s.spread
    elseif s.mode == "breathe" then
        bright = bright * (0.15 + 0.85 * (0.5 - 0.5 * math.cos(t * cyc * 2 * math.pi)))
    elseif s.mode == "music" then
        bright = bright * (0.08 + 0.92 * music)
        if s.beat == "beat" then
            h, sat, v = h + s.hue, math.max(sat, 0.6), math.max(v, 0.8)
        elseif s.beat == "rainbow" then
            h, sat, v = h + t * cyc, math.max(sat, 0.6), math.max(v, 0.8)
            spread = s.spread
        end
    end
    return h, sat, v, bright, spread
end

-- full = every light, else only the ones we color get checked
local function apply(s, check_color)
    local fc = {}                                    -- this tick's color per area
    for id, look in pairs(s.looks) do fc[id] = { frame_color(look, s.hue) } end
    local n = 0
    local seen = {}                                  -- fixtures whose glow was set this tick
    refresh()
    for _, l in ipairs(lights) do
        if l.c then
            if wanted(l, s) then
                adopt(l, check_color)
                local h, sat, v, bright, spread = table.unpack(fc[l.area])
                local m = s.looks[l.area].mix
                local o = base[l.key]
                local lr, lg, lb = hsv2rgb(h + l.idx * spread / 360, sat, v)
                local w = { r = o.r * (1 - m) + lr * m, g = o.g * (1 - m) + lg * m,
                            b = o.b * (1 - m) + lb * m, i = o.i * bright, tr = lr, tg = lg, tb = lb }
                local p = wrote[l.key]
                in_apply = true
                local ok, err = pcall(function()
                    if not p or math.abs(p.r - w.r) + math.abs(p.g - w.g) + math.abs(p.b - w.b) > 0.004 then
                        set_color(l.c, w.r, w.g, w.b)
                    else
                        w.r, w.g, w.b = p.r, p.g, p.b
                    end
                    if not p or math.abs(p.i - w.i) > 0.001 * math.max(1, w.i) then
                        l.c:SetIntensity(w.i)
                    else
                        w.i = p.i
                    end
                end)
                in_apply = false
                if not ok then note(err) end
                wrote[l.key] = w
                if w.i > 0 and o.i > 0 then o.last_w, o.last_b = w.i, o.i end   -- see adopt()
                local lin =function(x) return x <= 0.04045 and x / 12.92 or ((x + 0.055) / 1.055) ^ 2.4 end
                glow(l, { lin(lr), lin(lg), lin(lb) }, m, bright, seen)   -- glow material is linear, not sRGB
                n = n + 1
            elseif wrote[l.key] then
                adopt(l, true)
                restore(l)
            end
        end
    end
    applied = n
end

-- STATIC: nothing to animate, so only look for game changes twice a second
local function recheck(s)
    local any = false
    refresh()
    for _, l in ipairs(lights) do
        if wrote[l.key] and l.c and adopt(l, true) then
            wrote[l.key] = nil          -- force a re-write over the game's change
            any = true
        end
    end
    if any then apply(s, false) end
end

-- ----- survey (once per session, read-only) -----

local surveyed = false

local function str(v, depth)
    if v == nil then return "nil" end
    local t = type(v)
    if t ~= "userdata" then return tostring(v) end
    -- validity first: reading off an empty object is the crash v7 fixed
    if not valid(v) then return "None" end
    local s = safe(function() return v:ToString() end)                 -- FName / FString / FText
    if s then return s end
    local n = safe(function() return v:GetFullName() end)               -- an object
    if n then return n end
    local cnt = safe(function() return v:GetArrayNum() end)             -- a TArray: its first few elements
    if cnt then
        if (depth or 0) > 1 then return "[" .. cnt .. "]" end
        local items = {}
        pcall(function()
            v:ForEach(function(i, e)
                if i <= 12 then items[#items + 1] = str(e:get(), (depth or 0) + 1) end
            end)
        end)
        return "[" .. cnt .. "] " .. table.concat(items, " | ")
    end
    local x = safe(function() return v.X end)                           -- FVector
    if x then return string.format("(%.1f,%.1f,%.1f)", x, safe(function() return v.Y end, 0), safe(function() return v.Z end, 0)) end
    local a = safe(function() return v.A end)                           -- FGuid
    if a then return string.format("guid(%s,%s,%s,%s)", tostring(a), tostring(safe(function() return v.B end)),
                                    tostring(safe(function() return v.C end)), tostring(safe(function() return v.D end))) end
    return "<struct>"
end

local function class_name(o)
    local c = safe(function() return o:GetClass() end)
    if not valid(c) then return "?" end
    return safe(function() return c:GetFName():ToString() end, "?")
end

-- every property its class (+ bp parents) declares: name, type, value
local function fields(o, out)
    local cls = safe(function() return o:GetClass() end)
    for _ = 1, 3 do
        if not valid(cls) then break end
        local cname = safe(function() return cls:GetFName():ToString() end, "?")
        pcall(function()
            cls:ForEachProperty(function(p)
                local pn = safe(function() return p:GetFName():ToString() end, "?")
                local pt = safe(function() return p:GetClass():GetFName():ToString() end, "?")
                local val = "?"
                pcall(function() val = str(o[pn]) end)
                out[#out + 1] = string.format("    %s.%s [%s] = %s", cname, pn, pt, val)
            end)
        end)
        if not cname:find("_C$") then break end                          -- stop at the first native class
        cls = safe(function() return cls:GetSuperStruct() end)
    end
end

local function bounds(a)
    local o, e = {}, {}
    local ok = pcall(function() a:GetActorBounds(false, o, e, false) end)
    if ok and o.X then return string.format("center (%.0f,%.0f,%.0f) half-size (%.0f,%.0f,%.0f)", o.X, o.Y, o.Z, e.X or 0, e.Y or 0, e.Z or 0) end
    local l = safe(function() return a:K2_GetActorLocation() end)
    return l and string.format("at (%.0f,%.0f,%.0f)", safe(function() return l.X end, 0), safe(function() return l.Y end, 0), safe(function() return l.Z end, 0)) or "?"
end

local function survey()
    local out = { "version=" .. VERSION, "level=" .. level, "time=" .. os.date("%Y-%m-%d %H:%M:%S"), "" }
    local hist, picks = {}, {}
    local WANT = { "expan", "wall", "door", "room", "partition", "store", "build", "facade", "machine", "zone", "area", "sign" }
    for _, a in ipairs(FindAllOf("Actor") or {}) do
        if valid(a) then
            local cn = class_name(a)
            hist[cn] = (hist[cn] or 0) + 1
            local low = cn:lower()
            for _, w in ipairs(WANT) do
                if low:find(w, 1, true) then picks[#picks + 1] = { a = a, cn = cn }; break end
            end
        end
    end
    local names = {}
    for cn, n in pairs(hist) do names[#names + 1] = string.format("%5d  %s", n, cn) end
    table.sort(names)
    out[#out + 1] = "# actor classes in the level"
    for _, l in ipairs(names) do out[#out + 1] = l end
    out[#out + 1] = ""
    out[#out + 1] = "# expansion / building / sign actors"
    for _, p in ipairs(picks) do
        out[#out + 1] = string.format("%s  %s  %s", p.cn, safe(function() return p.a:GetFullName() end, "?"), bounds(p.a))
        if p.cn:lower():find("expan", 1, true) or p.cn:lower():find("machine", 1, true) then fields(p.a, out) end
    end
    -- every actor + its bounds: the shell + partitions that aren't Wall_*, for the room map
    out[#out + 1] = ""
    out[#out + 1] = "# all actors: class, full name, bounds, mesh"
    for _, a in ipairs(FindAllOf("Actor") or {}) do
        if valid(a) then
            local cn = class_name(a)
            local mesh = "-"
            if cn == "StaticMeshActor" then
                local smc = safe(function() return a.StaticMeshComponent end)
                if valid(smc) then
                    local sm = safe(function() return smc.StaticMesh end)
                    if valid(sm) then mesh = safe(function() return sm:GetFName():ToString() end, "?") end
                end
            end
            out[#out + 1] = string.format("A\t%s\t%s\t%s\t%s", cn, safe(function() return a:GetFullName() end, "?"), bounds(a), mesh)
        end
    end
    out[#out + 1] = ""
    out[#out + 1] = "# lights: area, light class key, owner, owner's attach parent"
    local m = live()
    for _, l in ipairs(lights) do
        local c = m[l.addr]
        if c then
            local owner = safe(function() return c:GetOwner() end)
            local on, par = "?", "-"
            if valid(owner) then
                on = safe(function() return owner:GetFullName() end, "?")
                local pa = safe(function() return owner:GetAttachParentActor() end)
                if valid(pa) then par = safe(function() return pa:GetFullName() end, "?") end
            end
            out[#out + 1] = string.format("%s\t%s\t%.0f,%.0f,%.0f\t%s\t%s", l.area, l.group, l.x or 0, l.y or 0, l.z or 0, on, par)
        end
    end
    local f = io.open(SURVEY, "w")
    if f then f:write(table.concat(out, "\n"), "\n"); f:close() end
end

-- the fixtures' mesh materials, read-only, once when matsurvey.flag is there
local MATFLAG, MATOUT = DIR .. "matsurvey.flag", DIR .. "matsurvey.txt"
local mat_surveyed = false

local function mat_params(mat, out, pad)
    out[#out + 1] = pad .. "material " .. safe(function() return mat:GetFullName() end, "?")
    local parent = safe(function() return mat.Parent end)
    if valid(parent) then out[#out + 1] = pad .. "  parent " .. safe(function() return parent:GetFullName() end, "?") end
    pcall(function()
        mat.VectorParameterValues:ForEach(function(_, e)
            local v = e:get()
            local nm = safe(function() return v.ParameterInfo.Name:ToString() end, "?")
            local c = safe(function() return v.ParameterValue end)
            out[#out + 1] = string.format("%s  vector %s = (%.3f, %.3f, %.3f, %.3f)", pad, nm,
                c and safe(function() return c.R end, -1) or -1, c and safe(function() return c.G end, -1) or -1,
                c and safe(function() return c.B end, -1) or -1, c and safe(function() return c.A end, -1) or -1)
        end)
    end)
    pcall(function()
        mat.ScalarParameterValues:ForEach(function(_, e)
            local v = e:get()
            out[#out + 1] = string.format("%s  scalar %s = %s", pad,
                safe(function() return v.ParameterInfo.Name:ToString() end, "?"),
                tostring(safe(function() return v.ParameterValue end, "?")))
        end)
    end)
end

local function mat_survey()
    local out = { "version=" .. VERSION, "level=" .. level, "time=" .. os.date("%Y-%m-%d %H:%M:%S"), "" }
    -- actors that own a light we sort: address -> area group
    local owners, m = {}, live()
    for _, l in ipairs(lights) do
        local c = m[l.addr]
        if c and not NEVER[l.group] and l.group:find("_C$") then
            local o = safe(function() return c:GetOwner() end)
            if valid(o) then
                local a = safe(function() return o:GetAddress() end)
                if a then owners[a] = { area = l.area, group = l.group, actor = o } end
            end
        end
    end
    local done, n = {}, 0
    for _, smc in ipairs(FindAllOf("StaticMeshComponent") or {}) do
        if valid(smc) then
            local o = safe(function() return smc:GetOwner() end)
            local info = valid(o) and owners[safe(function() return o:GetAddress() end)]
            if info then
                local cname = safe(function() return smc:GetFName():ToString() end, "?")
                local key = info.group .. "/" .. cname
                if not done[key] then
                    done[key] = true
                    n = n + 1
                    local sm = safe(function() return smc.StaticMesh end)
                    out[#out + 1] = string.format("%s\t%s\tcomponent %s\tmesh %s", info.area, info.group, cname,
                        valid(sm) and safe(function() return sm:GetFName():ToString() end, "?") or "-")
                    for i = 0, safe(function() return smc:GetNumMaterials() end, 0) - 1 do
                        local mat = safe(function() return smc:GetMaterial(i) end)
                        if valid(mat) then mat_params(mat, out, "    [" .. i .. "] ") end
                    end
                end
            end
        end
    end
    -- each fixture blueprint's own settings, once per class
    out[#out + 1] = ""
    out[#out + 1] = "# fixture blueprint properties"
    local seen = {}
    for _, info in pairs(owners) do
        if not seen[info.group] and (info.group:find("Light") or info.group:find("Ceill")) then
            seen[info.group] = true
            out[#out + 1] = info.group
            pcall(function() fields(info.actor, out) end)
        end
    end
    out[#out + 1] = string.format("# %d mesh component(s)", n)
    local f = io.open(MATOUT, "w")
    if f then f:write(table.concat(out, "\n"), "\n"); f:close() end
end

-- ----- the loop (game thread only) -----

local ticks = 0
local loading = false
local loading_since = 0

local function tick()
    ticks = ticks + 1
    if loading then
        if os.time() - loading_since > 15 then loading = false; dirty = true end   -- failsafe
        return
    end
    t = t + TICK_MS / 1000
    poll()
    if ticks % 30 == 1 then rescan() end
    if state and state.survey and not surveyed and ticks > 180 and level:find("Store", 1, true) and #lights > 0 then
        surveyed = true                              -- only when the editor asks (survey=1)
        local ok, err = pcall(survey)
        if not ok then note("survey: " .. tostring(err)) end
    end
    if not mat_surveyed and ticks > 180 and level:find("Store", 1, true) and #lights > 0 then
        mat_surveyed = true
        local fl = io.open(MATFLAG, "r")
        if fl then
            fl:close()
            local ok, err = pcall(mat_survey)
            if not ok then note("matsurvey: " .. tostring(err)) end
        end
    end
    if state then
        local animated, any_music = false, false
        for _, look in pairs(state.looks) do
            if look.on and look.mode ~= "static" then animated = true end
            if look.on and look.mode == "music" then any_music = true end
        end
        animated = animated and state.on
        if any_music then
            local k = (state.lvl > music) and 0.6 or 0.25     -- fast attack, smooth release
            music = music + (state.lvl - music) * k
        end
        if animated or dirty then
            apply(state, ticks % 15 == 0 or dirty)
            dirty = false
        elseif ticks % 15 == 0 then
            recheck(state)
        end
    end
    if ticks % 60 == 0 then
        game_writes_shown, game_writes = game_writes, 0
        local cb = {}
        for k, n in pairs(changed_by) do cb[#cb + 1] = k .. ":" .. n end
        table.sort(cb)
        changed_by = {}
        local hooked_shown = hooked
        hooked = 0
        local f = io.open(STATUS .. ".tmp", "w")
        if f then
            f:write("version=", VERSION, "\ntick=", ticks, "\nlevel=", level, "\nlights=", #lights,
                    "\napplied=", applied, "\ngame_changes=", game_writes_shown,
                    "\ncaught_in_frame=", hooked_shown, "\nhooks=", hooks_ok, "\nerrors=", errors,
                    "\nlast_error=", last_error, "\nareas=", areas_line, "\ngroups=", groups_line,
                    "\nexpansions=", expansions_line, "\nchanged_by=", table.concat(cb, ","), "\n")
            f:close()
            os.remove(STATUS)
            os.rename(STATUS .. ".tmp", STATUS)
        end
    end
end

LoopInGameThreadWithDelay(TICK_MS, function()
    local ok, err = pcall(tick)
    if not ok then note(err) end
end)

-- level loads: drop every light reference before the old level is torn down
local function hook(name, fn)
    if type(_G[name]) == "function" then
        local ok, err = pcall(_G[name], fn)
        if not ok then print("[RRLights] couldn't hook " .. name .. ": " .. tostring(err) .. "\n") end
    end
end
hook("RegisterLoadMapPreHook", function()
    loading = true
    loading_since = os.time()
    lights, base, wrote, box, by_addr = {}, {}, {}, nil, {}
    em_base, em_wrote = {}, {}
    level = "loading"
end)
hook("RegisterLoadMapPostHook", function()
    loading = false
    ticks = 0                  -- rescan on the next tick
    dirty = true
end)

print("[RRLights] v" .. VERSION .. " loaded (game-thread loop), control file: " .. CONTROL .. "\n")
