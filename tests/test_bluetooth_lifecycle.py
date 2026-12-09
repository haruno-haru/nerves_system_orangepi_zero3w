"""Run the helper's actual lifecycle with fake UART, HCI and management tools."""

import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parent.parent
HELPER = ROOT / "package/orangepi-bluetooth/orangepi-bluetooth"


@unittest.skipUnless(sys.platform == "linux", "Linux procfs is required")
class BluetoothLifecycleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = HELPER.read_text()
        cls.lifecycle = cls.source[cls.source.index("child=\n"):]
        cls.cc = shutil.which("cc")
        if not cls.cc:
            raise RuntimeError("A host C compiler is required")

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="zero3w-bt-lifecycle-")
        self.addCleanup(self.temporary.cleanup)
        self.work = Path(self.temporary.name)
        self.tools = self.work / "bin"
        self.tools.mkdir()
        self.events = self.work / "events"
        self.wake = self.work / "wake"
        self.wake.write_text("0\n")
        self.controllers = self.work / "bluetooth"
        self.controllers.mkdir()
        self.owned = self.work / "devices/ttyS1/bluetooth/hci2"
        self.owned.mkdir(parents=True)
        (self.controllers / "hci2").symlink_to(self.owned)
        other = self.work / "devices/ttyUSB0/bluetooth/hci7"
        other.mkdir(parents=True)
        (other / "unchanged").write_text("untouched\n")
        (self.controllers / "hci7").symlink_to(other)
        self.radio = self.work / "rfkill"
        self.radio.mkdir()
        (self.radio / "soft").write_text("0\n")
        self.child_pid = self.work / "child-pid"
        child_source = self.work / "child.c"
        child_source.write_text(CHILD_SOURCE)
        subprocess.run([self.cc, "-std=c11", str(child_source), "-o",
                        str(self.tools / "hciattach")], check=True, capture_output=True)
        self.script("modprobe", "exit 0\n")
        self.script("btmgmt", MGMT_SCRIPT)
        self.script("hciconfig", CLOSE_SCRIPT)
        self.helper_process = None
        self.addCleanup(self.stop_fixture)

    def script(self, name, body):
        path = self.tools / name
        path.write_text("#!/bin/sh\nset -eu\n" + body)
        path.chmod(0o755)
        return path

    def stop_fixture(self):
        if self.helper_process and self.helper_process.poll() is None:
            self.helper_process.terminate()
            try:
                self.helper_process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.helper_process.kill()
                self.helper_process.wait(timeout=2)
        if self.child_pid.exists():
            pid = int(self.child_pid.read_text())
            try:
                if os.readlink(f"/proc/{pid}/exe") == str(self.tools / "hciattach"):
                    os.kill(pid, signal.SIGTERM)
            except (FileNotFoundError, ProcessLookupError):
                pass

    def wait_event(self, text):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if self.events.exists() and text in self.events.read_text().splitlines():
                return
            time.sleep(0.02)
        self.fail(f"Missing event {text}")

    def run_case(self, mode="success", repeated_signal=False, launch_race=False,
                 missing_hci=False, child_exit=False, pre_exec=False, wake_race=False,
                 active_link=False, with_lock=False):
        if missing_hci:
            (self.controllers / "hci2").unlink()
        if active_link:
            link = self.owned / "hci2:18"
            link.mkdir()
            (self.controllers / "hci2:18").symlink_to(link)
        body = self.lifecycle.replace("/proc/bluetooth/sleep/btwrite", str(self.wake))
        body = body.replace("/sys/class/bluetooth", str(self.controllers))
        if launch_race:
            body = body.replace("child=$!\n", "sleep 1\nchild=$!\n")
        if wake_race:
            write_wake = "printf '1\\n' > " + str(self.wake) + "\n"
            body = body.replace(write_wake, write_wake +
                                "printf 'wake-written\\n' >> \"$EVENTS\"\nsleep 1\n")
        lock_file = self.work / "orangepi-bluetooth.lock"
        lock_prefix = ""
        if with_lock:
            lock_prefix = f"exec 9>{lock_file}\nflock -n 9\n"
        helper = self.script("helper", "PATH=" + str(self.tools) + ":/usr/bin:/bin\n"
                             "soft=0\nradio=" + str(self.radio) + "\n" + lock_prefix + body)
        env = dict(os.environ, EVENTS=str(self.events), WAKE=str(self.wake),
                   CHILD_PID=str(self.child_pid), MGMT_MODE=mode,
                   CHILD_EXIT="1" if child_exit else "0", PRE_EXEC="1" if pre_exec else "0",
                   SPAWN_LATE_CHILD="1" if with_lock else "0")
        started = time.monotonic()
        self.helper_process = subprocess.Popen([str(helper)], env=env,
                                               stdout=subprocess.PIPE,
                                               stderr=subprocess.STDOUT, text=True)
        self.wait_event("wake-written" if wake_race else
                        "pre-exec-ready" if pre_exec else "child-ready")
        if not child_exit:
            self.helper_process.terminate()
            if repeated_signal:
                self.wait_event("power-start")
                self.helper_process.terminate()
        output, _ = self.helper_process.communicate(timeout=10)
        elapsed = time.monotonic() - started
        self.assertEqual(self.helper_process.returncode, 0 if child_exit else 143, output)
        if with_lock:
            lock_check = subprocess.run(["flock", "-n", str(lock_file), "true"])
            self.assertEqual(lock_check.returncode, 0, "Lock fd 9 leaked to a child process")
        self.assertEqual(self.wake.read_text(), "0\n", output)
        self.assertEqual((self.radio / "soft").read_text(), "0\n")
        self.assertEqual((self.controllers / "hci7/unchanged").read_text(), "untouched\n")
        if wake_race:
            self.assertFalse(self.child_pid.exists())
            self.assertNotIn("power-start", self.events.read_text().splitlines())
            return
        child = int(self.child_pid.read_text())
        self.assertFalse(Path(f"/proc/{child}").exists(), output)
        events = self.events.read_text().splitlines()
        if missing_hci or child_exit or pre_exec:
            self.assertNotIn("power-start", events)
        else:
            self.assertIn("power-start", events)
            self.assertLess(events.index("power-start"), events.index("child-term"))
            if mode in ("success", "multiline"):
                self.assertLess(events.index("power-complete"), events.index("close-start"))
                self.assertLess(events.index("close-complete"), events.index("child-term"))
                self.assertIn("hci2 controller close completed before UART detach", output)
            else:
                self.assertIn("continuing UART cleanup without confirmed power-off", output)
                self.assertNotIn("controller close completed before UART detach", output)
                if mode.startswith("barrier-"):
                    self.assertLess(events.index("power-complete"), events.index("close-start"))
                    self.assertLess(events.index("close-start"), events.index("child-term"))
                    self.assertIn("controller close was not confirmed", output)
                else:
                    self.assertNotIn("close-start", events)
        self.assertLess(elapsed, 9)

    def test_requested_shutdown_orders_poweroff_before_child_and_releases_wake(self):
        self.run_case()

    def test_shutdown_with_active_hci_link_entry_still_powers_off_owned_controller(self):
        self.run_case(active_link=True)

    def test_shutdown_with_multiline_mgmt_events_still_confirms_poweroff(self):
        self.run_case(mode="multiline")

    def test_lock_fd_is_closed_before_spawning_children(self):
        self.run_case(with_lock=True)

    def test_rejected_command_exit_zero_still_detaches_and_releases_wake(self):
        self.run_case(mode="rejected")

    def test_unresponsive_command_is_bounded_and_still_cleans_up(self):
        self.run_case(mode="hang")

    def test_failed_close_barrier_still_detaches_and_releases_wake(self):
        self.run_case(mode="barrier-failed")

    def test_unresponsive_close_barrier_is_bounded_and_still_cleans_up(self):
        self.run_case(mode="barrier-hang")

    def test_repeated_term_does_not_interrupt_cleanup(self):
        self.run_case(repeated_signal=True)

    def test_shutdown_between_child_launch_and_pid_assignment(self):
        self.run_case(launch_race=True)

    def test_shutdown_while_child_has_not_execed_hciattach(self):
        self.run_case(pre_exec=True)

    def test_shutdown_immediately_after_wake_assertion(self):
        self.run_case(wake_race=True)

    def test_missing_owned_hci_does_not_power_down_other_controller(self):
        self.run_case(missing_hci=True)

    def test_natural_child_exit_releases_wake_without_power_command(self):
        self.run_case(child_exit=True)


CHILD_SOURCE = r'''
#define _POSIX_C_SOURCE 200809L
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/prctl.h>
#include <unistd.h>
static volatile sig_atomic_t stopped;
static void stop(int signal) { stopped = 1; }
static void event(const char *text) {
    FILE *file = fopen(getenv("EVENTS"), "a");
    fprintf(file, "%s\n", text); fclose(file);
}
int main(void) {
    FILE *file = fopen(getenv("CHILD_PID"), "w");
    fprintf(file, "%ld\n", (long)getpid()); fclose(file);
    if (*getenv("PRE_EXEC") == '1') {
        prctl(PR_SET_NAME, "helper-pre-exec", 0, 0, 0);
        event("pre-exec-ready");
        sleep(3);
        prctl(PR_SET_NAME, "hciattach", 0, 0, 0);
    }
    signal(SIGTERM, stop);
    event("child-ready");
    if (*getenv("CHILD_EXIT") == '1') return 0;
    while (!stopped) pause();
    event("child-term");
    return 0;
}
'''

MGMT_SCRIPT = r'''
[ "$*" = "--index 2 power off" ]
[ "$(cat "$WAKE")" = 1 ]
kill -0 "$(cat "$CHILD_PID")"
printf 'power-start\n' >> "$EVENTS"
if [ "${SPAWN_LATE_CHILD:-0}" = 1 ]; then
    # Simulate a lingering BusyBox timeout watchdog child that outlives the helper.
    (sleep 2 >/dev/null 2>&1 </dev/null &)
fi
case "$MGMT_MODE" in
    hang) trap '' TERM; exec sleep 30 ;;
    rejected) echo 'Set Powered for hci2 failed with status 0x0b (Rejected)'; exit 0 ;;
    multiline)
        sleep 0.2
        kill -0 "$(cat "$CHILD_PID")"
        printf 'power-complete\n' >> "$EVENTS"
        echo 'hci2 type 6 discovering off'
        echo 'hci2 64:C0:45:1D:C3:89 type LE Public disconnected with reason: 2'
        echo 'hci2 Set Powered complete, settings: br/edr le '
        exit 0
        ;;
esac
sleep 0.2
kill -0 "$(cat "$CHILD_PID")"
printf 'power-complete\n' >> "$EVENTS"
echo 'hci2 Set Powered complete, settings: br/edr le '
'''

CLOSE_SCRIPT = r'''
[ "$*" = "hci2 down" ]
[ "$(cat "$WAKE")" = 1 ]
kill -0 "$(cat "$CHILD_PID")"
printf 'close-start\n' >> "$EVENTS"
case "$MGMT_MODE" in
    barrier-failed) echo 'Cannot close controller' >&2; exit 1 ;;
    barrier-hang) trap '' TERM; exec sleep 30 ;;
esac
sleep 0.2
kill -0 "$(cat "$CHILD_PID")"
printf 'close-complete\n' >> "$EVENTS"
'''


if __name__ == "__main__":
    unittest.main()
