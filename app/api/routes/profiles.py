from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, select

from app.api.deps import get_db
from app.api.schemas.profiles import ProfileCreate, ProfileResponse, ProfileUpdate
from app.db.repositories import get_current_profile as current_profile
from app.models.models import Profile
from app.services import os_cert_store, pdf_signer

router = APIRouter(prefix="/profiles", tags=["Profiles"])


class SigningCertificateStatusResponse(BaseModel):
    configured: bool
    mode: str | None = None
    fingerprint: str | None = None
    subject_cn: str | None = None
    issuer_cn: str | None = None
    valid_until: str | None = None
    filename: str | None = None
    os_store_supported: bool = False


class OSCertificateItem(BaseModel):
    fingerprint: str
    subject_cn: str | None = None
    issuer_cn: str | None = None
    valid_until: str | None = None
    key_type: str | None = None


class OSCertificateListResponse(BaseModel):
    supported: bool
    certificates: list[OSCertificateItem]


class SelectOSCertificateRequest(BaseModel):
    fingerprint: str


@router.get("/signing-certificate", response_model=SigningCertificateStatusResponse)
def get_signing_certificate():
    return pdf_signer.get_certificate_status()


@router.get("/signing-certificate/os", response_model=OSCertificateListResponse)
def list_os_signing_certificates():
    return {
        "supported": os_cert_store.is_os_store_supported(),
        "certificates": os_cert_store.list_os_certificates(),
    }


@router.post("/signing-certificate/os", response_model=SigningCertificateStatusResponse)
def select_os_signing_certificate(body: SelectOSCertificateRequest):
    return pdf_signer.select_os_certificate(body.fingerprint)


@router.delete("/signing-certificate")
def delete_signing_certificate():
    pdf_signer.delete_certificate()
    return {"deleted": True}


@router.get("/", response_model=ProfileResponse | None)
def get_current_profile(db: Session = Depends(get_db)):
    return current_profile(db)


@router.post("/", response_model=ProfileResponse, status_code=201)
def create_profile(profile: ProfileCreate, db: Session = Depends(get_db)):
    db_profile = Profile(**profile.model_dump())
    db.add(db_profile)
    db.commit()
    db.refresh(db_profile)
    return db_profile


@router.get("/{profile_id}", response_model=ProfileResponse)
def get_profile(profile_id: UUID, db: Session = Depends(get_db)):
    db_profile = db.exec(select(Profile).where(Profile.profile_id == profile_id)).first()
    if not db_profile:
        raise HTTPException(status_code=404, detail="Profile not found")
    return db_profile


@router.patch("/{profile_id}", response_model=ProfileResponse)
def update_profile(profile_id: UUID, profile_update: ProfileUpdate, db: Session = Depends(get_db)):
    db_profile = db.exec(select(Profile).where(Profile.profile_id == profile_id)).first()
    if not db_profile:
        raise HTTPException(status_code=404, detail="Profile not found")

    update_data = profile_update.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(db_profile, key, value)
    db_profile.updated_at = datetime.now(timezone.utc)

    db.commit()
    db.refresh(db_profile)
    return db_profile