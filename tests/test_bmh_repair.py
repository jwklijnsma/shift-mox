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
      *"get baremetalhosts"*) cat "$FAKE/bmh" ;;
      *) : ;;
    esac
    """)


class BmhRepairTest(unittest.TestCase):
    def run_script(self, machines, nodes, bmh):
        with tempfile.TemporaryDirectory() as d:
            oc = os.path.join(d, "oc")
            with open(oc, "w") as fh:
                fh.write(FAKE_OC)
            os.chmod(oc, os.stat(oc).st_mode | stat.S_IEXEC)
            for name, body in (("machines", machines), ("nodes", nodes), ("bmh", bmh)):
                with open(os.path.join(d, name), "w") as fh:
                    fh.write(body)
            env = dict(os.environ, PATH=f"{d}:{os.environ['PATH']}", FAKE=d, MIN_AGE="600")
            out = subprocess.run(["bash", SCRIPT], env=env, capture_output=True, text=True, check=True).stdout
            calls = ""
            if os.path.exists(os.path.join(d, "calls")):
                with open(os.path.join(d, "calls")) as fh:
                    calls = fh.read()
            return out, [c for c in calls.splitlines() if c.startswith("delete node")]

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


if __name__ == "__main__":
    unittest.main()
