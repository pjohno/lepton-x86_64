#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Add exactly the pinned payload product to a prepared Lepton board.
lepton_install_translator_product() {
    local source=$1 board=$2 target=$2/leptronator_x86_64 file
    local registration='PRODUCT_MAKEFILES += aosp_leptronator_x86_64:$(LOCAL_DIR)/leptronator_x86_64/aosp_leptronator_x86_64.mk'
    [[ -f "$board/AndroidProducts.mk" && ! -L "$board/AndroidProducts.mk" && ! -L "$target" ]] || return 1
    mkdir -p -- "$target" || return 1
    for file in aosp_leptronator_x86_64.mk BoardConfig.mk; do
        if [[ -e "$target/$file" || -L "$target/$file" ]]; then
            [[ ! -L "$target/$file" ]] && cmp -s -- "$source/$file" "$target/$file" || {
                printf 'Conflicting local product file: %s\n' "$target/$file" >&2
                return 1
            }
        else
            install -m 644 -- "$source/$file" "$target/$file" || return 1
        fi
    done
    if ! grep -Fxq -- "$registration" "$board/AndroidProducts.mk"; then
        printf '\n%s\n' "$registration" >> "$board/AndroidProducts.mk" || return 1
    fi
}
