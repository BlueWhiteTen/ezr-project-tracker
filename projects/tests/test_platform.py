"""Tests for uploads, the combined background check, and the split costing page."""
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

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


class BellAndChatTests(TestCase):
    def setUp(self):
        from django.contrib.auth.models import User
        from projects.models import Notification, Message
        self.me = User.objects.create_user('me', password='x', first_name='Me')
        self.you = User.objects.create_user('you', password='x', first_name='You')
        self.client.login(username='me', password='x')
        self.Notification, self.Message = Notification, Message

    def test_bell_list_newest_first_and_hides_message_type(self):
        self.Notification.objects.create(user=self.me, type='tag', text='first')
        self.Notification.objects.create(user=self.me, type='message', text='chat')
        self.Notification.objects.create(user=self.me, type='tag', text='second')
        d = self.client.get('/notifications/list/').json()
        self.assertEqual([i['text'] for i in d['items']], ['second', 'first'])
        self.assertTrue(all(not i['read'] for i in d['items']))   # listing never marks read

    def test_bell_mark_read_only_own(self):
        n = self.Notification.objects.create(user=self.me, type='tag', text='a')
        o = self.Notification.objects.create(user=self.you, type='tag', text='b')
        self.assertEqual(self.client.post('/notifications/mark-read/').status_code, 200)
        n.refresh_from_db(); o.refresh_from_db()
        self.assertTrue(n.read); self.assertFalse(o.read)

    def test_conversation_shows_last_50_and_older_loads_rest(self):
        for i in range(120):
            self.Message.objects.create(sender=self.you, recipient=self.me, text=f'm{i}')
        r = self.client.get(f'/messages/{self.you.pk}/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.context['messages_qs']), 50)
        self.assertTrue(r.context['has_older'])
        self.assertContains(r, 'm119'); self.assertNotContains(r, '>m69<')
        first = r.context['messages_qs'][0].pk
        d = self.client.get(f'/messages/{self.you.pk}/older/?before={first}').json()
        self.assertTrue(d['has_older'])
        self.assertIn('m69', d['html'])
        d2 = self.client.get(f'/messages/{self.you.pk}/older/?before={first - 50}').json()
        self.assertFalse(d2['has_older'])

    def test_conversation_query_count_is_flat(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        for i in range(40):
            self.Message.objects.create(sender=self.you, recipient=self.me, text=f'm{i}')
        with CaptureQueriesContext(connection) as c:
            self.client.get(f'/messages/{self.you.pk}/')
        self.assertLess(len(c), 25)

    def test_other_users_chat_not_visible(self):
        from django.contrib.auth.models import User
        third = User.objects.create_user('third', password='x')
        self.Message.objects.create(sender=self.you, recipient=third, text='secret')
        r = self.client.get(f'/messages/{self.you.pk}/')
        self.assertNotContains(r, 'secret')

    def test_feedback_button_gone_but_page_works(self):
        r = self.client.get('/')
        self.assertNotContains(r, 'id="fb-fab"')
        self.assertEqual(self.client.get('/feedback/').status_code, 200)

    def test_inbox_and_widget_and_photo_and_deleted(self):
        self.Message.objects.create(sender=self.you, recipient=self.me, text='hello', is_deleted=False)
        self.Message.objects.create(sender=self.me, recipient=self.you, text='', photo_data=b'\xff\xd8x', photo_mime='image/jpeg')
        self.Message.objects.create(sender=self.you, recipient=self.me, text='', is_deleted=True)
        for url in ('/messages/', '/chat-widget/', f'/messages/{self.you.pk}/'):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        r = self.client.get(f'/messages/{self.you.pk}/')
        self.assertContains(r, '/messages/photo/')
        self.assertContains(r, 'This message was deleted')
        self.assertEqual(r.context['total_unread'], 0)


class PulseAndAppTests(TestCase):
    def setUp(self):
        from django.contrib.auth.models import User
        from projects.models import Notification, Message
        self.me = User.objects.create_user('me2', password='x', first_name='Me')
        self.you = User.objects.create_user('you2', password='x', first_name='You')
        self.client.login(username='me2', password='x')
        self.N, self.M = Notification, Message

    def test_baseline_has_no_new_lists_then_cursors_give_every_new_item(self):
        d = self.client.get('/api/pulse/').json()
        self.assertNotIn('new_notifs', d); self.assertNotIn('new_msgs', d)
        n0, m0 = d['notif_max'], d['msg_max']
        for t in ('a', 'b', 'c'):
            self.N.objects.create(user=self.me, type='tag', text=t)
        for t in ('x', 'y'):
            self.M.objects.create(sender=self.you, recipient=self.me, text=t)
        d = self.client.get(f'/api/pulse/?n={n0}&m={m0}').json()
        self.assertEqual([n['text'] for n in d['new_notifs']], ['a', 'b', 'c'])   # all, not just the newest
        self.assertEqual([m['text'] for m in d['new_msgs']], ['x', 'y'])
        d2 = self.client.get(f"/api/pulse/?n={d['notif_max']}&m={d['msg_max']}").json()
        self.assertEqual(d2['new_notifs'], []); self.assertEqual(d2['new_msgs'], [])   # nothing twice

    def test_read_or_old_items_are_not_announced(self):
        from datetime import timedelta
        from django.utils import timezone
        old = self.N.objects.create(user=self.me, type='tag', text='old')
        self.N.objects.filter(pk=old.pk).update(timestamp=timezone.now() - timedelta(minutes=30))
        self.N.objects.create(user=self.me, type='tag', text='seen', read=True)
        self.N.objects.create(user=self.me, type='message', text='chat')
        fresh = self.N.objects.create(user=self.me, type='tag', text='fresh')
        d = self.client.get('/api/pulse/?n=0&m=0').json()
        self.assertEqual([n['text'] for n in d['new_notifs']], ['fresh'])

    def test_due_reminder_comes_through_as_one_notification(self):
        from datetime import timedelta
        from django.utils import timezone
        from projects.models import Reminder, Project
        p = Project.objects.create(customer='Reminder Co')
        base = self.client.get('/api/pulse/').json()
        Reminder.objects.create(project=p, notify_user=self.me, message='Call', remind_at=timezone.now() - timedelta(minutes=1))
        d = self.client.get(f"/api/pulse/?n={base['notif_max']}&m={base['msg_max']}").json()
        self.assertEqual(len(d['fired']), 1)
        self.assertEqual([n['text'] for n in d['new_notifs']], ['Call'])

    def test_apps_have_separate_identities(self):
        import json, os
        from django.conf import settings
        base = os.path.join(settings.BASE_DIR, 'static')
        m = {n: json.load(open(os.path.join(base, f'{n}-manifest.json'))) for n in ('app', 'chat', 'todo')}
        self.assertEqual(len({v['id'] for v in m.values()}), 3)
        self.assertEqual(m['chat']['scope'], '/chat-widget/'); self.assertEqual(m['todo']['scope'], '/todo-widget/')
        self.assertTrue(m['chat']['start_url'].startswith(m['chat']['scope']))
        self.assertTrue(m['todo']['start_url'].startswith(m['todo']['scope']))

    def test_service_worker_handles_notification_clicks(self):
        self.assertContains(self.client.get('/sw.js'), 'notificationclick')

    def test_pages_render_with_shared_helper(self):
        for url in ('/', '/chat-widget/', '/todo-widget/', '/chat/', '/messages/'):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, url)
        self.assertContains(self.client.get('/chat-widget/'), 'ezrAnnounce')
        self.assertContains(self.client.get('/'), 'ezrAnnounce')
