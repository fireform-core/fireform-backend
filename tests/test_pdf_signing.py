"""Tests for OS-native PDF digital signing, ECDSA DER conversion, and fallback behavior."""

from __future__ import annotations

import hashlib
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.x509.oid import NameOID
from fastapi.testclient import TestClient
from pyhanko.pdf_utils.reader import PdfFileReader
from pypdf import PdfWriter
from pypdf.generic import (
    ArrayObject,
    DictionaryObject,
    FloatObject,
    NameObject,
    TextStringObject,
)

from app.core import config
from app.main import app
from app.models import Template
from app.services import os_cert_store, pdf_signer
from app.services.form import FormService

SAMPLE_PDF = Path(__file__).resolve().parents[1] / "data" / "inputs" / "file_template_manual.pdf"


def _make_rsa_cert_and_key(cn: str = "Test Officer"):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.now(timezone.utc)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=365))
        .sign(key, hashes.SHA256())
    )
    der = cert.public_bytes(serialization.Encoding.DER)
    return key, der, hashlib.sha256(der).hexdigest()


def _make_ec_cert_and_key(cn: str = "Test EC Officer"):
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(timezone.utc)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=365))
        .sign(key, hashes.SHA256())
    )
    der = cert.public_bytes(serialization.Encoding.DER)
    return key, der, hashlib.sha256(der).hexdigest()


def _write_pdf_with_nested_signature_field(path: Path) -> None:
    """One page with an empty /Sig widget whose full name is form1.Signature."""
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    parent = DictionaryObject({NameObject("/T"): TextStringObject("form1")})
    parent_ref = writer._add_object(parent)
    widget_ref = writer._add_object(
        DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Annot"),
                NameObject("/Subtype"): NameObject("/Widget"),
                NameObject("/FT"): NameObject("/Sig"),
                NameObject("/T"): TextStringObject("Signature"),
                NameObject("/Rect"): ArrayObject(FloatObject(v) for v in (150, 690, 350, 720)),
                NameObject("/Parent"): parent_ref,
            }
        )
    )
    parent[NameObject("/Kids")] = ArrayObject([widget_ref])
    page[NameObject("/Annots")] = ArrayObject([widget_ref])
    writer._root_object[NameObject("/AcroForm")] = writer._add_object(
        DictionaryObject({NameObject("/Fields"): ArrayObject([parent_ref])})
    )
    writer.write(path)


def test_raw_ecdsa_to_der_roundtrip():
    key = ec.generate_private_key(ec.SECP256R1())
    message = b"fireform-ecdsa-digest-payload"
    der_sig = key.sign(message, ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der_sig)
    raw_sig = r.to_bytes(32, "big") + s.to_bytes(32, "big")

    converted = os_cert_store._raw_ecdsa_to_der(raw_sig)
    key.public_key().verify(converted, message, ec.ECDSA(hashes.SHA256()))

    with pytest.raises(ValueError):
        os_cert_store._raw_ecdsa_to_der(b"\x01\x02\x03")


def test_select_sign_and_delete_rsa_with_os_store(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LLM_SECRET_KEY_FILE", tmp_path / "secrets" / "llm_secret.key")
    key, der, fp = _make_rsa_cert_and_key("Alex Rivera")
    meta = os_cert_store._cert_metadata_from_der(der)
    cert_entry = {k: v for k, v in meta.items() if k != "der"}

    def fake_sign(fingerprint: str, data: bytes, digest_algorithm: str) -> bytes:
        assert fingerprint == fp
        return key.sign(data, padding.PKCS1v15(), hashes.SHA256())

    with (
        patch.object(os_cert_store, "is_os_store_supported", return_value=True),
        patch.object(os_cert_store, "list_os_certificates", return_value=[cert_entry]),
        patch.object(os_cert_store, "get_os_certificate_der", return_value=der),
        patch.object(os_cert_store, "sign_data_with_os_certificate", side_effect=fake_sign),
    ):
        status = pdf_signer.select_os_certificate(fp)
        assert status["configured"] is True
        assert status["mode"] == "os"
        assert status["subject_cn"] == "Alex Rivera"

        pdf_copy = tmp_path / "filled.pdf"
        shutil.copy(SAMPLE_PDF, pdf_copy)
        assert pdf_signer.sign_pdf_if_configured(pdf_copy) is True

        with pdf_copy.open("rb") as f:
            reader = PdfFileReader(f, strict=False)
            assert [s.field_name for s in reader.embedded_signatures] == ["signature_DigitalSig"]

        pdf_signer.delete_certificate()
        assert pdf_signer.get_certificate_status()["configured"] is False


def test_sign_ec_certificate_with_os_store(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LLM_SECRET_KEY_FILE", tmp_path / "secrets" / "llm_secret.key")
    key, der, fp = _make_ec_cert_and_key("EC Officer")
    meta = os_cert_store._cert_metadata_from_der(der)
    cert_entry = {k: v for k, v in meta.items() if k != "der"}

    def fake_sign(fingerprint: str, data: bytes, digest_algorithm: str) -> bytes:
        assert fingerprint == fp
        return key.sign(data, ec.ECDSA(hashes.SHA256()))

    with (
        patch.object(os_cert_store, "is_os_store_supported", return_value=True),
        patch.object(os_cert_store, "list_os_certificates", return_value=[cert_entry]),
        patch.object(os_cert_store, "get_os_certificate_der", return_value=der),
        patch.object(os_cert_store, "sign_data_with_os_certificate", side_effect=fake_sign),
    ):
        pdf_signer.select_os_certificate(fp)
        pdf_copy = tmp_path / "filled_ec.pdf"
        shutil.copy(SAMPLE_PDF, pdf_copy)
        assert pdf_signer.sign_pdf_if_configured(pdf_copy) is True

        with pdf_copy.open("rb") as f:
            reader = PdfFileReader(f, strict=False)
            assert len(reader.embedded_signatures) == 1


def test_sign_uses_signature_field_nested_under_a_parent(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LLM_SECRET_KEY_FILE", tmp_path / "secrets" / "llm_secret.key")
    key, der, fp = _make_rsa_cert_and_key()
    meta = os_cert_store._cert_metadata_from_der(der)
    cert_entry = {k: v for k, v in meta.items() if k != "der"}

    def fake_sign(fingerprint: str, data: bytes, digest_algorithm: str) -> bytes:
        return key.sign(data, padding.PKCS1v15(), hashes.SHA256())

    pdf_path = tmp_path / "nested.pdf"
    _write_pdf_with_nested_signature_field(pdf_path)

    with (
        patch.object(os_cert_store, "is_os_store_supported", return_value=True),
        patch.object(os_cert_store, "list_os_certificates", return_value=[cert_entry]),
        patch.object(os_cert_store, "get_os_certificate_der", return_value=der),
        patch.object(os_cert_store, "sign_data_with_os_certificate", side_effect=fake_sign),
    ):
        pdf_signer.select_os_certificate(fp)
        assert pdf_signer.sign_pdf_if_configured(pdf_path) is True

    with pdf_path.open("rb") as f:
        reader = PdfFileReader(f, strict=False)
        # The form's own field is signed, and no second field is added next to it.
        assert [s.field_name for s in reader.embedded_signatures] == ["form1.Signature"]
        assert len(reader.root["/AcroForm"]["/Fields"]) == 1


def test_signing_certificate_endpoints(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LLM_SECRET_KEY_FILE", tmp_path / "secrets" / "llm_secret.key")
    _, der, fp = _make_rsa_cert_and_key("API Officer")
    meta = os_cert_store._cert_metadata_from_der(der)
    cert_entry = {k: v for k, v in meta.items() if k != "der"}

    client = TestClient(app)
    with (
        patch.object(os_cert_store, "is_os_store_supported", return_value=True),
        patch.object(os_cert_store, "list_os_certificates", return_value=[cert_entry]),
    ):
        res_list = client.get("/api/v1/profiles/signing-certificate/os")
        assert res_list.status_code == 200
        assert res_list.json()["certificates"][0]["fingerprint"] == fp

        res_select = client.post("/api/v1/profiles/signing-certificate/os", json={"fingerprint": fp})
        assert res_select.status_code == 200
        assert res_select.json()["configured"] is True

        res_status = client.get("/api/v1/profiles/signing-certificate")
        assert res_status.status_code == 200
        assert res_status.json()["subject_cn"] == "API Officer"

        res_del = client.delete("/api/v1/profiles/signing-certificate")
        assert res_del.status_code == 200
        assert client.get("/api/v1/profiles/signing-certificate").json()["configured"] is False


def test_fill_and_persist_keeps_unsigned_pdf_when_signing_fails(tmp_path, monkeypatch):
    pdf_copy = tmp_path / "template.pdf"
    shutil.copy(SAMPLE_PDF, pdf_copy)
    template = Template(id=1, name="Manual", pdf_path=str(pdf_copy), fields={})

    def fake_fill(pdf_path, narrative, out_path, **kwargs):
        shutil.copy(pdf_path, out_path)
        return {"values": {}}

    session = MagicMock()
    svc = FormService()

    with (
        patch("app.services.form.paths._resolve_project_file", return_value=pdf_copy),
        patch("app.services.form.paths.make_storable_path", side_effect=lambda p: str(p)),
        patch("app.services.form.filler.fill", side_effect=fake_fill),
        patch("app.services.form.sign_pdf_if_configured", side_effect=RuntimeError("Keychain locked")),
        patch("app.services.form.create_form", side_effect=lambda _s, sub: sub),
    ):
        submission = svc.fill_and_persist(
            session=session,
            template=template,
            transcript="Incident narrative",
            input_id=uuid4(),
            registry=MagicMock(),
        )

    assert Path(submission.output_pdf_path).is_file()
    assert "digital signing failed: Keychain locked" in getattr(submission, "_signing_warning", "")


def test_sign_pdf_if_configured_ignores_corrupt_metadata(tmp_path, monkeypatch):
    key_file = tmp_path / "llm_secret.key"
    meta_file = tmp_path / "signing_cert.json"
    meta_file.write_text("{corrupt", encoding="utf-8")
    pdf_copy = tmp_path / "sample.pdf"
    shutil.copy(SAMPLE_PDF, pdf_copy)

    monkeypatch.setattr(config, "LLM_SECRET_KEY_FILE", key_file)

    assert pdf_signer.get_certificate_status()["configured"] is False
    assert pdf_signer.sign_pdf_if_configured(pdf_copy) is False
