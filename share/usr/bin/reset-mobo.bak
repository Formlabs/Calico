#!/bin/sh

if [ -t 2 ] && [ "$(readlink /proc/self/fd/2)" != /dev/console ]; then
    ANSI_ESC_RESET="\e[0m"
    ANSI_ESC_BOLD="\e[1m"
    ANSI_ESC_BOLD_RED="\e[1;31m"
    ANSI_ESC_BOLD_YELLOW="\e[1;33m"
fi

log_colorized() {
    local color="$1"; shift

    printf "${color}%s: %s${ANSI_ESC_RESET:-}\n" "$(basename "$0")" "$*" >&2
}

info() { log_colorized "${ANSI_ESC_RESET:-}${ANSI_ESC_BOLD:-}" "INFO:" "$*"; }
warn() { log_colorized "${ANSI_ESC_BOLD_YELLOW:-}" "WARN:" "$*"; }
error() { log_colorized "${ANSI_ESC_BOLD_RED:-}" "ERROR:" "$*"; }

acquire_process_lock() {
    local lock_file="${FL_LOCKS}/$(basename "$0").lock" lock_fd=9
    local pid

    # If there is a directory where the lock file should be, delete it.
    mkdir -p "$(dirname "${lock_file}")"
    rm -rf "${lock_file:?}"/

    # Open (create if necessary) and blockingly acquire the lock file.
    eval "exec ${lock_fd}<> ${lock_file}"
    flock --timeout=60 "${lock_fd}" & pid="$!"
    sleep 0.1
    if kill -0 "${pid}" 2> /dev/null; then
        info "Lock file ${lock_file} is held by another process; waiting..."
    fi
    if ! wait "$!"; then
        error "Timed out waiting to acquire lock file."
        return 1
    fi

    return 0
}

reset_mobo() {

    sleep .3

    gpioset -c 0 -t 0 0=0                       # MCU_nRESET low, stop the MCU
    sleep 0.2
    gpioset -c 1 -t 0 10=0                      # Boot (GPIO1_B2) pull low
    sleep 0.2
    gpioset -c 0 -t 0 0=1                       # MCU_nRESET high, start the MCU
}

main() {
    echo "-1000" > /proc/self/oom_score_adj

    acquire_process_lock || return 1

    # Make this process nigh-unkillable while twiddling the GPIOs to
    # guarantee that we leave the GPIOs in the intended states.
    trap "" HUP INT QUIT PIPE TERM
    reset_mobo & wait "$!"
}

main "$@"
