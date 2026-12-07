from dotenv import load_dotenv
load_dotenv()

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# ── Security ──────────────────────────────────────────────────────────────────
SECRET_KEY = os.environ.get('SECRET_KEY', 'django-insecure-local-dev-only-change-in-production')
DEBUG = os.environ.get('DEBUG', 'false').lower() == 'true'
ALLOWED_HOSTS = os.environ.get('ALLOWED_HOSTS', '*').split(',')
ALLOWED_HOSTS += ['ezrshelvingtracker.uk', 'www.ezrshelvingtracker.uk', 'localhost', '127.0.0.1']

# Cookies/redirects should only be forced secure when not running locally —
# DEBUG is the simplest signal we have for "this is local dev, not Railway".
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SECURE_SSL_REDIRECT = not DEBUG

# Trust reverse proxy headers
CSRF_TRUSTED_ORIGINS = [
    h for h in os.environ.get('CSRF_TRUSTED_ORIGINS', '').split(',') if h
]
CSRF_TRUSTED_ORIGINS += [
    'https://ezrshelvingtracker.uk',
    'https://www.ezrshelvingtracker.uk',
    'http://localhost:8000',
    'http://127.0.0.1:8000',
]

# Tell Django it's behind a proxy (nginx on the droplet terminates HTTPS)
USE_X_FORWARDED_HOST = True
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

# ── Apps ──────────────────────────────────────────────────────────────────────
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.humanize',
    'projects',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',   # serve static files
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'projects.middleware.SlowRequestLogMiddleware',   # logs pages slower than 1 second
]

ROOT_URLCONF = 'project_tracker.urls'
TEMPLATES = [{
    'BACKEND': 'django.template.backends.django.DjangoTemplates',
    'DIRS': [],
    'APP_DIRS': True,
    'OPTIONS': {'context_processors': [
        'django.template.context_processors.debug',
        'django.template.context_processors.request',
        'django.contrib.auth.context_processors.auth',
        'django.contrib.messages.context_processors.messages',
        'projects.context_processors.feature_flags',
    ]},
}]

# ── Feature flags ─────────────────────────────────────────────────────────────
# The app is being scaled back to focus on project tracking, costing, quoting,
# and picking lists, since Stock/POs/valuation duties are moving to Sage.
# Nothing behind these flags is deleted — code, models, and data all stay in
# place so any of this can be switched back on later just by flipping a flag
# here and redeploying, with no rebuilding required.
FEATURE_FLAGS = {
    'purchase_orders': False,     # PO creation/PDF, draft-PO-from-low-stock, receiving
    'stock_movements': False,     # stock quantity adjustment/allocation
    'shortage_warning': False,    # free-stock check when accepting a costing option
    'stock_valuation': False,     # valuation summary, itemized breakdown, GIT, exchange rates
    'daily_accounts_report': False,
    'proforma_invoice': False,
    'supplier_documents': False,  # price lists/brochures on a Supplier, and PO-ordering side of Suppliers
    'sales_summary': False,       # sales aren't tracked comprehensively in the app anymore
}

WSGI_APPLICATION = 'project_tracker.wsgi.application'

# ── Database ──────────────────────────────────────────────────────────────────
# Uses PostgreSQL in production (set DATABASE_URL env var), SQLite locally
DATABASE_URL = os.environ.get('DATABASE_URL', '')
if DATABASE_URL:
    import dj_database_url
    DATABASES = {'default': dj_database_url.parse(DATABASE_URL, conn_max_age=600)}
else:
    DATABASES = {'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': BASE_DIR / 'db.sqlite3',
    }}

# ── Passwords ─────────────────────────────────────────────────────────────────
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
]

# ── Localisation ─────────────────────────────────────────────────────────────
LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'Europe/London'
USE_I18N = True
USE_TZ = True

# ── Static files ──────────────────────────────────────────────────────────────
STATIC_URL = '/static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'
STATICFILES_STORAGE = 'whitenoise.storage.CompressedStaticFilesStorage'

# Whitenoise serves from STATICFILES_DIRS directly if STATIC_ROOT doesn't exist
WHITENOISE_USE_FINDERS = True
WHITENOISE_AUTOREFRESH = True

# ── Media files (stored in database — no filesystem needed) ───────────────────
MEDIA_URL  = '/media/'
MEDIA_ROOT = Path(os.environ.get('MEDIA_ROOT', str(BASE_DIR / 'media')))
try:
    Path(MEDIA_ROOT).mkdir(parents=True, exist_ok=True)
except Exception:
    pass

# ── Auth ──────────────────────────────────────────────────────────────────────
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
LOGIN_URL = '/login/'
LOGIN_REDIRECT_URL = '/'

# ── Email ─────────────────────────────────────────────────────────────────────
RESEND_API_KEY = os.environ.get('RESEND_API_KEY', '')
RESEND_FROM_EMAIL = os.environ.get('RESEND_FROM_EMAIL', 'EZR Project Tracker <noreply@ezrshelvingtracker.uk>')

if RESEND_API_KEY:
    # Railway blocks outbound raw SMTP at the network level (confirmed via a
    # direct connection test — "Network is unreachable" on all ports), so
    # send over HTTPS via Resend instead once an API key is configured.
    EMAIL_BACKEND = 'projects.email_backends.ResendEmailBackend'
else:
    EMAIL_BACKEND = 'django.core.mail.backends.smtp.EmailBackend'
EMAIL_HOST = os.environ.get('EMAIL_HOST', 'smtp.gmail.com')
EMAIL_PORT = int(os.environ.get('EMAIL_PORT', 587))
EMAIL_USE_TLS = True
EMAIL_HOST_USER = os.environ.get('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_HOST_PASSWORD', '')
EMAIL_TIMEOUT = 10  # seconds — fail fast with a clear error instead of the page hanging forever if the SMTP server can't be reached
# ezrshelvingtracker.uk is verified with Resend, so it can send to anyone —
# not just the Resend account's own address (that restriction only applies
# to the onboarding@resend.dev sandbox address, used before verification).
DEFAULT_FROM_EMAIL = os.environ.get('DEFAULT_FROM_EMAIL', RESEND_FROM_EMAIL if RESEND_API_KEY else 'EZR Project Tracker <noreply@ezrshelving.com>')


# Shared across gunicorn workers (login attempt limiter). Falls back harmlessly if unwritable.
import tempfile as _tf
CACHES = {'default': {
    'BACKEND': 'django.core.cache.backends.filebased.FileBasedCache',
    'LOCATION': os.path.join(_tf.gettempdir(), 'ezr_django_cache'),
}}


# ── File storage on disk ─────────────────────────────────────────────────────
# When set, uploaded photos/documents are saved as files here instead of inside the database.
# Leave empty to keep the old behaviour (everything in the database).
FILE_STORE_ROOT = os.environ.get('FILE_STORE_ROOT', '')

# ── Uploads ───────────────────────────────────────────────────────────────────
# Per-file limits are enforced in projects/views/utils.py (check_upload).
# Keep Django's own ceiling a little above the biggest allowed file (video).
DATA_UPLOAD_MAX_MEMORY_SIZE = 20 * 1024 * 1024   # non-file form data
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024    # bigger files spool to disk

# ── Error logging and crash emails ────────────────────────────────────────────
# Set ERROR_EMAIL on the server (comma separated) to get an email whenever a page crashes.
_err_emails = [e.strip() for e in os.environ.get('ERROR_EMAIL', '').split(',') if e.strip()]
ADMINS = [('EZR Tracker admin', e) for e in _err_emails]
SERVER_EMAIL = os.environ.get('SERVER_EMAIL', DEFAULT_FROM_EMAIL)

SLOW_REQUEST_SECONDS = float(os.environ.get('SLOW_REQUEST_SECONDS', '1.0'))

_log_dir = Path(os.environ.get('LOG_DIR', '/var/log/ezr'))
_file_ok = False
try:
    _log_dir.mkdir(parents=True, exist_ok=True)
    _t = _log_dir / '.w'
    _t.write_text('x')
    _t.unlink()
    _file_ok = True
except Exception:
    _file_ok = False

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'std': {'format': '%(asctime)s %(levelname)s %(name)s: %(message)s'},
    },
    'handlers': {
        'console': {'class': 'logging.StreamHandler', 'formatter': 'std'},
        'mail_admins': {
            'level': 'ERROR',
            'class': 'projects.logging_handlers.BackgroundAdminEmailHandler',
            'include_html': False,
        },
        **({'file': {
            'class': 'logging.handlers.RotatingFileHandler',
            'filename': str(_log_dir / 'ezr_errors.log'),
            'maxBytes': 5 * 1024 * 1024,
            'backupCount': 5,
            'level': 'WARNING',
            'formatter': 'std',
        }} if _file_ok else {}),
    },
    'loggers': {
        'django.request': {
            'handlers': ['console'] + (['file'] if _file_ok else []) + (['mail_admins'] if ADMINS else []),
            'level': 'ERROR',
            'propagate': False,
        },
        'projects': {
            'handlers': ['console'] + (['file'] if _file_ok else []),
            'level': 'WARNING',
            'propagate': False,
        },
    },
}
