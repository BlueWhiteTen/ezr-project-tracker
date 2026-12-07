import threading

from django.utils.log import AdminEmailHandler


class BackgroundAdminEmailHandler(AdminEmailHandler):
    """Crash emails are sent in a background thread, so a slow or broken mail server can never
    make the page that crashed (or any other page) wait."""

    def send_mail(self, subject, message, *args, **kwargs):
        def _send():
            try:
                super(BackgroundAdminEmailHandler, self).send_mail(subject, message, *args, **kwargs)
            except Exception:
                pass          # the error is already in the log; never raise from here
        threading.Thread(target=_send, daemon=True).start()
