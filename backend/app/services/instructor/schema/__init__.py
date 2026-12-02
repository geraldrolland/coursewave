"""Request and response schemas for the instructor service."""

import json
from datetime import datetime
from pathlib import PurePath
from typing import Any, Literal, Self
from uuid import UUID

from fastapi import UploadFile
from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    HttpUrl,
    SecretStr,
    field_validator,
    model_validator,
)

from app.services.instructor.model import (
    DegreeType,
    InstructorVerificationStatus,
)
from app.services.instructor.utils import (
    _normalize_email,
    _normalize_token,
    validate_password_strength,
)

INSTRUCTOR_PROFILE_PICTURE_EXTENSIONS = frozenset({".jpg", ".jpeg"})
INSTRUCTOR_PROFILE_PICTURE_CONTENT_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}
INSTRUCTOR_PROFILE_PICTURE_MAX_BYTES = 5 * 1024 * 1024

EDUCATION_CERTIFICATE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png"})
EDUCATION_CERTIFICATE_CONTENT_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
}
EDUCATION_CERTIFICATE_MAX_BYTES = 5 * 1024 * 1024

IDENTIFICATION_IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png"})
IDENTIFICATION_IMAGE_CONTENT_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
}
IDENTIFICATION_IMAGE_MAX_BYTES = 5 * 1024 * 1024

PROFESSIONAL_PHOTO_EXTENSIONS = frozenset({".jpeg", ".jpg", ".png"})
PROFESSIONAL_PHOTO_CONTENT_TYPES = {
    ".jpeg": "image/jpeg",
    ".jpg": "image/jpeg",
    ".png": "image/png",
}
PROFESSIONAL_PHOTO_MAX_BYTES = 5 * 1024 * 1024

NIG_BANKS: tuple[str, ...] = (
    "9 Payment Service Bank",
    "Access Bank",
    "Airtel SmartCash PSB",
    "Carbon",
    "Citibank Nigeria",
    "Ecobank Nigeria",
    "Eyowo",
    "FairMoney Microfinance Bank",
    "Fidelity Bank",
    "First Bank of Nigeria",
    "First City Monument Bank",
    "Globus Bank",
    "Guaranty Trust Bank",
    "Hope Payment Service Bank",
    "Jaiz Bank",
    "Keystone Bank",
    "Kuda Microfinance Bank",
    "Lotus Bank",
    "Mint Microfinance Bank",
    "Moniepoint MFB",
    "Money Master PSB",
    "MTN MoMo PSB",
    "Opay Digital Services",
    "Optimus Bank",
    "Paga",
    "PalmPay",
    "Parallex Bank",
    "Polaris Bank",
    "Premium Trust Bank",
    "Providus Bank",
    "Rubies MFB",
    "Sparkle Microfinance Bank",
    "Stanbic IBTC Bank",
    "Standard Chartered Bank",
    "Sterling Bank",
    "SunTrust Bank",
    "TAJBank",
    "Titan Trust Bank",
    "Union Bank of Nigeria",
    "United Bank for Africa",
    "Unity Bank",
    "VBank",
    "Wema Bank",
    "Zenith Bank",
)
NIG_BANK_BY_CASEFOLD = {
    bank.casefold(): bank for bank in NIG_BANKS
}


def _validate_instructor_image(upload: UploadFile) -> None:
    """Validate an instructor image upload's filename and size."""

    filename = (upload.filename or "").strip()
    if not filename:
        raise ValueError("Image filename cannot be empty")

    if (
        PurePath(filename).suffix.lower()
        not in INSTRUCTOR_PROFILE_PICTURE_EXTENSIONS
    ):
        raise ValueError("Image must be a .jpg or .jpeg file")

    if upload.size is not None:
        if upload.size <= 0:
            raise ValueError("Image cannot be empty")

        if upload.size >= INSTRUCTOR_PROFILE_PICTURE_MAX_BYTES:
            raise ValueError("Image must be smaller than 5 MB")


class InstructorRegisterRequest(BaseModel):
    """Payload accepted by the instructor registration endpoint."""

    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: SecretStr
    confirm_password: SecretStr

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return _normalize_email(value)

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: SecretStr) -> SecretStr:
        return validate_password_strength(value)

    @model_validator(mode="after")
    def validate_password_confirmation(self) -> Self:
        if (
            self.password.get_secret_value()
            != self.confirm_password.get_secret_value()
        ):
            raise ValueError("Password and confirm password do not match")

        return self


class InstructorRegisterResponse(BaseModel):
    """Successful instructor registration response."""

    instructor_id: UUID
    message: str


class InstructorLoginRequest(BaseModel):
    """Payload accepted by the instructor login endpoint."""

    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: SecretStr

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return _normalize_email(value)


class InstructorLoginResponse(BaseModel):
    """Successful instructor login response."""

    access_token: str = Field(serialization_alias="accessToken")


class InstructorVerifyOtpRequest(BaseModel):
    """Payload accepted by the instructor OTP verification endpoint."""

    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")
    token: str = Field(min_length=1, max_length=256)

    @field_validator("token")
    @classmethod
    def normalize_token(cls, value: str) -> str:
        return _normalize_token(value)


class InstructorResendOtpRequest(BaseModel):
    """Payload accepted by the instructor OTP resend endpoint."""

    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=1, max_length=256)

    @field_validator("token")
    @classmethod
    def normalize_token(cls, value: str) -> str:
        return _normalize_token(value)


class InstructorVerifyEmailRequest(BaseModel):
    """Payload accepted by the instructor email verification endpoint."""

    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=1, max_length=256)

    @field_validator("token")
    @classmethod
    def normalize_token(cls, value: str) -> str:
        return _normalize_token(value)


class InstructorEmailRequest(BaseModel):
    """Payload accepted by the password-reset email endpoint."""

    model_config = ConfigDict(extra="forbid")

    email: EmailStr

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return _normalize_email(value)


class InstructorPasswordResetRequest(BaseModel):
    """Payload accepted by the instructor password reset endpoint."""

    model_config = ConfigDict(extra="forbid")

    password: SecretStr
    confirm_password: SecretStr
    token: str = Field(min_length=1, max_length=256)

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: SecretStr) -> SecretStr:
        return validate_password_strength(value)

    @field_validator("token")
    @classmethod
    def normalize_token(cls, value: str) -> str:
        return _normalize_token(value)

    @model_validator(mode="after")
    def validate_password_confirmation(self) -> Self:
        if (
            self.password.get_secret_value()
            != self.confirm_password.get_secret_value()
        ):
            raise ValueError("Password and confirm password do not match")

        return self


class InstructorMessageResponse(BaseModel):
    """Generic message response for instructor account actions."""

    message: str


class InstructorMeResponse(BaseModel):
    """Identity of the currently authenticated instructor."""

    id: str
    email: EmailStr


class InstructorOverviewResponse(BaseModel):
    """Instructor identity and selected detail verification status."""

    instructor_id: UUID
    email: EmailStr
    is_2fa_enabled: bool
    profile_pic_url: str | None
    cover_image_url: str | None
    verification_status: InstructorVerificationStatus


class Instructor2FAUpdateRequest(BaseModel):
    """Payload accepted by the instructor 2FA update endpoint."""

    model_config = ConfigDict(extra="forbid")

    status: bool = Field(strict=True)


class InstructorProfilePictureMetadata(BaseModel):
    """Validated metadata for an instructor profile picture."""

    model_config = ConfigDict(extra="forbid")

    filename: str = Field(min_length=1, max_length=255)
    size: int
    content_type: str | None = None

    @field_validator("filename")
    @classmethod
    def validate_extension(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Profile picture filename cannot be empty")

        if (
            PurePath(value).suffix.lower()
            not in INSTRUCTOR_PROFILE_PICTURE_EXTENSIONS
        ):
            raise ValueError(
                "Profile picture must be a .jpg or .jpeg file"
            )

        return value

    @field_validator("size")
    @classmethod
    def validate_size(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("Profile picture cannot be empty")

        if value >= INSTRUCTOR_PROFILE_PICTURE_MAX_BYTES:
            raise ValueError("Profile picture must be smaller than 5 MB")

        return value

    @property
    def extension(self) -> str:
        """Return the normalized file extension."""

        return PurePath(self.filename).suffix.lower()

    @property
    def upload_content_type(self) -> str:
        """Return the content type derived from the file extension."""

        return INSTRUCTOR_PROFILE_PICTURE_CONTENT_TYPES[self.extension]


class InstructorProfilePicForm(BaseModel):
    """Multipart form accepted by the instructor profile-picture endpoint."""

    model_config = ConfigDict(extra="forbid")

    profile_pic: list[UploadFile] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_profile_picture(self) -> Self:
        if len(self.profile_pic) != 1:
            raise ValueError("Exactly one profile picture is required")

        _validate_instructor_image(self.profile_pic[0])
        return self

    @property
    def picture(self) -> UploadFile:
        """Return the single validated upload."""

        return self.profile_pic[0]


class InstructorCoverImageForm(BaseModel):
    """Multipart form accepted by the instructor cover-image endpoint."""

    model_config = ConfigDict(extra="forbid")

    cover_image: list[UploadFile] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_cover_image(self) -> Self:
        if len(self.cover_image) != 1:
            raise ValueError("Exactly one cover image is required")

        _validate_instructor_image(self.cover_image[0])
        return self

    @property
    def picture(self) -> UploadFile:
        """Return the single validated upload."""

        return self.cover_image[0]


class InstructorProfilePicResponse(BaseModel):
    """Profile picture URL returned after an upload."""

    profile_pic_url: str


class InstructorCoverImageResponse(BaseModel):
    """Cover image URL returned after an upload."""

    cover_image_url: str


def _validate_certificate_upload(upload: UploadFile) -> UploadFile:
    """Validate an education certificate upload."""

    filename = (upload.filename or "").strip()
    if not filename:
        raise ValueError("Certificate image filename cannot be empty")

    extension = PurePath(filename).suffix.lower()
    if extension not in EDUCATION_CERTIFICATE_EXTENSIONS:
        raise ValueError(
            "Certificate image must be a .jpg, .jpeg, or .png file"
        )

    if upload.size is None:
        raise ValueError("Certificate image size cannot be determined")

    if upload.size <= 0:
        raise ValueError("Certificate image cannot be empty")

    if upload.size >= EDUCATION_CERTIFICATE_MAX_BYTES:
        raise ValueError("Certificate image must be smaller than 5 MB")

    return upload


def _parse_json_form_value(value: object) -> object:
    """Parse a JSON string supplied through a multipart form field."""

    if (
        isinstance(value, list)
        and len(value) == 1
        and isinstance(value[0], str)
    ):
        value = value[0]

    if not isinstance(value, str):
        return value

    value = value.strip()
    if not value:
        return None

    try:
        return json.loads(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("Field must contain valid JSON") from exc


def _validate_professional_photo(upload: UploadFile) -> UploadFile:
    """Validate an instructor professional photo upload."""

    filename = (upload.filename or "").strip()
    if not filename:
        raise ValueError("Professional photo filename cannot be empty")

    extension = PurePath(filename).suffix.lower()
    if extension not in PROFESSIONAL_PHOTO_EXTENSIONS:
        raise ValueError(
            "Professional photo must be a .jpeg, .jpg, or .png file"
        )

    if upload.size is None:
        raise ValueError("Professional photo size cannot be determined")

    if upload.size <= 0:
        raise ValueError("Professional photo cannot be empty")

    if upload.size > PROFESSIONAL_PHOTO_MAX_BYTES:
        raise ValueError("Professional photo must be 5 MB or smaller")

    return upload


def _validate_identification_image(upload: UploadFile) -> UploadFile:
    """Validate an identification image upload."""

    filename = (upload.filename or "").strip()
    if not filename:
        raise ValueError("Identification image filename cannot be empty")

    extension = PurePath(filename).suffix.lower()
    if extension not in IDENTIFICATION_IMAGE_EXTENSIONS:
        raise ValueError(
            "Identification image must be a .jpg, .jpeg, or .png file"
        )

    if upload.size is None:
        raise ValueError("Identification image size cannot be determined")

    if upload.size <= 0:
        raise ValueError("Identification image cannot be empty")

    if upload.size > IDENTIFICATION_IMAGE_MAX_BYTES:
        raise ValueError(
            "Identification image must be 5 MB or smaller"
        )

    return upload


class InstructorEducationForm(BaseModel):
    """Multipart form accepted by the instructor education endpoint."""

    model_config = ConfigDict(extra="forbid")

    institution_name: str = Field(min_length=1, max_length=255)
    degree_type: DegreeType
    field_of_study: str = Field(min_length=1, max_length=255)
    certificate_image: UploadFile

    @field_validator("institution_name", "field_of_study")
    @classmethod
    def validate_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Field cannot be empty")
        return value

    @field_validator("certificate_image")
    @classmethod
    def validate_certificate_image(cls, value: UploadFile) -> UploadFile:
        return _validate_certificate_upload(value)

    @property
    def certificate_extension(self) -> str:
        """Return the normalized certificate file extension."""

        return PurePath(self.certificate_image.filename or "").suffix.lower()

    @property
    def certificate_content_type(self) -> str:
        """Return the certificate content type from its extension."""

        return EDUCATION_CERTIFICATE_CONTENT_TYPES[self.certificate_extension]


class InstructorEducationUpdateForm(BaseModel):
    """Optional multipart form accepted by the education update endpoint."""

    model_config = ConfigDict(extra="forbid")

    institution_name: str | None = Field(
        default=None,
        min_length=1,
        max_length=255,
    )
    degree_type: DegreeType | None = None
    field_of_study: str | None = Field(
        default=None,
        min_length=1,
        max_length=255,
    )
    certificate_image: UploadFile | None = None

    @field_validator("institution_name", "field_of_study")
    @classmethod
    def validate_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None

        value = value.strip()
        if not value:
            raise ValueError("Field cannot be empty")
        return value

    @field_validator("certificate_image")
    @classmethod
    def validate_optional_certificate(
        cls,
        value: UploadFile | None,
    ) -> UploadFile | None:
        if value is None:
            return None
        return _validate_certificate_upload(value)

    @model_validator(mode="after")
    def validate_at_least_one_field(self) -> Self:
        if (
            self.institution_name is None
            and self.degree_type is None
            and self.field_of_study is None
            and self.certificate_image is None
        ):
            raise ValueError("At least one field must be provided")

        return self

    @property
    def certificate_extension(self) -> str:
        """Return the normalized certificate file extension."""

        if self.certificate_image is None:
            return ""

        return PurePath(
            self.certificate_image.filename or ""
        ).suffix.lower()

    @property
    def certificate_content_type(self) -> str:
        """Return the certificate content type from its extension."""

        return EDUCATION_CERTIFICATE_CONTENT_TYPES[
            self.certificate_extension
        ]


class InstructorPaymentInfoRequest(BaseModel):
    """JSON payment info accepted by the create endpoint."""

    model_config = ConfigDict(extra="forbid")

    full_name: str = Field(min_length=1, max_length=200)
    account_number: str = Field(
        min_length=10,
        max_length=10,
        pattern=r"^\d{10}$",
    )
    bank: str

    @field_validator("full_name")
    @classmethod
    def validate_full_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Full name cannot be empty")
        return value

    @field_validator("bank")
    @classmethod
    def validate_bank(cls, value: str) -> str:
        canonical = NIG_BANK_BY_CASEFOLD.get(value.strip().casefold())
        if canonical is None:
            raise ValueError("Bank must be a supported Nigerian bank")
        return canonical


class InstructorPaymentInfoUpdateRequest(BaseModel):
    """Optional JSON payment info accepted by the update endpoint."""

    model_config = ConfigDict(extra="forbid")

    full_name: str | None = Field(
        default=None,
        min_length=1,
        max_length=200,
    )
    account_number: str | None = Field(
        default=None,
        min_length=10,
        max_length=10,
        pattern=r"^\d{10}$",
    )
    bank: str | None = None

    @field_validator("full_name")
    @classmethod
    def validate_full_name(cls, value: str | None) -> str | None:
        if value is None:
            return None

        value = value.strip()
        if not value:
            raise ValueError("Full name cannot be empty")
        return value

    @field_validator("bank")
    @classmethod
    def validate_bank(cls, value: str | None) -> str | None:
        if value is None:
            return None

        canonical = NIG_BANK_BY_CASEFOLD.get(value.strip().casefold())
        if canonical is None:
            raise ValueError("Bank must be a supported Nigerian bank")
        return canonical

    @model_validator(mode="after")
    def validate_at_least_one_field(self) -> Self:
        if (
            self.full_name is None
            and self.account_number is None
            and self.bank is None
        ):
            raise ValueError("At least one field must be provided")

        return self


class InstructorIdentificationForm(BaseModel):
    """Multipart form accepted by the identification endpoints."""

    model_config = ConfigDict(extra="forbid")

    identification_type: Literal[
        "NATIONAL_ID",
        "DRIVERS_LICENCE",
        "INTERNATIONAL_PASSPORT",
    ]
    id_image: UploadFile

    @field_validator("id_image")
    @classmethod
    def validate_id_image(cls, value: UploadFile) -> UploadFile:
        return _validate_identification_image(value)

    @property
    def id_image_extension(self) -> str:
        """Return the normalized identification image extension."""

        return PurePath(self.id_image.filename or "").suffix.lower()

    @property
    def id_image_content_type(self) -> str:
        """Return the identification image content type."""

        return IDENTIFICATION_IMAGE_CONTENT_TYPES[
            self.id_image_extension
        ]


class InstructorInfoResponse(BaseModel):
    """Full instructor info record returned by the education endpoint."""

    id: UUID
    instructor_id: UUID
    verification_status: InstructorVerificationStatus
    rejection_reason: str | None
    version: int
    professional_info: dict[str, Any] | None
    education: dict[str, Any] | None
    payment_info: dict[str, Any] | None
    identification: dict[str, Any] | None
    created_at: datetime
    updated_at: datetime


class InstructorSocialLinks(BaseModel):
    """Social links stored in an instructor's JSON profile."""

    model_config = ConfigDict(extra="forbid")

    linkedin: HttpUrl | None = None
    x: HttpUrl | None = None

    @model_validator(mode="after")
    def validate_at_least_one_link(self) -> Self:
        if self.linkedin is None and self.x is None:
            raise ValueError("At least one social link must be provided")

        return self


class InstructorProfileUpdateRequest(BaseModel):
    """Partial multipart profile payload accepted by the PATCH endpoint."""

    model_config = ConfigDict(extra="forbid")

    first_name: str | None = Field(default=None, max_length=100)
    middle_name: str | None = Field(default=None, max_length=100)
    last_name: str | None = Field(default=None, max_length=100)
    gender: Literal["male", "female"] | None = None
    country_of_residence: str | None = Field(default=None, max_length=100)
    state: str | None = Field(default=None, max_length=100)
    city: str | None = Field(default=None, max_length=100)
    bio: str | None = Field(default=None, max_length=1000)
    headline: str | None = Field(default=None, max_length=255)
    expertise: list[str] | None = Field(default=None, min_length=1)
    years_of_exp: int | None = Field(default=None, gt=0)
    current_occupation: str | None = Field(default=None, max_length=255)
    company: str | None = Field(default=None, max_length=255)
    social_links: list[InstructorSocialLinks] | None = Field(
        default=None,
        min_length=1,
    )
    professional_photo: UploadFile | None = None

    @field_validator("expertise", "social_links", mode="before")
    @classmethod
    def parse_json_field(cls, value: object) -> object:
        return _parse_json_form_value(value)

    @field_validator(
        "first_name",
        "middle_name",
        "last_name",
        "country_of_residence",
        "state",
        "city",
        "bio",
        "headline",
        "current_occupation",
        "company",
        mode="before",
    )
    @classmethod
    def blank_text_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator(
        "first_name",
        "middle_name",
        "last_name",
        "country_of_residence",
        "state",
        "city",
        "bio",
        "headline",
        "current_occupation",
        "company",
    )
    @classmethod
    def validate_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None

        value = value.strip()
        if not value:
            raise ValueError("Field cannot be empty")
        return value

    @field_validator("expertise")
    @classmethod
    def validate_expertise(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None

        normalized: list[str] = []
        for item in value:
            item = item.strip()
            if not item:
                raise ValueError("Expertise entries cannot be empty")
            normalized.append(item)

        return normalized

    @field_validator("professional_photo")
    @classmethod
    def validate_professional_photo(
        cls,
        value: UploadFile | None,
    ) -> UploadFile | None:
        if value is None:
            return None
        return _validate_professional_photo(value)

    @model_validator(mode="after")
    def validate_at_least_one_field(self) -> Self:
        values = (
            self.first_name,
            self.middle_name,
            self.last_name,
            self.gender,
            self.country_of_residence,
            self.state,
            self.city,
            self.bio,
            self.headline,
            self.expertise,
            self.years_of_exp,
            self.current_occupation,
            self.company,
            self.social_links,
            self.professional_photo,
        )
        if all(value is None for value in values):
            raise ValueError("At least one field must be provided")

        return self

    @property
    def professional_photo_content_type(self) -> str | None:
        """Return the professional photo content type when supplied."""

        if self.professional_photo is None:
            return None

        extension = PurePath(
            self.professional_photo.filename or ""
        ).suffix.lower()
        return PROFESSIONAL_PHOTO_CONTENT_TYPES[extension]


class InstructorProfileCreateRequest(BaseModel):
    """Multipart profile payload accepted by the instructor profile endpoint."""

    model_config = ConfigDict(extra="forbid")

    first_name: str = Field(min_length=1, max_length=100)
    middle_name: str | None = Field(default=None, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    gender: Literal["male", "female"]
    country_of_residence: str = Field(min_length=1, max_length=100)
    state: str = Field(min_length=1, max_length=100)
    city: str = Field(min_length=1, max_length=100)
    bio: str = Field(min_length=1, max_length=1000)
    headline: str = Field(min_length=1, max_length=255)
    expertise: list[str] = Field(min_length=1)
    years_of_exp: int = Field(gt=0)
    current_occupation: str = Field(min_length=1, max_length=255)
    company: str | None = Field(default=None, max_length=255)
    social_links: list[InstructorSocialLinks] = Field(min_length=1)
    professional_photo: UploadFile

    @field_validator("expertise", "social_links", mode="before")
    @classmethod
    def parse_json_field(cls, value: object) -> object:
        return _parse_json_form_value(value)

    @field_validator(
        "first_name",
        "last_name",
        "country_of_residence",
        "state",
        "city",
        "bio",
        "headline",
        "current_occupation",
    )
    @classmethod
    def validate_required_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Field cannot be empty")
        return value

    @field_validator("middle_name", "company", mode="before")
    @classmethod
    def blank_optional_text(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("middle_name", "company")
    @classmethod
    def validate_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None

        value = value.strip()
        if not value:
            raise ValueError("Field cannot be empty")
        return value

    @field_validator("expertise")
    @classmethod
    def validate_expertise(cls, value: list[str]) -> list[str]:
        normalized: list[str] = []
        for item in value:
            item = item.strip()
            if not item:
                raise ValueError("Expertise entries cannot be empty")
            normalized.append(item)

        return normalized

    @field_validator("professional_photo")
    @classmethod
    def validate_professional_photo(cls, value: UploadFile) -> UploadFile:
        return _validate_professional_photo(value)

    @property
    def professional_photo_content_type(self) -> str:
        """Return the professional photo content type."""

        extension = PurePath(
            self.professional_photo.filename or ""
        ).suffix.lower()
        return PROFESSIONAL_PHOTO_CONTENT_TYPES[extension]


__all__ = [
    "EDUCATION_CERTIFICATE_CONTENT_TYPES",
    "EDUCATION_CERTIFICATE_EXTENSIONS",
    "EDUCATION_CERTIFICATE_MAX_BYTES",
    "Instructor2FAUpdateRequest",
    "InstructorEducationForm",
    "InstructorEducationUpdateForm",
    "InstructorIdentificationForm",
    "InstructorInfoResponse",
    "InstructorPaymentInfoRequest",
    "InstructorPaymentInfoUpdateRequest",
    "NIG_BANKS",
    "InstructorEmailRequest",
    "InstructorLoginRequest",
    "InstructorLoginResponse",
    "InstructorMeResponse",
    "InstructorMessageResponse",
    "InstructorOverviewResponse",
    "InstructorCoverImageForm",
    "InstructorCoverImageResponse",
    "InstructorPasswordResetRequest",
    "InstructorProfileCreateRequest",
    "InstructorProfilePicForm",
    "InstructorProfilePicResponse",
    "InstructorProfilePictureMetadata",
    "InstructorProfileUpdateRequest",
    "InstructorRegisterRequest",
    "PROFESSIONAL_PHOTO_CONTENT_TYPES",
    "PROFESSIONAL_PHOTO_EXTENSIONS",
    "PROFESSIONAL_PHOTO_MAX_BYTES",
    "InstructorRegisterResponse",
    "InstructorResendOtpRequest",
    "InstructorSocialLinks",
    "InstructorVerifyEmailRequest",
    "InstructorVerifyOtpRequest",
    "INSTRUCTOR_PROFILE_PICTURE_CONTENT_TYPES",
    "INSTRUCTOR_PROFILE_PICTURE_EXTENSIONS",
    "INSTRUCTOR_PROFILE_PICTURE_MAX_BYTES",
]
