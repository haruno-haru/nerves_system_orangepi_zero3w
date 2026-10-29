import Config

config :shoehorn, init: [:nerves_runtime, :nerves_pack]
config :nerves_runtime, startup_guard_enabled: false
config :nerves, :erlinit, update_clock: true
config :logger, :default_handler, false
config :zero3w_bringup, save_diagnostics: true

key_file = System.fetch_env!("NERVES_AUTHORIZED_KEYS_FILE")
keys = key_file |> File.read!() |> String.split("\n", trim: true)
if keys == [], do: raise("The SSH authorized keys file must not be empty")
config :nerves_ssh, authorized_keys: keys

config :vintage_net,
  regulatory_domain: "00",
  config: [
    {"usb0", %{type: VintageNetDirect}},
    {"wlan0", %{type: VintageNetWiFi}}
  ]

config :mdns_lite,
  hosts: [:hostname],
  services: [%{protocol: "ssh", transport: "tcp", port: 22}]
