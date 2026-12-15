ifeq ($(BR2_LINUX_KERNEL),y)

LINUX_HASH_FILES += $(NERVES_DEFCONFIG_DIR)/linux/linux.hash
LINUX_DL_OPTS += --depth=1 --filter=blob:none
LINUX_MAKE_FLAGS += LOCALVERSION=

define ORANGEPI_VERIFY_KERNEL_INPUTS
	python3 $(NERVES_DEFCONFIG_DIR)/linux/verify-inputs.py --kernel-commit $(LINUX_VERSION)
endef
LINUX_PRE_PATCH_HOOKS += ORANGEPI_VERIFY_KERNEL_INPUTS

define ORANGEPI_RECORD_KERNEL_INPUTS
	python3 $(NERVES_DEFCONFIG_DIR)/linux/verify-inputs.py \
		--kernel-commit $(LINUX_VERSION) --record-applied $(@D)
endef
LINUX_POST_PATCH_HOOKS += ORANGEPI_RECORD_KERNEL_INPUTS

define ORANGEPI_CHECK_KERNEL_CONFIG
	if grep -Eq '^CONFIG_(AW_)?REGULATOR_VIRTUAL_CONSUMER=' $(@D)/.config; then \
		echo 'Kernel config enables a test-only regulator virtual consumer' >&2; exit 1; \
	fi
endef
LINUX_POST_CONFIGURE_HOOKS += ORANGEPI_CHECK_KERNEL_CONFIG

ORANGEPI_GPU_OUTPUT = $(@D)/.nerves-gpu

define ORANGEPI_BUILD_GPU_MODULE
	$(LINUX_MAKE_ENV) $(BR2_MAKE) $(LINUX_MAKE_FLAGS) \
		-C $(@D)/bsp/modules/gpu \
		LICHEE_PLATFORM=linux LICHEE_ARCH=$(KERNEL_ARCH) \
		LICHEE_KERN_DIR=$(@D) LICHEE_TOOLCHAIN_PATH=$(HOST_DIR)/bin \
		LICHEE_CROSS_COMPILER=$(notdir $(TARGET_CROSS)) \
		OUT=$(ORANGEPI_GPU_OUTPUT) build
	test -s $(ORANGEPI_GPU_OUTPUT)/target_aarch64/kbuild/pvrsrvkm.ko
endef
LINUX_POST_BUILD_HOOKS += ORANGEPI_BUILD_GPU_MODULE

define ORANGEPI_INSTALL_GPU_MODULE
	$(LINUX_MAKE_ENV) $(BR2_MAKE1) $(LINUX_MAKE_FLAGS) -C $(@D) \
		M=$(ORANGEPI_GPU_OUTPUT)/target_aarch64/kbuild \
		INSTALL_MOD_DIR=extra/powervr modules_install
	printf '%s\n' extra/powervr/pvrsrvkm.ko >> \
		$(TARGET_DIR)/lib/modules/$$(cat $(@D)/include/config/kernel.release)/modules.order
endef
LINUX_POST_INSTALL_TARGET_HOOKS += ORANGEPI_INSTALL_GPU_MODULE

define ORANGEPI_INSTALL_KERNEL_METADATA
	$(INSTALL) -m 0644 $(@D)/.nerves-source-inputs.json $(BINARIES_DIR)/kernel-source.json
	$(INSTALL) -m 0644 $(@D)/include/config/kernel.release $(BINARIES_DIR)/kernel.release
	$(INSTALL) -m 0644 $(@D)/arch/arm64/boot/dts/allwinner/sun60i-a733-orangepi-zero3w.dtb \
		$(BINARIES_DIR)/sun60i-a733-orangepi-zero3w.base.dtb
endef
LINUX_POST_INSTALL_IMAGES_HOOKS += ORANGEPI_INSTALL_KERNEL_METADATA

endif
