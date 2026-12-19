"""Django settings for OD-to-TAZ Mapping Platform for India."""
import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR.parent / ".env")

SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "dev-insecure-secret-key-change-in-production")
DEBUG = os.getenv("DJANGO_DEBUG", "true").lower() in ("1", "true", "yes")
ALLOWED_HOSTS = [h.strip() for h in os.getenv("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,*").split(",") if h.strip()]

USE_POSTGIS = os.getenv("USE_POSTGIS", "false").lower() in ("1", "true", "yes")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Third-party
    "rest_framework",
    "corsheaders",
    "django_filters",
    # Local apps
    "apps.taz",
    "apps.gazetteer",
    "apps.od_mapping",
]

if USE_POSTGIS:
    INSTALLED_APPS.insert(6, "django.contrib.gis")

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

if USE_POSTGIS:
    DATABASES = {
        "default": {
            "ENGINE": "django.contrib.gis.db.backends.postgis",
            "NAME": os.getenv("POSTGRES_DB", "taz_mapper"),
            "USER": os.getenv("POSTGRES_USER", "taz_user"),
            "PASSWORD": os.getenv("POSTGRES_PASSWORD", "taz_password"),
            "HOST": os.getenv("POSTGRES_HOST", "db"),
            "PORT": os.getenv("POSTGRES_PORT", "5432"),
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }

AUTH_PASSWORD_VALIDATORS = []

LANGUAGE_CODE = "en-us"
TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

MEDIA_URL = "/media/"
MEDIA_ROOT = Path(os.getenv("MEDIA_ROOT", BASE_DIR / "media"))

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# CORS
CORS_ALLOWED_ORIGINS = [
    o.strip() for o in os.getenv("CORS_ALLOWED_ORIGINS", "http://localhost:5173,http://localhost:80,http://localhost:3000").split(",") if o.strip()
]
CORS_ALLOW_ALL_ORIGINS = DEBUG

# REST Framework
REST_FRAMEWORK = {
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 50,
    "DEFAULT_FILTER_BACKENDS": [
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ],
}

# Upload limits
MAX_UPLOAD_SIZE_MB = int(os.getenv("MAX_UPLOAD_SIZE_MB", "250"))
DATA_UPLOAD_MAX_MEMORY_SIZE = MAX_UPLOAD_SIZE_MB * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 20 * 1024 * 1024
OD_CHUNK_SIZE = int(os.getenv("OD_CHUNK_SIZE", "10000"))

# Celery
CELERY_BROKER_URL = os.getenv("CELERY_BROKER_URL", "redis://redis:6379/0")
CELERY_RESULT_BACKEND = os.getenv("CELERY_RESULT_BACKEND", "redis://redis:6379/1")
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_ALWAYS_EAGER = os.getenv("CELERY_TASK_ALWAYS_EAGER", "false").lower() in ("1", "true", "yes")
CELERY_TASK_EAGER_PROPAGATES = True

# Pelias Geocoding Engine
PELIAS_ENABLED = os.getenv("PELIAS_ENABLED", "true").lower() in ("1", "true", "yes")
PELIAS_BASE_URL = os.getenv("PELIAS_BASE_URL", "http://pelias-api:4000").rstrip("/")
PELIAS_TIMEOUT_SECONDS = int(os.getenv("PELIAS_TIMEOUT_SECONDS", "10"))
PELIAS_MAX_CANDIDATES = int(os.getenv("PELIAS_MAX_CANDIDATES", "10"))
PELIAS_COUNTRY_CODE = os.getenv("PELIAS_COUNTRY_CODE", "IND")

# NLP Engine
SPACY_MODEL = os.getenv("SPACY_MODEL", "en_core_web_sm")
ENABLE_LIBPOSTAL = os.getenv("ENABLE_LIBPOSTAL", "false").lower() in ("1", "true", "yes")
ENABLE_TRANSFORMER_SIMILARITY = os.getenv("ENABLE_TRANSFORMER_SIMILARITY", "false").lower() in ("1", "true", "yes")
TRANSFORMER_MODEL = os.getenv("TRANSFORMER_MODEL", "ai4bharat/indic-bert")

# Spatial Assignment Defaults
DEFAULT_ROAD_POLICY = os.getenv("DEFAULT_ROAD_POLICY", "max_length_overlap")
DEFAULT_LOCALITY_POLICY = os.getenv("DEFAULT_LOCALITY_POLICY", "max_area_overlap")
DEFAULT_MAX_NEAREST_DISTANCE_M = float(os.getenv("DEFAULT_MAX_NEAREST_DISTANCE_M", "1500"))
DEFAULT_AMBIGUITY_MARGIN = float(os.getenv("DEFAULT_AMBIGUITY_MARGIN", "0.07"))
