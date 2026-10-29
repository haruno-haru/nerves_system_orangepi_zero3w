defmodule Zero3wBringup.MemoryTest do
  use ExUnit.Case, async: true

  test "decodes capacities across the 32-bit boundary" do
    for mib <- [512, 1024, 4096, 6144, 12_288, 16_384] do
      size = mib * 1024 * 1024

      assert Zero3wBringup.decode_memory(<<0x40000000::64, size::64>>, 2, 2) ==
               [%{address: 0x40000000, size: size}]
    end
  end

  test "preserves separate banks above 4 GiB" do
    data = <<0x40000000::64, 0x80000000::64, 0x140000000::64, 0x100000000::64>>

    assert Zero3wBringup.decode_memory(data, 2, 2) == [
             %{address: 0x40000000, size: 0x80000000},
             %{address: 0x140000000, size: 0x100000000}
           ]
  end

  test "accepts one-cell sizes and rejects truncated or empty properties" do
    assert Zero3wBringup.decode_memory(<<0x40000000::64, 0x20000000::32>>, 2, 1) ==
             [%{address: 0x40000000, size: 0x20000000}]

    for data <- [<<>>, <<0x40000000::64, 0::32>>] do
      assert_raise ArgumentError, fn -> Zero3wBringup.decode_memory(data, 2, 2) end
    end
  end
end
