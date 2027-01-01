"""Service configuration, from the environment only (see deploy/cloud/.env.example). No secret has a default."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, ValidationInfo, field_validator, model_validator

from .vault import read_keys
from .webpush import read_key as read_push_key

PREFIX = "PRINTOS_CLOUD_"
STRIPE = "https://api.stripe.com"
PWNED = "https://api.pwnedpasswords.com"


class CloudSettings(BaseModel):
    env: Literal["development", "production"] = "production"
    database_url: str = Field(repr=False)                              # role of the service: owns nothing, RLS applies
    owner_database_url: str | None = Field(default=None, repr=False)   # migrations only; not given to the service
    public_url: str = "http://127.0.0.1:8790"                          # address people and Bridges use
    host: str = "127.0.0.1"
    port: int = 8790
    trusted_proxies: str = ""                                          # addresses allowed to set X-Forwarded-*
    data_dir: Path = Path("./cloud-data")
    # files of the workspaces: in data_dir, or in an S3-compatible bucket (buckets.py) when its address is given
    s3_url: str = ""                                                   # https://host/bucket, or https://host/bucket/folder
    s3_region: str = "us-east-1"
    s3_key_id: str = ""
    s3_secret: str = Field(default="", repr=False)
    push_key: str = Field(default="", repr=False)                      # signs the notifications pushed to the browsers (push.py); without it they are not offered
    web_dir: Path | None = None                                        # built interface (frontend/dist-cloud)
    plans_file: Path | None = None
    brand: str = Field(default="PRINT OS", pattern=r"^\w[\w .&'+-]{0,38}\w$")   # name of the service, wherever people read it
    # what whoever runs the service shows to everybody, signed in or not; empty: no such link
    download_url: str = ""                                             # where the program of the workshop's computer is
    terms_url: str = ""
    privacy_url: str = ""
    contact_url: str = ""                                              # https://… or mailto:…
    operator_email: str = ""                                           # told when the service needs its operator (alerts.py); empty: nobody is
    default_plan: str = "free"
    signup: Literal["open", "invite", "closed"] = "invite"
    session_days: int = Field(default=30, ge=1, le=365)
    pool_size: int = Field(default=10, ge=2, le=200)
    security_log_days: int = Field(default=365, ge=30)                 # who did what in a workspace, with the address it came from
    workshop_log_days: int = Field(default=0, ge=0)                    # logs of the printers and of their commands; 0: as long as the workspace
    metrics_token: str = Field(default="", repr=False)                 # opens /api/metrics (metrics.py); empty: no such page
    leaked_passwords: str = ""                                         # address of the Pwned Passwords service; empty: not checked
    # e-mail: "log" writes the message to the service log (development), "smtp" sends it
    mailer: Literal["log", "smtp"] = "log"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = Field(default="", repr=False)
    mail_from: str = ""
    compute_at_once: int = Field(default=2, ge=1, le=64)               # 3D analyses and repairs at the same time, for all the workspaces
    compute_memory_mb: int = Field(default=3072, ge=512)               # most that one of them may use
    private_webhooks: bool = False                                     # development only: http:// and local servers (webhooks, AI)
    secret_key: str = Field(default="", repr=False)                    # encrypts the AI keys of the workspaces (vault.py); without it, no assistant
    # subscriptions (billing.py): the first three together, or none and nothing is sold
    stripe_secret_key: str = Field(default="", repr=False)
    stripe_webhook_secret: str = Field(default="", repr=False)
    stripe_prices: str = ""                                            # pro=price_…,pro=price_…,business=price_…
    stripe_live: bool = False                                          # real payments; without it a live key is refused
    stripe_api: str = STRIPE                                           # development only: a stand-in for the tests

    @classmethod
    def from_env(cls, **overrides: object) -> "CloudSettings":
        given = {k: os.environ[PREFIX + k.upper()] for k in cls.model_fields if os.environ.get(PREFIX + k.upper())}
        return cls(**(given | overrides))

    @field_validator("leaked_passwords")
    @classmethod
    def _leaks(cls, v: str) -> str:
        v = {"true": PWNED, "false": ""}.get(v.strip().lower(), v.strip().rstrip("/"))
        if v and not v.startswith("https://") and not v.startswith("http://127.0.0.1:"):
            raise ValueError("PRINTOS_CLOUD_LEAKED_PASSWORDS: expected true, false or https://…")
        return v

    @field_validator("operator_email")
    @classmethod
    def _operator(cls, v: str) -> str:
        if v and not re.fullmatch(r"[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+", v):
            raise ValueError("PRINTOS_CLOUD_OPERATOR_EMAIL: expected an address")
        return v

    @field_validator("download_url", "terms_url", "privacy_url", "contact_url")
    @classmethod
    def _link(cls, v: str, info: ValidationInfo) -> str:
        v = v.strip()
        if v and not re.fullmatch(r"https://[^\s/]+\S*" + (r"|mailto:[^\s@]+@[^\s@]+" if info.field_name == "contact_url" else ""), v):
            raise ValueError(f"{PREFIX}{info.field_name.upper()}: expected https://…" + (" or mailto:…" if info.field_name == "contact_url" else ""))
        return v

    @property
    def links(self) -> dict[str, str]:
        given = {"download": self.download_url, "terms": self.terms_url, "privacy": self.privacy_url, "contact": self.contact_url}
        return {k: v for k, v in given.items() if v}

    @model_validator(mode="after")
    def _safe(self) -> "CloudSettings":
        u = urlsplit(self.public_url)
        if u.scheme not in ("http", "https") or not u.netloc or u.path not in ("", "/"):
            raise ValueError("PRINTOS_CLOUD_PUBLIC_URL: expected https://host[:port]")
        self.public_url = f"{u.scheme}://{u.netloc}"
        try:
            read_keys(self.secret_key)
        except ValueError as e:
            raise ValueError(f"PRINTOS_CLOUD_SECRET_KEY: {e}") from None
        try:
            _ = self.push_key and read_push_key(self.push_key)
        except ValueError as e:
            raise ValueError(f"PRINTOS_CLOUD_PUSH_KEY: {e}") from None
        self._stripe()
        if self.metrics_token and len(self.metrics_token) < 20:
            raise ValueError("PRINTOS_CLOUD_METRICS_TOKEN: 20 characters at least (openssl rand -hex 24)")
        if self.env == "production":
            if u.scheme != "https":
                raise ValueError("PRINTOS_CLOUD_PUBLIC_URL must be https in production")
            if self.mailer != "smtp" or not (self.smtp_host and self.mail_from):
                raise ValueError("PRINTOS_CLOUD_MAILER=smtp, SMTP_HOST and MAIL_FROM are required in production")
            if self.private_webhooks:
                raise ValueError("PRINTOS_CLOUD_PRIVATE_WEBHOOKS would open the server's own network: development only")
            if self.stripe_api != STRIPE:
                raise ValueError("PRINTOS_CLOUD_STRIPE_API would send the key elsewhere: development only")
        self._bucket()
        return self

    def _bucket(self) -> None:
        if not self.s3_url:
            return
        b = urlsplit(self.s3_url)
        if b.scheme not in ("http", "https") or not b.netloc or not b.path.strip("/") or b.query or b.username is not None:
            raise ValueError("PRINTOS_CLOUD_S3_URL: expected https://host/bucket")
        if self.env == "production" and b.scheme != "https":
            raise ValueError("PRINTOS_CLOUD_S3_URL must be https in production")
        if not self.s3_key_id or not self.s3_secret:
            raise ValueError("PRINTOS_CLOUD_S3_URL, S3_KEY_ID and S3_SECRET go together")

    def _stripe(self) -> None:
        given = [bool(x) for x in (self.stripe_secret_key, self.stripe_webhook_secret, self.stripe_prices)]
        if not any(given):
            return
        if not all(given):
            raise ValueError("PRINTOS_CLOUD_STRIPE_SECRET_KEY, STRIPE_WEBHOOK_SECRET and STRIPE_PRICES go together")
        if not re.fullmatch(r"(sk|rk)_(test|live)_\S+", self.stripe_secret_key):
            raise ValueError("PRINTOS_CLOUD_STRIPE_SECRET_KEY: expected sk_test_… or rk_test_…")
        if self.stripe_live_key and not self.stripe_live:
            raise ValueError("PRINTOS_CLOUD_STRIPE_SECRET_KEY is a live key: it would charge people. "
                             "Use a test key, or set PRINTOS_CLOUD_STRIPE_LIVE=true once real payments are decided")
        if not self.stripe_webhook_secret.startswith("whsec_"):
            raise ValueError("PRINTOS_CLOUD_STRIPE_WEBHOOK_SECRET: expected whsec_…")
        self.stripe_price_plans                                        # raises if it cannot be read

    @property
    def stripe_live_key(self) -> bool:
        return "_live_" in self.stripe_secret_key[:8]

    @property
    def stripe_price_plans(self) -> dict[str, str]:
        """{Stripe price: plan}. A plan may have several prices (monthly, yearly)."""
        out: dict[str, str] = {}
        for part in filter(None, (x.strip() for x in self.stripe_prices.split(","))):
            plan, _, price = (x.strip() for x in part.partition("="))
            if not plan or not re.fullmatch(r"price_\w+", price) or price in out:
                raise ValueError(f"PRINTOS_CLOUD_STRIPE_PRICES: expected plan=price_…,plan=price_…, each price once ({part!r})")
            out[price] = plan
        return out

    @property
    def secure(self) -> bool:
        return self.public_url.startswith("https://")

    @property
    def cookie_name(self) -> str:
        return "__Host-printos" if self.secure else "printos_dev"
