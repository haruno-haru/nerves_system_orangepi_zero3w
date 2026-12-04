defmodule Zero3wBringup.InventoryTest do
  use ExUnit.Case, async: true

  @moduletag :tmp_dir

  test "distinguishes absent classes from present classes with no listed devices", %{
    tmp_dir: root
  } do
    File.mkdir_p!(Path.join(root, "sys/class/spi_master"))
    result = Zero3wBringup.Inventory.snapshot(root)

    assert result.classes["spi_master"] == %{status: "present", items: []}
    assert result.classes["bluetooth"] == %{status: "unavailable", reason: "enoent", items: []}
  end

  test "reports bound device identity and tolerates absent optional attributes", %{tmp_dir: root} do
    path = Path.join(root, "sys/class/i2c-adapter/i2c-9")
    File.mkdir_p!(Path.join(path, "device"))
    File.write!(Path.join(path, "name"), "sunxi-twi\n")
    File.ln_s!("../../../bus/platform/drivers/sunxi-i2c", Path.join(path, "device/driver"))
    File.mkdir_p!(Path.join(root, "sys/class/pwm/pwmchip0"))
    File.write!(Path.join(root, "sys/class/pwm/pwmchip0/npwm"), "10\n")

    result = Zero3wBringup.Inventory.snapshot(root)
    assert [adapter] = result.classes["i2c-adapter"].items
    assert adapter.name == "i2c-9"
    assert adapter.driver == "../../../bus/platform/drivers/sunxi-i2c"
    assert adapter.attributes == %{"name" => "sunxi-twi"}
    assert adapter.module == nil
    assert [pwm] = result.classes["pwm"].items
    assert pwm.attributes == %{"npwm" => "10"}
  end

  test "does not mistake governor directories for CPU frequency policies", %{tmp_dir: root} do
    base = Path.join(root, "sys/devices/system/cpu/cpufreq")
    File.mkdir_p!(Path.join(base, "policy0"))
    File.mkdir_p!(Path.join(base, "schedutil"))
    File.write!(Path.join(base, "policy0/affected_cpus"), "0 1 2 3 4 5\n")

    assert [policy] = Zero3wBringup.Inventory.snapshot(root).cpu_frequency.items
    assert policy.name == "policy0"
    assert policy.attributes["affected_cpus"] == "0 1 2 3 4 5"
  end
end
