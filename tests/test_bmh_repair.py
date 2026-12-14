"""Tests for roles/ocp_autoscale/files/bmh-repair.sh with a fake `oc`.

    python3 -m unittest tests/test_bmh_repair.py
"""

import os
import stat
import subprocess
import tempfile
import textwrap
import unittest

SCRIPT = os.path.join(os.path.dirname(__file__), "..", "roles", "ocp_autoscale", "files", "bmh-repair.sh")

FAKE_OC = textwrap.dedent("""\
    #!/bin/bash
    # fake oc: answers from files in $FAKE, logs every call to $FAKE/calls
    echo "$*" >> "$FAKE/calls"
    case "$*" in
      *"get machines"*)       cat "$FAKE/machines" ;;
      *"get nodes"*)          cat "$FAKE/nodes" ;;
      *"provisioning.state"*) cat "$FAKE/power" 2>/dev/null ;;
      *"get baremetalhosts"*) cat "$FAKE/bmh" ;;
      *) : ;;
    esac
    """)


class BmhRepairTest(unittest.TestCase):
    def run_script(self, machines, nodes, bmh, power="", power_hosts="", want="delete node"):
        with tempfile.TemporaryDirectory() as d:
            oc = os.path.join(d, "oc")
            with open(oc, "w") as fh:
                fh.write(FAKE_OC)
            os.chmod(oc, os.stat(oc).st_mode | stat.S_IEXEC)
            for name, body in (("machines", machines), ("nodes", nodes), ("bmh", bmh), ("power", power)):
                with open(os.path.join(d, name), "w") as fh:
                    fh.write(body)
            env = dict(os.environ, PATH=f"{d}:{os.environ['PATH']}", FAKE=d, MIN_AGE="600",
                       POWER_HOSTS=power_hosts)
            out = subprocess.run(["bash", SCRIPT], env=env, capture_output=True, text=True, check=True).stdout
            calls = ""
            if os.path.exists(os.path.join(d, "calls")):
                with open(os.path.join(d, "calls")) as fh:
                    calls = fh.read()
            return out, [c for c in calls.splitlines() if want in c]

    def test_free_host_stale_node_is_deleted(self):
        out, deletes = self.run_script(
            machines="w-0|2026-11-24T18:00:00Z|worker-0\n",
            nodes="worker-0|2026-11-24T18:00:00Z|True\nworker-auto-0|2026-11-24T22:27:43Z|Unknown\n",
            bmh="worker-auto-0|OK|||2026-12-03T20:00:00Z\n")
        self.assertEqual(deletes, ["delete node worker-auto-0 --wait=false"])
        self.assertIn("host is free", out)

    def test_node_older_than_new_machine_is_deleted(self):
        _, deletes = self.run_script(
            machines="w-new|2026-12-03T20:40:00Z|\n",
            nodes="worker-auto-3|2026-11-29T04:00:34Z|Unknown\n",
            bmh="worker-auto-3|OK||w-new|2026-12-03T20:41:00Z\n")
        self.assertEqual(deletes, ["delete node worker-auto-3 --wait=false"])

    def test_joining_node_newer_than_machine_is_kept(self):
        _, deletes = self.run_script(
            machines="w-new|2026-12-03T20:40:00Z|\n",
            nodes="worker-auto-3|2026-12-03T21:05:00Z|False\n",
            bmh="worker-auto-3|OK||w-new|2026-12-03T20:41:00Z\n")
        self.assertEqual(deletes, [])

    def test_linked_or_ready_nodes_are_kept(self):
        _, deletes = self.run_script(
            machines="w-1|2026-12-03T20:40:00Z|worker-auto-1\n",
            nodes="worker-auto-1|2026-12-03T21:00:00Z|Unknown\nworker-auto-2|2026-11-01T00:00:00Z|True\n",
            bmh="worker-auto-1|OK||w-1|2026-12-03T20:41:00Z\nworker-auto-2|OK|||2026-12-03T20:00:00Z\n")
        self.assertEqual(deletes, [])

    # 3. power recovery: name|state|online|poweredOn|op|errorType|lastUpdated|annotations
    PERR = "provisioned|true|false|error|power management error|2026-01-01T00:00:00Z|"

    def power(self, power, hosts="worker-0 worker-2 worker-auto-0"):
        return self.run_script(machines="", nodes="", bmh="", power=power,
                               power_hosts=hosts, want="reboot.metal3.io")

    def test_worker_off_with_power_error_gets_a_reboot(self):
        out, calls = self.power("worker-2|" + self.PERR + '{"x":"y"}\n')
        self.assertEqual(len(calls), 1)
        self.assertIn("annotate baremetalhosts.metal3.io worker-2 reboot.metal3.io=", calls[0])
        self.assertIn("asking Metal3 to power it on", out)

    def test_master_is_never_touched(self):
        _, calls = self.power("master-0|" + self.PERR + "\n")
        self.assertEqual(calls, [])

    def test_recent_error_waits(self):
        recent = self.PERR.replace("2026-01-01T00:00:00Z", __import__("datetime").datetime.now(
            __import__("datetime").timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        out, calls = self.power("worker-2|" + recent + "\n")
        self.assertEqual(calls, [])
        self.assertIn("waiting", out)

    def test_reboot_already_requested_is_not_repeated(self):
        out, calls = self.power("worker-2|" + self.PERR + '{"reboot.metal3.io":""}\n')
        self.assertEqual(calls, [])
        self.assertIn("already requested", out)

    def test_healthy_or_unprovisioned_hosts_are_left_alone(self):
        _, calls = self.power(
            "worker-0|provisioned|true|true|OK||2026-01-01T00:00:00Z|\n"
            "worker-auto-0|available|true|false|error|power management error|2026-01-01T00:00:00Z|\n"
            "worker-2|provisioned|false|false|error|power management error|2026-01-01T00:00:00Z|\n")
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
