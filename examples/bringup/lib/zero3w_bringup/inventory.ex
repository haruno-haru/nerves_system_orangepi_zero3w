defmodule Zero3wBringup.Inventory do
  @moduledoc "Read-only inventory of Linux peripheral interfaces on the bring-up system."

  @classes %{
    "drm" => ~w(status enabled modes),
    "sound" => ~w(id),
    "video4linux" => ~w(name),
    "gpio" => ~w(label base ngpio),
    "i2c-adapter" => ~w(name),
    "spi_master" => [],
    "spidev" => [],
    "pwm" => ~w(npwm),
    "rtc" => ~w(name date time hctosys),
    "thermal" => ~w(type temp mode policy cur_state max_state),
    "hwmon" => ~w(name temp1_input temp1_label fan1_input),
    "leds" => ~w(brightness max_brightness trigger),
    "devfreq" => ~w(name cur_freq available_frequencies governor),
    "bluetooth" => [],
    "udc" => ~w(state current_speed maximum_speed function),
    "usb_role" => ~w(role),
    "typec" => ~w(data_role power_role port_type power_operation_mode),
    "rfkill" => ~w(name type state soft hard),
    "remoteproc" => ~w(name state firmware),
    "block" => ~w(size ro removable),
    "regulator" => ~w(name state microvolts num_users min_microvolts max_microvolts)
  }

  @bus_attributes %{
    "platform" => [],
    "gpio" => ~w(dev),
    "i2c" => ~w(name),
    "spi" => ~w(modalias),
    "sdio" => ~w(vendor device class),
    "usb" => ~w(idVendor idProduct product manufacturer speed),
    "pci" => ~w(vendor device class current_link_speed current_link_width)
  }

  @proc_files ~w(modules asound/cards asound/pcm tty/driver/serial tty/driver/sunxi-uart)

  @doc "Read known sysfs attributes and device names without opening peripheral devices."
  @spec snapshot(Path.t()) :: map()
  def snapshot(root \\ "/") do
    %{
      classes:
        Map.new(@classes, fn {name, attributes} ->
          {name, entries(root, "sys/class/#{name}", attributes)}
        end),
      buses:
        Map.new(@bus_attributes, fn {name, attributes} ->
          {name, entries(root, "sys/bus/#{name}/devices", attributes)}
        end),
      cpu_frequency: entries(root, "sys/devices/system/cpu/cpufreq", ~w(
          affected_cpus cpuinfo_min_freq cpuinfo_max_freq scaling_cur_freq
          scaling_governor scaling_available_governors
        ), ~r/^policy\d+$/),
      device_nodes: device_nodes(root),
      device_groups:
        Map.new(~w(dri snd dma_heap input), fn name ->
          {name, directory_names(Path.join([root, "dev", name]))}
        end),
      proc: Map.new(@proc_files, &{&1, read(Path.join([root, "proc", &1]))})
    }
  end

  defp entries(root, relative, attributes, name_pattern \\ ~r/./) do
    base = Path.join(root, relative)

    case File.ls(base) do
      {:ok, names} ->
        items =
          names
          |> Enum.sort()
          |> Enum.filter(&Regex.match?(name_pattern, &1))
          |> Enum.filter(&File.dir?(Path.join(base, &1)))
          |> Enum.map(fn name ->
            path = Path.join(base, name)

            %{
              name: name,
              driver: link(path, "driver") || link(path, "device/driver"),
              module: link(path, "driver/module") || link(path, "device/driver/module"),
              device_tree: link(path, "of_node") || link(path, "device/of_node"),
              attributes: Map.new(attributes, &{&1, read(Path.join(path, &1))})
            }
          end)

        %{status: "present", items: items}

      {:error, reason} ->
        %{status: "unavailable", reason: Atom.to_string(reason), items: []}
    end
  end

  defp device_nodes(root) do
    case File.ls(Path.join(root, "dev")) do
      {:ok, names} ->
        names
        |> Enum.filter(
          &Regex.match?(
            ~r/^(gpiochip|i2c-|spidev|ttyS|ttyGS|rtc|video|media|cedar|vipcore|watchdog)/,
            &1
          )
        )
        |> Enum.sort()

      {:error, _} ->
        []
    end
  end

  defp directory_names(path) do
    case File.ls(path) do
      {:ok, names} -> Enum.sort(names)
      {:error, _} -> []
    end
  end

  defp read(path) do
    case File.read(path) do
      {:ok, value} -> String.trim(value)
      {:error, _} -> nil
    end
  end

  defp link(path, child) do
    case File.read_link(Path.join(path, child)) do
      {:ok, target} -> target
      {:error, _} -> nil
    end
  end
end
