"""Shared three-field OpenAI-compatible provider setup for both terminal frontends.

The actual secret is process-local, never a config value. Changing endpoint never
silently forwards the previously configured endpoint's key.
"""
from __future__ import annotations

import os
from uuid import uuid4
from urllib.parse import urlsplit

from pydantic import ValidationError

from .config import Config, ProviderConfig


class ProviderSetupError(ValueError):
    """Safe, actionable UI message; never contains raw form values."""

    def __init__(self, field: str, message: str):
        self.field = field
        super().__init__(message)


def same_endpoint(provider: ProviderConfig, url: str) -> bool:
    return provider.kind == "openai" and provider.base_url.rstrip("/") == url.rstrip("/")


def setup_custom_provider(config: Config, base_url: str, model: str, secret: str) -> Config:
    """Validate first, then install the credential and return a new config.

    Blank credentials retain an existing key only at the exact configured API
    root. Unauthenticated loopback servers are supported. A newly pasted key
    gets its own environment variable (old sessions keep their own key reference).
    Advanced API dialects and provider-specific parameters remain available via
    CLI/TOML; this form intentionally configures ordinary Chat Completions.
    """
    url = base_url.strip().rstrip("/")
    model = model.strip()
    key = secret.strip()
    if not url or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in url):
        raise ProviderSetupError("base_url", "Enter a valid HTTPS API base URL (e.g. https://gateway.example/v1).")
    try:
        u = urlsplit(url)
        # Access port as well: urlsplit otherwise accepts some invalid ports.
        _ = u.port
        if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password or u.query or u.fragment:
            raise ValueError
        local = u.hostname in ("localhost", "127.0.0.1", "::1")
        if u.scheme == "http" and not local:
            raise ProviderSetupError("base_url", "Use HTTPS for remote providers. HTTP is allowed only on loopback.")
        if u.path.endswith(("/chat/completions", "/responses", "/messages", "/completions")):
            raise ProviderSetupError("base_url", "Enter the API root (e.g. /v1), not the full request endpoint.")
    except ProviderSetupError:
        raise
    except ValueError:
        raise ProviderSetupError("base_url", "Use a valid API root without embedded credentials, query or fragment.") from None
    if not model or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in model):
        raise ProviderSetupError("model", "Enter the exact model ID from your provider (no spaces).")
    if key and any(not (33 <= ord(c) <= 126) for c in key):
        raise ProviderSetupError("secret", "API key must not contain spaces, line breaks or control characters.")
    if len(key) >= 8 and (key in url or key == model):
        raise ProviderSetupError("secret", "Put the API key only in the masked API key field.")

    old = config.provider
    same = same_endpoint(old, url)
    if key:
        key_env = "AARSA_SESSION_KEY_" + uuid4().hex.upper()
    elif same and os.getenv(old.key_env):
        key_env = old.key_env
    elif local:
        # Never reuse a key from a different provider on a local endpoint.
        key_env = "AARSA_SESSION_KEY_" + uuid4().hex.upper()
    else:
        raise ProviderSetupError("secret", "Enter your API key. A new remote endpoint needs its own credential.")

    # Preserve explicitly configured advanced settings only when editing the
    # identical OpenAI-compatible endpoint AND model, not when switching models.
    if same and old.model == model:
        values = old.model_dump()
    else:
        values = ProviderConfig().model_dump()
    values.update(kind="openai", base_url=url, model=model, key_env=key_env)
    data = config.model_dump()
    data["provider"] = values
    try:
        new = Config.model_validate(data)
        new.validate_runtime()
    except ValidationError:
        raise ProviderSetupError("", "Provider settings are invalid. Check the API root and model ID.") from None
    except ValueError as exc:
        # Runtime constraints are deliberately actionable but do not interpolate
        # arbitrary exception text, which could contain a pasted credential.
        if config.budget.dollars is not None:
            message = "A dollar budget requires provider pricing. Configure pricing in TOML or remove the dollar cap there."
        elif config.verify.checks and config.tools.execution == "disabled":
            message = "Executable verification requires tool execution permission in TOML."
        else:
            message = "An existing advanced configuration is incompatible. Check provider, context and tool settings in TOML."
        raise ProviderSetupError("", message) from None
    if key:
        os.environ[key_env] = key
    return new
