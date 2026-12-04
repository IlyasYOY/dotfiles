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
