include $(sort $(wildcard $(NERVES_DEFCONFIG_DIR)/package/*/*.mk))
include $(NERVES_DEFCONFIG_DIR)/linux/integration.mk
