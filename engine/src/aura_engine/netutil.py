"""LAN IP detection and self-signed certificate generation."""

from __future__ import annotations

import datetime as dt
import ipaddress
import os
import socket
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

ENGINE_ROOT = Path(__file__).resolve().parents[2]
CERT_DIR = ENGINE_ROOT / ".certs"
CERT_VALID_DAYS = 397  # Apple rejects TLS server certs valid for longer than 398 days


def lan_ip() -> str:
    """Best-effort primary LAN IPv4. No packets are sent (UDP connect only sets the route)."""
    override = os.environ.get("AURA_LAN_IP")
    if override:
        return override
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("10.254.254.254", 1))
        ip = sock.getsockname()[0]
    except OSError:
        ip = "127.0.0.1"
    finally:
        sock.close()
    return ip


def _cert_has_ip(cert_path: Path, ip: str) -> bool:
    try:
        cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        not_after = cert.not_valid_after_utc
    except (OSError, ValueError, x509.ExtensionNotFound):
        return False
    if not_after - dt.timedelta(days=7) < dt.datetime.now(dt.UTC):
        return False
    return ipaddress.ip_address(ip) in san.get_values_for_type(x509.IPAddress)


def ensure_cert(cert_dir: Path = CERT_DIR, ip: str | None = None) -> tuple[Path, Path]:
    """Return (cert.pem, key.pem); (re)generate when missing, expiring or the LAN IP changed."""
    ip = ip or lan_ip()
    cert_path, key_path = cert_dir / "cert.pem", cert_dir / "key.pem"
    if cert_path.exists() and key_path.exists() and _cert_has_ip(cert_path, ip):
        return cert_path, key_path
    cert_dir.mkdir(parents=True, exist_ok=True)
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "AURA local engine")])
    ips = {ipaddress.ip_address("127.0.0.1"), ipaddress.ip_address(ip)}
    san = [x509.DNSName("localhost"), *(x509.IPAddress(a) for a in sorted(ips, key=str))]
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=CERT_VALID_DAYS))
        .add_extension(x509.SubjectAlternativeName(san), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True, key_cert_sign=True, crl_sign=False,
                content_commitment=False, key_encipherment=False, data_encipherment=False,
                key_agreement=False, encipher_only=False, decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(key, hashes.SHA256())
    )
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    os.chmod(key_path, 0o600)
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return cert_path, key_path
