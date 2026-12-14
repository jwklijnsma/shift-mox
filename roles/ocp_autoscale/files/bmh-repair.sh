#!/bin/bash
# Shiftmox autoscale repair (CronJob in openshift-machine-api), every 5 minutes:
#
# 1. re-register autoscale BareMetalHosts that are stuck in an error state for
#    MIN_AGE seconds and that no Machine uses. The Redfish BMC deletes any
#    leftover VM once the host is "available" again.
# 2. delete stale Nodes of autoscale slots: a Node named after a slot that no
#    Machine links to (no nodeRef) and that is not Ready, when
#      - the slot's host is free (scale-down left the Node behind), or
#      - the Machine that now uses the slot is newer than the Node (a Node of
#        an earlier VM in this slot).
#    Such a Node blocks the next worker in that slot: the machine-approver does
#    not approve the kubelet CSR of a node name that already exists.
# 3. power on workers that Metal3 gave up on: a host in POWER_HOSTS (the
#    installed workers and the autoscale slots, never a master) that is
#    provisioned, should be online, is off and has had a "power management
#    error" for MIN_AGE seconds (e.g. its VM could not start while the storage
#    was down). Ironic keeps such a host off - a VM started by hand is switched
#    off again - so ask Metal3 for a reboot (reboot.metal3.io) once; it powers
#    the host on again through the Redfish BMC.
set -euo pipefail
NS=openshift-machine-api
MIN_AGE="${MIN_AGE:-600}"
POWER_HOSTS="${POWER_HOSTS:-}"
now="$(date +%s)"
epoch() { date -d "${1:-1970-01-01T00:00:00Z}" +%s; }

# machine -> created|node it links to; node -> created|Ready
declare -A M_CREATED LINKED N_CREATED N_READY
while IFS='|' read -r m created node; do
  [[ -z "$m" ]] && continue
  M_CREATED[$m]="$created"
  [[ -n "$node" ]] && LINKED[$node]="$m"
done < <(oc -n "$NS" get machines.machine.openshift.io -o \
  jsonpath='{range .items[*]}{.metadata.name}{"|"}{.metadata.creationTimestamp}{"|"}{.status.nodeRef.name}{"\n"}{end}')
while IFS='|' read -r n created ready; do
  [[ -z "$n" ]] && continue
  N_CREATED[$n]="$created"; N_READY[$n]="$ready"
done < <(oc get nodes -o \
  jsonpath='{range .items[*]}{.metadata.name}{"|"}{.metadata.creationTimestamp}{"|"}{.status.conditions[?(@.type=="Ready")].status}{"\n"}{end}')

stale_node() {  # stale_node <slot> <consumer machine or "">
  local slot="$1" consumer="$2" why=""
  [[ -n "${N_CREATED[$slot]:-}" ]] || return 0            # no Node with this name
  [[ -z "${LINKED[$slot]:-}" ]] || return 0                # a Machine owns it
  [[ "${N_READY[$slot]:-}" != True ]] || { echo "$slot: Node is Ready but no Machine links to it - leaving it"; return 0; }
  if [[ -z "$consumer" ]]; then
    why="host is free"
  elif [[ -n "${M_CREATED[$consumer]:-}" ]] && (( $(epoch "${N_CREATED[$slot]}") < $(epoch "${M_CREATED[$consumer]}") )); then
    why="older than Machine $consumer that now uses the slot"
  else
    return 0                                               # new worker still joining
  fi
  echo "$slot: stale Node (${why}, Ready=${N_READY[$slot]:-?}) - deleting it"
  oc delete node "$slot" --wait=false || echo "$slot: could not delete the Node"
}

oc -n "$NS" get baremetalhosts.metal3.io -l openshift5/role=autoscale-worker -o \
  jsonpath='{range .items[*]}{.metadata.name}{"|"}{.status.operationalStatus}{"|"}{.status.errorType}{"|"}{.spec.consumerRef.name}{"|"}{.status.lastUpdated}{"\n"}{end}' |
while IFS='|' read -r name op err consumer updated; do
  [[ -z "$name" ]] && continue
  stale_node "$name" "$consumer"
  if [[ -n "$consumer" ]]; then continue; fi                 # a worker runs on it
  if [[ "$op" != "error" && -z "$err" ]]; then continue; fi   # healthy
  age=$(( now - $(epoch "$updated") ))
  if (( age < MIN_AGE )); then
    echo "$name: ${err:-error} for ${age}s - waiting (BMO may still recover it)"
    continue
  fi
  if [[ ! -s "/manifests/$name.yaml" ]]; then
    echo "$name: ${err:-error}, but no manifest to re-create it from - skipping"
    continue
  fi
  echo "$name: ${err:-error} for ${age}s - registering it again"
  oc -n "$NS" delete baremetalhosts.metal3.io "$name" --wait=true --timeout=10m
  oc apply -f "/manifests/$name.yaml"
done
power_recover() {
  local name state online powered op err updated ann age
  oc -n "$NS" get baremetalhosts.metal3.io -o \
    jsonpath='{range .items[*]}{.metadata.name}{"|"}{.status.provisioning.state}{"|"}{.spec.online}{"|"}{.status.poweredOn}{"|"}{.status.operationalStatus}{"|"}{.status.errorType}{"|"}{.status.lastUpdated}{"|"}{.metadata.annotations}{"\n"}{end}' |
  while IFS='|' read -r name state online powered op err updated ann; do
    [[ -z "$name" ]] && continue
    [[ " $POWER_HOSTS " == *" $name "* ]] || continue                  # never a master
    [[ "$state" == provisioned && "$online" == true && "$powered" != true ]] || continue
    [[ "$op" == error && "$err" == "power management error" ]] || continue
    if [[ "$ann" == *'reboot.metal3.io'* ]]; then
      echo "$name: power management error, a reboot is already requested - waiting"
      continue
    fi
    age=$(( now - $(epoch "$updated") ))
    if (( age < MIN_AGE )); then
      echo "$name: power management error for ${age}s - waiting (BMO may still recover it)"
      continue
    fi
    echo "$name: off with a power management error for ${age}s - asking Metal3 to power it on (reboot.metal3.io)"
    oc -n "$NS" annotate baremetalhosts.metal3.io "$name" reboot.metal3.io= --overwrite ||
      echo "$name: could not request the reboot"
  done
}
power_recover

echo "repair check done"
