import os
from datetime import timedelta
from pathlib import Path

from celery.schedules import crontab
from django.core.exceptions import ImproperlyConfigured
from kombu import Queue

from core.settings.env import (
    database_config,
    env_bool,
    env_list,
    parse_key_ring,
    redis_url_with_db,
)

BASE_DIR = Path(__file__).resolve().parents[2]

SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "botera-master-development-secret")
DEBUG = env_bool("DJANGO_DEBUG", False)
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", ["localhost", "127.0.0.1"])
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS", [])

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "apps.accounts.apps.AccountsConfig",
    "apps.partners.apps.PartnersConfig",
    "apps.bot.apps.BotConfig",
    "apps.clients.apps.ClientsConfig",
    "apps.catalog.apps.CatalogConfig",
    "apps.schedule.apps.ScheduleConfig",
    "apps.appointments.apps.AppointmentsConfig",
    "apps.notifications.apps.NotificationsConfig",
    "apps.broadcasts.apps.BroadcastsConfig",
    "apps.messaging.apps.MessagingConfig",
    "apps.finance.apps.FinanceConfig",
    "apps.audit.apps.AuditConfig",
    "apps.integrations.apps.IntegrationsConfig",
    "apps.app_api.apps.AppApiConfig",
    "apps.team.apps.TeamConfig",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "core.middleware.CookieLocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "core.urls"
WSGI_APPLICATION = "core.wsgi.application"
ASGI_APPLICATION = "core.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "core.context_processors.partner_access",
            ]
        },
    }
]

DATABASES = {"default": database_config()}

AUTH_USER_MODEL = "accounts.User"
AUTHENTICATION_BACKENDS = ["apps.accounts.backends.PartnerOwnerModelBackend"]

LANGUAGE_CODE = "uk"
LANGUAGES = [
    ("uk", "Українська"),
    ("ru", "Русский"),
    ("en", "English"),
]
LOCALE_PATHS = [BASE_DIR / "locale"]
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

REDIS_URL = env_list("REDIS_URL", ["redis://localhost:6379/0"])[0]
CELERY_BROKER_URL = env_list("CELERY_BROKER_URL", [REDIS_URL])[0]
CELERY_RESULT_BACKEND = env_list("CELERY_RESULT_BACKEND", [REDIS_URL])[0]
CELERY_TASK_IGNORE_RESULT = True
# Shared cache for every web worker. The Mini App API keeps idempotency keys here
# (decision 2026-12-11). CACHE_URL defaults to database 2 of the Celery Redis, so
# clearing the cache can never flush the Celery broker's database.
# Telegram Mini App (decision 2026-12-11): the HTTPS address the SPA is served at,
# ending in "/", e.g. https://<BOTERA_DOMAIN>/app/. Empty: the bot sends no Mini App
# buttons for any partner (Telegram refuses web_app buttons without HTTPS). Partners
# switch the app on for clients and the master in the admin Bot workspace.
MINI_APP_URL = os.environ.get("MINI_APP_URL", "").strip()
if MINI_APP_URL and not (MINI_APP_URL.startswith("https://") and MINI_APP_URL.endswith("/")):
    raise ImproperlyConfigured("MINI_APP_URL must be an https:// address ending in '/'.")

CACHE_URL = env_list("CACHE_URL", [redis_url_with_db(REDIS_URL, 2)])[0]
# Caddy is the one proxy in front of Django: Ninja rate limits take the client IP it
# appends to X-Forwarded-For (a client cannot spoof it by sending its own header).
NINJA_NUM_PROXIES = 1
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": CACHE_URL,
        "KEY_PREFIX": "botera-cache",
    }
}
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_DEFAULT_QUEUE = "default"
CELERY_TASK_QUEUES = (
    Queue("default"),
    Queue("notifications"),
    Queue("broadcasts"),
    Queue("maintenance"),
)
CELERY_TASK_ROUTES = {
    "appointments.expire_pending_proposals": {"queue": "maintenance"},
    "audit.cleanup_expired_retained_records": {"queue": "maintenance"},
    "audit.heartbeat": {"queue": "maintenance"},
    "audit.refresh_worker_health": {"queue": "maintenance"},
    "broadcasts.dispatch_due_recipients": {"queue": "broadcasts"},
    "broadcasts.queue_due_campaigns": {"queue": "broadcasts"},
    "integrations.deliver_pending_events": {"queue": "default"},
    "messaging.dispatch_queued_conversation_messages": {"queue": "notifications"},
    "notifications.dispatch_due_notifications": {"queue": "notifications"},
    "notifications.schedule_morning_digests": {"queue": "notifications"},
}
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_BEAT_SCHEDULE = {
    "dispatch-due-notifications": {
        "task": "notifications.dispatch_due_notifications",
        "schedule": timedelta(seconds=15),
        "options": {"queue": "notifications", "expires": 30},
    },
    "dispatch-queued-conversation-messages": {
        "task": "messaging.dispatch_queued_conversation_messages",
        "schedule": timedelta(seconds=15),
        "options": {"queue": "notifications", "expires": 30},
    },
    "schedule-morning-digests": {
        "task": "notifications.schedule_morning_digests",
        "schedule": timedelta(minutes=1),
        "options": {"queue": "notifications", "expires": 90},
    },
    "dispatch-broadcast-recipient": {
        "task": "broadcasts.dispatch_due_recipients",
        "schedule": timedelta(seconds=1),
        "options": {"queue": "broadcasts", "expires": 5},
    },
    "queue-due-broadcast-campaigns": {
        "task": "broadcasts.queue_due_campaigns",
        "schedule": timedelta(minutes=1),
        "options": {"queue": "broadcasts", "expires": 90},
    },
    "deliver-pending-integration-events": {
        "task": "integrations.deliver_pending_events",
        "schedule": timedelta(minutes=1),
        "options": {"queue": "default", "expires": 90},
    },
    "refresh-worker-health": {
        "task": "audit.refresh_worker_health",
        "schedule": timedelta(minutes=1),
        "options": {"queue": "maintenance", "expires": 90},
    },
    "cleanup-expired-retained-records": {
        "task": "audit.cleanup_expired_retained_records",
        "schedule": crontab(hour=3, minute=30),
        "options": {"queue": "maintenance"},
    },
    "expire-pending-appointment-proposals": {
        "task": "appointments.expire_pending_proposals",
        "schedule": timedelta(minutes=1),
        "options": {"queue": "maintenance", "expires": 90},
    },
    "heartbeat-celery-beat": {
        "task": "audit.heartbeat",
        "schedule": timedelta(minutes=1),
        "kwargs": {"component": "celery_beat"},
        "options": {"queue": "maintenance", "expires": 90},
    },
    "heartbeat-default-worker": {
        "task": "audit.heartbeat",
        "schedule": timedelta(minutes=1),
        "kwargs": {"component": "default_worker"},
        "options": {"queue": "default", "expires": 90},
    },
    "heartbeat-notifications-worker": {
        "task": "audit.heartbeat",
        "schedule": timedelta(minutes=1),
        "kwargs": {"component": "notifications_worker"},
        "options": {"queue": "notifications", "expires": 90},
    },
    "heartbeat-broadcast-worker": {
        "task": "audit.heartbeat",
        "schedule": timedelta(minutes=5),
        "kwargs": {"component": "broadcast_worker"},
        "options": {"queue": "broadcasts", "expires": 360},
    },
}

BOT_TOKEN_ENCRYPTION_KEYS = parse_key_ring(os.getenv("BOT_TOKEN_ENCRYPTION_KEYS"))
BOT_TOKEN_CURRENT_KEY_ID = os.getenv("BOT_TOKEN_CURRENT_KEY_ID", "")
TOKEN_FINGERPRINT_KEY = os.getenv("TOKEN_FINGERPRINT_KEY", "")
INTEGRATION_EVENT_DELIVERY_ENABLED = env_bool("INTEGRATION_EVENT_DELIVERY_ENABLED", False)
