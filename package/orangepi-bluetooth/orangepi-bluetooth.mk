ORANGEPI_BLUEZ_PATCH_DIR = $(NERVES_DEFCONFIG_DIR)/package/orangepi-bluetooth
BLUEZ5_UTILS_PATCH += \
	file+file://$(ORANGEPI_BLUEZ_PATCH_DIR)/0001-bluez-5.86-print-noninteractive-output.patch \
	file+file://$(ORANGEPI_BLUEZ_PATCH_DIR)/0002-bluez-5.86-preserve-global-monitor-records.patch \
	file+file://$(ORANGEPI_BLUEZ_PATCH_DIR)/0003-bluez-5.86-accept-all-phy-arguments.patch
BLUEZ5_UTILS_HASH_FILES += $(ORANGEPI_BLUEZ_PATCH_DIR)/bluez5_utils.hash

ifeq ($(BR2_PACKAGE_BLUEZ5_UTILS_CLIENT)$(BR2_PACKAGE_BLUEZ5_UTILS_TOOLS)$(BR2_PACKAGE_BLUEZ5_UTILS_DEPRECATED),yyy)
define ORANGEPI_BLUETOOTH_INSTALL_TOOLS
	$(INSTALL) -D -m 0755 $(@D)/tools/btmgmt $(TARGET_DIR)/usr/bin/btmgmt
	$(INSTALL) -D -m 0755 $(NERVES_DEFCONFIG_DIR)/package/orangepi-bluetooth/orangepi-bluetooth $(TARGET_DIR)/usr/sbin/orangepi-bluetooth
endef
BLUEZ5_UTILS_POST_INSTALL_TARGET_HOOKS += ORANGEPI_BLUETOOTH_INSTALL_TOOLS
endif
