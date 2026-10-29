defmodule Zero3wBringup.Application do
  @moduledoc false
  use Application
  require Logger

  @impl true
  def start(_type, _args) do
    if Application.get_env(:zero3w_bringup, :save_diagnostics, false), do: save_diagnostics()
    Supervisor.start_link([], strategy: :one_for_one, name: Zero3wBringup.Supervisor)
  end

  defp save_diagnostics do
    report = Zero3wBringup.hardware()
    File.mkdir_p!("/root/bringup")
    File.write!("/root/bringup/hardware.txt", inspect(report, pretty: true, limit: :infinity))
    Logger.info("Orange Pi Nerves started with #{report.physical_bytes} bytes of detected RAM")
  rescue
    error -> Logger.error("Could not save boot diagnostics: #{Exception.message(error)}")
  end
end
