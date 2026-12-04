# Two-node with fencing

A highly available cluster on **two** masters instead of three: one VM (and
its 32 GB) less than a compact cluster, and still no single point of failure
for the control plane.

```yaml
ocp_master_count: 2
ocp_worker_count: 0
install_method: agent      # or ipi
```

Two-node OpenShift with fencing (TNF) keeps etcd consistent with the RHEL High
Availability stack: when one master stops answering, the other **fences** it —
powers it off or resets it through its BMC — before it carries on alone. It is
generally available since OpenShift 4.22 (and in OKD).

## Fencing through the Shiftmox BMC

TNF needs a Redfish BMC per node. Shiftmox already has one: the same
[Redfish emulator](../autoscaling/overview.md) that drives autoscaling and
`ipi`. For a two-node cluster it

- is installed **before** the cluster (`bmc` stage of `site.yml`), also with
  `install_method: agent`;
- exposes `master-0` and `master-1`, and both masters get it as their fencing
  device in `install-config.yaml`:

```yaml
controlPlane:
  replicas: 2
  fencing:
    credentials:
      - hostname: master-0
        address: redfish+https://<redfish_bmc_address>:<redfish_bmc_port>/redfish/v1/Systems/master-0.<cluster>
        username: metal3
        password: …                      # redfish_bmc_password
        certificateVerification: Disabled
      - hostname: master-1
        …
```

A fence becomes a hard power-off / power-on of the VM through the Proxmox API.

## Requirements and limits

- **Exactly two masters and no workers** — the playbook refuses anything else,
  and `./ocp.sh autoscale` refuses two-node clusters.
- `install_method: agent` or `ipi`; not `external` (TNF needs platform `baremetal`).
- Both masters must reach `redfish_bmc_address:redfish_bmc_port` (TCP 8443 by
  default) — on the Proxmox host, allow it in its firewall.
- **The BMC host is the fencing device.** If it is down at the moment a master
  fails, the survivor can't fence and waits (it never risks split brain). Keep
  the runner LXC / Proxmox host that runs the BMC up; put the two masters on
  different Proxmox nodes (`proxmox_nodes: [pve01, pve02]`) so one host failure
  doesn't take both.
- Some failures need manual recovery on a node; see the OpenShift
  documentation on degraded two-node clusters.

## Footprint compared

| | VMs | RAM (defaults) |
|---|---|---|
| compact (3 masters) | 3 | 96 GB |
| **two-node with fencing** | **2** | **64 GB** |
| SNO | 1 | 32 GB, no HA |

With `install_method: ipi`, also consider the
[provisioner as a container](ipi.md#provisioner-as-a-container-smaller-footprint).
