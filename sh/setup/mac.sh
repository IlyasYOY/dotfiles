#!/usr/bin/env bash

load_mac_brew() {
    load_brew /opt/homebrew/bin/brew /usr/local/bin/brew
}

setup_mac_homebrew() {
    if ! load_mac_brew; then
        NONINTERACTIVE=1 run_downloaded_installer \
            https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh /bin/bash || return 1
        if ! load_mac_brew; then
            error "Homebrew installed but could not be loaded into the current shell"
            return 1
        fi
    fi
    persist_brew_shellenv
}

setup_mac_using_brew() {
    if ! is_mac; then 
        info "This is not mac, skipping installing Homebrew packages"
        return 1;
    fi

    info "🍺 Installing Homebrew packages..."
    brew_bundle_install "$DOTFILES_DIR/Brewfile.mac" "Homebrew packages"
}

setup_mac_using_brew_cask() {
    if ! is_mac; then 
        info "This is not mac, skipping installing Homebrew casks packages"
        return 1;
    fi

    info "🍺 Installing Homebrew casks packages..."
    brew_bundle_install "$DOTFILES_DIR/Brewfile.mac.cask" "Homebrew casks"
}

setup_rex_config() {
    local config_dir="${XDG_CONFIG_HOME:-$HOME_DIR/.config}/rex"
    mkdir -pv "$config_dir"
    symlink "$DOTFILES_DIR/config/rex/init.lua" "$config_dir/init.lua"
}

rex_imported_theme_files() {
    defaults export com.superlogical.rex - | python3 -c '
import json
import plistlib
import sys

try:
    preferences = plistlib.loads(sys.stdin.buffer.read())
    themes = json.loads(preferences.get("Workspace.customThemes", b"[]"))
    for theme in themes:
        source = theme.get("source") or {}
        filename = (source.get("ghosttyFile") or {}).get("fileName")
        if filename:
            print(filename)
except (AttributeError, TypeError, ValueError, plistlib.InvalidFileException):
    sys.exit("Unrecognized Rex theme preferences.")
'
}

rex_local_client_id() {
    "$@" client ls --json | python3 -c '
import json
import sys

clients = [
    client["client_id"]
    for client in json.load(sys.stdin)["clients"]
    if client["connection_state"] == "connected"
    and (client.get("info") or {}).get("kind") == "app"
    and client["info"].get("platform") == "macos"
    and client["principal"]["transport"] == "unix"
]
if len(clients) != 1:
    sys.exit("Expected one connected local Rex app.")
print(clients[0])
'
}

setup_rex_themes() {
    local imported theme rex_cli client result failed=0
    local -a missing=() rex_command
    if ! imported=$(rex_imported_theme_files 2>&1); then
        warning "Could not read imported Rex themes: $imported"
        return 1
    fi

    for theme in "$DOTFILES_DIR/config/rex/themes/IlyasYOY Monochrome "{Light,Dark}.ghostty; do
        if ! grep -Fxq -- "${theme##*/}" <<< "$imported"; then
            missing+=("$theme")
        fi
    done
    if [ "${#missing[@]}" -eq 0 ]; then
        return 0
    fi

    rex_cli=$(command -v rex) ||
        rex_cli="/Applications/Rex.app/Contents/Helpers/Rex Server.rex/Contents/MacOS/rex"
    if [ ! -x "$rex_cli" ]; then
        warning "Could not find the Rex CLI for theme import."
        return 1
    fi

    rex_command=("$rex_cli" --autostart=false
        --server "unix://$HOME_DIR/Library/Application Support/rex/server.sock")
    if ! client=$(rex_local_client_id "${rex_command[@]}" 2>&1); then
        warning "Could not connect to the local Rex app for theme import: $client"
        return 1
    fi

    for theme in "${missing[@]}"; do
        if result=$("${rex_command[@]}" -C "$client" "do" client.theme.import "path=$theme" 2>&1); then
            success "Imported Rex theme ${theme##*/}"
        else
            warning "Could not import Rex theme ${theme##*/}: $result"
            failed=1
        fi
    done
    return "$failed"
}

write_mac_default() {
    local domain="$1"
    local key="$2"
    shift 2

    if defaults write "$domain" "$key" "$@"; then
        return 0
    fi

    warning "Failed to write macOS default: $domain $key"
    return 1
}

setup_mac_pinentry_defaults() {
    if ! is_mac; then
        return 0
    fi

    info "🔐 Configuring pinentry defaults..."

    if write_mac_default org.gpgtools.common DisableKeychain -bool yes; then
        success "Pinentry defaults configured"
    else
        warning "Some pinentry defaults could not be applied"
    fi
}

setup_mac_defaults() {
    if ! is_mac; then
        info "This is not mac, skipping macOS defaults"
        return 0
    fi

    info "⚙️ Applying macOS defaults..."

    local mac_defaults_failed=0
    local current_reduce_transparency

    write_mac_default NSGlobalDomain AppleLanguages -array "en-RU" "ru-RU" || mac_defaults_failed=1
    write_mac_default NSGlobalDomain AppleLocale -string "en_RU" || mac_defaults_failed=1
    write_mac_default NSGlobalDomain AppleInterfaceStyleSwitchesAutomatically -bool true || mac_defaults_failed=1
    write_mac_default NSGlobalDomain AppleShowAllExtensions -bool true || mac_defaults_failed=1
    write_mac_default NSGlobalDomain ApplePressAndHoldEnabled -bool false || mac_defaults_failed=1

    write_mac_default com.apple.finder ShowStatusBar -bool true || mac_defaults_failed=1
    write_mac_default com.apple.finder FXPreferredViewStyle -string "clmv" || mac_defaults_failed=1
    write_mac_default com.apple.finder ShowExternalHardDrivesOnDesktop -bool true || mac_defaults_failed=1
    write_mac_default com.apple.finder ShowHardDrivesOnDesktop -bool true || mac_defaults_failed=1
    write_mac_default com.apple.finder ShowMountedServersOnDesktop -bool true || mac_defaults_failed=1
    write_mac_default com.apple.finder ShowRemovableMediaOnDesktop -bool true || mac_defaults_failed=1

    write_mac_default com.apple.dock autohide -bool true || mac_defaults_failed=1
    write_mac_default com.apple.dock tilesize -int 64 || mac_defaults_failed=1

    write_mac_default com.apple.menuextra.clock IsAnalog -bool true || mac_defaults_failed=1
    write_mac_default com.apple.menuextra.clock ShowDate -int 2 || mac_defaults_failed=1
    write_mac_default com.apple.menuextra.clock ShowDayOfWeek -bool false || mac_defaults_failed=1
    write_mac_default com.apple.menuextra.clock TimeAnnouncementsEnabled -bool false || mac_defaults_failed=1

    if current_reduce_transparency=$(defaults read com.apple.universalaccess reduceTransparency 2>/dev/null) &&
        [ "$current_reduce_transparency" = "1" ]; then
        debug "macOS default already set: com.apple.universalaccess reduceTransparency"
    else
        write_mac_default com.apple.universalaccess reduceTransparency -bool true || mac_defaults_failed=1
    fi

    if [ "$mac_defaults_failed" -eq 0 ]; then
        success "macOS defaults applied"
    else
        warning "Some macOS defaults could not be applied"
    fi

    return 0
}

restart_mac_ui_services() {
    if ! is_mac; then
        info "This is not mac, skipping macOS UI restart"
        return 0
    fi

    info "🔄 Restarting macOS UI services..."

    local service
    for service in Dock Finder SystemUIServer; do
        killall "$service" >/dev/null 2>&1 || true
    done

    success "macOS UI services restarted"
}


update_brew() {
    if ! is_mac; then 
        info "This is not mac, skipping updating Homebrew"
        return 1;
    fi

    info "🍺 Updating Homebrew..."

    if brew update; then
        success "Brew updated"
    else
        error "Failed to update Brew"
        return 1
    fi
}

update_brew_packages() {
    if ! is_mac; then 
        info "This is not mac, skipping updating Homebrew packages"
        return 1;
    fi

    info "🍺 Updating Homebrew packages..."

    if brew upgrade --formula; then
        success "Brew packages upgraded"
    else
        error "Failed to upgrade packages"
        return 1
    fi
}

update_brew_cask_packages() {
    if ! is_mac; then 
        info "This is not mac, skipping updating Homebrew cask packages"
        return 1;
    fi

    info "🍺 Updating Homebrew cask packages..."

    if brew upgrade --cask; then
        success "Brew casks upgraded"
    else
        error "Failed to upgrade casks"
        return 1
    fi
}
