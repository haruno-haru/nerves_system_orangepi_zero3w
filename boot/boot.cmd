setenv kernel_addr_r 0x41000000
setenv fdt_addr_r 0x4a000000

# U-Boot fixes the memory node from boot0's detected DRAM size at booti.
# Keep the kernel below the firmware reservation at 0x48000000.
if part uuid ${devtype} ${devnum}:2 nerves_rootuuid; then
    setenv bootargs "root=PARTUUID=${nerves_rootuuid} rootwait rootfstype=squashfs ro devtmpfs.mount=1 console=ttyS0,115200 earlyprintk=sunxi-uart,0x02500000 clk_ignore_unused swiotlb=65536 coherent_pool=2M panic=10"
    if load ${devtype} ${devnum}:1 ${kernel_addr_r} Image; then
        if load ${devtype} ${devnum}:1 ${fdt_addr_r} sun60i-a733-orangepi-zero3w.dtb; then
            fdt addr ${fdt_addr_r}
            fdt resize 65536
            booti ${kernel_addr_r} - ${fdt_addr_r}
        fi
    fi
fi
echo "Nerves boot failed; keep this card for diagnostics."
