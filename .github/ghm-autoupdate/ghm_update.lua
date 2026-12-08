-- GitHub Manager Auto Update for Lua projects (kit version 3). Works with plain Lua 5.1 to 5.4, LuaJIT and LOVE.
-- It uses curl (or wget / PowerShell on Windows) through os.execute, so no extra Lua library is needed.
--
-- Added to your project automatically when the release is built: ghm_update.lua (this file),
-- ghm_version.lua (version of this build) and one line at the top of main.lua that calls auto().
--   require("ghm_update").auto()   starts a background refresh and shows "Update available" for an update
--                                  found earlier (never blocks your program, works offline too)
--   M.on_update = function(info)   lets your program show its own dialog (info.version, info.whatsNew)
--   M.check() / M.update(info)     manual check and install (downloads the release zip and extracts it)
--   lua ghm_update.lua check|update   from a terminal
local M = {}
M.repo = "__GHM_REPO__"
M.on_update = nil

local windows = (package.config:sub(1, 1) == "\\")

local function script_dir()
  local src = debug.getinfo(1, "S").source
  if src:sub(1, 1) == "@" then
    return src:sub(2):match("^(.*)[/\\][^/\\]*$") or "."
  end
  return "."
end
M.dir = script_dir()

local vf = loadfile(M.dir .. "/ghm_version.lua")
local vinfo = (vf and vf()) or {}
M.version = tostring(vinfo.version or "0")
M.root_up = tonumber(vinfo.root_up) or 0

local function q(s)
  if windows then return '"' .. s:gsub('"', "") .. '"' end
  return "'" .. s:gsub("'", "'\\''") .. "'"
end

local function sh(cmd)
  local p = io.popen(cmd .. (windows and " 2>nul" or " 2>/dev/null"), "r")
  if not p then return nil end
  local out = p:read("*a")
  p:close()
  return out
end

local function okexec(r) return r == 0 or r == true end

local function fetch(url)
  local cmds = {
    "curl -fsSL -m 15 " .. q(url),
    "wget -qO- -T 15 " .. q(url),
  }
  if windows then
    cmds[#cmds + 1] = 'powershell -NoProfile -Command "(Invoke-WebRequest -UseBasicParsing -TimeoutSec 15 -Uri \'' .. url .. '\').Content"'
  end
  for _, c in ipairs(cmds) do
    local out = sh(c)
    if out and #out > 0 then return out end
  end
  return nil
end

local function parse(text)
  if not text or not text:find("versionName=", 1, true) then return nil end
  local t = {}
  for line in text:gmatch("[^\r\n]+") do
    local k, v = line:match("^([%w_]+)=(.*)$")
    if k then t[k] = v end
  end
  local info = { version = t.versionName, asset = t.asset or t.apk, size = tonumber(t.size) or 0 }
  info.whatsNew = (t.whatsNew or ""):gsub("\\(.)", function(c) if c == "n" then return "\n" end return c end)
  return info
end

local function vt(v)
  local r = {}
  for n in tostring(v):gmatch("%d+") do r[#r + 1] = tonumber(n) end
  return r
end

local function newer(info)
  if not info or not info.version then return false end
  local a, b = vt(info.version), vt(M.version)
  for i = 1, math.max(#a, #b) do
    local x, y = a[i] or 0, b[i] or 0
    if x ~= y then return x > y end
  end
  return false
end

local function url(name) return "https://github.com/" .. M.repo .. "/releases/latest/download/" .. name end

function M.describe(info)
  local s = "Update available: version " .. info.version .. " (you have " .. M.version .. ")."
  if info.whatsNew ~= "" then s = s .. "\nWhat's new:\n" .. info.whatsNew end
  return s
end

local function notify(info)
  if M.on_update then
    if pcall(M.on_update, info) then return end
  end
  print(M.describe(info))
end

--- Blocking check. Returns info when a newer version exists, nil when you are up to date, or nil plus an error text.
function M.check()
  local info = parse(fetch(url("update.txt")))
  if not info then return nil, "could not reach GitHub (or no release yet)" end
  if newer(info) then return info end
  return nil
end

function M.root()
  local r = M.dir
  for _ = 1, M.root_up do r = r:match("^(.*)[/\\][^/\\]*$") or r end
  return r
end

--- Downloads the release zip and extracts it over this program. Returns true or false plus an error text.
function M.update(info)
  if not info then
    local err
    info, err = M.check()
    if not info then return false, err or "already on the latest version" end
  end
  local file = M.dir .. "/ghm_update_download.zip"
  local link = url((info.asset:gsub(" ", "%%20")))
  local got = false
  for _, c in ipairs({
    "curl -fsSL -m 300 -o " .. q(file) .. " " .. q(link),
    "wget -q -O " .. q(file) .. " " .. q(link),
    windows and ('powershell -NoProfile -Command "Invoke-WebRequest -UseBasicParsing -Uri \'' .. link .. '\' -OutFile \'' .. file .. '\'"') or nil,
  }) do
    if okexec(os.execute(c)) then
      local f = io.open(file, "rb")
      if f then
        local size = f:seek("end")
        f:close()
        if size and size > 0 and (info.size == 0 or size == info.size) then got = true break end
      end
    end
  end
  if not got then os.remove(file) return false, "download failed" end
  local root = M.root()
  local done = false
  local ex = {}
  if windows then
    ex[#ex + 1] = "tar -xf " .. q(file) .. " -C " .. q(root)
    ex[#ex + 1] = 'powershell -NoProfile -Command "Expand-Archive -Force -Path \'' .. file .. '\' -DestinationPath \'' .. root .. '\'"'
  else
    ex[#ex + 1] = "unzip -oq " .. q(file) .. " -d " .. q(root)
  end
  for _, c in ipairs(ex) do
    if okexec(os.execute(c)) then done = true break end
  end
  os.remove(file)
  if not done then return false, "could not extract the update (unzip, tar or PowerShell is needed)" end
  os.remove(M.dir .. "/ghm_update_state.txt")
  print("Updated to version " .. info.version .. ". Please restart the program.")
  return true
end

--- Call this once at start. Never blocks.
function M.auto()
  local cache = M.dir .. "/ghm_update_state.txt"
  local f = io.open(cache, "r")
  if f then
    local info = parse(f:read("*a"))
    f:close()
    if newer(info) then notify(info) end
  end
  local link = url("update.txt")
  local cmd
  if windows then
    cmd = "start /b \"\" curl -fsSL -m 15 -o " .. q(cache) .. " " .. q(link) .. " >nul 2>nul"
  else
    cmd = "curl -fsSL -m 15 -o " .. q(cache) .. " " .. q(link) .. " >/dev/null 2>&1 &"
  end
  pcall(os.execute, cmd)
end

if arg and arg[0] and tostring(arg[0]):match("ghm_update%.lua$") then
  if arg[1] == "update" then
    local ok, err = M.update()
    if not ok then print(err) end
  else
    local info, err = M.check()
    if info then print(M.describe(info)) elseif err then print(err) else print("You are on the latest version (" .. M.version .. ").") end
  end
end

return M
