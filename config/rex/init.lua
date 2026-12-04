-- luacheck: read globals rex

rex.action {
    name = "codex_resume",
    title = "Resume Codex in a New Tab",
    run = function(ctx)
        if not ctx.block_id then
            error("Focus a terminal before resuming Codex", 0)
        end

        local process, process_error = rex.block.call(
            "com.superlogical.terminal",
            "process",
            { block_id = ctx.block_id }
        )
        if not process then
            error(process_error, 0)
        end

        local cwd = process.foreground and process.foreground.cwd
        if not cwd then
            error("Could not determine the terminal's working directory", 0)
        end

        local window, window_error = rex.session.new_window {
            window_label = "Codex",
            focus = true,
            layout = rex.layout.block {
                flavor = "com.superlogical.terminal.shell",
                options = {
                    cwd = cwd,
                    shell = "none",
                    command = { "/bin/zsh", "-ilc", "exec codex resume" },
                },
            },
        }
        if not window then
            error(window_error, 0)
        end
        return { window_id = window.window_id }
    end,
}

rex.bind("cmd+alt+[KeyA]", "codex_resume")
rex.bind("ctrl+[KeyW]", "pane.send_key", { key = "ctrl+w" })

rex.bind("ctrl+b>shift+'", "pane.split", { direction = "down" })
rex.bind("ctrl+b>shift+5", "pane.split", { direction = "right" })
rex.bind("ctrl+b>ctrl+b", "pane.send_key", { key = "ctrl+b" })

-- Kitty keyboard protocol: 1 + Super (8) + Alt (2) for Command+Option.
local arrow_final = { up = "A", down = "B", right = "C", left = "D" }
local terminal = "com.superlogical.terminal"

local function running_neovim(process)
    if not process then
        return false
    end
    if process.foreground and process.foreground.name == "nvim" then
        return true
    end
    for _, ancestor in ipairs(process.ancestors or {}) do
        if ancestor.name == "nvim" then
            return true
        end
    end
    return false
end

rex.action {
    name = "navigate_split",
    title = "Navigate Neovim or Rex Split",
    args = { direction = "string" },
    repeats = true,
    run = function(ctx, args)
        local final = assert(arrow_final[args.direction], "Unknown direction")
        if not ctx.session_id or not ctx.block_id then
            return
        end
        local source = { session_id = ctx.session_id, block_id = ctx.block_id }
        local process = rex.block.call(terminal, "process", source)
        -- Drop a delayed repeat if the key's source already lost focus.
        local view = assert(rex.session.view { session_id = ctx.session_id })
        for _, window in ipairs(view.windows) do
            if
                window.window_id == view.active_window_id
                and window.focused_block_id == ctx.block_id
            then
                if running_neovim(process) then
                    source.data = "\27[1;11" .. final
                    return rex.block.call(terminal, "write", source)
                end
                return rex.session.focus_direction {
                    session_id = ctx.session_id,
                    direction = args.direction,
                    wrap = false,
                }
            end
        end
    end,
}

for direction in pairs(arrow_final) do
    rex.bind(
        "alt+cmd+" .. direction,
        "navigate_split",
        { direction = direction }
    )
end
