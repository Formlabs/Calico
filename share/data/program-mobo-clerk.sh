#!/bin/sh

long_help() {
    cat << EOF >&2
    Flash the motherboard MCU

    Gas like diesel, get it?
    George, Alex, Steven Flash

Usage:
    $(basename "$0") [OPTION...] [KEY_OR_BIN_FILE]

Options:
    -y, --yes                   Answer "yes" to all prompts.
    -f, --force                 Force.
    -k, --key                   Program the SW_GP2 AES Key. Binary is 128 bit key instead of firmware image.
    -c, --check-key             Check if the SW_GP2 AES Key is locked. No binary required.
    -s, --srk                   Program the SRK_HASH fuses. Binary is 32 byte super root key has isntead of firmware image.
    -l, --lock                  Lock the MCU into secure booting by burning fuses. No binary required.
    -p, --check-lock            Check if the MCU has been locked into secure booting by burning fuses. No binary required.
    -r, --check-rev             Check rev and UID.
    -h, --help                  Show this message and exit.

Examples:
    $(basename "$0")
                                Flash the binary packaged in '${ASSETS_DIR}'.
    $(basename "$0") path/to/bin
                                Flash a custom binary at 'path/to/bin'.
    $(basename "$0") -k path/to/key-bin
                                Burn an AES key into SW_GP2 from 'path/to/key-bin'
    $(basename "$0") -s path/to/srk-bin
                                Burn a SRK hash into SRK_HASH fuses from 'path/to/srk-bin'
    $(basename "$0") -l
                                Lock the MCU into secure boot mode.
EOF
}

short_help() {
    cat << EOF >&2
$(basename "$0"): $*
Try '$(basename "$0") --help' for more information.
EOF
}

. /etc/profile.d/formlabs_env.sh

# Product-specific prefix of flashloader binary that is used for flashing the mobo firmware.
FLASHLOADER_PREFIX="clerk"

# Product-specific prefix of the mobo firmware binary.
FW_PREFIX="clerk"
# # If this machine is a 4L, prefer the 4L-specific firmware if available.
# if [ "$(get_canonical_machine_type_id)" = "FRML-4" ] \
#         && [ -n "$(ls -A /lib/firmware/clerk-l-rev-*.* 2> /dev/null)" ]; then
#     FW_PREFIX="clerk-l"
# fi

# MCU gpios used to read the board revision resistors
# GPIO4_IO19
HW_REV0_PIN="19"
HW_REV0_REGISTER="0x401c4000" # GPIO4 base address
# GPIO3_IO20
HW_REV1_PIN="20"
HW_REV1_REGISTER="0x401c0000" # GPIO3 base address
# GPIO2_IO21
HW_REV2_PIN="21"
HW_REV2_REGISTER="0x401bc000" # GPIO2 base address

# MCU UID registers
HW_UID0_REGISTER="0x401f4410"
HW_UID1_REGISTER="0x401f4420"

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

PROCESS_LOCK="${FL_LOCKS}/$(basename "$0").lock"

acquire_process_lock() {
    if [ -e "${PROCESS_LOCK}" ] && [ ! -d "${PROCESS_LOCK}" ]; then
        warn "Process lock ${PROCESS_LOCK} exists but is not a directory; removing."
        rm -rf "${PROCESS_LOCK}"
    fi

    if ! mkdir "${PROCESS_LOCK}" 2> /dev/null; then
        error "Could not acquire process lock '${PROCESS_LOCK}'."
        return 1
    fi
    return 0
}

release_process_lock() {
    rm -rf "${PROCESS_LOCK}" 2> /dev/null
    return 0
}

YES_MODE=0
FORCE_MODE=0
KEY_PROGRAMMING_MODE=0
SRK_PROGRAMMING_MODE=0
SECURITY_LOCK_MODE=0
CHECK_KEY_MODE=0
CHECK_LOCK_MODE=0
CHECK_REV_MODE=0

NEEDS_RESET_MOBO=0
NEEDS_TASK_ENGINE_STOP_START=0
TEMP_DIR=""

on_enter() {
    if ! acquire_process_lock; then
        error "$(basename "$0") is already running (is this the first boot after an update?)."
        return 1
    fi

    trap 'trap - INT && exit 130' INT
    trap 'trap - TERM && exit 143' TERM
    trap 'on_exit' EXIT

    TEMP_DIR="$(mktemp --directory --tmpdir .XXXXXX)"
}

on_exit() {
    local status="$?"

    if [ "${NEEDS_RESET_MOBO}" -eq 1 ]; then
        info "Exiting, booting board."
        reset-mobo
    fi

    if [ "${NEEDS_TASK_ENGINE_STOP_START}" -eq 1 ]; then
        info "Starting task engine."
        /etc/init.d/task_engine start > /dev/null 2>&1
    fi

    if [ "${CHECK_KEY_MODE}" -eq 1 ] \
            || [ "${CHECK_LOCK_MODE}" -eq 1 ] \
            || [ "${CHECK_REV_MODE}" -eq 1 ]; then
        :
    elif [ "${status}" -eq 130 ]; then
        error "Update was interrupted by user."
    elif [ "${status}" -eq 143 ]; then
        error "Update was terminated by user."
    elif [ "${status}" -ne 0 ]; then
        error "Update failed."
    else
        info "Update succeeded."
    fi

    jobs -p | xargs kill -- 2> /dev/null
    wait 2> /dev/null

    rm -rf "${TEMP_DIR}"

    release_process_lock
}

get_permission_to_stop_task_engine() {
    if [ ! -t 2 ]; then
        # Normally, we would want to be conservative and throw an error
        # if we need to prompt the user and they are not at their terminal,
        # but to not break TARS, we will just throw a warning and continue.
        warn "Assuming you are OK with the task engine being stopped."
        return 0
    fi

    if [ "${YES_MODE}" -eq 1 ]; then
        return 0
    fi

    cat << EOF >&2
#######################################################################
#                                                                     #
#                              ATTENTION                              #
#                                                                     #
#######################################################################

The task engine is running.  We will need to stop it and restart it
after programming.

Are you sure you want to continue?

Use the -y flag next time to skip this prompt.

EOF
    while :; do
        read -erp "Please enter 'continue' or 'abort': " selection < /dev/tty
        selection="$(echo "${selection}" | xargs | tr '[:upper:]' '[:lower:]')"
        case "${selection}" in
        continue)
            return 0
            break
            ;;
        abort)
            warn "Aborting update."
            return 1
            ;;
        esac
    done

    error "Couldn't get permission to stop the task engine."
    return 1
}

ensure_task_engine_stopped() {
    if /etc/init.d/task_engine status > /dev/null 2>&1; then
        get_permission_to_stop_task_engine || return 1

        info "Stopping task engine."
        NEEDS_TASK_ENGINE_STOP_START=1
        /etc/init.d/task_engine stop > /dev/null 2>&1
    fi

    return 0
}

REV_FILE="${FL_USER_CALIBRATION}/mobo-rev"
REV_FILE_LEGACY="/tmp/mobo-rev"

write_rev_files() {
    local hw_rev_name="$1"; shift

    if [ "$#" -eq 0 ]; then
        set -- "${REV_FILE}" "${REV_FILE_LEGACY}"
    fi

    for file in "$@"; do
        # If the file is on the data partition, only try to write it out
        # if the data partition is actually there.
        case "${file}" in
        "${FL_DATA}"*)
            if ! mountpoint -q "${FL_DATA}"; then
                continue
            fi
            ;;
        esac

        if [ "$(cat "${file}" 2> /dev/null)" != "${hw_rev_name}" ]; then
            mkdir -p "$(dirname "${file}")"
            echo "${hw_rev_name}" > "${file}"
        fi
    done

    sync
}

read_verify_write_rev_files() {
    local file file_content

    if [ "$#" -eq 0 ]; then
        set -- "${REV_FILE}" "${REV_FILE_LEGACY}"
    fi

    for file in "$@"; do
        file_content="$(cat "${file}" 2> /dev/null)"
        case "${file_content}" in
        rev-[a-z])
            write_rev_files "${file_content}" "$@"
            echo "${file_content}"
            return 0
            ;;
        esac
    done

    return 1
}

get_hw_rev_name_from_emmc() {
    read_verify_write_rev_files "$@"
}

UID_FILE="${FL_USER_CALIBRATION}/mobo-uid"
UID_FILE_LEGACY="/tmp/mobo-uid"

write_uid_files() {
    local hw_uid="$1"; shift

    if [ "$#" -eq 0 ]; then
        set -- "${UID_FILE}" "${UID_FILE_LEGACY}"
    fi

    for file in "$@"; do
        # If the file is on the data partition, only try to write it out
        # if the data partition is actually there.
        case "${file}" in
        "${FL_DATA}"*)
            if ! mountpoint -q "${FL_DATA}"; then
                continue
            fi
            ;;
        esac

        if [ "$(cat "${file}" 2> /dev/null)" != "${hw_uid}" ]; then
            mkdir -p "$(dirname "${file}")"
            echo "${hw_uid}" > "${file}"
        fi
    done

    sync
}

read_verify_write_uid_files() {
    local file file_content

    if [ "$#" -eq 0 ]; then
        set -- "${UID_FILE}" "${UID_FILE_LEGACY}"
    fi

    for file in "$@"; do
        file_content="$(cat "${file}" 2> /dev/null)"
        case "${file_content}" in
        [0-9A-F]*[0-9A-F])
            write_uid_files "${file_content}" "$@"
            echo "${file_content}"
            return 0
            ;;
        esac
    done

    return 1
}

get_hw_uid_from_emmc() {
    read_verify_write_uid_files "$@"
}

get_hw_info_from_emmc() {
    local status=0

    get_hw_rev_name_from_emmc "$@"
    : "$((status = status | "$?"))"

    get_hw_uid_from_emmc "$@"
    : "$((status = status | "$?"))"

    return "${status}"
}

# Lifted from sdphost src/blfwk/SDPCommand.h:
NXP_SUCCESS="$((0x0))"
NXP_HAB_ENABLED="$((0x12343412))"
NXP_HAB_DISABLED="$((0x56787856))"
NXP_WRITE_COMPLETE="$((0x128a8a12))"
NXP_WRITE_FILE_COMPLETE="$((0x88888888))"
NXP_HAB_STATUS_FAILURE="$((0x33333333))"
NXP_HAB_STATUS_WARNING="$((0x69696969))"
NXP_HAB_STATUS_SUCCESS="$((0xf0f0f0f0))"
NXP_RE_ENUM_ACK="$((0x89232389))"
NXP_STATUS_NO_RESPONSE="$((10004))"
NXP_OK_ACK="$((0x900dd009))"

run_nxp_flashing_utility() {
    local utility="$1"; shift

    # The --timeout flag seems to not work, so use util-linux timeout.
    if ! { timeout 1m "${utility}" --port /dev/ttyS8 "$@" & wait "$!"; }; then
        error "NXP command failed or timed out."
        return 1
    fi

    return 0
}

check_nxp_flashing_utility_json() {
    local input junk json expected_status_value

    # The NXP commands may contain some junk before the JSON.
    input="$(cat)"
    junk="$(echo "${input}" | sed -n '/^{/q;p')"
    json="$(echo "${input}" | sed -n '/^{/,$p' | jq -c . 2> /dev/null)"

    # Re-echo the input so the caller can still access it.
    if [ -n "${junk}" ]; then
        echo "${junk}"
    fi
    if [ -n "${json}" ]; then
        echo "${json}"
    fi

    if [ -z "${json}" ]; then
        error "NXP command output does not contain valid JSON."
        return 1
    fi

    for expected_status_value in "$@"; do
        if echo "${json}" | jq -re ".status.value == ${expected_status_value}" > /dev/null; then
            return 0
        fi
    done

    error "NXP command status value is not any of: $*"
    return 1
}

run_blhost() {
    run_nxp_flashing_utility blhost "$@"
}

run_sdphost() {
    run_nxp_flashing_utility sdphost "$@"
}

run_blhost_with_checked_json() {
    run_blhost --json "$@" | check_nxp_flashing_utility_json "${NXP_SUCCESS}"
}

run_sdphost_with_checked_json() {
    # sdphost has a colorful selection of "success" responses.
    run_sdphost --json "$@" | check_nxp_flashing_utility_json \
        "${NXP_SUCCESS}" \
        "${NXP_HAB_ENABLED}" \
        "${NXP_HAB_DISABLED}" \
        "${NXP_WRITE_COMPLETE}" \
        "${NXP_WRITE_FILE_COMPLETE}" \
        "${NXP_HAB_STATUS_WARNING}" \
        "${NXP_HAB_STATUS_SUCCESS}" \
        "${NXP_RE_ENUM_ACK}" \
        "${NXP_OK_ACK}" \
        ;
}

read_register() {
    local register="$1"; shift
    local output value

    if ! output="$(run_blhost_with_checked_json -- read-memory "${register}" 4)"; then
        error "Could not read GPIO mapped at: ${register}"
        return 1
    fi

    value="$(echo "${output}" \
            | xargs \
            | sed -n 's/^\([0-9a-f]*\) \([0-9a-f]*\) \([0-9a-f]*\) \([0-9a-f]*\).*/\1 \2 \3 \4/p')"
    if [ -z "${value}" ]; then
        error "Could not parse bytes from: '${output}'"
        return 1
    fi

    echo "${value}"
    return 0
}

read_gpio() {
    local register="$1"; shift
    local pin="$1"; shift
    local output value

    output="$(read_register "${register}")" || return 1
    value="$(echo "${output}" \
            | xargs \
            | sed -n 's/^\([0-9a-f]*\) \([0-9a-f]*\) \([0-9a-f]*\) \([0-9a-f]*\).*/0x\4\3\2\1/p')"
    if [ -z "${value}" ]; then
        error "Could not parse GPIO value from: '${output}'"
        return 1
    fi

    echo "$(((value >> pin) & 1))"
    return 0
}

read_hw_rev() {
    local hw_rev0 hw_rev1 hw_rev2

    hw_rev0="$(read_gpio "${HW_REV0_REGISTER}" "${HW_REV0_PIN}")" || { error "Could not read HW_REV0."; return 1; }
    hw_rev1="$(read_gpio "${HW_REV1_REGISTER}" "${HW_REV1_PIN}")" || { error "Could not read HW_REV1."; return 1; }
    hw_rev2="$(read_gpio "${HW_REV2_REGISTER}" "${HW_REV2_PIN}")" || { error "Could not read HW_REV2."; return 1; }

    # echo "$(( (hw_rev0 << 0) | (hw_rev1 << 1) | (hw_rev2 << 2) ))"
    return 0
}

get_hw_rev_name_from_nxp_bootloader() {
    local hw_rev_int hw_rev_ascii hw_rev_name

    # hw_rev_int="$(read_hw_rev)" || { error "Could not get hardware revision."; return 1; }
    # hw_rev_ascii="$(awk "BEGIN{printf \"%c\n\", 0x61 + ${hw_rev_int}}")" || { error "Could not convert hardware revision to an ASCII letter."; return 1; }
    hw_rev_name="rev-b" # Hardcode to rev-b for clerk
    write_rev_files "${hw_rev_name}"
    echo "${hw_rev_name}"
    return 0
}

read_hw_uid() {
    local hw_uid0 hw_uid1

    hw_uid0="$(read_register "${HW_UID0_REGISTER}")" || { error "Could not read HW_UID0."; return 1; }
    hw_uid1="$(read_register "${HW_UID1_REGISTER}")" || { error "Could not read HW_UID1."; return 1; }

    echo "${hw_uid0}${hw_uid1}" | tr -d ' ' | tr 'a-f' 'A-F'
    return 0
}

get_hw_uid_from_nxp_bootloader() {
    local hw_uid

    # hw_uid="$(read_hw_uid)" || { error "Could not get hardware UID."; return 1; }
    # TODO get mcu hw uid back eventually
    hw_uid="1234567890ABCDEF" # Hardcode to a dummy UID for clerk
    write_uid_files "${hw_uid}"
    echo "${hw_uid}"
    return 0
}

get_hw_info_from_nxp_bootloader() {
    local status=0

    get_hw_rev_name_from_nxp_bootloader "$@"
    : "$((status = status | "$?"))"

    get_hw_uid_from_nxp_bootloader "$@"
    : "$((status = status | "$?"))"

    return "${status}"
}

ASSETS_DIR="/lib/firmware"
KEY_OR_BIN_FILE=""

find_first_file_in_list() {
    local file

    file="$(ls -U1 "$@" 2> /dev/null | head -n1)"

    if [ ! -f "${file}" ]; then
        error "Could not find any of the files $*."
        return 1
    fi

    echo "${file}"
    return 0
}

find_firmware_file() {
    local hw_rev_name default_signed_bin default_unsigned_bin default_s19

    if [ -z "${KEY_OR_BIN_FILE}" ]; then
        hw_rev_name="$(get_hw_rev_name_from_nxp_bootloader)" || { error "Could not determine firmware file to flash."; return 1; }
        get_hw_uid_from_nxp_bootloader > /dev/null  # Take this opportunity to also record the HW UID to disk.
        default_signed_bin="${ASSETS_DIR}/${FW_PREFIX}-${hw_rev_name}-signed.bin"
        default_unsigned_bin="${ASSETS_DIR}/${FW_PREFIX}-${hw_rev_name}-unsigned.bin"
        default_s19="${ASSETS_DIR}/${FW_PREFIX}-${hw_rev_name}.s19"
        if ! KEY_OR_BIN_FILE="$(find_first_file_in_list "${default_signed_bin}" "${default_unsigned_bin}" "${default_s19}")"; then
            error "Could not find a suitable firmware file to flash."
        fi
    fi

    if [ ! -f "${KEY_OR_BIN_FILE}" ]; then
        error "Could not find firmware file ${KEY_OR_BIN_FILE}."
        return 1
    fi
}

reset_board_to_flashing() {
    ensure_task_engine_stopped || return 1

    info "Resetting board into flashing mode."
    NEEDS_RESET_MOBO=1
    gpioset -t 0 -c 1 10=1                      # Boot (GPIO1_B2) pull high for bootloader mode
    gpioset -t 0 -c 0 0=0                       # Rst (GPIO0_A0) pull low to cut power to the MCU
    sleep 0.3                                   # wait for power down
    gpioset -t 0 -c 0 0=1                       # Rst (GPIO0_A0) pull high to restore power to the MCU
    sleep 0.3                                   # wait for power up
    gpioset -t 0 -c 1 10=0                      # Boot (GPIO1_B2) pull low for normal mode

}

program_flashloader() {
    local signed_flashloader unsigned_flashloader ivt_flashloader flashloader write_address jump_address

    signed_flashloader="${ASSETS_DIR}/${FLASHLOADER_PREFIX}-flashloader-signed.bin"
    unsigned_flashloader="${ASSETS_DIR}/${FLASHLOADER_PREFIX}-flashloader-unsigned.bin"
    ivt_flashloader="${ASSETS_DIR}/mobo_ivt_flashloader.bin"
    if ! flashloader="$(find_first_file_in_list "${signed_flashloader}" "${unsigned_flashloader}" "${ivt_flashloader}")"; then
        error "Could not find a suitable flashloader to flash."
        return 1
    fi

    write_address="0x20208000"
    jump_address="0x20208400"

    info "Flashing flashloader file ${flashloader} to ${write_address}."
    run_sdphost_with_checked_json -- write-file "${write_address}" "${flashloader}" || return 1
    sleep 1

    info "Jumping to ${jump_address} in flashloader."
    run_sdphost_with_checked_json -- jump-address "${jump_address}" || return 1
    sleep 1
}

flash_bin_file() {
    info "Flashing firmware file ${KEY_OR_BIN_FILE}."
    # Generate 512 byte FCB from 32 bit word configuration
    run_blhost_with_checked_json -- fill-memory 0x20202000 4 0xC1000007 word || return 1
    sleep 1
    run_blhost_with_checked_json -- fill-memory 0x20202004 4 0x10000 word || return 1
    sleep 1
    run_blhost_with_checked_json -- configure-memory 9 0x20202000 || return 1
    sleep 1
    # Program generated FCB to the start of flash memory with 0xF000000F command
    run_blhost_with_checked_json -- flash-erase-region 0x60000000 320000 || return 1
    sleep 1
    run_blhost_with_checked_json -- fill-memory 0x20202000 4 0xF000000F word || return 1
    sleep 1
    run_blhost_with_checked_json -- configure-memory 9 0x20202000 || return 1
    sleep 1
    # Flash binary image
    run_blhost_with_checked_json -- write-memory 0x60001000 "${KEY_OR_BIN_FILE}" || return 1
    sleep 1

    return 0
}

flash_s19_file() {
    test -f "${KEY_OR_BIN_FILE}" || { error "Firmware file '${KEY_OR_BIN_FILE}' does not exist"; return 1; }
    test -s "${KEY_OR_BIN_FILE}" || { error "Firmware file '${KEY_OR_BIN_FILE}' is empty"; return 1; }
    file -L "${KEY_OR_BIN_FILE}" | grep -q 'Motorola S-Record' || { error "Firmware file '${KEY_OR_BIN_FILE}' is not an SREC file"; return 1; }

    info "Building ${FW_PREFIX}_nopadding.bin from ${KEY_OR_BIN_FILE}."
    elftosb -f imx -V -c "${ASSETS_DIR}/mobo-imx-flexspinor-normal-unsigned.bd" -o "${TEMP_DIR}/${FW_PREFIX}.bin" "${KEY_OR_BIN_FILE}" || return 1
    test -s "${TEMP_DIR}/${FW_PREFIX}_nopadding.bin" || { error "Error building bin from KEY_OR_BIN_FILE"; return 1; }

    info "Building ${FW_PREFIX}.sb from ${FW_PREFIX}_nopadding.bin."
    elftosb -f kinetis -V -c "${ASSETS_DIR}/mobo_program_flexspinor_image_qspinor.bd" -o "${TEMP_DIR}/${FW_PREFIX}.sb" "${TEMP_DIR}/${FW_PREFIX}_nopadding.bin" || return 1
    test -s "${TEMP_DIR}/${FW_PREFIX}.sb" || { error "Error building sb from bin"; return 1; }

    info "Flashing ${FW_PREFIX}.sb."
    # run_blhost_with_checked_json -- fill-memory 0x20202000 4 0xc1000007 word || return 1
    # sleep 1
    # run_blhost_with_checked_json -- fill-memory 0x20202004 4 0x10000 word || return 1
    # sleep 1
    # run_blhost_with_checked_json -- configure-memory 9 0x20202000 || return 1
    # sleep 1
    run_blhost_with_checked_json -- receive-sb-file "${TEMP_DIR}/${FW_PREFIX}.sb" || return 1
    sleep 1

    return 0
}

gas_it_up() {
    local output

    if [ "${CHECK_REV_MODE}" -eq 1 ] && [ "${FORCE_MODE}" -eq 0 ]; then
        if output="$(get_hw_info_from_emmc 2> /dev/null)"; then
            echo "${output}"
            return 0
        fi

        info "Board hardware info is not cached on disk; retrieving from NXP bootloader."
    fi

    reset_board_to_flashing || return 1
    program_flashloader || return 1

    if [ "${CHECK_REV_MODE}" -eq 1 ]; then
        get_hw_info_from_nxp_bootloader
        return
    fi

    find_firmware_file || return 1

    case "${KEY_OR_BIN_FILE}" in
    *.bin) flash_bin_file || return 1;;
    *.s19) flash_s19_file || return 1;;
    *) error "Don't know how to flash file ${KEY_OR_BIN_FILE}."; return 1;;
    esac

    return 0
}

gas_it_up_with_retries() {
    gas_it_up \
        || { warn "Retrying (1/3)"; sleep 1; gas_it_up; } \
        || { warn "Retrying (2/3)"; sleep 1; gas_it_up; } \
        || { warn "Retrying (3/3)"; sleep 1; gas_it_up; } \
        ;
}

HW_OCOTP_SW_GP2_0=0x29
HW_OCOTP_SW_GP2_1=0x2A
HW_OCOTP_SW_GP2_2=0x2B
HW_OCOTP_SW_GP2_3=0x2C

HW_OCOTP_LOCK=0x00
LOCK_GP2_RW=00A00000

gas_up_the_aes_key() {
    reset_board_to_flashing || return 1
    program_flashloader || return 1

    info "Writing AES key to SW_GP2 fuses"
    # Break key into 4 32 bit little-endian hex chunks
    AES_KEY_0="$(xxd -e ${KEY_OR_BIN_FILE} | cut -d ' ' -f2)" || return 1
    AES_KEY_1="$(xxd -e ${KEY_OR_BIN_FILE} | cut -d ' ' -f3)" || return 1
    AES_KEY_2="$(xxd -e ${KEY_OR_BIN_FILE} | cut -d ' ' -f4)" || return 1
    AES_KEY_3="$(xxd -e ${KEY_OR_BIN_FILE} | cut -d ' ' -f5)" || return 1

    # Write key to SW_GP2 fuses
    run_blhost_with_checked_json -- efuse-program-once ${HW_OCOTP_SW_GP2_0} ${AES_KEY_0} || return 1
    run_blhost_with_checked_json -- efuse-program-once ${HW_OCOTP_SW_GP2_1} ${AES_KEY_1} || return 1
    run_blhost_with_checked_json -- efuse-program-once ${HW_OCOTP_SW_GP2_2} ${AES_KEY_2} || return 1
    run_blhost_with_checked_json -- efuse-program-once ${HW_OCOTP_SW_GP2_3} ${AES_KEY_3} || return 1

    info "R/W locking AES key"
    run_blhost_with_checked_json -- efuse-program-once ${HW_OCOTP_LOCK} ${LOCK_GP2_RW} || return 1
    return 0
}

HW_OCOTP_SRK_0=0x18
HW_OCOTP_SRK_1=0x19
HW_OCOTP_SRK_2=0x1A
HW_OCOTP_SRK_3=0x1B
HW_OCOTP_SRK_4=0x1C
HW_OCOTP_SRK_5=0x1D
HW_OCOTP_SRK_6=0x1E
HW_OCOTP_SRK_7=0x1F

gas_up_the_srk() {
    reset_board_to_flashing || return 1
    program_flashloader || return 1

    info "Writing Public Super Root Key (SRK) Hash to fuses"
    # Break hash into x8 32 bit little-endian hex chunks
    SRK_0="$(xxd -ps -s 0 -l 4 ${KEY_OR_BIN_FILE} | tac -rs .. | echo "$(tr -d '\n')")" || return 1
    SRK_1="$(xxd -ps -s 4 -l 4 ${KEY_OR_BIN_FILE} | tac -rs .. | echo "$(tr -d '\n')")" || return 1
    SRK_2="$(xxd -ps -s 8 -l 4 ${KEY_OR_BIN_FILE} | tac -rs .. | echo "$(tr -d '\n')")" || return 1
    SRK_3="$(xxd -ps -s 12 -l 4 ${KEY_OR_BIN_FILE} | tac -rs .. | echo "$(tr -d '\n')")" || return 1
    SRK_4="$(xxd -ps -s 16 -l 4 ${KEY_OR_BIN_FILE} | tac -rs .. | echo "$(tr -d '\n')")" || return 1
    SRK_5="$(xxd -ps -s 20 -l 4 ${KEY_OR_BIN_FILE} | tac -rs .. | echo "$(tr -d '\n')")" || return 1
    SRK_6="$(xxd -ps -s 24 -l 4 ${KEY_OR_BIN_FILE} | tac -rs .. | echo "$(tr -d '\n')")" || return 1
    SRK_7="$(xxd -ps -s 28 -l 4 ${KEY_OR_BIN_FILE} | tac -rs .. | echo "$(tr -d '\n')")" || return 1

    # Write SRK hash to SRK fuses
    run_blhost_with_checked_json -- efuse-program-once ${HW_OCOTP_SRK_0} ${SRK_0} || return 1
    run_blhost_with_checked_json -- efuse-program-once ${HW_OCOTP_SRK_1} ${SRK_1} || return 1
    run_blhost_with_checked_json -- efuse-program-once ${HW_OCOTP_SRK_2} ${SRK_2} || return 1
    run_blhost_with_checked_json -- efuse-program-once ${HW_OCOTP_SRK_3} ${SRK_3} || return 1
    run_blhost_with_checked_json -- efuse-program-once ${HW_OCOTP_SRK_4} ${SRK_4} || return 1
    run_blhost_with_checked_json -- efuse-program-once ${HW_OCOTP_SRK_5} ${SRK_5} || return 1
    run_blhost_with_checked_json -- efuse-program-once ${HW_OCOTP_SRK_6} ${SRK_6} || return 1
    run_blhost_with_checked_json -- efuse-program-once ${HW_OCOTP_SRK_7} ${SRK_7} || return 1
    return 0
}

HW_OCOTP_BOOT_CONFIG_0=0x05
HW_OCOTP_BOOT_CONFIG_1=0x06
HW_OCOTP_BOOT_CONFIG_2=0x07

USE_SECURE_BOOT=00000002

gas_up_the_security() {
    reset_board_to_flashing || return 1
    program_flashloader || return 1

    info "Burning MCU fuses to force secure booting"
    run_blhost_with_checked_json -- efuse-program-once ${HW_OCOTP_BOOT_CONFIG_1} ${USE_SECURE_BOOT} || return 1
}

gas_up_the_key_check() {
    local json got_bits expected_bits masked bits
    reset_board_to_flashing || return 1
    program_flashloader || return 1

    info "Checking if AES key is locked. This indicates it is present. Returns 0 if unlocked, 1 if err, and 3 if locked"
    json=$(run_blhost_with_checked_json -- efuse-read-once ${HW_OCOTP_LOCK} || return 1)
    echo "${json}"

    got_bits=$(echo "${json}" | jq ".response.[1]")
    expected_bits=$((16#${LOCK_GP2_RW}))
    masked_bits=$((${got_bits} & ${expected_bits}))

    if [ "${masked_bits}" -eq "${expected_bits}" ]; then
        warn "The AES key is locked"
        return 3
    else
        info "The AES key is unlocked"
        return 0
    fi
}

gas_up_the_lock_check() {
    local json
    reset_board_to_flashing || return 1
    program_flashloader || return 1

    info "Checking if MCU is locked into secure booting. This indicates the SRK is present. Returns 0 if unlocked, 1 if err, and 3 if locked"
    json=$(run_blhost_with_checked_json -- efuse-read-once ${HW_OCOTP_BOOT_CONFIG_1} || return 1)
    echo "${json}"

    got_bits=$(echo "${json}" | jq ".response.[1]")
    expected_bits=$((16#${USE_SECURE_BOOT}))
    masked_bits=$((${got_bits} & ${expected_bits}))

    if [ "${masked_bits}" -eq "${expected_bits}" ]; then
        warn "Secure boot is locked"
        return 3
    else
        info "Secure boot is unlocked"
        return 0
    fi
}

parse_args() {
    while [ "$#" -gt 0 ]; do
        case "$1" in
        -y | --yes) YES_MODE=1;;
        -f | --force) FORCE_MODE=1;;
        -k | --key) KEY_PROGRAMMING_MODE=1;;
        -s | --srk) SRK_PROGRAMMING_MODE=1;;
        -l | --lock) SECURITY_LOCK_MODE=1;;
        -c | --check-key) CHECK_KEY_MODE=1;;
        -p | --check-lock) CHECK_LOCK_MODE=1;;
        -r | --check-rev) CHECK_REV_MODE=1;;
        -h | --help) long_help; exit 0;;
        -*) short_help "Unhandled option: '$1'"; return 1;;
        *)
            if [ -n "${KEY_OR_BIN_FILE}" ]; then
                short_help "Too many firmware binaries or key binaries specified."
                return 1
            fi
            KEY_OR_BIN_FILE="$1"
            ;;
        esac
        shift
    done

    if [ "${KEY_PROGRAMMING_MODE}" -eq 1 ] && [ "${SRK_PROGRAMMING_MODE}" -eq 1 ]; then
        short_help "Cannot program AES key and SRK with same command."
        return 1
    fi
    return 0
}

main() {
    parse_args "$@" || return 1
    on_enter || return 1
    if [ "${KEY_PROGRAMMING_MODE}" -eq 1 ]; then
        gas_up_the_aes_key || return 1
    elif [ "${SRK_PROGRAMMING_MODE}" -eq 1 ]; then
        gas_up_the_srk || return 1
    elif [ "${SECURITY_LOCK_MODE}" -eq 1 ]; then
        gas_up_the_security || return 1
    elif [ "${CHECK_KEY_MODE}" -eq 1 ]; then
        gas_up_the_key_check
    elif [ "${CHECK_LOCK_MODE}" -eq 1 ]; then
        gas_up_the_lock_check
    else
        gas_it_up_with_retries || return 1
    fi
}

main "$@"
