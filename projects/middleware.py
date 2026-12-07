"""Logs any page that takes longer than SLOW_REQUEST_SECONDS (default 1s), with where the time went.

Look for the lines with:   journalctl -u ezr | grep SLOW     or     grep SLOW /var/log/ezr/ezr_errors.log
"""
import logging
import time

from django.conf import settings
from django.db import connection

logger = logging.getLogger('projects')


class SlowRequestLogMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
        self.threshold = float(getattr(settings, 'SLOW_REQUEST_SECONDS', 1.0))

    def __call__(self, request):
        stats = {'n': 0, 'db': 0.0}

        def timer(execute, sql, params, many, context):
            t = time.monotonic()
            try:
                return execute(sql, params, many, context)
            finally:
                stats['n'] += 1
                stats['db'] += time.monotonic() - t

        start = time.monotonic()
        with connection.execute_wrapper(timer):
            response = self.get_response(request)
        total = time.monotonic() - start
        if total >= self.threshold:
            user = getattr(getattr(request, 'user', None), 'username', '-')
            logger.warning('SLOW %.2fs (database %.2fs, %d queries) %s %s status=%s user=%s',
                           total, stats['db'], stats['n'], request.method, request.get_full_path()[:200],
                           getattr(response, 'status_code', '?'), user)
        return response
