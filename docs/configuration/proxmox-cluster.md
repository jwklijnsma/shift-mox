# Spread over a Proxmox cluster

A Shiftmox cluster does not have to live on one Proxmox node. When the nodes
form **one Proxmox cluster** (one API, Corosync), list them in `proxmox_nodes`
and the VMs are dealt out round-robin, so the masters land on different hosts
and one host going down does not take the control plane with it. This is
supported for every install method; Ceph RBD for the disks and NFS for the ISOs
is a tested combination.

For independent Proxmox installations (each its own API and token) see
[Several Proxmox clusters](multi-proxmox.md).

## Configure

```yaml
proxmox_api_host: 192.168.1.40            # any node of the Proxmox cluster
proxmox_nodes: [node04, node05, node06, node07, node09, node10, node11]
proxmox_disk_storage: data             # Ceph RBD pool, shared
proxmox_iso_storage: Nas01             # NFS with content "iso", shared
```

With 3 masters and that list, `master-0..2` go to node04, node05 and node06 and
the workers follow on node07 and up. Pin a VM with `node_overrides`
(`worker-1: { pve_node: node10 }`) and spread the autoscale slots with
`autoscale_proxmox_nodes`.

## Storage

| What | Needs | Why |
|---|---|---|
| `proxmox_disk_storage` | on every node in `proxmox_nodes`, content `images` | each VM's disk is created on its own node. Shared storage (Ceph RBD, NFS, iSCSI/LVM) also allows live migration and HA; node-local storage with the same name on every node works too |
| `proxmox_iso_storage` | **shared**, content `iso` (agent / external) | these methods upload one ISO per Proxmox cluster and every VM boots it |
| `proxmox_iso_storage` | content `iso` on every VM node (ipi, autoscale) | the Redfish BMC uploads the ISO to the node of each VM itself, so node-local `local` is enough |

Turn on the content type under **Datacenter > Storage > (storage) > Content**, or:

```bash
pvesm set Nas01 --content backup,iso
```

Preflight stops the deploy when the ISO storage is missing on a VM node, lacks
content `iso`, or is not shared while the VMs of an agent / external cluster run
on more than one node.

## Where things run

- **Ansible / `./ocp.sh`** runs on one node of the cluster (or any host that
  reaches the API). The ipi provisioner goes to the first node in
  `proxmox_nodes` (`ipi_provisioner_pve_node`); the Redfish BMC runs on the
  runner LXC and talks to the cluster API, so it serves VMs on every node.
- **API token**: one token for the whole Proxmox cluster. `./ocp.sh token --print`
  on any of its nodes creates it.
- **Network**: `proxmox_bridge` (and `proxmox_vlan`) must exist on every node and
  carry the same L2 network (`machine_network`).
