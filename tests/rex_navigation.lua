-- Run from the repository root with lua tests/rex_navigation.lua.
local actions, bindings = {}, {}
local source = { session_id = "session", block_id = "editor" }
local process, write, focus
local focused = source.block_id
local api = {
    action = function(action)
        actions[action.name] = action.run
    end,
    bind = function(key, action, args)
        bindings[key] = { action = action, args = args }
    end,
    block = {
        call = function(creator, method, args)
            assert(creator == "com.superlogical.terminal")
            assert(
                args.session_id == source.session_id
                    and args.block_id == source.block_id
            )
            if method == "process" then
                return process
            end
            assert(method == "write")
            write = args.data
            return {}
        end,
    },
    session = {
        view = function(args)
            assert(args.session_id == source.session_id)
            return {
                active_window_id = "tab",
                windows = { { window_id = "tab", focused_block_id = focused } },
            }
        end,
        focus_direction = function(args)
            assert(args.session_id == source.session_id and args.wrap == false)
            focus = args.direction
            return {}
        end,
    },
}

assert(
    loadfile(
        "config/rex/init.lua",
        "t",
        { rex = api, pairs = pairs, ipairs = ipairs, assert = assert }
    )
)()
for direction, final in pairs { left = "D", right = "C", down = "B", up = "A" } do
    local binding = assert(bindings["alt+cmd+" .. direction])
    local function press()
        write, focus = nil, nil
        actions[binding.action](source, binding.args)
    end
    for _, snapshot in ipairs {
        { foreground = { name = "nvim" } },
        { foreground = { name = "sh" }, ancestors = { { name = "nvim" } } },
    } do
        process = snapshot
        press()
        assert(write == "\27[1;11" .. final and focus == nil)
    end
    process = { foreground = { name = "zsh" } }
    press()
    assert(focus == direction and write == nil)
    focused = "other"
    press()
    assert(focus == nil and write == nil)
    focused = source.block_id
    assert(bindings["shift+alt+" .. direction] == nil)
end
for _, key in ipairs { "h", "j", "k", "l" } do
    assert(bindings["ctrl+" .. key] == nil)
end
assert(bindings["ctrl+[KeyW]"].args.key == "ctrl+w")
print "Rex navigation contract passed"
