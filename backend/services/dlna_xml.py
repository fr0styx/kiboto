"""Kiboto's DLNA media server: the XML it speaks (UPnP Device Architecture 1.0, ContentDirectory:1,
ConnectionManager:1, DIDL-Lite).

The device description, the three service descriptions (SCPD), SOAP answers and faults, and the
reading of a SOAP request. Every value written goes through text() or attr(), which escape it and
drop characters XML 1.0 can't carry, so a file named "Tom & Jerry <1>" or one with a control
character in its name still gives a document a TV can read. A request with a DOCTYPE is refused
before it is parsed (no entities, no outside references).
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape, quoteattr

from backend.services.dlna_ssdp import CONNECTION_MANAGER, CONTENT_DIRECTORY, DEVICE, REGISTRAR

_NOT_XML = re.compile("[^\u0009\u000a\u000d -퟿-�\U00010000-\U0010ffff]")
SOAP_ENV = "http://schemas.xmlsoap.org/soap/envelope/"
MAX_REQUEST = 64 * 1024
DIDL_OPEN = (
    '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" xmlns:dc="http://purl.org/dc/elements/1.1/"'
    ' xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/" xmlns:dlna="urn:schemas-dlna-org:metadata-1-0/">'
)
DIDL_CLOSE = "</DIDL-Lite>"

# (url name, service type, service id) of each service the device offers
SERVICE_TABLE = (
    ("ContentDirectory", CONTENT_DIRECTORY, "urn:upnp-org:serviceId:ContentDirectory"),
    ("ConnectionManager", CONNECTION_MANAGER, "urn:upnp-org:serviceId:ConnectionManager"),
    ("X_MS_MediaReceiverRegistrar", REGISTRAR, "urn:microsoft.com:serviceId:X_MS_MediaReceiverRegistrar"),
)


def clean(value: object) -> str:
    """The value as text XML can carry: characters it can't are left out."""
    return _NOT_XML.sub("", str(value))


def text(value: object) -> str:
    return escape(clean(value))


def attr(value: object) -> str:
    """The value as a quoted attribute (with its quotes)."""
    return quoteattr(clean(value))


def description(name: str, uuid: str) -> bytes:
    """The device description a TV reads first (LOCATION of the announcements)."""
    services = "".join(
        f"<service><serviceType>{stype}</serviceType><serviceId>{sid}</serviceId>"
        f"<SCPDURL>/dlna/{url}.xml</SCPDURL><controlURL>/dlna/control/{url}</controlURL>"
        f"<eventSubURL>/dlna/event/{url}</eventSubURL></service>"
        for url, stype, sid in SERVICE_TABLE
    )
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<root xmlns="urn:schemas-upnp-org:device-1-0" xmlns:dlna="urn:schemas-dlna-org:device-1-0">'
        "<specVersion><major>1</major><minor>0</minor></specVersion>"
        f"<device><deviceType>{DEVICE}</deviceType><friendlyName>{text(name)}</friendlyName>"
        "<manufacturer>Kiboto</manufacturer><manufacturerURL>https://kiboto.net</manufacturerURL>"
        "<modelDescription>Kiboto home NAS media server</modelDescription><modelName>Kiboto</modelName>"
        "<modelNumber>2</modelNumber><modelURL>https://kiboto.net</modelURL>"
        f"<UDN>uuid:{text(uuid)}</UDN><dlna:X_DLNADOC>DMS-1.50</dlna:X_DLNADOC>"
        f"<serviceList>{services}</serviceList></device></root>"
    ).encode()


# --- service descriptions ---------------------------------------------------------------------------
# action -> [(argument, direction, related state variable)]
_CD_ACTIONS = {
    "Browse": [
        ("ObjectID", "in", "A_ARG_TYPE_ObjectID"),
        ("BrowseFlag", "in", "A_ARG_TYPE_BrowseFlag"),
        ("Filter", "in", "A_ARG_TYPE_Filter"),
        ("StartingIndex", "in", "A_ARG_TYPE_Index"),
        ("RequestedCount", "in", "A_ARG_TYPE_Count"),
        ("SortCriteria", "in", "A_ARG_TYPE_SortCriteria"),
        ("Result", "out", "A_ARG_TYPE_Result"),
        ("NumberReturned", "out", "A_ARG_TYPE_Count"),
        ("TotalMatches", "out", "A_ARG_TYPE_Count"),
        ("UpdateID", "out", "A_ARG_TYPE_UpdateID"),
    ],
    "GetSearchCapabilities": [("SearchCaps", "out", "SearchCapabilities")],
    "GetSortCapabilities": [("SortCaps", "out", "SortCapabilities")],
    "GetSystemUpdateID": [("Id", "out", "SystemUpdateID")],
}
_CD_VARS = [
    ("A_ARG_TYPE_ObjectID", "string", ""),
    ("A_ARG_TYPE_BrowseFlag", "string", "BrowseMetadata,BrowseDirectChildren"),
    ("A_ARG_TYPE_Filter", "string", ""),
    ("A_ARG_TYPE_Index", "ui4", ""),
    ("A_ARG_TYPE_Count", "ui4", ""),
    ("A_ARG_TYPE_SortCriteria", "string", ""),
    ("A_ARG_TYPE_Result", "string", ""),
    ("A_ARG_TYPE_UpdateID", "ui4", ""),
    ("SearchCapabilities", "string", ""),
    ("SortCapabilities", "string", ""),
    ("SystemUpdateID", "ui4", "events"),
]
_CM_ACTIONS = {
    "GetProtocolInfo": [("Source", "out", "SourceProtocolInfo"), ("Sink", "out", "SinkProtocolInfo")],
    "GetCurrentConnectionIDs": [("ConnectionIDs", "out", "CurrentConnectionIDs")],
    "GetCurrentConnectionInfo": [
        ("ConnectionID", "in", "A_ARG_TYPE_ConnectionID"),
        ("RcsID", "out", "A_ARG_TYPE_RcsID"),
        ("AVTransportID", "out", "A_ARG_TYPE_AVTransportID"),
        ("ProtocolInfo", "out", "A_ARG_TYPE_ProtocolInfo"),
        ("PeerConnectionManager", "out", "A_ARG_TYPE_ConnectionManager"),
        ("PeerConnectionID", "out", "A_ARG_TYPE_ConnectionID"),
        ("Direction", "out", "A_ARG_TYPE_Direction"),
        ("Status", "out", "A_ARG_TYPE_ConnectionStatus"),
    ],
}
_CM_VARS = [
    ("SourceProtocolInfo", "string", "events"),
    ("SinkProtocolInfo", "string", "events"),
    ("CurrentConnectionIDs", "string", "events"),
    (
        "A_ARG_TYPE_ConnectionStatus",
        "string",
        "OK,ContentFormatMismatch,InsufficientBandwidth,UnreliableChannel,Unknown",
    ),
    ("A_ARG_TYPE_ConnectionManager", "string", ""),
    ("A_ARG_TYPE_Direction", "string", "Input,Output"),
    ("A_ARG_TYPE_ProtocolInfo", "string", ""),
    ("A_ARG_TYPE_ConnectionID", "i4", ""),
    ("A_ARG_TYPE_AVTransportID", "i4", ""),
    ("A_ARG_TYPE_RcsID", "i4", ""),
]
_MR_ACTIONS = {
    "IsAuthorized": [("DeviceID", "in", "A_ARG_TYPE_DeviceID"), ("Result", "out", "A_ARG_TYPE_Result")],
    "IsValidated": [("DeviceID", "in", "A_ARG_TYPE_DeviceID"), ("Result", "out", "A_ARG_TYPE_Result")],
    "RegisterDevice": [
        ("RegistrationReqMsg", "in", "A_ARG_TYPE_RegistrationReqMsg"),
        ("RegistrationRespMsg", "out", "A_ARG_TYPE_RegistrationRespMsg"),
    ],
}
_MR_VARS = [
    ("A_ARG_TYPE_DeviceID", "string", ""),
    ("A_ARG_TYPE_Result", "int", ""),
    ("A_ARG_TYPE_RegistrationReqMsg", "bin.base64", ""),
    ("A_ARG_TYPE_RegistrationRespMsg", "bin.base64", ""),
    ("AuthorizationGrantedUpdateID", "ui4", "events"),
    ("AuthorizationDeniedUpdateID", "ui4", "events"),
    ("ValidationSucceededUpdateID", "ui4", "events"),
    ("ValidationRevokedUpdateID", "ui4", "events"),
]
SCPD_TABLE = {
    "ContentDirectory": (_CD_ACTIONS, _CD_VARS),
    "ConnectionManager": (_CM_ACTIONS, _CM_VARS),
    "X_MS_MediaReceiverRegistrar": (_MR_ACTIONS, _MR_VARS),
}


def _variable(name: str, dtype: str, extra: str) -> str:
    events = "yes" if extra == "events" else "no"
    allowed = ""
    if extra and extra != "events":
        allowed = (
            "<allowedValueList>"
            + "".join(f"<allowedValue>{v}</allowedValue>" for v in extra.split(","))
            + "</allowedValueList>"
        )
    return (
        f'<stateVariable sendEvents="{events}"><name>{name}</name><dataType>{dtype}</dataType>{allowed}</stateVariable>'
    )


def scpd(service: str) -> bytes | None:
    """The description of one service (its actions and state variables); None for an unknown one."""
    if service not in SCPD_TABLE:
        return None
    actions, variables = SCPD_TABLE[service]
    acts = "".join(
        f"<action><name>{name}</name><argumentList>"
        + "".join(
            f"<argument><name>{a}</name><direction>{d}</direction><relatedStateVariable>{v}</relatedStateVariable></argument>"
            for a, d, v in args
        )
        + "</argumentList></action>"
        for name, args in actions.items()
    )
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n<scpd xmlns="urn:schemas-upnp-org:service-1-0">'
        "<specVersion><major>1</major><minor>0</minor></specVersion>"
        f"<actionList>{acts}</actionList>"
        f"<serviceStateTable>{''.join(_variable(*v) for v in variables)}</serviceStateTable></scpd>"
    ).encode()


# --- SOAP -------------------------------------------------------------------------------------------
class SoapError(ValueError):
    """A request that is not a SOAP action Kiboto can read."""


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def read_action(body: bytes) -> tuple[str, dict[str, str]]:
    """(action, {argument: value}) of a SOAP request. Raises SoapError for anything else."""
    if len(body) > MAX_REQUEST:
        raise SoapError("too long")
    if b"<!DOCTYPE" in body.upper() or b"<!ENTITY" in body.upper():
        raise SoapError("a DOCTYPE is not read")
    try:
        root = ET.fromstring(body)
    except ET.ParseError as e:
        raise SoapError("not XML") from e
    soap_body = next((el for el in root if _local(el.tag) == "Body"), None)
    if soap_body is None or not len(soap_body):
        raise SoapError("no SOAP body")
    action = soap_body[0]
    return _local(action.tag), {_local(arg.tag): (arg.text or "") for arg in action}


def envelope(service_type: str, action: str, values: list[tuple[str, object]]) -> bytes:
    """The answer to an action: each value escaped (a DIDL-Lite result is escaped once more here)."""
    args = "".join(f"<{k}>{text(v)}</{k}>" for k, v in values)
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        f'<s:Envelope xmlns:s="{SOAP_ENV}" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
        f'<u:{action}Response xmlns:u="{service_type}">{args}</u:{action}Response></s:Body></s:Envelope>'
    ).encode()


def fault(code: int, description_text: str) -> bytes:
    """A UPnP error (401 invalid action, 402 invalid arguments, 701 no such object, 720 can't process)."""
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        f'<s:Envelope xmlns:s="{SOAP_ENV}" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
        "<s:Fault><faultcode>s:Client</faultcode><faultstring>UPnPError</faultstring><detail>"
        f'<UPnPError xmlns="urn:schemas-upnp-org:control-1-0"><errorCode>{int(code)}</errorCode>'
        f"<errorDescription>{text(description_text)}</errorDescription></UPnPError>"
        "</detail></s:Fault></s:Body></s:Envelope>"
    ).encode()
