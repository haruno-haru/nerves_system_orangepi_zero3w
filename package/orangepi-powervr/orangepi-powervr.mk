ORANGEPI_POWERVR_VERSION = 24.2.6603887
ORANGEPI_POWERVR_SITE = $(NERVES_DEFCONFIG_DIR)/.local-powervr-assets
ORANGEPI_POWERVR_SITE_METHOD = local
ORANGEPI_POWERVR_LICENSE = Unknown (vendor binaries), MIT (gbm.h)
ORANGEPI_POWERVR_LICENSE_FILES = staging/usr/include/gbm.h
ORANGEPI_POWERVR_REDISTRIBUTE = NO
ORANGEPI_POWERVR_INSTALL_STAGING = YES
ORANGEPI_POWERVR_PROVIDES = libegl libgles libgbm libopencl
ORANGEPI_POWERVR_DEPENDENCIES = host-python3 mesa3d-headers opencl-icd-loader \
	libdrm libudev expat zlib libxcb xlib_libX11 xlib_libxshmfence

define ORANGEPI_POWERVR_BUILD_CMDS
	$(HOST_DIR)/bin/python3 $(NERVES_DEFCONFIG_DIR)/scripts/import-powervr-assets.py \
		--check --destination $(@D)
endef

define ORANGEPI_POWERVR_INSTALL_STAGING_CMDS
	mkdir -p $(STAGING_DIR)/usr
	cp -a $(@D)/rootfs/usr/. $(STAGING_DIR)/usr/
	cp -a $(@D)/staging/. $(STAGING_DIR)/
endef

define ORANGEPI_POWERVR_INSTALL_TARGET_CMDS
	cp -a $(@D)/rootfs/. $(TARGET_DIR)/
endef

$(eval $(generic-package))
