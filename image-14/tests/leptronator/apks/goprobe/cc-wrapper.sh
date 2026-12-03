#!/bin/bash
# SPDX-License-Identifier: MIT
# cgo C compiler for the Go probe: AOSP clang with bionic headers. When linking,
# use only the libraries in $GOPROBE_LIBDIR (guest or platform libc/libdl/liblog).
set -u
args=(--target="$GOPROBE_TARGET"
      -isystem "$GOPROBE_TREE/bionic/libc/include"
      -isystem "$GOPROBE_TREE/bionic/libc/kernel/uapi"
      -isystem "$GOPROBE_TREE/bionic/libc/kernel/uapi/asm-$GOPROBE_ASM"
      -isystem "$GOPROBE_TREE/bionic/libc/kernel/android/uapi"
      -isystem "$GOPROBE_TREE/system/logging/liblog/include")
link=1
for a in "$@"; do case "$a" in -c|-E|-S|-M|-MM) link=0 ;; esac; done
if [[ $link == 1 ]]; then
    exec "$GOPROBE_CLANG" "${args[@]}" -nostdlib -fuse-ld=lld -L"$GOPROBE_LIBDIR" "$@" -lc -ldl
fi
exec "$GOPROBE_CLANG" "${args[@]}" "$@"
