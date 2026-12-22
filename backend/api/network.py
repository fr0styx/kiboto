"""
Kiboto - Network Management API Router
Provides REST endpoints for network topology, port tuning (MTU, WOL, speed/duplex),
friendly interface aliases, and Docker network management.
"""

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.errors import ApiError
from backend.hardware.net.host import NotOnThisHost, current_host
from backend.hardware.network import (
    create_docker_network,
    delete_docker_network,
    get_bond_config,
    get_bridge_config,
    get_host_ip_config,
    get_network_topology,
    get_port_config,
    get_vlans,
    save_port_alias,
)

router = APIRouter(tags=["Network & Switching"])


def _change(setting: str, target: str, changes: dict) -> dict:
    """A change to the host's wiring: made only where Kiboto manages the host (SET-16, D2)."""
    try:
        return current_host().apply(setting, target, changes)
    except NotOnThisHost as e:
        raise ApiError(409, str(e), "not_on_this_host") from None
    except ValueError as e:  # what was asked cannot be: said as it is
        raise HTTPException(status_code=400, detail=str(e)) from None
    except RuntimeError as e:  # the machine could not do it
        raise HTTPException(status_code=502, detail=str(e)) from None


@router.get("/network/capabilities", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_network_capabilities():
    """What Kiboto may change on this host's network, and where the host's own settings are."""
    return await asyncio.to_thread(lambda: current_host().capabilities())


class HostIpConfigApplyRequest(BaseModel):
    mode: str = Field(default="static", description="Protocol mode: 'dhcp' or 'static'")
    interface: str | None = Field(default="br0", description="Target network interface (e.g. br0, eth0)")
    ip_address: str | None = Field(default=None, description="Static IPv4 address (e.g. 192.168.1.50)")
    netmask: str | None = Field(default="255.255.255.0", description="Subnet mask or CIDR prefix")
    gateway: str | None = Field(default=None, description="Default gateway IPv4 address")
    dns1: str | None = Field(default=None, description="Primary upstream DNS server")
    dns2: str | None = Field(default=None, description="Secondary upstream DNS server")
    timeout_sec: int | None = Field(default=60, ge=10, le=300, description="Canary rollback safety timeout in seconds")
    ipv6_mode: str | None = Field(default=None, description="Kiboto OS: 'auto', 'off' or 'static'")
    ipv6_address: str | None = Field(default=None, description="Kiboto OS: a fixed IPv6 address with its prefix")
    ipv6_gateway: str | None = Field(
        default=None, description="Kiboto OS: the IPv6 router (in the prefix, or link-local)"
    )
    routes: list[dict[str, str]] | None = Field(
        default=None, max_length=16, description="Kiboto OS: further networks, each {destination, gateway}"
    )


class HostIpConfirmRequest(BaseModel):
    canary_id: str | None = Field(default=None, description="Canary test token ID to seal")


class HostIpRevertRequest(BaseModel):
    canary_id: str | None = Field(default=None, description="Canary test token ID to cancel and rollback")


class PortConfigUpdateRequest(BaseModel):
    alias: str | None = Field(default=None, description="User-friendly port description/name")
    mtu: int | None = Field(default=None, ge=68, le=9216, description="Interface MTU (68-9216)")
    wol_enabled: bool | None = Field(default=None, description="Wake-on-LAN magic packet enable")
    autoneg: bool | None = Field(default=True, description="Enable automatic link speed negotiation")
    speed: int | None = Field(default=None, description="Forced link speed in Mbps (e.g. 10000, 2500, 1000, 100)")
    duplex: str | None = Field(default="full", description="Duplex mode: 'full' or 'half'")


class DockerNetworkCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=64, description="Network name")
    driver: str = Field(default="bridge", description="Network driver: 'bridge', 'macvlan', 'ipvlan'")
    subnet: str | None = Field(default="", description="Subnet CIDR (e.g. 172.28.0.0/16)")
    gateway: str | None = Field(default="", description="Gateway IP address (e.g. 172.28.0.1)")


class BondConfigUpdateRequest(BaseModel):
    mode: str = Field(
        default="1",
        description="Bonding mode: '0' (balance-rr), '1' (active-backup), '2' (balance-xor), '4' (802.3ad), '6' (balance-alb)",
    )
    slaves: list[str] = Field(
        ...,
        min_length=1,
        description="list of slave member interfaces to enslave (e.g. ['eth0', 'eth1'])",
    )
    miimon: int | None = Field(
        default=100, ge=10, le=1000, description="MII link monitoring interval in milliseconds (10-1000)"
    )


class BridgeConfigUpdateRequest(BaseModel):
    stp: bool = Field(default=False, description="Enable Spanning Tree Protocol (STP) to prevent network loops")
    forward_delay: int | None = Field(default=0, ge=0, le=30, description="Bridge forward delay in seconds (0-30)")
    members: list[str] = Field(
        default_factory=list, description="list of member interfaces attached to the bridge (e.g. ['bond0'])"
    )


class VlanCreateRequest(BaseModel):
    parent: str = Field(..., description="Parent network interface name (e.g. eth0, br0, bond0)")
    vlan_id: int = Field(..., ge=1, le=4094, description="802.1Q VLAN Tag ID (1-4094)")
    alias: str | None = Field(default="", description="Friendly role/purpose alias for this VLAN")


@router.get("/network/topology", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_network_topology_endpoint():
    """Retrieve full host network topology, physical NICs, bridges, bonds, and Docker networks."""
    return await asyncio.to_thread(get_network_topology)


@router.get("/network/port/{iface_name}", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_port_config_endpoint(iface_name: str):
    """Retrieve configuration, live capabilities, and alias for a specific interface."""
    res = await asyncio.to_thread(get_port_config, iface_name)
    if res.get("status") == "error":
        raise HTTPException(status_code=404, detail=res.get("message", "Interface not found"))
    return res


@router.post("/network/port/{iface_name}", dependencies=[Depends(require_scope("system:config"))])
async def update_port_config_endpoint(iface_name: str, req: PortConfigUpdateRequest):
    """A port's nickname (always), or its packet size, speed or Wake-on-LAN (only on a host Kiboto manages; 409 not_on_this_host elsewhere)."""
    updates = req.model_dump(exclude_unset=True)
    alias = updates.pop("alias", None)
    res: dict = {"status": "ok"}
    if updates:  # packet size, speed, Wake-on-LAN: the host's wiring, refused whole where it is not Kiboto's
        res = await asyncio.to_thread(_change, "port", iface_name, updates)
    if alias is not None:  # the nickname is Kiboto's own label
        res["alias"] = await asyncio.to_thread(save_port_alias, iface_name, alias)
    return res


@router.post("/network/docker/create", dependencies=[Depends(require_scope("containers:manage"))])
async def create_docker_network_endpoint(req: DockerNetworkCreateRequest):
    """Create a new Docker bridge or custom network."""
    res = await asyncio.to_thread(
        create_docker_network,
        name=req.name,
        driver=req.driver,
        subnet=req.subnet or "",
        gateway=req.gateway or "",
    )
    if res.get("status") == "error":
        raise HTTPException(status_code=400, detail=res.get("message", "Failed to create Docker network"))
    return res


@router.delete("/network/docker/{net_id_or_name}", dependencies=[Depends(require_scope("containers:manage"))])
async def delete_docker_network_endpoint(net_id_or_name: str):
    """Delete a custom Docker network."""
    res = await asyncio.to_thread(delete_docker_network, net_id_or_name)
    if res.get("status") == "error":
        raise HTTPException(status_code=400, detail=res.get("message", "Failed to delete Docker network"))
    return res


@router.get("/network/host/config", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_host_ip_config_endpoint():
    """Retrieve host IP assignment mode, primary interface, netmask, gateway, and DNS servers."""
    return await asyncio.to_thread(get_host_ip_config)


@router.post("/network/host/apply", dependencies=[Depends(require_scope("system:config"))])
async def apply_host_ip_config_endpoint(req: HostIpConfigApplyRequest):
    """Change the host's address: only on a host Kiboto manages (409 not_on_this_host elsewhere)."""
    return await asyncio.to_thread(_change, "address", "", req.model_dump(exclude_unset=True))


@router.post("/network/host/confirm", dependencies=[Depends(require_scope("system:config"))])
async def confirm_host_ip_config_endpoint(req: HostIpConfirmRequest | None = None):
    """Keep a trial address: only on a host Kiboto manages (409 not_on_this_host elsewhere)."""
    return await asyncio.to_thread(_change, "address", "", {"confirm": req.canary_id if req else None})


@router.post("/network/host/revert", dependencies=[Depends(require_scope("system:config"))])
async def revert_host_ip_config_endpoint(req: HostIpRevertRequest | None = None):
    """Go back from a trial address: only on a host Kiboto manages (409 not_on_this_host elsewhere)."""
    return await asyncio.to_thread(_change, "address", "", {"revert": req.canary_id if req else None})


class HostBridgeRequest(BaseModel):
    on: bool
    interface: str = Field(default="", max_length=15, description="The port the bridge takes (when turning it on)")


@router.post("/network/host/bridge", dependencies=[Depends(require_scope("system:config"))])
async def host_bridge_endpoint(req: HostBridgeRequest):
    """On a machine set up for Kiboto: puts the main port into the bridge virtual machines join,
    or takes it away. A trial like an address change (409 not_on_this_host elsewhere)."""
    from backend import runtime

    if not runtime.managed_host():
        raise ApiError(
            409, "This is changed in the host system's own network settings, not in Kiboto.", "not_on_this_host"
        )
    from backend.hardware.net import host_ip, managed

    now = await asyncio.to_thread(host_ip.get_host_ip_config)
    try:
        from backend import door

        return await asyncio.to_thread(
            door.via,
            "network.try_bridge",
            managed.start_bridge_trial,
            on=req.on,
            port=req.interface or now.get("interface", ""),
            now=now,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e)) from None


class HostKeepRequest(BaseModel):
    canary_id: str = Field(min_length=16, max_length=128, description="The key of the change being tried")


@router.post("/network/host/keep")
async def keep_host_ip_config_endpoint(req: HostKeepRequest):
    """Keeps a trial address from the machine's new address, where nobody is signed in yet: the
    trial's own key, which only the link shown to the administrator carries, is the credential.
    It can do nothing else, and nothing at all when no change is being tried."""
    from backend import runtime

    if not runtime.managed_host():
        raise HTTPException(status_code=404, detail="Not found")
    from backend.hardware.net import managed

    try:
        from backend import door

        return await asyncio.to_thread(door.via, "network.keep", managed.keep, key=req.canary_id)
    except ValueError as e:
        raise HTTPException(status_code=403, detail=str(e)) from None


@router.get("/network/bond/{bond_name}", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_bond_config_endpoint(bond_name: str):
    """Retrieve configuration, operational mode, active slave, and candidates for a bonding group."""
    res = await asyncio.to_thread(get_bond_config, bond_name)
    if res.get("status") == "error":
        raise HTTPException(status_code=404, detail=res.get("message", "Bond interface not found"))
    return res


@router.post("/network/bond/{bond_name}", dependencies=[Depends(require_scope("system:config"))])
async def update_bond_config_endpoint(bond_name: str, req: BondConfigUpdateRequest):
    """Change a bond: only on a host Kiboto manages (409 not_on_this_host elsewhere)."""
    return await asyncio.to_thread(_change, "bond", bond_name, req.model_dump(exclude_unset=True))


@router.delete("/network/bond/{bond_name}", dependencies=[Depends(require_scope("system:config"))])
async def delete_bond_endpoint(bond_name: str):
    """Take a bond apart: only on a host Kiboto manages (409 not_on_this_host elsewhere)."""
    return await asyncio.to_thread(_change, "bond", bond_name, {"delete": True})


@router.get("/network/bridge/{br_name}", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_bridge_config_endpoint(br_name: str):
    """Retrieve configuration, STP state, forward delay, and members for a virtual bridge."""
    res = await asyncio.to_thread(get_bridge_config, br_name)
    if res.get("status") == "error":
        raise HTTPException(status_code=404, detail=res.get("message", "Bridge interface not found"))
    return res


@router.post("/network/bridge/{br_name}", dependencies=[Depends(require_scope("system:config"))])
async def update_bridge_config_endpoint(br_name: str, req: BridgeConfigUpdateRequest):
    """Change a bridge: only on a host Kiboto manages (409 not_on_this_host elsewhere)."""
    return await asyncio.to_thread(_change, "bridge", br_name, req.model_dump(exclude_unset=True))


@router.get("/network/vlans", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_vlans_endpoint():
    """list all active and configured 802.1Q VLAN sub-interfaces."""
    return {"status": "ok", "vlans": await asyncio.to_thread(get_vlans)}


@router.post("/network/vlan/create", dependencies=[Depends(require_scope("system:config"))])
async def create_vlan_endpoint(req: VlanCreateRequest):
    """Add a VLAN: only on a host Kiboto manages (409 not_on_this_host elsewhere)."""
    return await asyncio.to_thread(_change, "vlan", req.parent, req.model_dump(exclude_unset=True))


@router.delete("/network/vlan/{vlan_iface}", dependencies=[Depends(require_scope("system:config"))])
async def delete_vlan_endpoint(vlan_iface: str):
    """Remove a VLAN: only on a host Kiboto manages (409 not_on_this_host elsewhere)."""
    return await asyncio.to_thread(_change, "vlan", vlan_iface, {"delete": True})


class RemoteAccessConnectRequest(BaseModel):
    login_server: str = Field(default="", max_length=255, description="A Headscale server; empty for Tailscale")
    auth_key: str = Field(default="", max_length=512, description="A pre-auth key, to sign in without a browser")
    # Kiboto OS: the container gets the host's network and NET_ADMIN only with an admin's password
    current_password: str | None = Field(default=None, max_length=1024)
    mfa_code: str | None = Field(default=None, max_length=64)


async def _with_admin_password(app: str, principal: Any, password: str | None, code: str | None, run: Any) -> Any:
    """run(reauth) in a thread; on Kiboto OS a container with the host's network asks for an admin's
    password first (409, the page asks and sends it again), checked by the root service too."""
    from backend.api.elevation_auth import reauth_from
    from backend.errors import ApiError, said
    from backend.services import elevation_password

    reauth = await asyncio.to_thread(reauth_from, principal, password, code)
    try:
        done = await asyncio.to_thread(run, reauth)
    except elevation_password.PasswordNeeded as e:
        return elevation_password.answer(app, e.reasons, getattr(principal, "user_id", "") or "")
    except elevation_password.PasswordRefused as e:
        raise ApiError(403, str(e), "reauth_failed", text=said("elevation_reauth")) from None
    elevation_password.used(reauth)
    return done


class RemoteAccessPublishRequest(BaseModel):
    app_port: int | None = Field(default=None, ge=1, le=65535, description="The port Kiboto is opened on here")


def _remote(fn, *args):
    from backend.services.remote_access import RemoteAccessError

    try:
        return fn(*args)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    except RemoteAccessError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None


def _may_change(principal: AuthenticatedPrincipal) -> bool:
    return principal.has_scope("system:config")


@router.get("/network/exposure", dependencies=[Depends(require_scope("system:view"))])
async def get_exposure():
    """What reaches this NAS from outside, read from the live settings: off, private (Tailscale or
    NetBird) or public (what Funnel publishes), with a tone and its reason (SET-24)."""
    from backend.services import exposure

    return await asyncio.to_thread(exposure.summary)


@router.get("/network/remote-access", dependencies=[Depends(require_scope("system:view"))])
async def get_remote_access(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Use from anywhere (COMP-01): tailnet state, sign-in link, and the addresses to open.
    The sign-in link only for someone who may change settings: opened with another account, it
    joins the NAS to that account's network (SET-02)."""
    from backend.services import remote_access

    st = await asyncio.to_thread(remote_access.status)
    return st if _may_change(principal) else {**st, "auth_url": ""}


def _ask_before_installing_tailscale(request: Request, principal: AuthenticatedPrincipal) -> None:
    """Putting Tailscale on the NAS means a container on the host's network that may change its
    network settings: asked on the server, once, before it is created (SET-02)."""
    from backend.confirmations import confirm_or_raise
    from backend.hardware.net import tailscale

    if not tailscale.installed():
        confirm_or_raise(request, principal, "network.tailscale_install", "tailscale")


class NetbirdConnectRequest(BaseModel):
    setup_key: str = Field(..., max_length=128, description="A setup key from NetBird Cloud or your own NetBird server")
    management_url: str = Field(
        default="", max_length=255, description="Your own NetBird server; empty for NetBird Cloud"
    )
    current_password: str | None = Field(default=None, max_length=1024)  # Kiboto OS: an admin's, for its container
    mfa_code: str | None = Field(default=None, max_length=64)


@router.get("/network/remote-access/netbird", dependencies=[Depends(require_scope("system:view"))])
async def get_netbird(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """NetBird's state (SET-16N); the address and devices only for someone who may change settings."""
    from backend.services import netbird

    s = await asyncio.to_thread(netbird.status)
    if _may_change(principal):
        return s
    return {"state": s.get("state")}


@router.post("/network/remote-access/netbird/connect", dependencies=[Depends(require_scope("system:config"))])
async def post_netbird_connect(
    req: NetbirdConnectRequest, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Joins NetBird with a setup key; asks first before its container is put on the host's network."""
    from backend.confirmations import confirm_or_raise
    from backend.services import netbird

    if not (await asyncio.to_thread(netbird.container))["exists"]:
        confirm_or_raise(request, principal, "network.netbird_install", "netbird")
    try:
        return await _with_admin_password(
            "NetBird",
            principal,
            req.current_password,
            req.mfa_code,
            lambda reauth: netbird.connect(req.setup_key, req.management_url, reauth),
        )
    except netbird.NetbirdError as e:
        raise ApiError(400, str(e), "netbird_failed") from None


@router.post("/network/remote-access/netbird/disconnect", dependencies=[Depends(require_scope("system:config"))])
async def post_netbird_disconnect():
    """Leaves NetBird; the container and its sign-in stay for next time."""
    from backend.services import netbird

    return await asyncio.to_thread(netbird.disconnect)


class HeadscaleOnRequest(BaseModel):
    # its certificate comes from Let's Encrypt, which accepts its Subscriber Agreement: the person said so
    accept_terms: bool = False
    staging: bool = Field(default=False, description="Let's Encrypt's test service (phones won't trust it)")
    current_password: str | None = Field(default=None, max_length=1024)  # Kiboto OS: an admin's, for its container
    mfa_code: str | None = Field(default=None, max_length=64)


@router.get("/network/headscale", dependencies=[Depends(require_scope("system:view"))])
async def get_headscale(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Kiboto's own remote access server (Headscale), off by default; its name,
    certificate and errors only for someone who may change settings."""
    from backend.services import headscale_server

    st = await asyncio.to_thread(headscale_server.status)
    return st if _may_change(principal) else {"state": st["state"]}


@router.post("/network/headscale/on", dependencies=[Depends(require_scope("system:config"))])
async def post_headscale_on(
    req: HeadscaleOnRequest, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Turns the server on: a certificate for the Dynamic DNS name, then its container. Asks first;
    on Kiboto OS an admin's password allows the container. The firewall stays closed to the outside."""
    from backend.confirmations import confirm_or_raise
    from backend.services import acme_dns, headscale_server, headscale_upgrade

    if not req.accept_terms:
        raise ApiError(
            400,
            "The server's certificate comes from Let's Encrypt, which accepts its Subscriber Agreement: send accept_terms true.",
            "terms_not_accepted",
            extra={"terms": acme_dns.TERMS},
        )
    confirm_or_raise(request, principal, "network.headscale_on", headscale_server.CONTAINER)
    try:
        return await _with_admin_password(
            "Headscale",
            principal,
            req.current_password,
            req.mfa_code,
            # a container of the version before goes through the pinned upgrade, with its way back (H5)
            lambda reauth: headscale_upgrade.turn_on(
                reauth, staging=req.staging, actor=principal.username, ip=request.client.host if request.client else ""
            ),
        )
    except headscale_server.HeadscaleError as e:
        raise ApiError(400, str(e), e.code) from None


@router.post("/network/headscale/off", dependencies=[Depends(require_scope("system:config"))])
async def post_headscale_off():
    """Closes the firewall to the server, then stops it; its devices and keys are kept for next time.
    The home network and home internet it offered administrators turn off with it. A NAS on it goes
    back to the Tailscale sign-in it kept, if there is one."""
    from backend.services import headscale_join, headscale_offer, headscale_server

    st = await asyncio.to_thread(headscale_server.turn_off)
    await asyncio.to_thread(headscale_offer.after_server_off)  # the home network and internet off first
    await asyncio.to_thread(headscale_join.after_server_off)
    return st


@router.post("/network/remote-access/connect", dependencies=[Depends(require_scope("system:config"))])
async def post_remote_access_connect(
    req: RemoteAccessConnectRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Joins Tailscale, or a Headscale server; answers with the sign-in link when one is needed."""
    from backend.services import remote_access

    _ask_before_installing_tailscale(request, principal)

    return await _with_admin_password(
        "Tailscale",
        principal,
        req.current_password,
        req.mfa_code,
        lambda reauth: _remote(remote_access.connect, req.login_server, req.auth_key, reauth),
    )


@router.post("/network/remote-access/publish", dependencies=[Depends(require_scope("system:config"))])
async def post_remote_access_publish(req: RemoteAccessPublishRequest):
    """HTTPS addresses in the tailnet for Kiboto and Immich."""
    from backend.services import remote_access

    return await asyncio.to_thread(_remote, remote_access.publish, req.app_port)


@router.post("/network/remote-access/disconnect", dependencies=[Depends(require_scope("system:config"))])
async def post_remote_access_disconnect():
    from backend.services import remote_access

    return await asyncio.to_thread(remote_access.disconnect)


@router.get("/network/mesh-vpn", dependencies=[Depends(require_scope("system:view"))])
async def get_mesh_vpn_endpoint(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Retrieves Zero-Trust Mesh VPN telemetry and status for Tailscale and WireGuard. The sign-in
    link, the devices with the addresses they connect from and the names of received files only
    for someone who may change settings; others get the counts (SET-02)."""
    from backend.hardware.network import cached_mesh_vpn_status

    doc = await asyncio.to_thread(cached_mesh_vpn_status)
    if _may_change(principal) or not isinstance(doc, dict):
        return doc
    ts = doc.get("tailscale")
    if isinstance(ts, dict):
        doc = {**doc, "tailscale": {**ts, "auth_url": "", "peers": [], "taildrop_files": []}}
    return doc


def _not_on_own_server() -> None:
    """Tailscale's own two switches act on Tailscale's account only: on this NAS's own Headscale they
    would offer the home network to everyone there."""
    from backend.hardware.net import tailscale
    from backend.services import headscale_state

    if headscale_state.is_own(tailscale.login_server()):
        raise ApiError(
            409,
            "This NAS is on its own server: use the switches on that server's card in Away from home.",
            "own_server",
        )


class TailscaleSetRoutesRequest(BaseModel):
    routes: str = Field(default="", max_length=512)
    enabled: bool = Field(default=True)


class TailscaleSetExitNodeRequest(BaseModel):
    enabled: bool = Field(default=True)


@router.post("/network/mesh-vpn/tailscale/set-routes", dependencies=[Depends(require_scope("system:config"))])
async def post_tailscale_set_routes(req: TailscaleSetRoutesRequest):
    """Advertises or withdraws subnet routes on the Tailscale network. Refused while this NAS is on its
    own server: that server's card has its own switch, for administrators only."""
    from backend.hardware.network import execute_tailscale_set_routes

    _not_on_own_server()

    return await asyncio.to_thread(execute_tailscale_set_routes, routes=req.routes, enabled=req.enabled)


@router.post("/network/mesh-vpn/tailscale/set-exit-node", dependencies=[Depends(require_scope("system:config"))])
async def post_tailscale_set_exit_node(req: TailscaleSetExitNodeRequest):
    """Enables or disables advertising this NAS as a Tailscale Exit Node. Refused while this NAS is on
    its own server (its card has the switch)."""
    from backend.hardware.network import execute_tailscale_set_exit_node

    _not_on_own_server()

    return await asyncio.to_thread(execute_tailscale_set_exit_node, enabled=req.enabled)


@router.post("/network/mesh-vpn/tailscale/reauth", dependencies=[Depends(require_scope("system:config"))])
async def post_tailscale_reauth():
    """Forces node re-authentication before node key expiration."""
    from backend.hardware.network import execute_tailscale_reauth

    return await asyncio.to_thread(execute_tailscale_reauth)


@router.get("/network/ports/listening", dependencies=[Depends(require_scope("system:config", "system:read"))])
async def get_listening_ports():
    """Returns active listening TCP and UDP ports and mapped container services."""
    from backend.hardware.network import get_active_listening_ports

    ports = await asyncio.to_thread(get_active_listening_ports)
    return {"ports": ports, "total": len(ports)}


class NetDiagTargetRequest(BaseModel):
    target: str = Field(min_length=1, max_length=253)
    count: int = Field(default=3, ge=1, le=5)


@router.get("/network/diagnostics/interfaces", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_network_interface_counters() -> dict:
    """Returns per-NIC link state, speed, MTU, traffic totals, and error/drop counters."""
    from backend.services import net_diagnostics

    rows = await asyncio.to_thread(net_diagnostics.interface_counters)
    return {"count": len(rows), "interfaces": rows}


@router.post("/network/diagnostics/ping", dependencies=[Depends(require_scope("system:config"))])
async def run_network_ping(req: NetDiagTargetRequest) -> dict:
    """Runs a bounded 1-5 packet ICMP ping probe against a validated hostname or IP."""
    from backend.config import logger
    from backend.logging_config import one_line
    from backend.services import net_diagnostics

    try:
        res = await asyncio.to_thread(net_diagnostics.ping_host, req.target, req.count)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:
        logger.error("[NetworkAPI] Ping diagnostic failed: %s", one_line(str(e)))
        raise HTTPException(status_code=503, detail="Ping tool is not available on this host.") from e
    return {
        "target": str(res["target"]),
        "method": str(res.get("method") or "icmp"),
        "tcp_port": int(res["tcp_port"]) if res.get("tcp_port") is not None else None,
        "reachable": bool(res["reachable"]),
        "transmitted": int(res["transmitted"]),
        "received": int(res["received"]),
        "loss_percent": float(res["loss_percent"]),
        "min_ms": res["min_ms"],
        "avg_ms": res["avg_ms"],
        "max_ms": res["max_ms"],
    }


@router.post("/network/diagnostics/dns", dependencies=[Depends(require_scope("system:config"))])
async def run_network_dns(req: NetDiagTargetRequest) -> dict:
    """Resolves a hostname to IPv4/IPv6 addresses and measures DNS lookup latency."""
    from backend.services import net_diagnostics

    try:
        res = await asyncio.to_thread(net_diagnostics.dns_lookup, req.target)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {
        "target": str(res["target"]),
        "record_type": str(res.get("record_type") or "A/AAAA"),
        "resolved": bool(res["resolved"]),
        "ptr_hostname": str(res.get("ptr_hostname") or ""),
        "canonical_name": str(res.get("canonical_name") or ""),
        "addresses": [str(a) for a in res["addresses"]],
        "ipv4_addresses": [str(a) for a in res.get("ipv4_addresses") or []],
        "ipv6_addresses": [str(a) for a in res.get("ipv6_addresses") or []],
        "nameservers": [str(n) for n in res.get("nameservers") or []],
        "elapsed_ms": float(res["elapsed_ms"]),
        "error": str(res["error"]),
    }


@router.get("/network/diagnostics/bonds", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_network_bonds_vlans() -> dict:
    """Returns read-only NIC bond slave health, Linux bridges, and 802.1Q VLAN configuration."""
    from backend.services import net_bonds

    res = await asyncio.to_thread(net_bonds.collect)
    return {
        "available": bool(res.get("available")),
        "degraded_bonds": int(res.get("degraded_bonds", 0)),
        "bonds": [
            {
                "name": str(b["name"]),
                "mode": str(b["mode"]),
                "mii_status": str(b["mii_status"]),
                "active_slave": str(b["active_slave"]),
                "degraded": bool(b["degraded"]),
                "slaves": [
                    {
                        "name": str(s["name"]),
                        "mii_status": str(s["mii_status"]),
                        "speed": str(s["speed"]),
                        "link_failures": int(s["link_failures"]),
                    }
                    for s in list(b.get("slaves") or [])
                ],
            }
            for b in list(res.get("bonds") or [])
        ],
        "bridges": [
            {
                "name": str(br["name"]),
                "stp_enabled": bool(br["stp_enabled"]),
                "ports": [str(p) for p in list(br.get("ports") or [])],
            }
            for br in list(res.get("bridges") or [])
        ],
        "vlans": [
            {"interface": str(v["interface"]), "vid": int(v["vid"]), "parent": str(v["parent"])}
            for v in list(res.get("vlans") or [])
        ],
    }


@router.get("/network/diagnostics/softnet", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_network_softnet_conntrack() -> dict:
    """Returns per-CPU SoftIRQ network drop stats and Netfilter conntrack table utilization."""
    from backend.services import net_softnet

    res = await asyncio.to_thread(net_softnet.collect)
    return {
        "available": bool(res.get("available")),
        "conntrack_count": int(res["conntrack_count"]) if res.get("conntrack_count") is not None else None,
        "conntrack_max": int(res["conntrack_max"]) if res.get("conntrack_max") is not None else None,
        "conntrack_pct": float(res["conntrack_pct"]) if res.get("conntrack_pct") is not None else None,
        "total_dropped": int(res.get("total_dropped", 0)),
        "total_time_squeeze": int(res.get("total_time_squeeze", 0)),
        "cpu_count": int(res.get("cpu_count", 0)),
        "cpus": [
            {
                "cpu": int(c["cpu"]),
                "processed": int(c["processed"]),
                "dropped": int(c["dropped"]),
                "time_squeeze": int(c["time_squeeze"]),
            }
            for c in list(res.get("cpus") or [])
        ],
        "status": str(res.get("status") or "ok"),
        "hint": str(res.get("hint") or ""),
    }


@router.get("/network/diagnostics/ethtool", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_network_ethtool_info() -> dict:
    """Returns read-only NIC driver firmware, offload flags (TSO/GSO/GRO), and RX/TX ring buffers."""
    from backend.services import net_ethtool

    res = await asyncio.to_thread(net_ethtool.collect)
    return {
        "available": bool(res.get("available")),
        "ethtool_present": bool(res.get("ethtool_present")),
        "interfaces": [
            {
                "name": str(i["name"]),
                "operstate": str(i["operstate"]),
                "speed_mbps": int(i["speed_mbps"]),
                "mtu": int(i["mtu"]),
                "driver": str(i["driver"]),
                "driver_version": str(i["driver_version"]),
                "firmware": str(i["firmware"]),
                "bus_info": str(i["bus_info"]),
                "offloads": {str(k): str(v) for k, v in dict(i.get("offloads") or {}).items()},
                "rings": {
                    "rx_max": int(i["rings"].get("rx_max", 0)),
                    "tx_max": int(i["rings"].get("tx_max", 0)),
                    "rx_current": int(i["rings"].get("rx_current", 0)),
                    "tx_current": int(i["rings"].get("tx_current", 0)),
                },
                "hint": str(i.get("hint") or ""),
            }
            for i in list(res.get("interfaces") or [])
        ],
    }


@router.get("/network/diagnostics/sockets", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_network_socket_summary() -> dict:
    """Returns kernel TCP/UDP socket state counts and connection health advisories from `/proc/net`."""
    from backend.services import net_sockets

    res = await asyncio.to_thread(net_sockets.collect)
    return {
        "available": bool(res.get("available")),
        "sockets_used": int(res.get("sockets_used", 0)),
        "tcp_total": int(res.get("tcp_total", 0)),
        "udp_total": int(res.get("udp_total", 0)),
        "tcp_orphan": int(res.get("tcp_orphan", 0)),
        "states": {str(k): int(v) for k, v in dict(res.get("states") or {}).items()},
        "status": str(res.get("status") or "ok"),
        "hint": str(res.get("hint") or ""),
    }


@router.get("/network/diagnostics/neighbors", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def get_network_routes_and_neighbors() -> dict:
    """Returns kernel IPv4/IPv6 routing table (`ip -j route`) and ARP/NDP LAN neighbors (`ip -j neigh`)."""
    from backend.services import net_neighbors

    res = await asyncio.to_thread(net_neighbors.collect)
    return {
        "available": bool(res.get("available")),
        "route_count": int(res.get("route_count", 0)),
        "neighbor_count": int(res.get("neighbor_count", 0)),
        "reachable_count": int(res.get("reachable_count", 0)),
        "routes": list(res.get("routes") or []),
        "neighbors": list(res.get("neighbors") or []),
    }


@router.get("/network/diagnostics/listening-ports", dependencies=[Depends(require_scope("system:config"))])
async def get_network_listening_ports() -> dict:
    """Returns open listening TCP/UDP ports, bind addresses, exposure level, and owning processes."""
    from backend.config import logger
    from backend.logging_config import one_line
    from backend.services import listening_ports

    try:
        res = await asyncio.to_thread(listening_ports.list_ports)
    except RuntimeError as e:
        logger.error("[NetworkAPI] List listening ports failed: %s", one_line(str(e)))
        raise HTTPException(status_code=500, detail="Could not list listening ports.") from e
    return {
        "supported": bool(res.get("supported")),
        "total_count": int(res.get("total_count", 0)),
        "exposed_count": int(res.get("exposed_count", 0)),
        "ports": list(res.get("ports") or []),
    }


# Removed in SET-16 (decisions D3 and D5, and the old connect form the "Use from anywhere" card
# replaced): for one release these answer 410 with what replaced them, so a script that still
# calls them learns why instead of meeting a 404.
_GONE = {
    ("POST", "/network/mesh-vpn/tailscale/up"): "Use POST /api/network/remote-access/connect.",
    ("POST", "/network/mesh-vpn/tailscale/down"): "Use POST /api/network/remote-access/disconnect.",
    ("POST", "/network/mesh-vpn/tailscale/deploy"): "Use POST /api/network/remote-access/connect.",
    (
        "POST",
        "/network/mesh-vpn/tailscale/set-ssh",
    ): "Tailscale SSH was removed: it opened the Tailscale container, not the NAS.",
    ("POST", "/network/mesh-vpn/tailscale/set-serve"): "Use POST /api/network/remote-access/publish.",
    ("POST", "/network/mesh-vpn/tailscale/taildrop/receive"): "Taildrop was removed.",
    ("GET", "/network/mesh-vpn/tailscale/taildrop/files"): "Taildrop was removed.",
    ("POST", "/network/mesh-vpn/tailscale/ping"): "Ping was removed.",
    (
        "POST",
        "/network/mesh-vpn/wireguard/client-config",
    ): "WireGuard was removed: it never produced a working connection.",
    (
        "GET",
        "/network/mesh-vpn/wireguard/subnet-routing",
    ): "WireGuard was removed: it never produced a working connection.",
    (
        "POST",
        "/network/mesh-vpn/wireguard/subnet-routing",
    ): "WireGuard was removed: it never produced a working connection.",
}


def _gone_route(method: str, path: str, why: str) -> None:
    async def gone():
        raise ApiError(410, why, "removed")

    gone.__doc__ = f"Removed (SET-16). {why}"
    scope = "system:view" if method == "GET" else "system:config"
    router.add_api_route(
        path, gone, methods=[method], dependencies=[Depends(require_scope(scope))], include_in_schema=False
    )


for (_method, _path), _why in _GONE.items():
    _gone_route(_method, _path, _why)


@router.get("/network/zero-vpn/plan", dependencies=[Depends(require_scope("system:view"))])
def get_zero_vpn_access_plan() -> dict:
    """Guided preflight plan for zero-VPN family remote access (Tailscale Funnel & Cloudflare Tunnel)."""
    from backend.services.zero_vpn_access import build_zero_vpn_plan

    return {"status": "ok", **build_zero_vpn_plan()}
