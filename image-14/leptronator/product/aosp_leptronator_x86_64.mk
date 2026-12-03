# SPDX-License-Identifier: Apache-2.0
# Module build for the ARM64 payload staged into the standard Android 14 image.
$(call inherit-product, device/waydroid/waydroid/lepton_x86_64/aosp_lepton_x86_64.mk)
$(call inherit-product, frameworks/libs/binary_translation/enable_arm64_to_x86_64.mk)

PRODUCT_DEVICE := leptronator_x86_64
PRODUCT_NAME := aosp_leptronator_x86_64
PRODUCT_MODEL := Lepton ARM64 native bridge
