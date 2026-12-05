defmodule NervesSystemOrangepiZero3w.MixProject do
  use Mix.Project

  def project do
    [
      app: :nerves_system_orangepi_zero3w,
      version: File.read!(Path.join(__DIR__, "VERSION")) |> String.trim(),
      elixir: "~> 1.17",
      compilers: Mix.compilers() ++ [:nerves_package],
      nerves_package: nerves_package(),
      deps: [
        {:nerves, "~> 1.15", runtime: false},
        {:nerves_system_br, "1.35.3", runtime: false},
        {:nerves_toolchain_aarch64_nerves_linux_gnu, "15.3.0", runtime: false}
      ],
      aliases: [loadconfig: [&bootstrap/1]]
    ]
  end

  def application, do: []
  def cli, do: [default_target: :target]

  defp bootstrap(args) do
    Application.start(:nerves_bootstrap)
    Mix.Task.run("loadconfig", args)
  end

  defp nerves_package do
    [
      type: :system,
      platform: Nerves.System.BR,
      platform_config: [defconfig: "nerves_defconfig"],
      artifact_sites: [],
      build_runner_opts: [make_args: ["all"]],
      env: [
        {"TARGET_ARCH", "aarch64"},
        {"TARGET_CPU", "cortex_a55"},
        {"TARGET_OS", "linux"},
        {"TARGET_ABI", "gnu"},
        {"TARGET_GCC_FLAGS",
         "-mabi=lp64 -mcpu=cortex-a55 -fstack-protector-strong -fPIE -pie -Wl,-z,now -Wl,-z,relro"}
      ],
      checksum: [
        ".local-vendor-assets",
        ".local-powervr-assets",
        ".local-cedar-assets",
        ".local-viplite-assets",
        "board",
        "boot",
        "linux",
        "package",
        "rootfs_overlay",
        "scripts",
        "Config.in",
        "busybox.fragment",
        "external.mk",
        "fwup.conf",
        "fwup-ops.conf",
        "fwup_include",
        "mix.exs",
        "nerves_defconfig",
        "post-build.sh",
        "post-createfs.sh"
      ]
    ]
  end
end
