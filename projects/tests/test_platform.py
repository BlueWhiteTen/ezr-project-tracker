"""Tests for uploads, the combined background check, and the split costing page."""
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings

from projects.models import ProjectDocument
from projects.views.utils import check_upload
from .test_costing import Base


class UploadTests(Base):
    def test_blocked_type(self):
        f = SimpleUploadedFile('virus.exe', b'x', content_type='application/octet-stream')
        self.assertIn('not allowed', check_upload(f))

    def test_too_big(self):
        f = SimpleUploadedFile('big.pdf', b'x' * (31 * 1024 * 1024), content_type='application/pdf')
        self.assertIn('too large', check_upload(f, 'document'))

    def test_ok_pdf(self):
        f = SimpleUploadedFile('plan.pdf', b'%PDF-1.4', content_type='application/pdf')
        self.assertIsNone(check_upload(f))

    def test_document_upload_rejects_script(self):
        f = SimpleUploadedFile('run.bat', b'echo hi', content_type='text/plain')
        r = self.client.post(f'/project/{self.project.pk}/documents/', {'file': f})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(ProjectDocument.objects.count(), 0)


class PulseTests(Base):
    def test_pulse_has_counts_and_fired(self):
        r = self.client.get('/api/pulse/')
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertIn('count', d)
        self.assertEqual(d['fired'], [])

    def test_pulse_needs_login(self):
        self.client.logout()
        self.assertEqual(self.client.get('/api/pulse/').status_code, 302)


class SplitPageTests(Base):
    def test_cost_page_includes_script_and_styles(self):
        r = self.client.get(f'/project/{self.project.pk}/cost/')
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('queueWeightRefresh', html)
        self.assertIn('est-weight', html)


class PriceCacheTests(Base):
    def test_stock_change_is_seen_immediately(self):
        from projects.models import Product
        from projects.views.utils import stock_lookup_by_code
        p = Product.objects.create(code='ZZTEST1', description='t', cost_price=1)
        self.assertEqual(float(stock_lookup_by_code()['ZZTEST1'].cost_price), 1.0)
        p.cost_price = 5
        p.save()
        self.assertEqual(float(stock_lookup_by_code()['ZZTEST1'].cost_price), 5.0)

    def test_page_loads_stock_table_once_not_per_line(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        for _ in range(30):
            self.line(line_type='frame', description='Frame', size='frame x 96 x 24 x BTP', quantity=1, unit_cost=1)
        with CaptureQueriesContext(connection) as q:
            self.client.get(f'/project/{self.project.pk}/cost/')
        product_full_loads = [x for x in q.captured_queries if 'FROM "projects_product"' in x['sql'] and 'WHERE' not in x['sql']]
        self.assertLessEqual(len(product_full_loads), 3)


class SlowLogTests(Base):
    def test_slow_page_is_logged(self):
        from django.test import override_settings
        with override_settings(SLOW_REQUEST_SECONDS=0.0):
            from projects.middleware import SlowRequestLogMiddleware
            from django.test import RequestFactory
            from django.http import HttpResponse
            mw = SlowRequestLogMiddleware(lambda r: HttpResponse('ok'))
            with self.assertLogs('projects', level='WARNING') as cm:
                mw(RequestFactory().get('/x/'))
            self.assertIn('SLOW', cm.output[0])


class AddLineBlankFieldsTests(Base):
    def add(self, payload):
        payload['cost_pk'] = self.cost.pk
        return self.post_json(f'/project/{self.project.pk}/cost/add-line/', payload)

    def test_blank_quantity_rows_are_skipped_not_crashing(self):
        for lt, row in [('frame', {'height': '96', 'depth': '24', 'quantity': ''}),
                        ('shelf_tfcv', {'width': '36', 'depth': '18', 'quantity': ''}),
                        ('shelf_twb', {'width': '36', 'depth': '18', 'quantity': ''}),
                        ('in_hang_multi', {'width': '36', 'depth': '18', 'quantity': ''}),
                        ('ls_frame', {'height': '96', 'depth': '24', 'quantity': ''}),
                        ('ls_shelf', {'width': '36', 'depth': '18', 'quantity': ''})]:
            r = self.add({'line_type': lt, 'rows': [row, dict(row, quantity='2')]})
            self.assertEqual(r.status_code, 200, lt)

    def test_blank_single_values(self):
        self.assertEqual(self.add({'line_type': 'ns', 'description': 'x', 'unit_cost': '', 'quantity': ''}).status_code, 200)


class CrashEmailTests(Base):
    def test_crash_email_does_not_block(self):
        import time
        from unittest import mock
        from projects.logging_handlers import BackgroundAdminEmailHandler
        h = BackgroundAdminEmailHandler()
        with mock.patch('django.utils.log.AdminEmailHandler.send_mail', side_effect=lambda *a, **k: time.sleep(2)):
            t = time.time()
            h.send_mail('subj', 'msg')
            self.assertLess(time.time() - t, 0.5)
