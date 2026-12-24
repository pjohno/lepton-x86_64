# SPDX-License-Identifier: Apache-2.0
# Build ARM64 native-bridge variants against the Lepton API-34 board.
include device/waydroid/waydroid/lepton_x86_64/BoardConfig.mk

TARGET_NATIVE_BRIDGE_ARCH := arm64
TARGET_NATIVE_BRIDGE_ARCH_VARIANT := armv8-a
TARGET_NATIVE_BRIDGE_CPU_VARIANT := generic
TARGET_NATIVE_BRIDGE_ABI := arm64-v8a
