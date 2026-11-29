"""Capability-specific Google grants kept separate from the existing read grant."""
import hashlib
import os

from app.core.config import settings
from app.integrations.google.credentials import GoogleCredentialsError, get_user_google_credentials
from app.integrations.google.oauth import GOOGLE_OAUTH_SCOPES
from app.integrations.google.token_storage import PREFIX
from app.services.integration_service import get_google_integration

SCOPE = "https://www.googleapis.com/auth/"
CAPABILITIES = {
    "calendar": "calendar.events.owned",
    "gmail_drafts": "gmail.compose",
    "gmail_send": "gmail.send",
    "gmail_organize": "gmail.modify",
    "drive": "drive.file",
}


def enabled():
    return (os.environ.get("AURA_GOOGLE_WRITES_ENABLED") == "true"
            and bool(settings.integration_token_key.get_secret_value()))


def provider(capability):
    return "google" if capability == "gmail_read" else "google_" + capability


def scopes_for(capability):
    return (*GOOGLE_OAUTH_SCOPES[:2], SCOPE + CAPABILITIES[capability])


def callback_capability(scopes):
    return next((cap for cap in CAPABILITIES if scopes == scopes_for(cap)), None)


def grant(db, user, capability, *, account=None):
    if capability != "gmail_read" and not enabled():
        raise PermissionError("Google write tools are disabled.")
    row = get_google_integration(db, user, provider=provider(capability))
    required = SCOPE + ("gmail.readonly" if capability == "gmail_read" else CAPABILITIES[capability])
    allowed = set(GOOGLE_OAUTH_SCOPES) if capability == "gmail_read" else set(scopes_for(capability))
    if (row is None or not row.provider_account_id or (account and row.provider_account_id != account)
            or not (row.access_token or "").startswith(PREFIX)
            or (row.refresh_token and not row.refresh_token.startswith(PREFIX))):
        raise PermissionError("Connect an encrypted Google grant for this capability.")
    scopes = set((row.scopes or "").split())
    if capability != "gmail_read":
        read = get_google_integration(db, user)
        if read and read.provider_account_id != row.provider_account_id:
            raise PermissionError("The Google capability belongs to a different connected account.")
    if required not in scopes or not scopes <= allowed:
        raise PermissionError("Google grant has incompatible scopes.")
    return row


def binding(row):
    identity = f"{row.provider}:{row.id}:{row.created_at.isoformat()}:{row.provider_account_id}"
    return hashlib.sha256(identity.encode()).hexdigest()


def credential(db, row):
    try:
        kwargs = {} if row.provider == "google" else {"provider": row.provider}
        return get_user_google_credentials(db, row.user_id, commit=False, **kwargs).token
    except GoogleCredentialsError:
        raise PermissionError("Google credentials are unavailable.") from None
