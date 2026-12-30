#
# Copyright (C) 2024 The LineageOS Project
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#      http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#

DEVICE_PATH := device/qcom/msm8974-liquid

# Architecture
TARGET_ARCH := arm
TARGET_ARCH_VARIANT := armv7-a-neon
TARGET_CPU_ABI := armeabi-v7a
TARGET_CPU_ABI2 := armeabi
TARGET_CPU_VARIANT := krait
TARGET_CPU_SMP := true
TARGET_2ND_ARCH :=
ARCH_ARM_HAVE_TLS_REGISTER := true

TARGET_BOARD_PLATFORM := msm8974
TARGET_BOOTLOADER_BOARD_NAME := MSM8974
TARGET_BOARD_INFO_FILE := $(DEVICE_PATH)/board-info.txt

# Assert
TARGET_OTA_ASSERT_DEVICE := msm8974-liquid,msm8974,LIQUID

# Bootloader / kernel
BOARD_KERNEL_CMDLINE := console=ttyHSL0,115200,n8 androidboot.hardware=qcom user_debug=31 msm_rtb.filter=0x37 ehci-hcd.park=3
BOARD_KERNEL_BASE := 0x00000000
BOARD_KERNEL_PAGESIZE := 2048
BOARD_KERNEL_IMAGE_NAME := zImage
BOARD_KERNEL_SEPARATED_DT := true
BOARD_MKBOOTIMG_ARGS := --kernel_offset 0x00008000 --ramdisk_offset 0x02000000 --tags_offset 0x01e00000 --second_offset 0x00f00000
TARGET_KERNEL_CONFIG := msm8974_defconfig
TARGET_KERNEL_SOURCE := kernel/msm8974
TARGET_KERNEL_ARCH := arm
TARGET_KERNEL_HEADER_ARCH := arm
BOARD_USES_LEGACY_MTD := false

# Recovery
BOARD_RECOVERYIMAGE_PARTITION_SIZE := 16777216
BOARD_BOOTIMAGE_PARTITION_SIZE := 16777216
TARGET_RECOVERY_PIXEL_FORMAT := RGBX_8888
TARGET_RECOVERY_FSTAB := $(DEVICE_PATH)/rootdir/etc/fstab.qcom
TARGET_RECOVERY_DEVICE_DIRS += $(DEVICE_PATH)
BOARD_HAS_NO_SELECT_BUTTON := true
BOARD_HAS_LARGE_FILESYSTEM := true
TARGET_RECOVERY_DENSITY := xhdpi
TARGET_RECOVERY_UI_MARGIN_HEIGHT := 120
TARGET_RECOVERY_UI_LIB := librecovery_ui_qcom

# Partitions (measured from the new GPT built by tools/gpt_repartition.py)
TARGET_USERIMAGES_USE_EXT4 := true
TARGET_USERIMAGES_USE_F2FS := true
BOARD_FLASH_BLOCK_SIZE := 131072

BOARD_SYSTEMIMAGE_PARTITION_SIZE := 3221225472
BOARD_SYSTEMIMAGE_FILE_SYSTEM_TYPE := ext4
BOARD_USERDATAIMAGE_PARTITION_SIZE := 27492063744
BOARD_USERDATAIMAGE_FILE_SYSTEM_TYPE := ext4
BOARD_CACHEIMAGE_PARTITION_SIZE := 33554432
BOARD_CACHEIMAGE_FILE_SYSTEM_TYPE := ext4
BOARD_PERSISTIMAGE_PARTITION_SIZE := 33554432
BOARD_PERSISTIMAGE_FILE_SYSTEM_TYPE := ext4

# No dedicated vendor partition: everything lives in /system
BOARD_USES_VENDORIMAGE := false
TARGET_COPY_OUT_VENDOR := system/vendor
TARGET_COPY_OUT_ODM := system/vendor
BOARD_USES_SYSTEM_EXTIMAGE := false
TARGET_COPY_OUT_PRODUCT := system/product
TARGET_COPY_OUT_SYSTEM_EXT := system/system_ext

# Android 13 needs a writable /data that is mounted by fs_mgr; the vendor
# tree is not on its own partition so we must not set up a dynamic Super
# partition.
BOARD_SUPER_PARTITION_SIZE :=
BOARD_USES_METADATA_PARTITION := false
BOARD_ROOT_EXTRA_FOLDERS := firmware firmware-modem persist

# SELinux
# Android 12 uses API 30 vendor compatibility data supplied by the klte-derived vendor layer.
BOARD_PLATFORM_SEPOLICY_VERSION := 30.0
BOARD_VNDK_VERSION := 30

# Bluetooth
BOARD_HAVE_BLUETOOTH := true
BOARD_HAVE_BLUETOOTH_QCOM := true
BOARD_BLUETOOTH_BDROID_BUILDCFG_INCLUDE_DIR := $(DEVICE_PATH)/bluetooth
BOARD_BLUEDROID_VENDOR_CONF := $(DEVICE_PATH)/bluetooth/vnd_msm8974.txt

# Wifi
BOARD_WLAN_DEVICE := qcwcn
WPA_SUPPLICANT_VERSION := VER_0_8_X
BOARD_WPA_SUPPLICANT_DRIVER := NL80211
BOARD_HOSTAPD_DRIVER := NL80211
WIFI_DRIVER_DEFAULT := qca_cld
BOARD_HAS_QCOM_WLAN := true
BOARD_HAS_QCOM_WLAN_SDK := true
BOARD_HOSTAPD_PRIVATE_LIB := lib_driver_cmd_qcwcn
BOARD_WPA_SUPPLICANT_PRIVATE_LIB := lib_driver_cmd_qcwcn
WIFI_DRIVER_MODULE_PATH := "/system/lib/modules/wlan.ko"
WIFI_DRIVER_MODULE_NAME := "wlan"

# Graphics
BOARD_USES_ADRENO := true
TARGET_USES_ION := true
TARGET_USES_NEW_ION_API := true
USE_DEVICE_SPECIFIC_ADRENO := true
USE_DEVICE_SPECIFIC_LIBQCOMUTILS := true
USE_DEVICE_SPECIFIC_GRALLOC := true
MAX_EGL_CACHE_SIZE := 4194304

# Display: MDSS eDP 1920x1080
TARGET_SCREEN_HEIGHT := 1920
TARGET_SCREEN_WIDTH := 1080
TARGET_USES_GRALLOC1 := true
TARGET_USES_HWC2 := false

# Audio
BOARD_USES_ALSA_AUDIO := true
USE_XML_AUDIO_POLICY_CONF := 1
AUDIO_FEATURE_ENABLED_MULTI_VOICE_SESSIONS := true

# Camera
USE_DEVICE_SPECIFIC_CAMERA := true
BOARD_QTI_CAMERA_32BIT_ONLY := true
TARGET_USES_MEDIA_EXTENSIONS := true

# GPS
BOARD_VENDOR_QCOM_GPS_LOC_API_HARDWARE := default

# RIL
BOARD_PROVIDES_LIBRIL := false
TARGET_USES_OLD_MNC_FORMAT := true

# USB
TARGET_USES_HARDWARE_USB := true

# Shims: Android 13 dropped libstdc++, the msm8974 blobs still need it
TARGET_LD_SHIM_LIBS += \
    /system/vendor/lib/libNimsWrap.so|libstdc++.so \
    /system/vendor/lib/libqc-opt.so|libstdc++.so

# Init
TARGET_INIT_VENDOR_LIB := libinit_msm8974
TARGET_RECOVERY_DEVICE_MODULES := libinit_msm8974

# Verified boot is not available on this unlocked aboot
BOARD_AVB_ENABLE := false
BOARD_BOOTIMAGE_USE_EXT2 := false

# Java
TARGET_USES_HARDWARE_LEGACY := true

# Misc
TARGET_NO_BOOTANIMATION := false
BOARD_NO_SECURE_DISCARD := true

include vendor/qcom/msm8974-liquid/BoardConfigVendor.mk
