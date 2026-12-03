ifeq ($(BR2_LINUX_KERNEL),y)

LINUX_HASH_FILES += $(NERVES_DEFCONFIG_DIR)/linux/linux.hash
LINUX_DL_OPTS += --depth=1 --filter=blob:none
LINUX_MAKE_FLAGS += LOCALVERSION=

ORANGEPI_AIC_MODULES = \
	bsp/drivers/net/wireless/aic8800/aic8800_bsp/aic8800_bsp.ko \
	bsp/drivers/net/wireless/aic8800/aic8800_fdrv/aic8800_fdrv.ko

define ORANGEPI_VERIFY_KERNEL_INPUTS
	python3 $(NERVES_DEFCONFIG_DIR)/linux/verify-inputs.py --kernel-commit $(LINUX_VERSION)
endef
LINUX_PRE_PATCH_HOOKS += ORANGEPI_VERIFY_KERNEL_INPUTS

define ORANGEPI_RECORD_KERNEL_INPUTS
	python3 $(NERVES_DEFCONFIG_DIR)/linux/verify-inputs.py \
		--kernel-commit $(LINUX_VERSION) --record-applied $(@D)
endef
LINUX_POST_PATCH_HOOKS += ORANGEPI_RECORD_KERNEL_INPUTS

# Buildroot's default "all" target builds every enabled module.
define LINUX_BUILD_CMDS
	$(call KCONFIG_DISABLE_OPT,CONFIG_GCC_PLUGINS)
	$(LINUX_MAKE_ENV) $(BR2_MAKE) $(LINUX_MAKE_FLAGS) -C $(@D) $(LINUX_TARGET_NAME)
	$(LINUX_BUILD_DTB)
	$(LINUX_MAKE_ENV) $(BR2_MAKE) $(LINUX_MAKE_FLAGS) -C $(@D) $(ORANGEPI_AIC_MODULES)
	printf '%s\n' $(ORANGEPI_AIC_MODULES:.ko=.o) > $(@D)/modules.order
endef

define ORANGEPI_INSTALL_KERNEL_METADATA
	$(INSTALL) -m 0644 $(@D)/.nerves-source-inputs.json $(BINARIES_DIR)/kernel-source.json
	$(INSTALL) -m 0644 $(@D)/include/config/kernel.release $(BINARIES_DIR)/kernel.release
endef
LINUX_POST_INSTALL_IMAGES_HOOKS += ORANGEPI_INSTALL_KERNEL_METADATA

endif
