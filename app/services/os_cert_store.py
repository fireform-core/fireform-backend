"""OS-native certificate store discovery and signing (macOS Keychain & Windows CertStore)."""

from __future__ import annotations

import ctypes
import hashlib
import sys
from datetime import timezone
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.x509.oid import NameOID


def _common_name(name: x509.Name) -> str | None:
    attrs = name.get_attributes_for_oid(NameOID.COMMON_NAME)
    if attrs:
        return str(attrs[0].value)
    return name.rfc4514_string() or None


def _cert_metadata_from_der(der_bytes: bytes) -> dict[str, Any]:
    cert = x509.load_der_x509_certificate(der_bytes)
    pub = cert.public_key()
    if isinstance(pub, rsa.RSAPublicKey):
        key_type = "rsa"
        key_size_bytes = (pub.key_size + 7) // 8
    elif isinstance(pub, ec.EllipticCurvePublicKey):
        key_type = "ec"
        key_size_bytes = 128
    else:
        key_type = "other"
        key_size_bytes = 256

    valid_until = getattr(cert, "not_valid_after_utc", None)
    if valid_until is None:
        valid_until = cert.not_valid_after.replace(tzinfo=timezone.utc)

    return {
        "fingerprint": hashlib.sha256(der_bytes).hexdigest(),
        "subject_cn": _common_name(cert.subject),
        "issuer_cn": _common_name(cert.issuer),
        "valid_until": valid_until.isoformat(),
        "key_type": key_type,
        "key_size_bytes": key_size_bytes,
        "der": der_bytes,
    }


def _raw_ecdsa_to_der(raw_sig: bytes) -> bytes:
    """Convert raw IEEE P1363 (r || s) ECDSA signature bytes to ASN.1 DER."""
    if len(raw_sig) == 0 or len(raw_sig) % 2 != 0:
        raise ValueError(f"Expected even-length raw ECDSA signature, got {len(raw_sig)} bytes")
    half = len(raw_sig) // 2
    r = int.from_bytes(raw_sig[:half], "big")
    s = int.from_bytes(raw_sig[half:], "big")
    return encode_dss_signature(r, s)


# ---------------------------------------------------------------------------
# macOS Keychain (Security.framework + CoreFoundation.framework)
# ---------------------------------------------------------------------------

if sys.platform == "darwin":
    _cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    _sec = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")

    _CFTypeRef = ctypes.c_void_p
    _CFIndex = ctypes.c_long
    _OSStatus = ctypes.c_int32

    _cf.CFRelease.argtypes = [_CFTypeRef]
    _cf.CFRelease.restype = None

    _cf.CFArrayGetCount.argtypes = [_CFTypeRef]
    _cf.CFArrayGetCount.restype = _CFIndex
    _cf.CFArrayGetValueAtIndex.argtypes = [_CFTypeRef, _CFIndex]
    _cf.CFArrayGetValueAtIndex.restype = _CFTypeRef

    _cf.CFDataCreate.argtypes = [_CFTypeRef, ctypes.POINTER(ctypes.c_uint8), _CFIndex]
    _cf.CFDataCreate.restype = _CFTypeRef
    _cf.CFDataGetLength.argtypes = [_CFTypeRef]
    _cf.CFDataGetLength.restype = _CFIndex
    _cf.CFDataGetBytePtr.argtypes = [_CFTypeRef]
    _cf.CFDataGetBytePtr.restype = ctypes.POINTER(ctypes.c_uint8)

    _cf.CFStringCreateWithCString.argtypes = [_CFTypeRef, ctypes.c_char_p, ctypes.c_uint32]
    _cf.CFStringCreateWithCString.restype = _CFTypeRef

    _cf.CFDictionaryCreateMutable.argtypes = [_CFTypeRef, _CFIndex, ctypes.c_void_p, ctypes.c_void_p]
    _cf.CFDictionaryCreateMutable.restype = _CFTypeRef
    _cf.CFDictionarySetValue.argtypes = [_CFTypeRef, _CFTypeRef, _CFTypeRef]
    _cf.CFDictionarySetValue.restype = None

    _kCFBooleanTrue = _CFTypeRef.in_dll(_cf, "kCFBooleanTrue")
    _kCFTypeDictionaryKeyCallBacks = ctypes.c_void_p.in_dll(_cf, "kCFTypeDictionaryKeyCallBacks")
    _kCFTypeDictionaryValueCallBacks = ctypes.c_void_p.in_dll(_cf, "kCFTypeDictionaryValueCallBacks")

    _kSecClass = _CFTypeRef.in_dll(_sec, "kSecClass")
    _kSecClassIdentity = _CFTypeRef.in_dll(_sec, "kSecClassIdentity")
    _kSecMatchLimit = _CFTypeRef.in_dll(_sec, "kSecMatchLimit")
    _kSecMatchLimitAll = _CFTypeRef.in_dll(_sec, "kSecMatchLimitAll")
    _kSecReturnRef = _CFTypeRef.in_dll(_sec, "kSecReturnRef")

    _kSecKeyAlgorithmRSASignatureMessagePKCS1v15SHA256 = _CFTypeRef.in_dll(
        _sec, "kSecKeyAlgorithmRSASignatureMessagePKCS1v15SHA256"
    )
    _kSecKeyAlgorithmRSASignatureMessagePKCS1v15SHA384 = _CFTypeRef.in_dll(
        _sec, "kSecKeyAlgorithmRSASignatureMessagePKCS1v15SHA384"
    )
    _kSecKeyAlgorithmRSASignatureMessagePKCS1v15SHA512 = _CFTypeRef.in_dll(
        _sec, "kSecKeyAlgorithmRSASignatureMessagePKCS1v15SHA512"
    )
    _kSecKeyAlgorithmECDSASignatureMessageX962SHA256 = _CFTypeRef.in_dll(
        _sec, "kSecKeyAlgorithmECDSASignatureMessageX962SHA256"
    )
    _kSecKeyAlgorithmECDSASignatureMessageX962SHA384 = _CFTypeRef.in_dll(
        _sec, "kSecKeyAlgorithmECDSASignatureMessageX962SHA384"
    )
    _kSecKeyAlgorithmECDSASignatureMessageX962SHA512 = _CFTypeRef.in_dll(
        _sec, "kSecKeyAlgorithmECDSASignatureMessageX962SHA512"
    )

    _sec.SecItemCopyMatching.argtypes = [_CFTypeRef, ctypes.POINTER(_CFTypeRef)]
    _sec.SecItemCopyMatching.restype = _OSStatus

    _sec.SecIdentityCopyCertificate.argtypes = [_CFTypeRef, ctypes.POINTER(_CFTypeRef)]
    _sec.SecIdentityCopyCertificate.restype = _OSStatus

    _sec.SecIdentityCopyPrivateKey.argtypes = [_CFTypeRef, ctypes.POINTER(_CFTypeRef)]
    _sec.SecIdentityCopyPrivateKey.restype = _OSStatus

    _sec.SecCertificateCopyData.argtypes = [_CFTypeRef]
    _sec.SecCertificateCopyData.restype = _CFTypeRef

    _sec.SecKeyCreateSignature.argtypes = [
        _CFTypeRef,
        _CFTypeRef,
        _CFTypeRef,
        ctypes.POINTER(_CFTypeRef),
    ]
    _sec.SecKeyCreateSignature.restype = _CFTypeRef

    def _cfdata_to_bytes(cf_data: _CFTypeRef) -> bytes:
        length = _cf.CFDataGetLength(cf_data)
        if length <= 0:
            return b""
        ptr = _cf.CFDataGetBytePtr(cf_data)
        return ctypes.string_at(ptr, length)

    def _bytes_to_cfdata(raw: bytes) -> _CFTypeRef:
        buf = (ctypes.c_uint8 * len(raw)).from_buffer_copy(raw)
        return _cf.CFDataCreate(None, buf, len(raw))

    def _iter_darwin_identities():
        query = _cf.CFDictionaryCreateMutable(
            None, 0, _kCFTypeDictionaryKeyCallBacks, _kCFTypeDictionaryValueCallBacks
        )
        try:
            _cf.CFDictionarySetValue(query, _kSecClass, _kSecClassIdentity)
            _cf.CFDictionarySetValue(query, _kSecMatchLimit, _kSecMatchLimitAll)
            _cf.CFDictionarySetValue(query, _kSecReturnRef, _kCFBooleanTrue)

            result = _CFTypeRef()
            status = _sec.SecItemCopyMatching(query, ctypes.byref(result))
            if status != 0 or not result.value:
                return
            try:
                count = _cf.CFArrayGetCount(result)
                for idx in range(count):
                    identity = _CFTypeRef(_cf.CFArrayGetValueAtIndex(result, idx))
                    cert_ref = _CFTypeRef()
                    if _sec.SecIdentityCopyCertificate(identity, ctypes.byref(cert_ref)) != 0 or not cert_ref.value:
                        continue
                    try:
                        cf_der = _sec.SecCertificateCopyData(cert_ref)
                        if not cf_der:
                            continue
                        try:
                            der = _cfdata_to_bytes(_CFTypeRef(cf_der))
                            yield identity, der
                        finally:
                            _cf.CFRelease(cf_der)
                    finally:
                        _cf.CFRelease(cert_ref)
            finally:
                _cf.CFRelease(result)
        finally:
            _cf.CFRelease(query)

    def _darwin_list_certs() -> list[dict[str, Any]]:
        seen: set[str] = set()
        certs: list[dict[str, Any]] = []
        for _identity, der in _iter_darwin_identities():
            try:
                meta = _cert_metadata_from_der(der)
            except Exception:
                continue
            if meta["fingerprint"] in seen:
                continue
            seen.add(meta["fingerprint"])
            certs.append({k: v for k, v in meta.items() if k != "der"})
        return certs

    def _darwin_get_cert_der(fingerprint: str) -> bytes | None:
        for _identity, der in _iter_darwin_identities():
            if hashlib.sha256(der).hexdigest() == fingerprint:
                return der
        return None

    def _darwin_sign_data(fingerprint: str, data: bytes, digest_algorithm: str) -> bytes:
        alg_key = digest_algorithm.lower()
        for identity, der in _iter_darwin_identities():
            if hashlib.sha256(der).hexdigest() != fingerprint:
                continue
            meta = _cert_metadata_from_der(der)
            if meta["key_type"] == "ec":
                alg_map = {
                    "sha256": _kSecKeyAlgorithmECDSASignatureMessageX962SHA256,
                    "sha384": _kSecKeyAlgorithmECDSASignatureMessageX962SHA384,
                    "sha512": _kSecKeyAlgorithmECDSASignatureMessageX962SHA512,
                }
            else:
                alg_map = {
                    "sha256": _kSecKeyAlgorithmRSASignatureMessagePKCS1v15SHA256,
                    "sha384": _kSecKeyAlgorithmRSASignatureMessagePKCS1v15SHA384,
                    "sha512": _kSecKeyAlgorithmRSASignatureMessagePKCS1v15SHA512,
                }
            sec_alg = alg_map.get(alg_key)
            if sec_alg is None:
                raise RuntimeError(f"Unsupported digest algorithm for macOS Keychain: {digest_algorithm}")

            priv_key = _CFTypeRef()
            status = _sec.SecIdentityCopyPrivateKey(identity, ctypes.byref(priv_key))
            if status != 0 or not priv_key.value:
                raise RuntimeError(f"Could not access private key in macOS Keychain (OSStatus={status})")
            try:
                cf_in = _bytes_to_cfdata(data)
                try:
                    cf_err = _CFTypeRef()
                    cf_sig = _sec.SecKeyCreateSignature(priv_key, sec_alg, cf_in, ctypes.byref(cf_err))
                    if not cf_sig:
                        if cf_err.value:
                            _cf.CFRelease(cf_err)
                        raise RuntimeError("macOS Keychain refused or failed to sign PDF digest.")
                    try:
                        return _cfdata_to_bytes(_CFTypeRef(cf_sig))
                    finally:
                        _cf.CFRelease(cf_sig)
                finally:
                    _cf.CFRelease(cf_in)
            finally:
                _cf.CFRelease(priv_key)

        raise RuntimeError(f"Certificate {fingerprint} not found in macOS Keychain.")


# ---------------------------------------------------------------------------
# Windows Certificate Store (crypt32.dll + ncrypt.dll)
# ---------------------------------------------------------------------------

if sys.platform == "win32":
    _crypt32 = ctypes.windll.crypt32
    _ncrypt = ctypes.windll.ncrypt

    class _CERT_CONTEXT(ctypes.Structure):
        _fields_ = [
            ("dwCertEncodingType", ctypes.c_uint32),
            ("pbCertEncoded", ctypes.POINTER(ctypes.c_uint8)),
            ("cbCertEncoded", ctypes.c_uint32),
            ("pCertInfo", ctypes.c_void_p),
            ("hCertStore", ctypes.c_void_p),
        ]

    class _BCRYPT_PKCS1_PADDING_INFO(ctypes.Structure):
        _fields_ = [("pszAlgId", ctypes.c_wchar_p)]

    _CRYPT_ACQUIRE_SILENT_FLAG = 0x00000040
    _CRYPT_ACQUIRE_ONLY_NCRYPT_KEY_FLAG = 0x00040000
    _BCRYPT_PAD_PKCS1 = 0x00000002

    _crypt32.CertOpenSystemStoreW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    _crypt32.CertOpenSystemStoreW.restype = ctypes.c_void_p
    _crypt32.CertCloseStore.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    _crypt32.CertCloseStore.restype = ctypes.c_int
    _crypt32.CertEnumCertificatesInStore.argtypes = [ctypes.c_void_p, ctypes.POINTER(_CERT_CONTEXT)]
    _crypt32.CertEnumCertificatesInStore.restype = ctypes.POINTER(_CERT_CONTEXT)
    _crypt32.CertFreeCertificateContext.argtypes = [ctypes.POINTER(_CERT_CONTEXT)]
    _crypt32.CertFreeCertificateContext.restype = ctypes.c_int
    _crypt32.CryptAcquireCertificatePrivateKey.argtypes = [
        ctypes.POINTER(_CERT_CONTEXT),
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.POINTER(ctypes.c_int),
    ]
    _crypt32.CryptAcquireCertificatePrivateKey.restype = ctypes.c_int

    _ncrypt.NCryptSignHash.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_uint8),
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint8),
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_uint32,
    ]
    _ncrypt.NCryptSignHash.restype = ctypes.c_uint32
    _ncrypt.NCryptFreeObject.argtypes = [ctypes.c_void_p]
    _ncrypt.NCryptFreeObject.restype = ctypes.c_uint32

    def _win32_iter_certs():
        store = _crypt32.CertOpenSystemStoreW(None, "MY")
        if not store:
            return
        try:
            ctx = _crypt32.CertEnumCertificatesInStore(store, None)
            while ctx:
                der = ctypes.string_at(ctx.contents.pbCertEncoded, ctx.contents.cbCertEncoded)
                yield store, ctx, der
                ctx = _crypt32.CertEnumCertificatesInStore(store, ctx)
        finally:
            _crypt32.CertCloseStore(store, 0)

    def _win32_list_certs() -> list[dict[str, Any]]:
        seen: set[str] = set()
        certs: list[dict[str, Any]] = []
        for _store, ctx, der in _win32_iter_certs():
            hkey = ctypes.c_void_p()
            spec = ctypes.c_uint32()
            free_flag = ctypes.c_int()
            ok = _crypt32.CryptAcquireCertificatePrivateKey(
                ctx,
                _CRYPT_ACQUIRE_SILENT_FLAG | _CRYPT_ACQUIRE_ONLY_NCRYPT_KEY_FLAG,
                None,
                ctypes.byref(hkey),
                ctypes.byref(spec),
                ctypes.byref(free_flag),
            )
            if ok and free_flag.value and hkey.value:
                _ncrypt.NCryptFreeObject(hkey)
            if not ok:
                continue
            try:
                meta = _cert_metadata_from_der(der)
            except Exception:
                continue
            if meta["fingerprint"] in seen:
                continue
            seen.add(meta["fingerprint"])
            certs.append({k: v for k, v in meta.items() if k != "der"})
        return certs

    def _win32_get_cert_der(fingerprint: str) -> bytes | None:
        for _store, _ctx, der in _win32_iter_certs():
            if hashlib.sha256(der).hexdigest() == fingerprint:
                return der
        return None

    def _win32_sign_data(fingerprint: str, data: bytes, digest_algorithm: str) -> bytes:
        alg_upper = digest_algorithm.upper()
        hash_map = {
            "SHA256": (hashlib.sha256, "SHA256"),
            "SHA384": (hashlib.sha384, "SHA384"),
            "SHA512": (hashlib.sha512, "SHA512"),
        }
        if alg_upper not in hash_map:
            raise RuntimeError(f"Unsupported digest algorithm for Windows CertStore: {digest_algorithm}")
        hash_fn, alg_name = hash_map[alg_upper]
        digest = hash_fn(data).digest()

        for _store, ctx, der in _win32_iter_certs():
            if hashlib.sha256(der).hexdigest() != fingerprint:
                continue
            hkey = ctypes.c_void_p()
            spec = ctypes.c_uint32()
            free_flag = ctypes.c_int()
            ok = _crypt32.CryptAcquireCertificatePrivateKey(
                ctx,
                _CRYPT_ACQUIRE_ONLY_NCRYPT_KEY_FLAG,
                None,
                ctypes.byref(hkey),
                ctypes.byref(spec),
                ctypes.byref(free_flag),
            )
            if not ok or not hkey.value:
                raise RuntimeError("Could not acquire private key from Windows Certificate Store.")
            try:
                meta = _cert_metadata_from_der(der)
                padding = _BCRYPT_PKCS1_PADDING_INFO(alg_name) if meta["key_type"] == "rsa" else None
                pad_ptr = ctypes.byref(padding) if padding is not None else None
                flags = _BCRYPT_PAD_PKCS1 if padding is not None else 0
                in_buf = (ctypes.c_uint8 * len(digest)).from_buffer_copy(digest)
                out_len = ctypes.c_uint32()
                status = _ncrypt.NCryptSignHash(
                    hkey, pad_ptr, in_buf, len(digest), None, 0, ctypes.byref(out_len), flags
                )
                if status != 0 or out_len.value == 0:
                    raise RuntimeError(f"NCryptSignHash sizing failed (status=0x{status:08x})")
                out_buf = (ctypes.c_uint8 * out_len.value)()
                status = _ncrypt.NCryptSignHash(
                    hkey, pad_ptr, in_buf, len(digest), out_buf, out_len.value, ctypes.byref(out_len), flags
                )
                if status != 0:
                    raise RuntimeError(f"NCryptSignHash failed (status=0x{status:08x})")
                raw_sig = ctypes.string_at(out_buf, out_len.value)
                if meta["key_type"] == "ec":
                    return _raw_ecdsa_to_der(raw_sig)
                return raw_sig
            finally:
                if free_flag.value:
                    _ncrypt.NCryptFreeObject(hkey)

        raise RuntimeError(f"Certificate {fingerprint} not found in Windows Certificate Store.")


# ---------------------------------------------------------------------------
# Cross-platform public API
# ---------------------------------------------------------------------------

def is_os_store_supported() -> bool:
    return sys.platform in ("darwin", "win32")


def list_os_certificates() -> list[dict[str, Any]]:
    if sys.platform == "darwin":
        return _darwin_list_certs()
    if sys.platform == "win32":
        return _win32_list_certs()
    return []


def get_os_certificate_der(fingerprint: str) -> bytes | None:
    if sys.platform == "darwin":
        return _darwin_get_cert_der(fingerprint)
    if sys.platform == "win32":
        return _win32_get_cert_der(fingerprint)
    return None


def sign_data_with_os_certificate(fingerprint: str, data: bytes, digest_algorithm: str) -> bytes:
    if sys.platform == "darwin":
        return _darwin_sign_data(fingerprint, data, digest_algorithm)
    if sys.platform == "win32":
        return _win32_sign_data(fingerprint, data, digest_algorithm)
    raise RuntimeError(f"OS certificate store signing is not supported on {sys.platform}.")
