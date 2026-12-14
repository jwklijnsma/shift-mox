# Troubleshooting

## autoscale-debug

One command collects everything about autoscaling. Run it **on the Proxmox
host** (the worker VMs are only reachable from there):

```bash
./ocp.sh autoscale-debug
```

It prints and saves to `.work/autoscale-debug-<time>.txt`:

- MachineSets, autoscalers, Machines (phase, node, errors), BareMetalHosts
  (state, power, consumer, errors), nodes, pending CSRs and pods;
- cluster-autoscaler and machine-controller logs, Metal3 events, repair job;
- `proxmox-redfish` log (without the routine GETs), DHCP log, `qm list`;
- the tail of every worker's **serial console log**;
- **inside every running worker VM** (over SSH as `core`): hostname, network,
  DNS, reachability of `api-int` on 6443 and 22623, `rpm-ostree status`,
  first-boot and kubelet logs, failed units — plus a console screenshot.

## Where a new worker gets stuck

| Symptom | Look at | Usual cause |
|---|---|---|
| Machine stays `Provisioning`, no VM in `qm list` | `journalctl -u proxmox-redfish` | BMC unreachable from the masters (8443, firewall), wrong BMC password |
| Host in *Registration error* / *Inspection error* | `oc get bmh`, repair job | fixed automatically by the repair job after 10 min |
| VM runs, console: `ignition … network is unreachable` | DHCP log, console log | no network on first boot — see [below](#new-worker-has-no-network) |
| Machine `Provisioned`, no CSR, no node | `autoscale-debug` VM section | kubelet can't reach `api-int:6443`, or first boot failed |
| CSRs stay `Pending` | `oc get csr` | approve by hand: `oc adm certificate approve <name>`, then report it |
| Worker removed after 45 min | autoscaler event `DeleteUnregistered` | it never registered; the console log shows why |

## Known problems (all fixed in the code)

### Install never starts: DNS wildcard

`agent wait-for bootstrap-complete` times out after ~1 hour; the log shows
`dns-wildcard-not-configured` on every host.

**Cause:** a wildcard like `*.example.com` at your DNS provider makes
`<anything>.<cluster>.<domain>` resolve. **Fix:** remove it, or make your local
DNS authoritative for `<cluster>.<domain>` with only `api`, `api-int`,
`*.apps` and the nodes. The preflight now catches this in seconds. The running
VMs pick it up by themselves after the fix; reconnect with `./ocp.sh wait`.

### New worker has no network

Console: `ignition[…]: GET https://<api-vip>:22623/config/worker … connect: network is unreachable`, forever.

**Cause:** the static network config for new workers named the NIC `ens18`,
but on q35 VMs the kernel calls it differently (e.g. `enp6s18`). Metal3 copied
that non-matching config into the installed system, which then skipped DHCP.
**Fix:** with `autoscale_dhcp: true` (default) new workers use only DHCP,
answered by `proxmox-redfish-dhcp` with their fixed IP and hostname.

!!! note "Another DHCP server on the network"
    If your router also hands out DHCP on the machine network, it may answer
    first with a different IP. Give the `worker-auto` MACs reservations there
    too, or set `autoscale_dhcp: false`.

### Scale-up hangs, scale-down leaves `worker-auto-N` NotReady

`oc get nodes` shows `worker-auto-N` NotReady (with only an IPv6 address)
after scaling down, its Machine is gone, and the next scale-up into that slot
waits forever with a kubelet CSR `Pending`. In the `proxmox-redfish-dhcp` log:
`DHCPDECLINE … acd failed` and later `not using configured address … because
it was previously declined`.

**Cause:** the slot's IP was already used by another machine on the network.
The new worker detected the conflict, declined the lease and came up without
IPv4, so its Node never matched the Machine's address (no `nodeRef`). Deleting
the Machine then didn't delete the Node, and that leftover Node blocks the CSR
of the next worker with the same name.
**Fix:** `./ocp.sh autoscale` now probes the slot addresses and stops on a
conflict - move the slots with `autoscale_ip_start` to a free, reserved range.
The repair CronJob deletes the leftover Nodes (see
[self-repair](autoscaling/operations.md#self-repair)).

### Re-running the playbook powered off a worker

Fixed: hosts that a worker runs on are no longer re-applied (that reset
`spec.online` to `false`).

### `can't lock file '/var/lock/qemu-server/lock-<id>.conf'`

A hard stop waited for a running shutdown task. The BMC now uses
`overrule-shutdown` (Proxmox VE 8.1+).

### `PUT /nodes/<node>/qemu/config` 501

A freshly created VM isn't listed by Proxmox for a few seconds; the BMC now
remembers it locally (this could otherwise create a second VM).

### A worker stays off after a storage outage

The worker's VM could not start while its Ceph disks were unreachable, so its
BareMetalHost shows *power management error*. Ironic then keeps the host off:
a VM you start by hand is switched off again within a minute (task by the
Shiftmox API token, `qmstop`).

Fixed: the `autoscale-bmh-repair` CronJob asks Metal3 for a reboot
(`reboot.metal3.io`) of a worker that has been off with a power management
error for `autoscale_repair_min_age`; Metal3 then powers it on through the
Redfish BMC. Masters are never touched. By hand, once the storage works again:

```bash
oc -n openshift-machine-api annotate bmh <worker> reboot.metal3.io=
```

If the VM still fails with `(108) Cannot send after transport endpoint
shutdown`, the node's Ceph client is blocklisted or holds a stale disk lock:

```bash
ceph osd blocklist ls                       # remove entries of a dead client:
ceph osd blocklist rm <addr>
rbd -p <pool> lock ls vm-<id>-disk-<n>      # a stopped VM must hold no lock:
rbd --rbd_blocklist_on_break_lock=false -p <pool> lock rm vm-<id>-disk-<n> "<id>" <locker>
```

Only do this when `qm status <id>` says stopped and no `kvm -id <id>` process
runs. A plain `rbd lock rm` blocklists the lock owner's address, which on the
same node can block the next start again.

### Preflight: "has Ceph ... installed, the Ceph monitors run ..."

A Proxmox node runs an older Ceph release than the cluster (e.g. Squid after
the cluster moved to Tentacle). VMs with Ceph disks fail to start there. Point
its Ceph repository at the cluster's release and upgrade the Ceph packages on
that node.

### kubemox cleanup hangs

`oc delete virtualmachine` waited for kubemox's finalizer while the operator
wasn't running. The playbook now removes the finalizer and deletes the VM
through the Proxmox API itself.

## Handy commands

```bash
# oc on the Proxmox host
export PATH=/root/shiftmox/.work/bin/<version>:$PATH
export KUBECONFIG=/root/shiftmox/.work/<cluster>/kubeconfig

# log into a worker (from the Proxmox host)
ssh core@<worker IP>

# watch a worker boot live
qm terminal <vmid>                                 # exit: Ctrl+O
tail -f /var/log/proxmox-redfish/worker-auto-*.log
```
