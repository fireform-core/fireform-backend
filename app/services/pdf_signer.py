"""Cryptographic PDF signing service using the OS certificate store and pyHanko."""

from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path

from asn1crypto import algos as asn1_algos, x509 as asn1_x509
from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
from pyhanko.sign import fields, signers
from pyhanko_certvalidator.registry import SimpleCertificateStore
from pypdf import PdfReader

from app.core import config
from app.core.errors.base import AppError
from app.services import os_cert_store

logger = logging.getLogger(__name__)

_DEFAULT_SIG_FIELD = "FireFormDigitalSignature"


def _secrets_dir() -> Path:
    directory = config.LLM_SECRET_KEY_FILE.parent
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _meta_path() -> Path:
    return _secrets_dir() / "signing_cert.json"


class OSStoreSigner(signers.Signer):
    """pyHanko Signer backed by the OS certificate store (macOS Keychain / Windows CertStore)."""

    def __init__(self, fingerprint: str, cert_der: bytes):
        asn1_cert = asn1_x509.Certificate.load(cert_der)
        cert_registry = SimpleCertificateStore()
        cert_registry.register(asn1_cert)
        meta = os_cert_store._cert_metadata_from_der(cert_der)
        mech_name = "sha256_ecdsa" if meta["key_type"] == "ec" else "sha256_rsa"
        super().__init__(
            signing_cert=asn1_cert,
            cert_registry=cert_registry,
            signature_mechanism=asn1_algos.SignedDigestAlgorithm({"algorithm": mech_name}),
        )
        self._fingerprint = fingerprint
        self._sig_size = max(256, meta["key_size_bytes"] + 32)

    async def async_sign_raw(
        self, data: bytes, digest_algorithm: str, dry_run: bool = False
    ) -> bytes:
        if dry_run:
            return b"\x00" * self._sig_size
        return os_cert_store.sign_data_with_os_certificate(
            self._fingerprint, data, digest_algorithm
        )


def get_certificate_status() -> dict:
    supported = os_cert_store.is_os_store_supported()
    meta_file = _meta_path()
    if not meta_file.is_file():
        return {
            "configured": False,
            "mode": None,
            "fingerprint": None,
            "subject_cn": None,
            "issuer_cn": None,
            "valid_until": None,
            "filename": None,
            "os_store_supported": supported,
        }
    try:
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {
            "configured": False,
            "mode": None,
            "fingerprint": None,
            "subject_cn": None,
            "issuer_cn": None,
            "valid_until": None,
            "filename": None,
            "os_store_supported": supported,
        }
    if meta.get("mode") != "os" or not meta.get("fingerprint"):
        return {
            "configured": False,
            "mode": None,
            "fingerprint": None,
            "subject_cn": None,
            "issuer_cn": None,
            "valid_until": None,
            "filename": None,
            "os_store_supported": supported,
        }
    return {
        "configured": True,
        "mode": "os",
        "fingerprint": meta.get("fingerprint"),
        "subject_cn": meta.get("subject_cn"),
        "issuer_cn": meta.get("issuer_cn"),
        "valid_until": meta.get("valid_until"),
        "filename": meta.get("filename"),
        "os_store_supported": supported,
    }


def select_os_certificate(fingerprint: str) -> dict:
    certs = os_cert_store.list_os_certificates()
    match = next((c for c in certs if c["fingerprint"] == fingerprint), None)
    if match is None:
        raise AppError(
            "Selected certificate was not found in the OS certificate store.",
            status_code=404,
            error_code="OS_CERTIFICATE_NOT_FOUND",
        )
    meta_payload = {
        "mode": "os",
        "fingerprint": match["fingerprint"],
        "subject_cn": match.get("subject_cn"),
        "issuer_cn": match.get("issuer_cn"),
        "valid_until": match.get("valid_until"),
        "filename": f"OS Keychain ({match.get('subject_cn') or fingerprint[:12]})",
    }
    _meta_path().write_text(json.dumps(meta_payload, indent=2), encoding="utf-8")
    return get_certificate_status()


def delete_certificate() -> None:
    meta_file = _meta_path()
    try:
        if meta_file.is_file():
            meta_file.unlink()
    except OSError:
        pass


def _find_target_signature_field(
    pdf_path: Path,
) -> tuple[str, bool, tuple[int, tuple[float, float, float, float]] | None]:
    """Return (field_name, already_sig_type, (page_idx, rect) | None)."""
    reader = PdfReader(str(pdf_path))
    text_sig_candidate: tuple[str, tuple[int, tuple[float, float, float, float]]] | None = None

    for page_idx, page in enumerate(reader.pages):
        annots = page.get("/Annots") or []
        for annot_ref in annots:
            annot = annot_ref.get_object()
            if annot.get("/Subtype") != "/Widget":
                continue
            parent = annot.get("/Parent")
            parent_obj = parent.get_object() if parent is not None else None
            ft = annot.get("/FT") or (parent_obj.get("/FT") if parent_obj else None)
            name = annot.get("/T") or (parent_obj.get("/T") if parent_obj else None)
            if not name:
                continue
            name_str = str(name)
            rect_raw = annot.get("/Rect")
            box = None
            if rect_raw and len(rect_raw) == 4:
                coords = tuple(float(v) for v in rect_raw)
                box = (page_idx, (coords[0], coords[1], coords[2], coords[3]))
            if ft == "/Sig":
                return name_str, True, box
            if "signature" in name_str.lower() and text_sig_candidate is None and box is not None:
                text_sig_candidate = (name_str, box)

    if text_sig_candidate is not None:
        return text_sig_candidate[0], False, text_sig_candidate[1]
    return _DEFAULT_SIG_FIELD, False, None


def sign_pdf_if_configured(pdf_path: str | Path) -> bool:
    """Cryptographically sign pdf_path using the selected OS certificate, if configured."""
    target_path = Path(pdf_path)
    if not target_path.is_file():
        return False

    meta_file = _meta_path()
    if not meta_file.is_file():
        return False

    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    if meta.get("mode") != "os" or not meta.get("fingerprint"):
        return False

    fingerprint = meta["fingerprint"]
    cert_der = os_cert_store.get_os_certificate_der(fingerprint)
    if not cert_der:
        raise AppError(
            "Configured OS certificate is no longer available in the system store.",
            status_code=500,
            error_code="OS_CERTIFICATE_NOT_FOUND",
        )
    signer = OSStoreSigner(fingerprint, cert_der)

    field_name, is_existing_sig, location = _find_target_signature_field(target_path)

    with tempfile.NamedTemporaryFile(
        dir=str(target_path.parent),
        prefix=f".{target_path.stem}_signed_",
        suffix=".pdf",
        delete=False,
    ) as tmp:
        tmp_path = Path(tmp.name)

    try:
        with target_path.open("rb") as infile:
            writer = IncrementalPdfFileWriter(infile, strict=False)
            if is_existing_sig:
                sig_field_name = field_name
            else:
                sig_field_name = (
                    field_name if field_name == _DEFAULT_SIG_FIELD else f"{field_name}_DigitalSig"
                )
                page_idx, box = location if location is not None else (0, (36.0, 24.0, 260.0, 64.0))
                fields.append_signature_field(
                    writer,
                    fields.SigFieldSpec(
                        sig_field_name=sig_field_name,
                        on_page=page_idx,
                        box=box,
                    ),
                )

            with tmp_path.open("wb") as outfile:
                signers.sign_pdf(
                    writer,
                    signers.PdfSignatureMetadata(
                        field_name=sig_field_name,
                        reason="Signed with FireForm",
                    ),
                    signer=signer,
                    output=outfile,
                )
        os.replace(tmp_path, target_path)
        logger.info("Cryptographically signed PDF %s (field=%s)", target_path.name, sig_field_name)
        return True
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise
