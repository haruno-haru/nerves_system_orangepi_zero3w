ORANGEPI_VIPLITE_VERSION = 2.0.3.2-dbb47d7342b5
ORANGEPI_VIPLITE_SITE = $(NERVES_DEFCONFIG_DIR)/.local-viplite-assets
ORANGEPI_VIPLITE_SITE_METHOD = local
ORANGEPI_VIPLITE_LICENSE = Unknown (vendor binaries)
ORANGEPI_VIPLITE_REDISTRIBUTE = NO
ORANGEPI_VIPLITE_DEPENDENCIES = host-python3

define ORANGEPI_VIPLITE_BUILD_CMDS
	$(HOST_DIR)/bin/python3 $(NERVES_DEFCONFIG_DIR)/scripts/import-viplite-assets.py \
		--check --destination $(@D) --sysroot $(TARGET_DIR) --readelf $(TARGET_READELF)
endef

define ORANGEPI_VIPLITE_INSTALL_TARGET_CMDS
	$(INSTALL) -D -m 0644 $(@D)/rootfs/usr/lib/libNBGlinker.so $(TARGET_DIR)/usr/lib/libNBGlinker.so
	$(INSTALL) -D -m 0644 $(@D)/rootfs/usr/lib/libVIPhal.so $(TARGET_DIR)/usr/lib/libVIPhal.so
	$(INSTALL) -D -m 0755 $(@D)/rootfs/usr/bin/vpm_run $(TARGET_DIR)/usr/bin/vpm_run
endef

$(eval $(generic-package))
