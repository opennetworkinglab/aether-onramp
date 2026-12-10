# aether-ims

Deploys the Aether IMS (VoNR) in the Kubernetes cluster of the SD-Core, with the
`ims` Helm chart published at `oci://ghcr.io/opennetworkinglab/ims` (from the
`ims-helm-charts` repository), in namespace `ims`. The P-CSCF asks the AF of the
core for QoS, which it reaches inside the cluster at
`af.aether-5gc.svc.cluster.local:7782`.

## Scope

The IMS this blueprint supports is the one of `ims-helm-charts`, deployed by this
blueprint in the same Kubernetes cluster as the SD-Core. This is a design choice, and
the configuration of the core follows from it:

- The AF is reached only through its in-cluster Service: OnRamp gives it no external
  address.
- That interface (`/api/nf/...`) is specific to the Aether P-CSCF; it is not a 3GPP
  interface. The AF turns its requests into `Npcf_PolicyAuthorization` requests to the
  PCF, which sets up the QoS flows of the calls, so the IMS needs the AF.

Other deployments have not been tested and are not supported: a third-party IMS, or
the `ims` chart outside this cluster or installed without this blueprint. A
third-party IMS would usually not use the AF at all: its P-CSCF acts as the AF itself
and needs the PCF's `Npcf_PolicyAuthorization` (N5) from outside the cluster.

## Install

1. Copy `vars/main-ims.yml` to `vars/main.yml` and set:
   - `core.ims.pcscf_ip`: the address of the node that runs the P-CSCF and RTPengine.
     They use the node's network so that the UEs reach them through the UPF. The SMF
     gives this address to the UEs as the P-CSCF.
   - `core.ims.ue_ip_pool_ims`: the UE addresses of the `ims` DNN. The core router role
     adds the route to it.
   - `ims.helm.chart_version`: the version of the published `ims` chart (`0.0.5` by
     default). To use a local copy of the chart instead (development, or an airgapped
     site), set `ims.helm.local_charts: true` and `ims.helm.chart_ref` to its path on
     the host that runs Ansible.
2. Install the core with the IMS DNN and the AF: `make aether-k8s-install aether-5gc-install`.
3. Install the IMS: `make aether-ims-install`.

`make aether-ims-uninstall` removes the release and the namespace, and with it the
volume of MySQL, where PyHSS keeps the subscribers.

## Subscribers

With `ims.provisioning.enabled: true` (set in `main-ims.yml`) the install also provisions PyHSS, the HSS of the
IMS, from the simapp configuration the core was installed with: the IMSI ranges and keys of `omec-sub-provision`,
and for every IMSI the MSISDN its device group gives it: at the same position, when the group lists `imsis` and
`msisdns`, or one by one from `msisdn-start` (to `msisdn-end`), when it gives `imsi-start` and `imsi-end`. Only the
device groups a network slice names (`site-device-group`) count: an IMSI of no such group is not served by the core
and is left out; one without an MSISDN stops the install. A UE is defined once, for the core and for the IMS.
Install the core first, since the values file it writes is where the ranges are read. To list the ranges instead,
set `ims.provisioning.from_simapp: false` and `ims.provisioning.subscribers`. A changed key is not updated in an
existing subscriber; see `ims-helm-charts/README.md`.

## What it does

- Checks that the core is installed (Service `af` in `aether-5gc`).
- Takes the PLMN of the IMS domain from the network slices of the core, unless `ims.mcc` and
  `ims.mnc` (or `ims.values.mcc` and `ims.values.mnc`) are set, and checks that it is one of
  the core's.
- Checks that `ims.values.pcscfIp`, if set, is `core.ims.pcscf_ip`: the SMF gives that
  address to the UEs as their P-CSCF.
- Creates namespace `ims`, labelled to allow privileged pods: RTPengine runs privileged, as in
  the Compose file. The P-CSCF does not, and does not change the node's `ip_nonlocal_bind`
  sysctl, unless `ims.values.pcscf.nonlocalBind` is set.
- Gives the IMS DNS Service a fixed address (`ims.dns.cluster_ip`, or
  `ims.values.dns.clusterIP`), which cannot change once the Service exists. Every IMS pod uses
  that DNS as its resolver, so its address has to be known when the pods are created.
  Empty (the default) keeps the one a previous install used, or has Kubernetes allocate
  one from the cluster's Service CIDR: the `dns` Service is created before the chart,
  with the ownership metadata of the release, and Helm adopts it.
- Installs the chart with the values it derives from `core.ims` and `ims`; `ims.values`
  adds or overrides any other value of the chart. The values above are checked whichever
  way they are given.

## Settings

See `vars/main.yml`. The ones to know: `ims.mcc`/`ims.mnc` (the PLMN of the IMS domain,
`ims.mnc<MNC>.mcc<MCC>.3gppnetwork.org`; empty takes the PLMN of the core's network slices, and a
set value has to be one of them),
`ims.host_node` (pins the P-CSCF and RTPengine to a node on a multi-node cluster),
`ims.security_context` (the `securityContext` of every IMS container, chart 0.0.5 or later; empty, the
default, sets `appArmorProfile: {type: Unconfined}` when any Node of the cluster, in the inventory or not,
is Ubuntu 26.04 or later (not only `ims.host_node`, which does not pin MySQL), where the node's AppArmor
keeps a container from signalling its own processes and MySQL crash loops with "pkill: ... Permission denied" and "A mysqld process already exists"; `{}` keeps the AppArmor profile,
any other value is used as given),
`ims.helm.chart_ref` and `ims.helm.chart_version` (the published chart), or
`ims.helm.local_charts: true` with `ims.helm.chart_ref` set to a local copy.
