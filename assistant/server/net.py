"""Network rules: who may connect, and the certificate for the phone link.

The server only answers devices on the local network or on Tailscale. A
request from the open internet is refused before anything else is looked at.
"""

from __future__ import annotations

import datetime
import ipaddress
import socket
from pathlib import Path

import psutil

# Tailscale gives every device an address in this range.
TAILSCALE = ipaddress.ip_network("100.64.0.0/10")

# The only networks the server answers: this laptop, home networks, Tailscale.
# The list is written out in full on purpose. Python's "is_private" also
# covers some ranges that are not home networks.
ALLOWED_NETWORKS = [ipaddress.ip_network(n) for n in (
    "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16",
    "100.64.0.0/10", "::1/128", "fc00::/7", "fe80::/10",
)]
LOCAL_HOST_NAMES = {"localhost", "127.0.0.1", "::1"}


def _parse(host: str):
    try:
        return ipaddress.ip_address(host.split("%")[0])
    except ValueError:
        return None


def client_allowed(host: str | None) -> bool:
    """True for this laptop, the home network and Tailscale. False for the internet."""
    address = _parse(host or "")
    if address is None:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return any(address.version == network.version and address in network
               for network in ALLOWED_NETWORKS)


def is_loopback(host: str | None) -> bool:
    address = _parse(host or "")
    return bool(address and address.is_loopback)


def host_header_allowed(host_header: str) -> bool:
    """Only accept requests addressed to this laptop by IP, localhost, .local or Tailscale name.

    This stops "DNS rebinding", where a web page on the internet points its own
    name at 127.0.0.1 to reach servers on your laptop.
    """
    host = host_header.strip().lower()
    if host.startswith("["):                      # [::1]:8765
        host = host[1:].split("]")[0]
    elif host.count(":") == 1:
        host = host.split(":")[0]
    if host in LOCAL_HOST_NAMES or host.endswith((".local", ".ts.net")):
        return True
    return _parse(host) is not None and client_allowed(host)


def lan_addresses() -> list[str]:
    """This laptop's addresses on the home network and on Tailscale."""
    found = []
    for addresses in psutil.net_if_addrs().values():
        for item in addresses:
            if item.family == socket.AF_INET:
                address = _parse(item.address)
                if address and not address.is_loopback and client_allowed(item.address):
                    found.append(item.address)
    # Home network first, Tailscale after.
    return sorted(set(found), key=lambda a: (_parse(a) in TAILSCALE, a))


def ensure_certificate(folder: Path) -> tuple[Path, Path]:
    """Make a self-signed certificate for the phone link (once).

    Phones only allow the microphone and camera on https pages, so the phone
    port uses https. The phone shows a warning the first time because the
    certificate is self-made; the README explains this and the Tailscale way
    to get a real certificate.
    """
    cert_path, key_path = folder / "phone-cert.pem", folder / "phone-key.pem"
    if cert_path.exists() and key_path.exists():
        return cert_path, key_path

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Personal Voice Assistant")])
    names: list[x509.GeneralName] = [x509.DNSName("localhost"),
                                     x509.DNSName(socket.gethostname())]
    for address in ["127.0.0.1", *lan_addresses()]:
        names.append(x509.IPAddress(ipaddress.ip_address(address)))
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name).issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=825))
        .add_extension(x509.SubjectAlternativeName(names), critical=False)
        .sign(key, hashes.SHA256())
    )
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()))
    key_path.chmod(0o600)
    return cert_path, key_path
