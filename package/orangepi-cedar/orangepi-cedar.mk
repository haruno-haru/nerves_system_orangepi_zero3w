ORANGEPI_CEDAR_VERSION = 2.0.0-dbb47d7342b5
ORANGEPI_CEDAR_SITE = $(NERVES_DEFCONFIG_DIR)/.local-cedar-assets
ORANGEPI_CEDAR_SITE_METHOD = local
ORANGEPI_CEDAR_LICENSE = Unknown (vendor binaries and headers)
ORANGEPI_CEDAR_REDISTRIBUTE = NO
ORANGEPI_CEDAR_INSTALL_STAGING = YES
ORANGEPI_CEDAR_DEPENDENCIES = host-python3

define ORANGEPI_CEDAR_BUILD_CMDS
	$(HOST_DIR)/bin/python3 $(NERVES_DEFCONFIG_DIR)/scripts/import-cedar-assets.py \
		--check --destination $(@D)
endef

define ORANGEPI_CEDAR_INSTALL_STAGING_CMDS
	mkdir -p $(STAGING_DIR)/usr/lib
	cp -a $(@D)/rootfs/usr/lib/. $(STAGING_DIR)/usr/lib/
	cp -a $(@D)/staging/. $(STAGING_DIR)/
endef

define ORANGEPI_CEDAR_INSTALL_TARGET_CMDS
	cp -a $(@D)/rootfs/. $(TARGET_DIR)/
endef

$(eval $(generic-package))
