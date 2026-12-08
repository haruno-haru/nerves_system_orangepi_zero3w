# Orange Pi Zero 3W Nerves A/B boot script with automatic rollback.
# U-Boot fixes the memory node from boot0's detected DRAM size at booti.
# Keep the kernel below the 16 MiB BL31 firmware reservation at 0x48000000.

# Hush local variables must start with an ASCII letter and hold non-empty values
# (pinned U-Boot common/cli_hush.c set_local_var).
zdevtype="${devtype}"
zdevnum="${devnum}"
zslot=a
zalt=b
zdirty=0

# Preserve live U-Boot env at 0x4d100000, load raw Nerves metadata from MMC
# sector 0x800 (1 MiB, 0x100 sectors = 128 KiB = CONFIG_ENV_SIZE) into
# 0x4d000000, evaluate A/B validation/rollback state, write back ONLY on trial
# boot or automatic rollback, then restore the original U-Boot env.
if test "${zdevtype}" = "mmc"; then
    if env export -c -s 0x20000 0x4d100000; then
        if mmc dev "${zdevnum}"; then
            if mmc read 0x4d000000 0x800 0x100; then
                if env import -d -c 0x4d000000 0x20000; then
                    if test "${nerves_fw_active}" = "b"; then
                        zslot=b
                        zalt=a
                    fi

                    if test "${nerves_fw_validated}" != "1"; then
                        if test "${nerves_fw_autovalidate}" = "1"; then
                            setenv nerves_fw_validated 1
                            if env exists nerves_fw_booted; then setenv nerves_fw_booted; fi
                            if env exists upgrade_available; then setenv upgrade_available; fi
                            zdirty=1
                        else
                            if test "${nerves_fw_booted}" = "1"; then
                                echo "Nerves: unvalidated slot ${zslot} failed; reverting to slot ${zalt}."
                                zslot="${zalt}"
                                setenv nerves_fw_active "${zslot}"
                                setenv nerves_fw_validated 1
                                if env exists nerves_fw_booted; then setenv nerves_fw_booted; fi
                                if env exists upgrade_available; then setenv upgrade_available; fi
                                zdirty=1
                            else
                                echo "Nerves: trying unvalidated slot ${zslot}."
                                setenv nerves_fw_booted 1
                                zdirty=1
                            fi
                        fi
                    fi

                    if test "${zdirty}" = "1"; then
                        if env export -c -s 0x20000 0x4d000000; then
                            mmc write 0x4d000000 0x800 0x100
                        fi
                    fi
                else
                    echo "Nerves: metadata CRC check failed; defaulting to slot a."
                fi
            fi
        fi
        env import -d -c 0x4d100000 0x20000
    fi
fi

setenv kernel_addr_r 0x41000000
setenv fdt_addr_r 0x4a000000

# Try the selected slot first; fall back to the opposite slot if a boot file
# is missing so a partial slot never bricks the board.
if test "${zslot}" = "b"; then
    zorder="b a"
else
    zorder="a b"
fi

for ztry in ${zorder}; do
    if test "${ztry}" = "b"; then
        zpart=3
    else
        zpart=2
    fi
    if part uuid "${zdevtype}" "${zdevnum}:${zpart}" nerves_rootuuid; then
        setenv bootargs "root=PARTUUID=${nerves_rootuuid} rootwait rootfstype=squashfs ro devtmpfs.mount=1 console=ttyS0,115200 earlyprintk=sunxi-uart,0x02500000 clk_ignore_unused swiotlb=65536 coherent_pool=2M panic=10"
        if load "${zdevtype}" "${zdevnum}:1" "${kernel_addr_r}" "Image.${ztry}"; then
            if load "${zdevtype}" "${zdevnum}:1" "${fdt_addr_r}" "sun60i-a733-orangepi-zero3w.${ztry}.dtb"; then
                fdt addr "${fdt_addr_r}"
                fdt resize 65536
                booti "${kernel_addr_r}" - "${fdt_addr_r}"
            fi
        fi
    fi
done

echo "Nerves boot failed; keep this card for diagnostics."
