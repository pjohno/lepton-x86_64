# shellcheck shell=bash
# SPDX-License-Identifier: MIT
# Call as a standalone command, never under if/!/&&/||: those contexts disable
# errexit inside Bash functions, even in a subshell that sets -e again.
# Isolate state; observable results must be files/output, not shell variables.
assert_status() {
    local expected="$1" actual errors
    shift
    errors="$(mktemp)"
    set +e
    (
        set -Eeuo pipefail
        # A refusal must come from the callable's return, not an intermediate
        # failed command that happens to have the same exit status.
        trap 'if [[ "${FUNCNAME[0]}" != assert_status && "$BASH_COMMAND" != return\ * && "$BASH_COMMAND" != \(\ * ]]; then
                  printf "Unexpected failure: %s\n" "$BASH_COMMAND" >> "$errors"
              fi' ERR
        # ERR/errexit are disabled inside production conditionals too. Missing
        # dependencies there still invalidate the test, even if it returns 1.
        command_not_found_handle() {
            printf 'Missing command: %s\n' "$*" >> "$errors"
            return 127
        }
        "$@"
    )
    actual=$?
    set -e
    if [[ -s "$errors" ]]; then
        cat "$errors" >&2
        rm -f -- "$errors"
        exit 1
    fi
    rm -f -- "$errors"
    if [[ "$actual" != "$expected" ]]; then
        printf 'FAIL: expected status %s, got %s: %s\n' "$expected" "$actual" "$*" >&2
        exit 1
    fi
}
