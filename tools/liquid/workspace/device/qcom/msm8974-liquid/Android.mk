LOCAL_PATH := $(call my-dir)

ifneq ($(filter msm8974-liquid,$(TARGET_DEVICE)),)
include $(call all-makefiles-under,$(LOCAL_PATH))
endif
