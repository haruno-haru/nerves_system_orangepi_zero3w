defmodule Zero3wBringup do
  @moduledoc "Read-only diagnostics for the first Orange Pi Zero 3W Nerves boot."

  @doc "Decode DT memory banks without truncating addresses or capacities to 32 bits."
  def decode_memory(data, address_cells, size_cells)
      when address_cells in 1..2 and size_cells in 1..2 do
    address_bytes = 4 * address_cells
    size_bytes = 4 * size_cells
    bank_bytes = address_bytes + size_bytes

    if byte_size(data) == 0 or rem(byte_size(data), bank_bytes) != 0 do
      raise ArgumentError, "Incomplete device-tree memory bank"
    end

    for <<address::binary-size(^address_bytes), size::binary-size(^size_bytes) <- data>> do
      %{address: :binary.decode_unsigned(address), size: :binary.decode_unsigned(size)}
    end
  end

  @doc "Report the runtime memory map, Linux usable memory and software versions."
  def hardware do
    base = "/sys/firmware/devicetree/base"
    <<address_cells::32>> = File.read!(Path.join(base, "#address-cells"))
    <<size_cells::32>> = File.read!(Path.join(base, "#size-cells"))

    banks =
      Path.wildcard(Path.join(base, "memory*/reg"))
      |> Enum.flat_map(fn path -> decode_memory(File.read!(path), address_cells, size_cells) end)

    if banks == [], do: raise("No runtime device-tree memory banks found")

    %{
      memory_banks: banks,
      physical_bytes: Enum.sum(Enum.map(banks, & &1.size)),
      meminfo: File.read!("/proc/meminfo"),
      cmdline: File.read!("/proc/cmdline") |> String.trim(),
      kernel: File.read!("/proc/sys/kernel/osrelease") |> String.trim(),
      otp: :erlang.system_info(:otp_release) |> List.to_string(),
      elixir: System.version(),
      schedulers: :erlang.system_info(:schedulers_online)
    }
  end
end
