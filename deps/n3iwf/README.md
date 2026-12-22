# N3IWF

This component deploys the Non-3GPP Interworking Function (N3IWF) in a Docker
container and connects it to the Aether SD-Core.

It is part of OnRamp and is run from the root of this repository: the playbooks
use roles in `deps/common/roles` and settings in the top-level `vars/main.yml`.
(The former `aether-n3iwf` repository is archived.) The blueprint is described
in the [Aether documentation](https://docs.aetherproject.org/onramp/n3iwf.html).

## Step-by-Step Installation
To install N3IWF, follow these steps from the root of the OnRamp repository,
with the 5G Core already running:

1. Copy `vars/main-n3iwf.yml` to `vars/main.yml`, and list the N3IWF node(s)
   under `[n3iwf_nodes]` in `hosts.ini`. There must be one entry in
   `n3iwf.servers` per node.
2. Set the variables for your deployment. **The addresses in the file are
   examples and must be replaced.**
   - `n3iwf_ip`: address the UEs connect to (IKE and IPsec). The interface that
     holds it is the parent of the `ipsec` interfaces towards the UEs.
   - `n2_ip` and `n3_ip`: addresses for N2 (AMF) and N3 (UPF).
   - `upf_next_hop` (optional): address of the Core node on the N3 network, used
     as next hop towards the UPF. Defaults to `core.amf.ip`; set it when N2 and
     N3 are separate networks, or uplink user traffic leaves on N2.
   - `nwu_ip`: address of the N3IWF inside the IPsec tunnels, in CIDR form. UEs
     get their inner address from this subnet. The N3IWF creates it, so it must
     not be in use elsewhere.
   - `core.amf.ip`: address of the AMF.
   - `conf_file`: N3IWF config template (PLMN, TAC, slice, FQDN).

   The container uses the host's network (`network.name: host`), so `n3iwf_ip`,
   `n2_ip` and `n3_ip` must already be configured on the node. They can be the
   same address.
3. Install Docker by running `make n3iwf-docker-install`.
   Note: If docker already installed then ignore this step
4. Set up the node's kernel parameters and its route to the UPF by running
   `make n3iwf-router-install`.
      - To undo it, run `make n3iwf-router-uninstall`.
5. Start the N3IWF Docker container using `make n3iwf-start`.
      - To stop the N3IWF, run `make n3iwf-stop`.

`make n3iwf-start` waits until the N3IWF has connected to the AMF and serves IKE,
and fails with the end of the container's log if it does not. The container
restarts by itself, so an N3IWF that started before the AMF connects once the AMF
is up. Run `make n3iwf-start` again to apply a changed config; the container is
restarted only if the config or the certificate changed.

### One-Step Installation
To install/deploy N3IWF in a single step, run `make n3iwf-install`.

### Files on the Node
| Path | Content |
|---|---|
| `/var/lib/n3iwf/conf/n3iwf-config.yaml` | rendered config |
| `/var/lib/n3iwf/tls/n3iwf.key` | private key |
| `/var/lib/n3iwf/tls/n3iwf.crt` | self-signed certificate, issued for the `fqdn` of the config |

A UE that authenticates the N3IWF has to trust `n3iwf.crt`. The certificate is
valid for 365 days. `make n3iwf-start` keeps it while it is valid, and issues a new
one when it has expired or `fqdn` changed; UEs then need the new one.

### Uninstall
To uninstall/remove N3IWF, run `make n3iwf-uninstall`.

This removes the rendered config but **keeps** `/var/lib/n3iwf/tls/`, so that UEs
still trust the N3IWF after a reinstall. Remove that directory yourself when the
node is decommissioned, or to have new ones generated.
