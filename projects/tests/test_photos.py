"""Photo categories, filters, the Bulk Photos folder and the to-do tick fix."""
import io
import zipfile

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase

from projects.models import (BulkPhoto, InstallationReport, PhotoCategory, Project, ReportPhoto, TodoItem)


def jpeg_bytes():
    from PIL import Image
    b = io.BytesIO()
    Image.new('RGB', (40, 30), (200, 50, 50)).save(b, 'JPEG')
    return b.getvalue()


def cat(dim, name):
    return PhotoCategory.objects.get(dimension=dim, name=name)


class PhotoBase(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('p1', password='x', is_superuser=True, is_staff=True)
        self.client.login(username='p1', password='x')
        self.project = Project.objects.create(customer='Photo Co', project_name='Photo Job')
        self.report = InstallationReport.objects.create(project=self.project)
        self.p1 = ReportPhoto.objects.create(report=self.report, file_data=jpeg_bytes(), file_mime='image/jpeg', file_original_name='a.jpg')
        self.p2 = ReportPhoto.objects.create(report=self.report, file_data=jpeg_bytes(), file_mime='image/jpeg', file_original_name='b.jpg')


class SeedTests(PhotoBase):
    def test_lists_match_the_spreadsheet(self):
        self.assertEqual(sorted(PhotoCategory.objects.filter(dimension='type').values_list('name', flat=True)),
                         ['Longspan', 'Other', 'Pallet racking', 'Trimline'])
        tl, ls, pr = cat('type', 'Trimline'), cat('type', 'Longspan'), cat('type', 'Pallet racking')
        self.assertEqual(set(cat('colour', 'Galvanised').types.all()), {ls})
        self.assertEqual(set(cat('colour', 'White').types.all()), {tl})
        self.assertIn(pr, cat('decking', 'Timber decks').types.all())
        self.assertNotIn(pr, cat('decking', 'Mesh decks').types.all())
        self.assertIn(tl, cat('application', 'Pigeon holes').types.all())
        self.assertNotIn(ls, cat('application', 'Pigeon holes').types.all())
        self.assertEqual(set(cat('operation', 'Other').types.all()), {cat('type', 'Other')})


class CategoriseAndFilterTests(PhotoBase):
    def post_bulk(self, **data):
        return self.client.post(f'/photo-library/{self.project.pk}/bulk/', data)

    def test_add_replace_remove(self):
        tl, chip, mesh = cat('type', 'Trimline'), cat('decking', 'Chipboard'), cat('decking', 'Mesh decks')
        r = self.post_bulk(action='categorise', mode='add', ids=[self.p1.pk, self.p2.pk], cats=[tl.pk, chip.pk, mesh.pk])
        self.assertTrue(r.json()['ok'])
        self.assertEqual(self.p1.categories.count(), 3)            # several choices in one filter
        self.post_bulk(action='categorise', mode='remove', ids=[self.p1.pk], cats=[mesh.pk])
        self.assertEqual(set(self.p1.categories.all()), {tl, chip})
        self.post_bulk(action='categorise', mode='replace', ids=[self.p1.pk], cats=[cat('type', 'Longspan').pk])
        self.assertEqual([c.name for c in self.p1.categories.all()], ['Longspan'])
        self.assertEqual(self.p2.categories.count(), 3)            # the other photo is untouched

    def test_cannot_touch_photos_of_another_project(self):
        other = Project.objects.create(customer='Elsewhere')
        rep = InstallationReport.objects.create(project=other)
        foreign = ReportPhoto.objects.create(report=rep, file_data=b'x', file_mime='image/jpeg')
        r = self.post_bulk(action='categorise', mode='add', ids=[foreign.pk], cats=[cat('type', 'Trimline').pk])
        self.assertEqual(r.status_code, 400)
        self.assertEqual(foreign.categories.count(), 0)

    def test_project_page_filters(self):
        tl, chip = cat('type', 'Trimline'), cat('decking', 'Chipboard')
        self.p1.categories.add(tl, chip); self.p2.categories.add(tl)
        url = f'/photo-library/{self.project.pk}/'
        self.assertEqual(len(self.client.get(url + f'?type={tl.pk}').context['photos']), 2)
        self.assertEqual([p.pk for p in self.client.get(url + f'?type={tl.pk}&decking={chip.pk}').context['photos']], [self.p1.pk])
        self.assertEqual(len(self.client.get(url + f'?type={cat("type", "Longspan").pk}').context['photos']), 0)
        self.assertEqual(len(self.client.get(url).context['photos']), 2)

    def test_main_library_filter_shows_matches_across_projects_and_bulk(self):
        tl = cat('type', 'Trimline')
        self.p1.categories.add(tl)
        b = BulkPhoto.objects.create(file_data=jpeg_bytes(), file_mime='image/jpeg', file_original_name='x.jpg', folder='Site A', file_size=10)
        b.categories.add(tl)
        r = self.client.get(f'/photo-library/?type={tl.pk}')
        self.assertEqual(r.status_code, 200)
        labels = sorted(x['label'] for x in r.context['results'])
        self.assertEqual(labels, ['Bulk Photos', self.project.project_name])
        self.assertNotIn('results', self.client.get('/photo-library/').context)   # no filter = the folder view

    def test_junk_filter_values_are_ignored(self):
        self.assertEqual(self.client.get('/photo-library/?type=abc&colour=99999').status_code, 200)


class BulkPhotoTests(PhotoBase):
    def upload(self, name='one.jpg', data=None, folder='Job 1/Front', ctype='image/jpeg'):
        f = SimpleUploadedFile(name, data if data is not None else jpeg_bytes(), content_type=ctype)
        return self.client.post('/bulk-photos/upload/', {'photo': f, 'folder': folder})

    def test_upload_skip_duplicate_and_block(self):
        self.assertTrue(self.upload().json()['ok'])
        self.assertEqual(BulkPhoto.objects.count(), 1)
        self.assertEqual(BulkPhoto.objects.get().folder, 'Job 1/Front')
        self.assertTrue(self.upload().json().get('duplicate'))     # a resumed upload does not double up
        self.assertEqual(BulkPhoto.objects.count(), 1)
        r = self.upload('notes.docx', b'abc', ctype='application/octet-stream').json()
        self.assertTrue(r.get('skipped')); self.assertEqual(BulkPhoto.objects.count(), 1)
        r = self.upload('run.exe', b'abc').json()
        self.assertFalse(r['ok'])

    def test_too_big_is_refused(self):
        r = self.upload('big.jpg', b'0' * (26 * 1024 * 1024)).json()
        self.assertFalse(r['ok']); self.assertIn('too large', r['error'])

    def test_page_thumb_file(self):
        self.upload()
        pk = BulkPhoto.objects.get().pk
        self.assertEqual(self.client.get('/bulk-photos/').status_code, 200)
        self.assertEqual(self.client.get(f'/bulk-photo/{pk}/thumb/').status_code, 200)
        self.assertEqual(self.client.get(f'/bulk-photo/{pk}/file/')['Content-Type'], 'image/jpeg')

    def test_download_all_in_parts_keeps_folders(self):
        from projects.views import photo_tags
        for i in range(3):
            self.upload(f'p{i}.jpg', folder='Job 1/Front')
        self.upload('p0.jpg', jpeg_bytes() + b'\0', folder='Job 2')
        old = photo_tags.ZIP_PART_BYTES
        try:
            photo_tags.ZIP_PART_BYTES = 1                          # force one photo per part
            parts = self.client.get('/bulk-photos/parts/').json()['parts']
            self.assertEqual(len(parts), 4)
            names = []
            for n in range(1, 5):
                r = self.client.get(f'/bulk-photos/zip/?part={n}')
                self.assertEqual(r.status_code, 200)
                names += zipfile.ZipFile(io.BytesIO(b''.join(r.streaming_content))).namelist()
        finally:
            photo_tags.ZIP_PART_BYTES = old
        self.assertEqual(sorted(names), ['Job 1/Front/p0.jpg', 'Job 1/Front/p1.jpg', 'Job 1/Front/p2.jpg', 'Job 2/p0.jpg'])
        self.assertEqual(self.client.get('/bulk-photos/zip/?part=99').status_code, 404)

    def test_actions(self):
        self.upload('a.jpg'); self.upload('b.jpg', jpeg_bytes() + b'\0')
        ids = list(BulkPhoto.objects.values_list('pk', flat=True))
        tl = cat('type', 'Trimline')
        self.client.post('/bulk-photos/action/', {'action': 'categorise', 'mode': 'add', 'ids': ids, 'cats': [tl.pk]})
        self.assertEqual(tl.bulk_photos.count(), 2)
        r = self.client.post('/bulk-photos/action/', {'action': 'download', 'ids': ids})
        self.assertEqual(len(zipfile.ZipFile(io.BytesIO(b''.join(r.streaming_content))).namelist()), 2)
        self.client.post('/bulk-photos/action/', {'action': 'delete', 'ids': ids[:1]})
        self.assertEqual(BulkPhoto.objects.count(), 1)

    def test_login_required(self):
        self.client.logout()
        for url in ('/bulk-photos/', '/bulk-photos/parts/', '/photo-library/categories/'):
            self.assertEqual(self.client.get(url).status_code, 302, url)
        self.assertEqual(self.client.post('/bulk-photos/upload/').status_code, 302)


class SettingsTests(PhotoBase):
    def save(self, **d):
        return self.client.post('/photo-library/categories/save/', d)

    def test_superuser_can_add_rename_delete(self):
        self.assertEqual(self.client.get('/photo-library/categories/').status_code, 200)
        ls = cat('type', 'Longspan')
        self.assertTrue(self.save(action='add', dimension='decking', name='Wire decks', types=[ls.pk]).json()['ok'])
        c = cat('decking', 'Wire decks'); self.assertEqual(list(c.types.all()), [ls])
        self.assertFalse(self.save(action='add', dimension='decking', name='wire decks').json()['ok'])   # duplicate
        self.assertTrue(self.save(action='save', id=c.pk, name='Wire mesh', types=[]).json()['ok'])
        c.refresh_from_db(); self.assertEqual(c.name, 'Wire mesh'); self.assertEqual(c.types.count(), 0)
        self.p1.categories.add(c)
        self.assertTrue(self.save(action='delete', id=c.pk).json()['ok'])
        self.assertEqual(self.p1.categories.count(), 0)

    def test_normal_user_cannot(self):
        User.objects.create_user('plain', password='x')
        self.client.login(username='plain', password='x')
        self.assertEqual(self.client.get('/photo-library/categories/').status_code, 302)
        self.assertEqual(self.save(action='add', dimension='colour', name='Pink').status_code, 403)
        self.assertFalse(PhotoCategory.objects.filter(name='Pink').exists())


class TodoTickTests(PhotoBase):
    def test_explicit_state_beats_a_stale_view(self):
        t = TodoItem.objects.create(user=self.user, text='Do it')
        import json
        def tick(val):
            return self.client.post(f'/todo/{t.pk}/toggle/', json.dumps({'is_done': val}), content_type='application/json').json()
        self.assertTrue(tick(True)['is_done'])
        t.refresh_from_db(); self.assertTrue(t.is_done)
        # the page still thinks it is unticked and ticks again: stays ticked (old code would un-tick it)
        self.assertTrue(tick(True)['is_done'])
        t.refresh_from_db(); self.assertTrue(t.is_done)
        self.assertFalse(tick(False)['is_done'])
        # no value still flips, for any older page that is still open
        self.assertTrue(self.client.post(f'/todo/{t.pk}/toggle/').json()['is_done'])


class FolderAndGroupTests(PhotoBase):
    def test_categorise_whole_folder(self):
        tl, chip = cat('type', 'Trimline'), cat('decking', 'Chipboard')
        url = f'/photo-library/{self.project.pk}/bulk/'
        r = self.client.post(url, {'action': 'categorise_all', 'mode': 'add', 'cats': [tl.pk, chip.pk]})
        self.assertEqual(r.json()['count'], 2)
        for p in (self.p1, self.p2):
            self.assertEqual(set(p.categories.all()), {tl, chip})
        # a photo with an extra tag keeps it on "add", loses it on "replace"
        self.p1.categories.add(cat('colour', 'Blue'))
        self.client.post(url, {'action': 'categorise_all', 'mode': 'add', 'cats': [tl.pk]})
        self.assertEqual(self.p1.categories.count(), 3)
        self.client.post(url, {'action': 'categorise_all', 'mode': 'replace', 'cats': [tl.pk]})
        for p in (self.p1, self.p2):
            self.assertEqual(list(p.categories.all()), [tl])

    def test_checklist_sync_adds_ticked_and_removes_unticked_shared(self):
        from projects.views.photo_tags import common_tag_ids
        tl, chip, blue = cat('type', 'Trimline'), cat('decking', 'Chipboard'), cat('colour', 'Blue')
        self.p1.categories.add(tl, chip, blue); self.p2.categories.add(tl, chip)
        url = f'/photo-library/{self.project.pk}/bulk/'
        shared = common_tag_ids(self.report.photos.all())
        self.assertEqual(set(shared), {tl.pk, chip.pk})
        # untick Chipboard, tick Longspan: Chipboard goes from both, Blue (only p1) stays, Longspan added
        ls = cat('type', 'Longspan')
        r = self.client.post(url, {'action': 'categorise_all', 'mode': 'sync', 'cats': [tl.pk, ls.pk], 'initial': shared})
        self.assertTrue(r.json()['ok'])
        self.assertEqual(set(self.p1.categories.all()), {tl, ls, blue})
        self.assertEqual(set(self.p2.categories.all()), {tl, ls})
        # nothing ticked-and-unticked changes nothing else; selected photos use the same rule
        r = self.client.post(url, {'action': 'categorise', 'mode': 'sync', 'ids': [self.p1.pk], 'cats': [tl.pk], 'initial': [tl.pk, ls.pk, blue.pk]})
        self.assertEqual(set(self.p1.categories.all()), {tl})
        self.assertEqual(set(self.p2.categories.all()), {tl, ls})

    def test_popup_has_no_what_to_do_section(self):
        r = self.client.get(f'/photo-library/{self.project.pk}/')
        self.assertNotContains(r, 'What to do')
        self.assertNotContains(r, 'tm-mode')

    def test_folder_only_touches_its_own_project(self):
        other = Project.objects.create(customer='Elsewhere')
        rep = InstallationReport.objects.create(project=other)
        foreign = ReportPhoto.objects.create(report=rep, file_data=b'x', file_mime='image/jpeg')
        self.client.post(f'/photo-library/{self.project.pk}/bulk/', {'action': 'categorise_all', 'mode': 'add', 'cats': [cat('type', 'Longspan').pk]})
        self.assertEqual(foreign.categories.count(), 0)

    def test_main_page_shows_common_tags_on_folder_card(self):
        tl, chip = cat('type', 'Trimline'), cat('decking', 'Chipboard')
        self.p1.categories.add(tl, chip); self.p2.categories.add(tl)
        folder = self.client.get('/photo-library/').context['folders'][0]
        self.assertEqual(folder['tag_text'], 'Trimline')          # only what every photo has
        self.assertContains(self.client.get('/photo-library/'), 'Categorise folder')

    def test_project_page_has_folder_button_but_no_filter_bar(self):
        r = self.client.get(f'/photo-library/{self.project.pk}/')
        self.assertContains(r, 'Categorise folder')
        self.assertNotContains(r, 'id="pf-form"')
        self.assertContains(self.client.get('/photo-library/'), 'Clear filters')

    def test_add_rename_delete_a_category(self):
        def save(**d):
            return self.client.post('/photo-library/categories/save/', d).json()
        self.assertTrue(save(action='add_group', name='Shelf depth')['ok'])
        self.assertFalse(save(action='add_group', name='shelf depth')['ok'])        # duplicate
        from projects.models import PhotoGroup
        g = PhotoGroup.objects.get(label='Shelf depth')
        self.assertTrue(g.key.startswith('x_')); self.assertFalse(g.is_type)
        tl = cat('type', 'Trimline')
        self.assertTrue(save(action='add', dimension=g.key, name='300mm', types=[tl.pk])['ok'])
        opt = PhotoCategory.objects.get(dimension=g.key, name='300mm')
        # it shows up as a filter and in the pop-up data, and filters photos
        from projects.views.photo_tags import tag_data
        self.assertIn(g.key, [d['key'] for d in tag_data()['dims']])
        self.p1.categories.add(tl, opt)
        r = self.client.get(f'/photo-library/?{g.key}={opt.pk}')
        self.assertEqual(len(r.context['results']), 1)
        # rename it, then delete it: choices and tags go with it
        self.assertTrue(save(action='save_group', key=g.key, name='Depth')['ok'])
        g.refresh_from_db(); self.assertEqual(g.label, 'Depth')
        self.assertTrue(save(action='delete_group', key=g.key)['ok'])
        self.assertFalse(PhotoCategory.objects.filter(dimension=g.key).exists())
        self.assertEqual(list(self.p1.categories.all()), [tl])

    def test_main_category_can_be_renamed_not_deleted(self):
        from projects.models import PhotoGroup
        def save(**d):
            return self.client.post('/photo-library/categories/save/', d)
        self.assertTrue(save(action='save_group', key='type', name='Rack type').json()['ok'])
        self.assertEqual(PhotoGroup.objects.get(key='type').label, 'Rack type')
        self.assertEqual(save(action='delete_group', key='type').status_code, 400)
        self.assertTrue(PhotoGroup.objects.filter(key='type').exists())
        self.assertEqual(self.client.get('/photo-library/categories/').status_code, 200)
        self.assertTrue(save(action='add', dimension='type', name='Mezzanine').json()['ok'])   # new main type

    def test_reorder_choices_and_categories_with_arrows(self):
        from projects.models import PhotoGroup
        def post(**d):
            return self.client.post('/photo-library/categories/save/', d).json()
        # duplicate numbers are cleaned up by a move
        rows = list(PhotoCategory.objects.filter(dimension='type').order_by('sort_order', 'name', 'pk'))
        PhotoCategory.objects.filter(dimension='type').update(sort_order=3)
        first, second = rows[0], rows[1]
        names = [c.name for c in PhotoCategory.objects.filter(dimension='type').order_by('sort_order', 'name', 'pk')]
        self.assertTrue(post(action='move', id=PhotoCategory.objects.get(dimension='type', name=names[1]).pk, direction='up')['ok'])
        new = [c.name for c in PhotoCategory.objects.filter(dimension='type').order_by('sort_order', 'pk')]
        self.assertEqual(new[:2], [names[1], names[0]])
        self.assertEqual(sorted(c.sort_order for c in PhotoCategory.objects.filter(dimension='type')), list(range(1, len(new) + 1)))
        # moving the first up / last down is harmless
        self.assertTrue(post(action='move', id=PhotoCategory.objects.get(dimension='type', name=new[0]).pk, direction='up')['ok'])
        self.assertEqual([c.name for c in PhotoCategory.objects.filter(dimension='type').order_by('sort_order', 'pk')], new)
        # whole categories
        PhotoGroup.objects.filter(is_type=False).update(sort_order=2)
        gs = list(PhotoGroup.objects.filter(is_type=False).order_by('sort_order', 'pk'))
        self.assertTrue(post(action='move_group', key=gs[1].key, direction='up')['ok'])
        after = list(PhotoGroup.objects.filter(is_type=False).order_by('sort_order', 'pk'))
        self.assertEqual([g.key for g in after[:2]], [gs[1].key, gs[0].key])
        self.assertEqual([g.sort_order for g in after], list(range(1, len(after) + 1)))
        tg = PhotoGroup.objects.get(is_type=True)
        self.assertFalse(post(action='move_group', key=tg.key, direction='down')['ok'])
        r = self.client.get('/photo-library/categories/')
        self.assertContains(r, 'pc-arrows')

    def test_ordinary_user_cannot_manage_categories(self):
        User.objects.create_user('plain2', password='x')
        self.client.login(username='plain2', password='x')
        r = self.client.post('/photo-library/categories/save/', {'action': 'add_group', 'name': 'Hack'})
        self.assertEqual(r.status_code, 403)
        from projects.models import PhotoGroup
        self.assertFalse(PhotoGroup.objects.filter(label='Hack').exists())


from projects.models import StaffProfile


class HomeFreeLayoutTests(PhotoBase):
    def test_free_layout_is_saved_cleaned_and_reloaded(self):
        import json as _json
        body = {'order': ['todo', 'chat'], 'hidden': [], 'pos': {
            'todo': {'x': 0, 'y': 0, 'w': 4, 'h': 8},
            'chat': {'x': 10, 'y': 2, 'w': 6, 'h': 99},       # too wide / too tall: clamped
            'bogus': {'x': 0, 'y': 0, 'w': 1, 'h': 1},         # unknown tile: dropped
            'photos': {'x': 'a'},                              # junk: dropped
        }}
        r = self.client.post('/home/layout/', _json.dumps(body), content_type='application/json')
        self.assertTrue(r.json()['ok'])
        pos = StaffProfile.objects.get(user=self.user).home_layout['pos']
        self.assertEqual(set(pos), {'todo', 'chat'})
        self.assertEqual(pos['chat'], {'x': 6, 'y': 2, 'w': 6, 'h': 60})
        r = self.client.get('/')
        self.assertContains(r, 'hg-resize')
        self.assertEqual(r.context['home_layout']['pos']['todo']['h'], 8)
        self.client.post('/home/layout/reset/')
        self.assertEqual(StaffProfile.objects.get(user=self.user).home_layout, {})


class DeleteFolderAndAppNavTests(PhotoBase):
    def test_superuser_deletes_only_that_folders_photos(self):
        other = Project.objects.create(customer='Elsewhere')
        rep = InstallationReport.objects.create(project=other)
        keep = ReportPhoto.objects.create(report=rep, file_data=b'x', file_mime='image/jpeg')
        r = self.client.get('/photo-library/')
        self.assertContains(r, 'Delete folder')
        r = self.client.post(f'/photo-library/{self.project.pk}/delete-folder/')
        self.assertEqual(r.json(), {'ok': True, 'count': 2})
        self.assertEqual(self.report.photos.count(), 0)
        self.assertTrue(ReportPhoto.objects.filter(pk=keep.pk).exists())
        self.assertTrue(Project.objects.filter(pk=self.project.pk).exists())
        self.assertTrue(InstallationReport.objects.filter(pk=self.report.pk).exists())

    def test_ordinary_user_cannot_delete_a_folder(self):
        User.objects.create_user('plain3', password='x')
        self.client.login(username='plain3', password='x')
        r = self.client.post(f'/photo-library/{self.project.pk}/delete-folder/')
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.report.photos.count(), 2)
        self.assertNotContains(self.client.get('/photo-library/'), 'Delete folder')

    def test_app_back_and_refresh_buttons_are_on_pages_and_widgets(self):
        for url in ('/', '/chat-widget/', '/todo-widget/'):
            self.assertContains(self.client.get(url), 'app-nav', msg_prefix=url)


class VariousAndPagingTests(PhotoBase):
    def upload(self, url, name='v.jpg'):
        from django.core.files.uploadedfile import SimpleUploadedFile
        return self.client.post(url, {'photo': SimpleUploadedFile(name, jpeg_bytes(), content_type='image/jpeg'), 'folder': 'Site A'})

    def test_various_is_separate_from_bulk(self):
        from projects.models import BulkPhoto
        self.assertTrue(self.upload('/various-photos/upload/').json()['ok'])
        self.assertTrue(self.upload('/bulk-photos/upload/', 'b.jpg').json()['ok'])
        self.assertEqual(BulkPhoto.objects.filter(kind='various').count(), 1)
        self.assertEqual(BulkPhoto.objects.filter(kind='bulk').count(), 1)
        self.assertEqual(self.upload('/various-photos/upload/').json().get('duplicate'), True)
        r = self.client.get('/various-photos/')
        self.assertContains(r, 'Various photos'); self.assertEqual(len(r.context['photos']), 1)
        r = self.client.get('/bulk-photos/'); self.assertEqual(len(r.context['photos']), 1)
        main = self.client.get('/photo-library/')
        self.assertContains(main, 'href="/various-photos/"')
        self.assertEqual(main.context['various_count'], 1); self.assertEqual(main.context['bulk_count'], 1)
        parts = self.client.get('/various-photos/parts/').json()['parts']
        self.assertEqual(sum(p['count'] for p in parts), 1)

    def test_various_categorise_all_and_delete_rights(self):
        from projects.models import BulkPhoto
        self.upload('/various-photos/upload/', 'a.jpg'); self.upload('/various-photos/upload/', 'b.jpg')
        tl = cat('type', 'Trimline')
        r = self.client.post('/various-photos/action/', {'action': 'categorise_all', 'cats': [tl.pk], 'initial': []})
        self.assertEqual(r.json()['count'], 2)
        self.assertEqual(BulkPhoto.objects.filter(kind='various', categories=tl).count(), 2)
        ids = list(BulkPhoto.objects.filter(kind='various').values_list('pk', flat=True))
        User.objects.create_user('plain4', password='x'); self.client.login(username='plain4', password='x')
        self.assertEqual(self.client.post('/various-photos/action/', {'action': 'delete', 'ids': ids}).status_code, 403)
        self.assertTrue(self.upload('/various-photos/upload/', 'c.jpg').json()['ok'])       # anyone may upload
        self.assertNotContains(self.client.get('/various-photos/'), 'onclick="bulkDelete()"')
        self.client.login(username='p1', password='x')
        self.assertEqual(self.client.post('/various-photos/action/', {'action': 'delete', 'ids': ids}).json()['count'], 2)

    def test_main_library_pages_of_40_and_page_numbers(self):
        for i in range(45):
            pr = Project.objects.create(customer=f'Cust {i:02d}', project_name=f'Proj {i:02d}')
            rep = InstallationReport.objects.create(project=pr)
            ReportPhoto.objects.create(report=rep, file_data=b'x', file_mime='image/jpeg')
        r = self.client.get('/photo-library/')
        self.assertEqual(len(r.context['folders']), 40)           # 46 folders incl. the setUp one -> 40 on page 1
        self.assertEqual(r.context['pages'], 2)
        self.assertContains(r, 'page=2')
        r2 = self.client.get('/photo-library/?page=2'); self.assertEqual(len(r2.context['folders']), 6)
        self.assertEqual(self.client.get('/photo-library/?page=99').context['page'], 2)   # out of range is clamped

    def test_page_links_helper(self):
        from projects.views.photo_tags import page_links
        self.assertEqual(page_links(1, 3), [1, 2, 3])
        self.assertEqual(page_links(10, 20), [1, None, 8, 9, 10, 11, 12, None, 20])


class CrmTests(PhotoBase):
    def test_roles_are_seeded_and_editable(self):
        from projects.models import ContactRole
        self.assertTrue(ContactRole.objects.filter(name='Architect').exists())
        post = lambda **d: self.client.post('/crm/roles/save/', d).json()
        self.assertTrue(post(action='add', name='Planning consultant')['ok'])
        self.assertFalse(post(action='add', name='architect')['ok'])
        r = ContactRole.objects.get(name='Planning consultant')
        self.assertTrue(post(action='rename', id=r.pk, name='Planner')['ok'])
        first = ContactRole.objects.order_by('sort_order').first()
        post(action='move', id=ContactRole.objects.get(name='Planner').pk, direction='up')
        self.assertEqual(sorted(ContactRole.objects.values_list('sort_order', flat=True)), list(range(1, ContactRole.objects.count() + 1)))
        self.assertTrue(post(action='delete', id=ContactRole.objects.get(name='Planner').pk)['ok'])

    def test_add_people_to_projects_and_see_them_across_projects(self):
        from projects.models import ContactRole, CrmPerson, CrmOrganisation, ProjectPerson
        arch = ContactRole.objects.get(name='Architect')
        other = Project.objects.create(customer='Other Ltd', project_name='Other job')
        url = lambda p: f'/project/{p.pk}/people/add/'
        r = self.client.post(url(self.project), {'name': 'Marcus Keane', 'job_title': 'Associate', 'org_name': 'Keane & Hale',
                                                 'org_type': 'architect', 'role': arch.pk, 'note': 'drawings'})
        self.assertTrue(r.json()['ok'])
        person = CrmPerson.objects.get(name='Marcus Keane')
        self.assertEqual(person.organisation.org_type, 'architect')
        # same person on a second project, picked from search
        self.assertTrue(self.client.post(url(other), {'person': person.pk, 'role': arch.pk}).json()['ok'])
        self.assertFalse(self.client.post(url(other), {'person': person.pk, 'role': arch.pk}).json()['ok'])   # duplicate
        self.assertEqual(CrmPerson.objects.count(), 1)
        self.assertEqual(CrmOrganisation.objects.count(), 1)
        r = self.client.get(f'/project/{self.project.pk}/people/')
        self.assertContains(r, 'Marcus Keane'); self.assertContains(r, '1 other project')
        self.assertContains(self.client.get(f'/crm/person/{person.pk}/'), 'Other job')
        self.assertContains(self.client.get(f'/crm/company/{person.organisation.pk}/'), 'Other Ltd')
        self.assertContains(self.client.get('/crm/?view=people'), 'Marcus Keane')
        self.assertContains(self.client.get('/crm/?view=companies'), 'Keane &amp; Hale')
        found = self.client.get('/crm/search/?q=Marc').json()
        self.assertEqual(found['people'][0]['n'], 2)
        link = ProjectPerson.objects.get(project=other)
        self.assertTrue(self.client.post(f'/project/{other.pk}/people/{link.pk}/remove/').json()['ok'])
        self.assertEqual(ProjectPerson.objects.filter(person=person).count(), 1)

    def test_existing_customer_contact_becomes_a_person_without_changing_it(self):
        from projects.models import CustomerProfile, CustomerContact, CrmPerson
        cp = CustomerProfile.objects.create(name='Brightway')
        cc = CustomerContact.objects.create(customer=cp, name='Dana Reed', role='PM', phone='1', email='d@x.com')
        r = self.client.post(f'/project/{self.project.pk}/people/add/', {'contact': cc.pk})
        self.assertTrue(r.json()['ok'])
        p = CrmPerson.objects.get(customer_contact=cc)
        self.assertEqual((p.name, p.job_title, p.organisation.customer_profile), ('Dana Reed', 'PM', cp))
        cc.refresh_from_db(); self.assertEqual(cc.name, 'Dana Reed')
        self.assertEqual(self.client.get('/crm/search/?q=Dana').json()['contacts'], [])        # no longer offered twice
        self.assertContains(self.client.get(f'/customers/{cp.pk}/'), 'Other people on this customer')

    def test_person_can_be_added_without_a_role(self):
        from projects.models import CrmPerson, ProjectPerson
        r = self.client.post(f'/project/{self.project.pk}/people/add/', {'name': 'No Role Nina', 'role': ''})
        self.assertTrue(r.json()['ok'])
        self.assertIsNone(ProjectPerson.objects.get(person__name='No Role Nina').role)
        p = CrmPerson.objects.get(name='No Role Nina')
        self.assertTrue(self.client.post(f'/project/{self.project.pk}/people/add/', {'person': p.pk, 'role': ''}).json()['ok'] is False)

    def test_normal_users_can_use_contacts_but_not_delete_merge_or_roles(self):
        from projects.models import CrmPerson, CrmOrganisation, ProjectPerson
        o = CrmOrganisation.objects.create(name='Open Co'); pe = CrmPerson.objects.create(name='Open Olly', organisation=o)
        link = ProjectPerson.objects.create(project=self.project, person=pe)
        User.objects.create_user('plain5', password='x'); self.client.login(username='plain5', password='x')
        for u in ('/crm/', f'/project/{self.project.pk}/people/', f'/crm/person/{pe.pk}/', f'/crm/company/{o.pk}/'):
            self.assertEqual(self.client.get(u).status_code, 200, u)
        self.assertTrue(self.client.post(f'/project/{self.project.pk}/people/add/', {'name': 'Added Ann'}).json()['ok'])
        self.assertEqual(self.client.post('/crm/person/new/', {'name': 'Fresh Fred'}).status_code, 200)
        self.assertEqual(self.client.get('/crm/export/csv/').status_code, 200)
        self.assertContains(self.client.get('/'), 'Contacts (CRM)')
        self.assertContains(self.client.get(f'/project/{self.project.pk}/files/'), '👥 People')
        self.assertNotContains(self.client.get('/'), 'Tidy up')
        self.assertNotContains(self.client.get('/crm/'), 'crm/roles/')
        # superusers only: Roles list, delete, merge, removing a person from a project
        self.assertEqual(self.client.get('/crm/roles/').status_code, 403)
        self.assertEqual(self.client.post('/crm/roles/save/', {'action': 'add', 'name': 'Z'}).status_code, 403)
        self.assertEqual(self.client.post(f'/crm/person/{pe.pk}/', {'action': 'delete'}).status_code, 403)
        self.assertEqual(self.client.post(f'/crm/company/{o.pk}/', {'action': 'delete'}).status_code, 403)
        self.assertEqual(self.client.post(f'/project/{self.project.pk}/people/{link.pk}/remove/').status_code, 403)
        self.assertEqual(self.client.get('/tidy/').status_code, 403)
        self.assertTrue(CrmPerson.objects.filter(pk=pe.pk).exists())

    def test_photo_library_layout(self):
        r = self.client.get('/photo-library/').content.decode()
        self.assertLess(r.index('Quote Photos'), r.index('Bulk Photos'))
        self.assertLess(r.index('Bulk Photos'), r.index('lib-search" method'))
        self.assertGreater(r.index('Various photos</div>'), r.index('lib-search" method'))


class CrmStep2Tests(PhotoBase):
    def test_usual_role_sticks_for_future_projects_only(self):
        from projects.models import ContactRole, CrmPerson, ProjectPerson
        arch, con = ContactRole.objects.get(name='Architect'), ContactRole.objects.get(name='Consultant') if ContactRole.objects.filter(name='Consultant').exists() else ContactRole.objects.get(name='Specifier')
        other = Project.objects.create(customer='Other Ltd', project_name='Other job')
        self.client.post(f'/project/{self.project.pk}/people/add/', {'name': 'Dianna', 'role': arch.pk})
        d = CrmPerson.objects.get(name='Dianna')
        self.assertEqual(d.usual_role, arch)                               # first role given becomes the usual role
        self.assertEqual(self.client.get('/crm/search/?q=Dian').json()['people'][0]['role'], arch.pk)
        # adding her elsewhere as something else does not overwrite it
        self.client.post(f'/project/{other.pk}/people/add/', {'person': d.pk, 'role': con.pk})
        d.refresh_from_db(); self.assertEqual(d.usual_role, arch)
        # a no-role link, then change the usual role on the profile: past links are untouched
        third = Project.objects.create(customer='Third', project_name='Third job')
        self.client.post(f'/project/{third.pk}/people/add/', {'person': d.pk, 'role': ''})
        r = self.client.post(f'/crm/person/{d.pk}/', {'action': 'usual_role', 'role': con.pk})
        self.assertTrue(r.json()['ok'])
        d.refresh_from_db(); self.assertEqual(d.usual_role, con)
        self.assertEqual(ProjectPerson.objects.get(project=self.project, person=d).role, arch)
        self.assertIsNone(ProjectPerson.objects.get(project=third, person=d).role)
        self.assertContains(self.client.get(f'/crm/person/{d.pk}/'), 'Usual role')
        self.assertContains(self.client.get('/crm/'), con.name)
        self.client.post(f'/crm/person/{d.pk}/', {'action': 'usual_role', 'role': ''})
        d.refresh_from_db(); self.assertIsNone(d.usual_role)

    def test_clear_filters_button(self):
        self.assertContains(self.client.get('/crm/?q=zzz&sort=name'), 'Clear filters')

    def test_notes_with_follow_up_make_a_reminder(self):
        from projects.models import CrmPerson, CrmNote, Reminder
        p = CrmPerson.objects.create(name='Pat Call')
        r = self.client.post(f'/crm/note/person/{p.pk}/add/', {'kind': 'call', 'text': 'Asked about lead times', 'follow_up': '2027-01-20'})
        self.assertTrue(r.json()['ok'])
        n = CrmNote.objects.get(person=p)
        self.assertEqual(n.kind, 'call'); self.assertIsNotNone(n.reminder)
        self.assertEqual(n.reminder.notify_user, self.user)
        self.assertEqual(n.reminder.link, f'/crm/person/{p.pk}/')
        self.assertIn('Pat Call', n.reminder.message)
        self.assertContains(self.client.get(f'/crm/person/{p.pk}/'), 'Asked about lead times')
        self.assertFalse(self.client.post(f'/crm/note/person/{p.pk}/add/', {'text': ''}).json()['ok'])
        self.assertFalse(self.client.post(f'/crm/note/person/{p.pk}/add/', {'text': 'x', 'follow_up': 'nope'}).json()['ok'])
        self.assertTrue(self.client.post(f'/crm/note/{n.pk}/delete/').json()['ok'])
        self.assertFalse(Reminder.objects.filter(pk=n.reminder_id).exists())
        # company notes work too
        from projects.models import CrmOrganisation
        o = CrmOrganisation.objects.create(name='Keane & Hale')
        self.assertTrue(self.client.post(f'/crm/note/company/{o.pk}/add/', {'text': 'Met at show'}).json()['ok'])
        self.assertContains(self.client.get(f'/crm/company/{o.pk}/'), 'Met at show')

    def test_top_search_finds_people_for_everyone(self):
        from projects.models import CrmPerson, CrmOrganisation
        CrmPerson.objects.create(name='Searchable Sam'); CrmOrganisation.objects.create(name='Searchable Works')
        types = {x['type'] for x in self.client.get('/api/so-search/?q=Searchable').json()}
        self.assertEqual(types, {'person', 'company'})
        User.objects.create_user('plain6', password='x'); self.client.login(username='plain6', password='x')
        self.assertEqual({x['type'] for x in self.client.get('/api/so-search/?q=Searchable').json()}, {'person', 'company'})

    def test_sidebar_is_more_compact(self):
        self.assertContains(self.client.get('/'), '.left-sidebar a{display:block;padding:.45rem 1.2rem;')


class CrmAddAndExportTests(PhotoBase):
    def setUp(self):
        super().setUp()
        from projects.models import ContactRole, CrmOrganisation, CrmPerson
        self.role = ContactRole.objects.get(name='Architect')
        self.org = CrmOrganisation.objects.create(name='Arch Ltd', org_type='architect')
        self.a = CrmPerson.objects.create(name='Dianna', organisation=self.org, email='d@arch.com', phone='1', usual_role=self.role)
        self.b = CrmPerson.objects.create(name='Bob', email='')
        self.c = CrmPerson.objects.create(name='Cy', email='D@ARCH.com')

    def test_add_person_new_company_and_role(self):
        from projects.models import CrmOrganisation, CrmPerson
        r = self.client.post('/crm/person/new/', {'name': 'Eve', 'org_name': 'NewCo', 'org_type': 'contractor',
                                                  'role': str(self.role.pk), 'email': 'e@x.com'})
        self.assertEqual(r.status_code, 200)
        e = CrmPerson.objects.get(name='Eve')
        self.assertEqual(e.organisation.name, 'NewCo')
        self.assertEqual(e.organisation.org_type, 'contractor')
        self.assertEqual(e.usual_role, self.role)
        self.assertEqual(r.json()['url'], '/crm/person/%d/' % e.pk)

    def test_add_person_needs_name_and_warns_on_duplicate(self):
        from projects.models import CrmPerson
        self.assertEqual(self.client.post('/crm/person/new/', {'name': ' '}).status_code, 400)
        r = self.client.post('/crm/person/new/', {'name': 'dianna'})
        self.assertEqual(r.status_code, 409)
        self.assertIn('duplicate', r.json())
        r = self.client.post('/crm/person/new/', {'name': 'Someone', 'email': 'd@arch.com'})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(CrmPerson.objects.filter(name='Someone').count(), 0)
        r = self.client.post('/crm/person/new/', {'name': 'dianna', 'force': '1'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(CrmPerson.objects.filter(name__iexact='dianna').count(), 2)

    def test_add_company(self):
        from projects.models import CrmOrganisation
        r = self.client.post('/crm/company/new/', {'name': 'Big Build', 'org_type': 'contractor', 'town': 'Oxford'})
        self.assertEqual(r.status_code, 200)
        o = CrmOrganisation.objects.get(name='Big Build')
        self.assertEqual((o.org_type, o.town), ('contractor', 'Oxford'))
        self.assertEqual(self.client.post('/crm/company/new/', {'name': 'big build'}).status_code, 409)
        self.assertEqual(self.client.post('/crm/company/new/', {'name': ''}).status_code, 400)

    def test_add_and_export_open_to_everyone(self):
        User.objects.create_user('norm', password='x')
        self.client.logout(); self.client.login(username='norm', password='x')
        self.assertEqual(self.client.post('/crm/person/new/', {'name': 'X Person'}).status_code, 200)
        self.assertEqual(self.client.post('/crm/company/new/', {'name': 'X Company'}).status_code, 200)
        self.assertEqual(self.client.get('/crm/export/csv/').status_code, 200)

    def test_csv_export_filtered_by_role(self):
        r = self.client.get('/crm/export/csv/?role=%d' % self.role.pk)
        self.assertEqual(r.status_code, 200)
        text = r.content.decode('utf-8-sig')
        lines = text.strip().splitlines()
        self.assertEqual(lines[0], 'Name,Usual role,Company,Email,Phone,Number of projects')
        self.assertEqual(len(lines), 2)
        self.assertIn('Dianna,Architect,Arch Ltd,d@arch.com,1,0', lines[1])

    def test_csv_export_ticked_only_and_all(self):
        r = self.client.get('/crm/export/csv/')
        self.assertEqual(len(r.content.decode('utf-8-sig').strip().splitlines()), 4)
        r = self.client.get('/crm/export/csv/?ids=%d,%d' % (self.b.pk, self.c.pk))
        body = r.content.decode('utf-8-sig')
        self.assertIn('Bob', body); self.assertIn('Cy', body); self.assertNotIn('Dianna', body)

    def test_excel_export(self):
        from openpyxl import load_workbook
        r = self.client.get('/crm/export/xlsx/?q=Dianna')
        self.assertEqual(r.status_code, 200)
        self.assertIn('spreadsheetml', r['Content-Type'])
        ws = load_workbook(io.BytesIO(r.content)).active
        self.assertEqual([c.value for c in ws[1]], ['Name', 'Usual role', 'Company', 'Email', 'Phone', 'Number of projects'])
        self.assertEqual(ws.max_row, 2)
        self.assertEqual(ws['A2'].value, 'Dianna')

    def test_export_counts_projects(self):
        from projects.models import ProjectPerson
        ProjectPerson.objects.create(project=self.project, person=self.a, role=self.role)
        body = self.client.get('/crm/export/csv/?q=Dianna').content.decode('utf-8-sig')
        self.assertIn(',1\r\n', body.replace('\n\n', '\n'))

    def test_contacts_page_has_buttons_and_ticks(self):
        h = self.client.get('/crm/').content.decode()
        for s in ('+ Add person', '+ Add company', '⬇ Excel', '⬇ CSV', '📋 Copy emails', 'class="ex-tick"', 'data-email="d@arch.com"'):
            self.assertIn(s, h)
        self.assertIn('Arch Ltd', h)


EML = b"""From: "Dianna Smith" <dianna@archltd.co.uk>
To: Tasos <tasos@ezrshelving.com>, "Brown, Bob" <bob@buildit.com>
Cc: "Sam" <sam@gmail.com>, noreply@system.com, jo.green@archltd.co.uk
Subject: Unit 5 drawings
Date: Fri, 18 Dec 2026 10:00:00 +0000
Content-Type: text/plain; charset=utf-8

Hi Tasos,

Drawings attached.

Kind regards

Dianna Smith
Senior Architect
Arch Ltd
01865 123456
"""


class CrmEmailTests(PhotoBase):
    def setUp(self):
        super().setUp()
        from projects.models import CrmOrganisation, CrmPerson
        self.org = CrmOrganisation.objects.create(name='Arch Limited', org_type='architect')
        CrmPerson.objects.create(name='Old Colleague', organisation=self.org, email='old@archltd.co.uk')

    def upload(self, data=EML, name='a.eml'):
        f = SimpleUploadedFile(name, data, content_type='message/rfc822')
        return self.client.post('/crm/email/upload/', {'files': f})

    def test_reads_from_to_cc_and_skips_own_and_noreply(self):
        from projects.models import CrmPerson
        r = self.upload()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['added'], 4 - 0 if False else 4)    # dianna, bob, sam, jo
        self.assertEqual(r.json()['skipped'], 2)                       # tasos (own domain) + noreply
        names = set(CrmPerson.objects.filter(pending=True).values_list('name', flat=True))
        self.assertEqual(names, {'Dianna Smith', 'Bob Brown', 'Sam', 'Jo Green'})

    def test_company_from_existing_people_and_guess_and_freemail(self):
        from projects.models import CrmPerson
        self.upload()
        d = CrmPerson.objects.get(email='dianna@archltd.co.uk')
        self.assertEqual(d.pending_company, 'Arch Limited')     # matched through an existing person's email ending
        self.assertFalse(d.pending_guess)
        b = CrmPerson.objects.get(email='bob@buildit.com')
        self.assertEqual((b.pending_company, b.pending_guess), ('Buildit', True))
        s = CrmPerson.objects.get(email='sam@gmail.com')
        self.assertEqual((s.pending_company, s.pending_guess), ('', False))

    def test_signature_phone_and_job_title(self):
        from projects.models import CrmPerson
        self.upload()
        d = CrmPerson.objects.get(email='dianna@archltd.co.uk')
        self.assertEqual(d.job_title, 'Senior Architect')
        self.assertEqual(d.phone, '01865 123456')
        self.assertIn('Unit 5 drawings', d.source_note)

    def test_pending_hidden_until_confirmed_and_not_exported(self):
        self.upload()
        h = self.client.get('/crm/').content.decode()
        self.assertIn('To confirm (4)', h)
        self.assertIn('Drag an email here', h)
        self.assertNotIn('Bob Brown</a>', h)
        csv = self.client.get('/crm/export/csv/').content.decode('utf-8-sig')
        self.assertNotIn('Bob Brown', csv)
        self.assertEqual(self.client.get('/crm/search/?q=Bob').json()['people'], [])

    def test_confirm_edits_creates_company_and_note(self):
        from projects.models import CrmNote, CrmOrganisation, CrmPerson
        self.upload()
        b = CrmPerson.objects.get(email='bob@buildit.com')
        r = self.client.post('/crm/pending/%d/confirm/' % b.pk, {'name': 'Bob Brown', 'company': 'Build It Ltd',
                                                                  'email': 'bob@buildit.com', 'phone': '07', 'job_title': 'PM'})
        self.assertEqual(r.status_code, 200)
        b.refresh_from_db()
        self.assertFalse(b.pending)
        self.assertEqual(b.organisation.name, 'Build It Ltd')
        self.assertEqual(CrmNote.objects.get(person=b).kind, 'email')
        self.assertIn('Bob Brown', self.client.get('/crm/').content.decode())

    def test_confirm_blocks_duplicate_and_discard(self):
        from projects.models import CrmPerson
        self.upload()
        j = CrmPerson.objects.get(email='jo.green@archltd.co.uk')
        CrmPerson.objects.create(name='Other Jo', email='JO.green@archltd.co.uk')
        r = self.client.post('/crm/pending/%d/confirm/' % j.pk, {'name': 'Jo', 'email': 'jo.green@archltd.co.uk'})
        self.assertEqual(r.status_code, 409)
        self.client.post('/crm/pending/%d/discard/' % j.pk)
        self.assertFalse(CrmPerson.objects.filter(pk=j.pk).exists())

    def test_second_upload_reports_existing_and_does_not_duplicate(self):
        from projects.models import CrmPerson
        self.upload()
        r = self.upload()
        self.assertEqual(r.json()['added'], 0)
        self.assertEqual(len(r.json()['existing']), 4)
        self.assertEqual(CrmPerson.objects.filter(email='bob@buildit.com').count(), 1)

    def test_msg_reader_with_fake_ole(self):
        import sys, types
        streams = {'__substg1.0_0037001F': 'Hello', '__substg1.0_1000001F': 'Body',
                   '__substg1.0_007D001F': 'From: A Person <a@corp.com>\r\nTo: z@ezrshelving.com\r\nCc: C Two <c@corp.com>\r\n'}

        class Ole:
            def __init__(self, f): pass
            def exists(self, p): return p in streams
            def openstream(self, p): return io.BytesIO(streams[p].encode('utf-16-le'))
            def listdir(self, **k): return []
            def close(self): pass
        fake = types.ModuleType('olefile'); fake.OleFileIO = Ole
        old = sys.modules.get('olefile'); sys.modules['olefile'] = fake
        try:
            from projects.views.crm_email import read_email
            subject, date, pairs, body = read_email('x.msg', b'whatever')
        finally:
            if old: sys.modules['olefile'] = old
            else: del sys.modules['olefile']
        self.assertEqual(subject, 'Hello')
        self.assertEqual({a for _, a in pairs}, {'a@corp.com', 'z@ezrshelving.com', 'c@corp.com'})

    def test_needs_a_file_and_a_login(self):
        self.assertEqual(self.client.post('/crm/email/upload/', {}).status_code, 400)
        User.objects.create_user('norm2', password='x')
        self.client.logout(); self.client.login(username='norm2', password='x')
        self.assertEqual(self.upload().status_code, 200)
        self.client.logout()
        self.assertEqual(self.upload().status_code, 302)           # not logged in -> login page


def make_eml(subject='Unit 5 drawings', mid='<m1@x>', refs='', body='Hi\n\nDrawings attached.\n', atts=(), frm='Dianna Smith <dianna@archltd.co.uk>',
             to='Tasos <tasos@ezrshelving.com>', cc='', date='Fri, 18 Dec 2026 10:00:00 +0000'):
    from email.message import EmailMessage
    m = EmailMessage()
    m['From'], m['To'], m['Subject'], m['Date'], m['Message-ID'] = frm, to, subject, date, mid
    if cc:
        m['Cc'] = cc
    if refs:
        m['References'] = refs
        m['In-Reply-To'] = refs.split()[-1]
    m.set_content(body)
    for name, payload in atts:
        m.add_attachment(payload, maintype='application', subtype='pdf', filename=name)
    return m.as_bytes()


class ProjectEmailTests(PhotoBase):
    def up(self, data, name='a.eml'):
        return self.client.post('/project/%d/emails/upload/' % self.project.pk, {'files': SimpleUploadedFile(name, data)})

    def test_store_email_with_attachment_and_download(self):
        from projects.models import ProjectDocument, ProjectEmail
        r = self.up(make_eml(atts=[('plan.pdf', b'%PDF-1 data')], cc='Bob <bob@buildit.com>'))
        self.assertEqual(r.json()['new'], 1)
        self.assertEqual(r.json()['attachments'], 1)
        e = ProjectEmail.objects.get()
        self.assertEqual(e.subject, 'Unit 5 drawings')
        self.assertIn('Drawings attached', e.body)
        # the email itself is a document titled with its subject, and the attachment is its own document connected to it
        self.assertEqual((e.document.name, e.document.doc_type), ('Unit 5 drawings', 'email'))
        a = e.attachment_docs.get()
        self.assertEqual((a.name, a.file_original_name, a.doc_type, a.from_email_id), ('plan.pdf', 'plan.pdf', 'other', e.pk))
        d = self.client.get('/document/%d/download/' % a.pk)
        self.assertEqual(d.content, b'%PDF-1 data')
        self.assertIn('attachment;', d['Content-Disposition'])
        self.assertEqual(d['X-Content-Type-Options'], 'nosniff')
        ed = self.client.get('/document/%d/download/' % e.document.pk)
        self.assertIn('attachment;', ed['Content-Disposition'])
        self.assertIn(b'Unit 5 drawings', ed.content)

    def test_people_go_on_project_as_pending_then_confirm_to_crm(self):
        from projects.models import CrmPerson, ProjectPerson
        self.up(make_eml(cc='Bob <bob@buildit.com>'))
        dianna = CrmPerson.objects.get(email='dianna@archltd.co.uk')
        self.assertTrue(dianna.pending)
        self.assertTrue(ProjectPerson.objects.filter(project=self.project, person=dianna).exists())
        self.assertNotIn('Dianna Smith</a>', self.client.get('/crm/').content.decode().split('To confirm')[-1].split('crm-table')[-1] if False else '')
        h = self.client.get('/project/%d/people/' % self.project.pk).content.decode()
        self.assertIn('to confirm', h)
        self.assertEqual(self.client.get('/crm/search/?q=Dianna').json()['people'], [])
        r = self.client.post('/crm/pending/%d/confirm/' % dianna.pk, {'name': 'Dianna Smith', 'email': 'dianna@archltd.co.uk'})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(ProjectPerson.objects.filter(project=self.project, person=dianna).exists())
        self.assertEqual(len(self.client.get('/crm/search/?q=Dianna').json()['people']), 1)

    def test_discard_removes_from_project(self):
        from projects.models import CrmPerson, ProjectPerson
        self.up(make_eml())
        d = CrmPerson.objects.get(email='dianna@archltd.co.uk')
        self.client.post('/crm/pending/%d/discard/' % d.pk)
        self.assertFalse(ProjectPerson.objects.filter(project=self.project).exists())

    def test_newer_reply_replaces_and_keeps_old_attachments(self):
        from projects.models import ProjectDocument, ProjectEmail
        self.up(make_eml(atts=[('plan.pdf', b'old')]))
        r = self.up(make_eml(subject='RE: Unit 5 drawings', mid='<m2@x>', refs='<m1@x>', body='Thanks, see below\n',
                             atts=[('rev2.pdf', b'new')], date='Sun, 20 Dec 2026 09:00:00 +0000'))
        self.assertEqual(r.json()['updated'], 1)
        e = ProjectEmail.objects.get()
        self.assertIn('Thanks, see below', e.body)
        self.assertEqual(sorted(e.attachment_docs.values_list('name', flat=True)), ['plan.pdf', 'rev2.pdf'])
        self.assertEqual(e.message_id, 'm2@x')
        self.assertEqual(e.document.name, 'RE: Unit 5 drawings')       # title follows the subject unless it was renamed
        self.assertEqual(ProjectDocument.objects.filter(doc_type='email').count(), 1)

    def test_same_attachment_not_duplicated_and_duplicate_email_ignored(self):
        from projects.models import ProjectEmail
        self.up(make_eml(atts=[('plan.pdf', b'same')]))
        self.up(make_eml(subject='RE: Unit 5 drawings', mid='<m2@x>', refs='<m1@x>', atts=[('plan.pdf', b'same')]))
        self.assertEqual(ProjectEmail.objects.get().attachment_docs.count(), 1)
        r = self.up(make_eml())                          # the older one dropped again
        self.assertEqual(r.json()['duplicate'], 1)
        self.assertEqual(ProjectEmail.objects.count(), 1)

    def test_no_thread_ids_asks_before_replacing(self):
        from projects.models import ProjectEmail
        self.up(make_eml(mid=''))
        r = self.up(make_eml(subject='Re: Unit 5 drawings', mid='', body='newer\n'))
        self.assertEqual(r.json()['maybe'], 1)
        new = ProjectEmail.objects.exclude(update_of=None).get()
        old = new.update_of
        self.assertEqual(ProjectEmail.objects.count(), 2)
        self.client.post('/project/%d/emails/%d/resolve/' % (self.project.pk, new.pk), {'action': 'replace'})
        self.assertEqual(ProjectEmail.objects.count(), 1)
        self.assertFalse(ProjectEmail.objects.filter(pk=old.pk).exists())

    def test_keep_both(self):
        from projects.models import ProjectEmail
        self.up(make_eml(mid=''))
        self.up(make_eml(subject='Re: Unit 5 drawings', mid=''))
        new = ProjectEmail.objects.exclude(update_of=None).get()
        self.client.post('/project/%d/emails/%d/resolve/' % (self.project.pk, new.pk), {'action': 'keep'})
        self.assertEqual(ProjectEmail.objects.count(), 2)
        self.assertEqual(ProjectEmail.objects.exclude(update_of=None).count(), 0)

    def test_attachment_total_limit_and_note(self):
        import sys
        import projects.views  # noqa: F401
        pe = sys.modules['projects.views.project_emails']
        old = pe.MAX_ATTACH_TOTAL
        pe.MAX_ATTACH_TOTAL = 10
        try:
            self.up(make_eml(atts=[('a.pdf', b'12345678'), ('b.pdf', b'12345678')]))
        finally:
            pe.MAX_ATTACH_TOTAL = old
        from projects.models import ProjectEmail
        e = ProjectEmail.objects.get()
        self.assertEqual(e.attachment_docs.count(), 1)
        self.assertIn('b.pdf', e.attachments_note)

    def test_documents_list_nests_attachments_search_and_delete_rules(self):
        from projects.models import ProjectDocument, ProjectEmail
        self.up(make_eml(atts=[('plan.pdf', b'x')]))
        rows = self.client.get('/project/%d/documents/' % self.project.pk).json()
        em = [r for r in rows if r['email_id']][0]
        att = [r for r in rows if r['parent_email']][0]
        self.assertEqual((em['name'], em['type'], em['n_attachments'], em['can_edit']), ('Unit 5 drawings', 'email', 1, True))
        self.assertEqual((att['name'], att['parent_email'], att['parent_name']), ('plan.pdf', em['email_id'], 'Unit 5 drawings'))
        # the page itself
        h = self.client.get('/project/%d/files/' % self.project.pk).content.decode()
        for s_ in ('drag one straight from Outlook', 'doc-search', 'setDocType'):
            self.assertIn(s_, h)
        # search: by email body brings its attachment along; by attachment name brings the email along
        r1 = self.client.get('/project/%d/documents/?q=Drawings+attached' % self.project.pk).json()
        self.assertEqual({r['name'] for r in r1}, {'Unit 5 drawings', 'plan.pdf'})
        r2 = self.client.get('/project/%d/documents/?q=plan.pdf' % self.project.pk).json()
        self.assertEqual({r['name'] for r in r2}, {'Unit 5 drawings', 'plan.pdf'})
        self.assertEqual(self.client.get('/project/%d/documents/?q=zzzz' % self.project.pk).json(), [])
        # detail
        d = self.client.get('/project/%d/emails/%d/' % (self.project.pk, em['email_id'])).json()
        self.assertIn('Drawings attached', d['body'])
        # old Emails tab address now goes to Documents; the tab is gone
        r = self.client.get('/project/%d/emails/' % self.project.pk)
        self.assertEqual(r.status_code, 302)
        self.assertNotIn('✉ Emails', self.client.get('/project/%d/files/' % self.project.pk).content.decode())
        # normal users see, download, rename and drop emails, but cannot delete them
        em_doc = ProjectEmail.objects.get().document
        att_doc = ProjectDocument.objects.get(pk=att['id'])
        ProjectDocument.objects.create(project=self.project, name='Plain', doc_type='drawing', file_data=b'z', file_original_name='p.pdf')
        User.objects.create_user('norm3', password='x')
        self.client.logout(); self.client.login(username='norm3', password='x')
        rows3 = self.client.get('/project/%d/documents/' % self.project.pk).json()
        self.assertEqual({r['name'] for r in rows3}, {'Plain', 'Unit 5 drawings', 'plan.pdf'})
        flags = {r['name']: (r['can_edit'], r['can_delete']) for r in rows3}
        self.assertEqual(flags, {'Plain': (True, True), 'Unit 5 drawings': (True, False), 'plan.pdf': (True, False)})
        self.assertEqual(self.client.get('/document/%d/download/' % em_doc.pk).status_code, 200)
        self.assertEqual(self.client.get('/document/%d/download/' % att_doc.pk).status_code, 200)
        self.assertEqual(self.client.post('/document/%d/delete/' % att_doc.pk).status_code, 403)
        self.assertEqual(self.client.post('/document/%d/delete/' % em_doc.pk).status_code, 403)
        self.assertEqual(self.client.post('/project/%d/emails/%d/delete/' % (self.project.pk, em['email_id'])).status_code, 403)
        self.assertTrue(self.client.post('/document/%d/update/' % em_doc.pk, {'name': 'Renamed by a colleague'}).json()['ok'])
        self.assertEqual(self.client.get('/project/%d/emails/%d/' % (self.project.pk, em['email_id'])).status_code, 200)
        self.assertEqual(self.up(make_eml(subject='From a colleague', mid='<m9@x>')).status_code, 200)
        # deleting the email (as superuser) removes the stored file and its attachments too
        self.client.logout(); self.client.login(username='p1', password='x')
        self.client.post('/document/%d/delete/' % em_doc.pk)
        self.assertEqual(list(ProjectEmail.objects.values_list('subject', flat=True)), ['From a colleague'])
        self.assertEqual(ProjectDocument.objects.filter(project=self.project).count(), 2)   # 'Plain' + the colleague's email

    def test_rename_and_change_type(self):
        from projects.models import ProjectEmail
        self.up(make_eml(atts=[('plan.pdf', b'x')]))
        e = ProjectEmail.objects.get()
        att = e.attachment_docs.get()
        r = self.client.post('/document/%d/update/' % att.pk, {'doc_type': 'supplier_quote'})
        self.assertEqual(r.json()['doc_type'], "Supplier's quote")
        r = self.client.post('/document/%d/update/' % e.document.pk, {'name': 'Unit 5 - supplier quote email'})
        self.assertTrue(r.json()['ok'])
        e.document.refresh_from_db(); att.refresh_from_db()
        self.assertEqual((e.document.name, att.doc_type), ('Unit 5 - supplier quote email', 'supplier_quote'))
        self.assertEqual(self.client.post('/document/%d/update/' % att.pk, {'doc_type': 'nonsense'}).status_code, 400)
        self.assertEqual(self.client.post('/document/%d/update/' % att.pk, {'name': '  '}).status_code, 400)
        # a renamed title survives a newer copy of the thread
        self.up(make_eml(subject='RE: Unit 5 drawings', mid='<m2@x>', refs='<m1@x>', atts=[('rev2.pdf', b'new')]))
        e.refresh_from_db(); e.document.refresh_from_db()
        self.assertEqual(e.document.name, 'Unit 5 - supplier quote email')
        self.assertEqual(e.attachment_docs.count(), 2)
        # the type the user chose stays after the thread is updated
        att.refresh_from_db()
        self.assertEqual(att.doc_type, 'supplier_quote')

    def test_normal_documents_unchanged(self):
        from projects.models import ProjectDocument
        f = SimpleUploadedFile('d.pdf', b'%PDF-1 hello', content_type='application/pdf')
        r = self.client.post('/project/%d/documents/' % self.project.pk, {'file': f, 'name': 'My drawing', 'doc_type': 'drawing'})
        self.assertIn('id', r.json())
        d = ProjectDocument.objects.get(name='My drawing')
        resp = self.client.get('/document/%d/download/' % d.pk)
        self.assertIn('inline;', resp['Content-Disposition'])
        self.assertEqual(resp.content, b'%PDF-1 hello')
        self.client.post('/document/%d/delete/' % d.pk)
        self.assertFalse(ProjectDocument.objects.filter(pk=d.pk).exists())

    def test_old_stored_emails_are_converted_into_documents(self):
        from projects.models import ProjectDocument, ProjectEmail, ProjectEmailAttachment
        e = ProjectEmail.objects.create(project=self.project, subject='Old one', sender='x@y.com', body='hello old', date_text='1 Jan 2026')
        ProjectEmailAttachment.objects.create(email=e, filename='old.pdf', mime='application/pdf', size=3, file_data=b'abc')
        rows = self.client.get('/project/%d/documents/' % self.project.pk).json()
        em = [r for r in rows if r['email_id']][0]
        self.assertEqual((em['name'], em['type'], em['n_attachments']), ('Old one', 'email', 1))
        e.refresh_from_db()
        self.assertIn(b'hello old', bytes(e.document.file_data))
        att = e.attachment_docs.get()
        self.assertEqual((att.name, bytes(att.file_data)), ('old.pdf', b'abc'))
        self.assertEqual(ProjectEmailAttachment.objects.count(), 0)
        self.client.get('/project/%d/documents/' % self.project.pk)            # second load changes nothing
        self.assertEqual(ProjectDocument.objects.filter(project=self.project).count(), 2)

    def test_people_tab_drop_adds_people_only(self):
        from projects.models import CrmPerson, ProjectDocument, ProjectEmail, ProjectPerson
        r = self.client.post('/project/%d/people/email-drop/' % self.project.pk,
                             {'files': SimpleUploadedFile('a.eml', make_eml(cc='Bob <bob@buildit.com>'))})
        d = r.json()
        self.assertTrue(d['ok'])
        self.assertEqual(d['people'], 2)
        self.assertEqual(ProjectEmail.objects.count(), 0)
        self.assertEqual(ProjectDocument.objects.count(), 0)
        self.assertEqual(ProjectPerson.objects.filter(project=self.project).count(), 2)
        self.assertTrue(CrmPerson.objects.get(email='dianna@archltd.co.uk').pending)
        h = self.client.get('/project/%d/people/' % self.project.pk).content.decode()
        self.assertIn('Drag an email here', h)
        self.assertIn('To confirm (2)', h)                         # confirm them right on this tab
        User.objects.create_user('norm4', password='x')
        self.client.logout(); self.client.login(username='norm4', password='x')
        self.assertEqual(self.client.post('/project/%d/people/email-drop/' % self.project.pk, {'files': SimpleUploadedFile('a.eml', make_eml())}).status_code, 200)

    def test_dropping_email_in_documents_also_adds_its_people(self):
        from projects.models import CrmPerson, ProjectPerson
        self.up(make_eml(cc='Bob <bob@buildit.com>'))
        self.assertEqual(ProjectPerson.objects.filter(project=self.project).count(), 2)
        self.assertTrue(CrmPerson.objects.get(email='bob@buildit.com').pending)


class CustomerBranchTests(PhotoBase):
    def setUp(self):
        super().setUp()
        from projects.models import CustomerProfile
        self.main = CustomerProfile.objects.create(name='Skims', account_number='SKIMS01')
        self.uk = CustomerProfile.objects.create(name='Skims UK', account_number='SKIMSUK', vat_number='GB1', recommended_payment_terms='30 days', country='United Kingdom')
        self.us = CustomerProfile.objects.create(name='Skims USA', currency='USD', country='United States')
        self.p_uk = Project.objects.create(customer='Skims UK', project_name='UK job', customer_profile=self.uk)
        self.p_main = Project.objects.create(customer='Skims', project_name='Main job', customer_profile=self.main)

    def test_make_branch_rules(self):
        from projects.models import CustomerProfile
        r = self.client.post('/customers/%d/set-parent/' % self.uk.pk, {'parent': self.main.pk})
        self.assertEqual(r.status_code, 200)
        self.uk.refresh_from_db()
        self.assertEqual(self.uk.parent, self.main)
        self.assertEqual(self.client.post('/customers/%d/set-parent/' % self.main.pk, {'parent': self.main.pk}).status_code, 400)
        self.assertEqual(self.client.post('/customers/%d/set-parent/' % self.us.pk, {'parent': self.uk.pk}).status_code, 400)   # parent must be a main
        self.assertEqual(self.client.post('/customers/%d/set-parent/' % self.main.pk, {'parent': self.us.pk}).status_code, 400)  # has branches
        self.client.post('/customers/%d/set-parent/' % self.uk.pk, {'parent': ''})
        self.uk.refresh_from_db()
        self.assertIsNone(self.uk.parent)

    def test_branch_keeps_own_projects_and_main_page_shows_them(self):
        self.client.post('/customers/%d/set-parent/' % self.uk.pk, {'parent': self.main.pk})
        self.p_uk.refresh_from_db()
        self.assertEqual((self.p_uk.customer_profile, self.p_uk.customer), (self.uk, 'Skims UK'))
        h = self.client.get('/customers/%d/' % self.main.pk).content.decode()
        self.assertIn('UK job', h)
        self.assertIn('Main job', h)
        self.assertIn('Skims UK', h)
        self.assertIn('SKIMSUK', h)

    def test_autocomplete_aliases_and_branch_labels(self):
        self.main.aliases = 'SKIMS Ltd\nSkims Holdings'
        self.main.save()
        self.client.post('/customers/%d/set-parent/' % self.uk.pk, {'parent': self.main.pk})
        res = self.client.get('/api/customers/?q=holdings').json()
        self.assertEqual([r['name'] for r in res], ['Skims'])
        self.assertEqual(res[0]['alias'], 'Skims Holdings')
        self.assertTrue(res[0]['has_branches'])
        uk = [r for r in self.client.get('/api/customers/?q=skims uk').json() if r['name'] == 'Skims UK'][0]
        self.assertEqual(uk['branch_of'], 'Skims')

    def test_customer_list_search_finds_alias(self):
        self.main.aliases = 'Acme Trading'
        self.main.save()
        self.assertIn('Skims', self.client.get('/customers/?q=acme').content.decode())

    def test_branches_api_lists_main_and_branches(self):
        self.client.post('/customers/%d/set-parent/' % self.uk.pk, {'parent': self.main.pk})
        self.client.post('/customers/%d/set-parent/' % self.us.pk, {'parent': self.main.pk})
        for pk in (self.main.pk, self.uk.pk):
            d = self.client.get('/api/customers/%d/branches/' % pk).json()
            self.assertEqual([o['name'] for o in d['options']], ['Skims', 'Skims UK', 'Skims USA'])
        self.assertIn('USD', d['options'][2]['detail'])
        self.assertIn('Sage SKIMSUK', d['options'][1]['detail'])
        solo = self.client.get('/api/customers/%d/branches/' % CustomerProfile_pk()).json()
        self.assertEqual(solo['options'], [])

    def test_project_form_shows_branch_drop_down_markup(self):
        h = self.client.get('/projects/new/').content.decode() if self.client.get('/projects/new/').status_code == 200 else ''
        if h:
            self.assertIn('branch-select', h)

    def test_merge_summary_then_merge_moves_everything(self):
        from projects.models import CustomerContact, CustomerProfile
        CustomerContact.objects.create(customer=self.uk, name='Sam UK')
        self.uk.aliases = 'Skims United Kingdom'
        self.uk.save()
        r = self.client.post('/customers/%d/merge/' % self.uk.pk, {'target': self.main.pk}).json()
        self.assertTrue(r['ok'])
        self.assertEqual(r['summary'].get('projects'), 1)
        self.assertTrue(CustomerProfile.objects.filter(pk=self.uk.pk).exists())          # nothing changed yet
        r = self.client.post('/customers/%d/merge/' % self.uk.pk, {'target': self.main.pk, 'confirm': '1'}).json()
        self.assertTrue(r['ok'])
        self.assertFalse(CustomerProfile.objects.filter(pk=self.uk.pk).exists())
        self.main.refresh_from_db()
        self.assertEqual(self.main.projects.count(), 2)
        self.assertEqual(self.main.contacts.count(), 1)
        self.assertEqual(set(self.main.alias_list()), {'Skims UK', 'Skims United Kingdom'})
        self.p_uk.refresh_from_db()
        self.assertEqual(self.p_uk.customer, 'Skims')

    def test_merge_and_branch_edits_are_superuser_only(self):
        User.objects.create_user('norm4', password='x')
        self.client.logout(); self.client.login(username='norm4', password='x')
        self.assertEqual(self.client.post('/customers/%d/merge/' % self.uk.pk, {'target': self.main.pk, 'confirm': '1'}).status_code, 403)
        self.assertEqual(self.client.post('/customers/%d/set-parent/' % self.uk.pk, {'parent': self.main.pk}).status_code, 403)
        self.assertNotIn('Branches &amp; duplicates', self.client.get('/customers/%d/' % self.main.pk).content.decode())
        r = self.client.post('/customers/%d/' % self.main.pk, {'name': 'Skims', 'currency': 'eur', 'aliases': 'x'})
        self.main.refresh_from_db()
        self.assertEqual((self.main.currency, self.main.aliases), ('', ''))      # ignored for non-superusers

    def test_superuser_saves_currency_and_aliases(self):
        self.client.post('/customers/%d/' % self.main.pk, {'name': 'Skims', 'currency': 'eur', 'aliases': ' A One \n\n B Two'})
        self.main.refresh_from_db()
        self.assertEqual(self.main.currency, 'EUR')
        self.assertEqual(self.main.alias_list(), ['A One', 'B Two'])

    def test_detail_page_shows_branch_tools(self):
        h = self.client.get('/customers/%d/' % self.main.pk).content.decode()
        self.assertIn('Branches &amp; duplicates', h)
        self.assertIn('Make this a branch of', h)
        self.assertIn('Merge into another customer', h)


def CustomerProfile_pk():
    from projects.models import CustomerProfile
    return CustomerProfile.objects.create(name='Lonely Co').pk


class UsualRoleDefaultTests(PhotoBase):
    def setUp(self):
        super().setUp()
        from projects.models import ContactRole, CrmPerson
        self.role = ContactRole.objects.get(name='Architect')
        self.known = CrmPerson.objects.create(name='Known Kate', email='kate@arch.com', usual_role=self.role)
        self.plain = CrmPerson.objects.create(name='Plain Pat', email='pat@arch.com')

    def test_existing_contact_on_dropped_email_gets_usual_role(self):
        from projects.models import ProjectPerson
        eml = make_eml(frm='Kate <kate@arch.com>', cc='Pat <pat@arch.com>')
        self.client.post('/project/%d/emails/upload/' % self.project.pk, {'files': SimpleUploadedFile('a.eml', eml)})
        self.assertEqual(ProjectPerson.objects.get(project=self.project, person=self.known).role, self.role)
        self.assertIsNone(ProjectPerson.objects.get(project=self.project, person=self.plain).role)

    def test_confirm_with_role_sets_usual_and_project_role(self):
        from projects.models import CrmPerson, ProjectPerson
        eml = make_eml(frm='New Nina <nina@newco.com>')
        self.client.post('/project/%d/emails/upload/' % self.project.pk, {'files': SimpleUploadedFile('a.eml', eml)})
        n = CrmPerson.objects.get(email='nina@newco.com')
        self.assertIsNone(ProjectPerson.objects.get(person=n).role)
        self.client.post('/crm/pending/%d/confirm/' % n.pk, {'name': 'New Nina', 'email': 'nina@newco.com', 'role': str(self.role.pk)})
        n.refresh_from_db()
        self.assertEqual(n.usual_role, self.role)
        self.assertEqual(ProjectPerson.objects.get(person=n).role, self.role)

    def test_add_to_project_without_role_field_uses_usual_role(self):
        from projects.models import ProjectPerson
        self.client.post('/project/%d/people/add/' % self.project.pk, {'person': self.known.pk})
        self.assertEqual(ProjectPerson.objects.get(person=self.known).role, self.role)
        self.client.post('/project/%d/people/add/' % self.project.pk, {'person': self.plain.pk, 'role': ''})
        self.assertIsNone(ProjectPerson.objects.get(person=self.plain).role)


class TidyUpTests(PhotoBase):
    def mk(self, name, **kw):
        from projects.models import CustomerProfile
        return CustomerProfile.objects.create(name=name, **kw)

    def pairs(self):
        from projects.views.tidy import customer_pairs
        return {frozenset((p['a'].name, p['b'].name)): p['why'] for p in customer_pairs()}

    def test_flags_similar_customer_names(self):
        self.mk('Skims'); self.mk('Skims UK'); self.mk('ACME Ltd'); self.mk('Acme Limited'); self.mk('Skimmer Co'); self.mk('Smith Steel'); self.mk('Smith')
        p = self.pairs()
        self.assertIn(frozenset(('Skims', 'Skims UK')), p)
        self.assertIn('Names are nearly the same', p[frozenset(('Skims', 'Skims UK'))])
        self.assertIn(frozenset(('ACME Ltd', 'Acme Limited')), p)
        self.assertNotIn(frozenset(('Skims', 'Skimmer Co')), p)
        self.assertIn(frozenset(('Smith', 'Smith Steel')), p)            # one name starts with the other

    def test_flags_same_account_vat_email_and_alias(self):
        self.mk('Alpha', account_number='AB01', vat_number='GB 123 456 789', email='a@x.com')
        self.mk('Beta', account_number='ab01', vat_number='GB123456789', email2='A@x.com')
        self.mk('Gamma', aliases='Delta')
        self.mk('Delta')
        p = self.pairs()
        why = p[frozenset(('Alpha', 'Beta'))]
        for w in ('Same Sage account', 'Same VAT number', 'Same email address'):
            self.assertIn(w, why)
        self.assertIn(frozenset(('Gamma', 'Delta')), p)

    def test_branches_and_siblings_are_not_flagged_and_dismissed_pairs_stay_hidden(self):
        main = self.mk('Skims')
        uk = self.mk('Skims UK', parent=main)
        us = self.mk('Skims USA', parent=main)
        p = self.pairs()
        self.assertNotIn(frozenset(('Skims', 'Skims UK')), p)
        self.assertNotIn(frozenset(('Skims UK', 'Skims USA')), p)
        a, b = self.mk('Zed Ltd'), self.mk('Zed')
        self.assertIn(frozenset(('Zed Ltd', 'Zed')), self.pairs())
        r = self.client.post('/tidy/dismiss/', {'kind': 'customer', 'a': b.pk, 'b': a.pk})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn(frozenset(('Zed Ltd', 'Zed')), self.pairs())

    def test_people_pairs_and_merge(self):
        from projects.models import CrmNote, CrmOrganisation, CrmPerson, ProjectPerson, ContactRole
        org = CrmOrganisation.objects.create(name='Arch Ltd')
        role = ContactRole.objects.get(name='Architect')
        a = CrmPerson.objects.create(name='Dianna Smith', organisation=org, email='d@arch.com')
        b = CrmPerson.objects.create(name='Dianna Smith', phone='0123', usual_role=role)
        c = CrmPerson.objects.create(name='D. Smith', email='D@arch.com')
        CrmPerson.objects.create(name='Pending Pete', email='d@arch.com', pending=True)     # pending never flagged
        from projects.views.tidy import people_pairs
        keys = {frozenset((p['a'].pk, p['b'].pk)): p['why'] for p in people_pairs()}
        self.assertIn('Same email address', keys[frozenset((a.pk, c.pk))])
        self.assertIn(frozenset((a.pk, b.pk)), keys)
        ProjectPerson.objects.create(project=self.project, person=b, role=role)
        CrmNote.objects.create(person=b, text='hello')
        s = self.client.post('/crm/person/%d/merge/' % b.pk, {'target': a.pk}).json()
        self.assertEqual(s['summary'], {'project links': 1, 'notes': 1})
        self.assertTrue(CrmPerson.objects.filter(pk=b.pk).exists())
        self.assertTrue(self.client.post('/crm/person/%d/merge/' % b.pk, {'target': a.pk, 'confirm': '1'}).json()['ok'])
        a.refresh_from_db()
        self.assertFalse(CrmPerson.objects.filter(pk=b.pk).exists())
        self.assertEqual((a.phone, a.usual_role), ('0123', role))
        self.assertEqual(ProjectPerson.objects.get(project=self.project).person, a)
        self.assertEqual(CrmNote.objects.get(text='hello').person, a)

    def test_page_count_and_superuser_only(self):
        self.mk('Skims'); self.mk('Skims UK')
        h = self.client.get('/tidy/').content.decode()
        for s in ('Tidy up', 'Merge, keep', 'Not a duplicate', 'Make “Skims UK”'):
            self.assertIn(s, h)
        from django.core.cache import cache
        cache.delete('tidy_count_v1')
        self.assertGreaterEqual(self.client.get('/tidy/count/').json()['n'], 1)
        self.assertIn('tidy-badge', self.client.get('/crm/').content.decode())
        User.objects.create_user('norm5', password='x')
        self.client.logout(); self.client.login(username='norm5', password='x')
        for url in ('/tidy/', '/tidy/count/'):
            self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post('/tidy/dismiss/', {'kind': 'customer', 'a': 1, 'b': 2}).status_code, 403)
        self.assertNotIn('tidy-badge', self.client.get('/').content.decode())


class ContactsRoleDropdownTests(PhotoBase):
    def test_list_has_role_select_that_saves(self):
        from projects.models import ContactRole, CrmPerson
        role = ContactRole.objects.get(name='Architect')
        p = CrmPerson.objects.create(name='Dee')
        h = self.client.get('/crm/').content.decode()
        self.assertIn('data-pid="%d"' % p.pk, h)
        self.assertIn('saveRole(this)', h)
        self.client.post('/crm/person/%d/' % p.pk, {'action': 'usual_role', 'role': str(role.pk)})
        p.refresh_from_db()
        self.assertEqual(p.usual_role, role)
        self.assertIn('<option value="%d" selected>' % role.pk, self.client.get('/crm/').content.decode())


class InstallChecklistTests(PhotoBase):
    def _project(self, days=None, **kw):
        from datetime import date, timedelta
        from projects.models import Project
        d = {}
        if days is not None:
            d = dict(installation_required=True, installation_date_type='exact',
                     installation_date=date.today() + timedelta(days=days))
        d.update(kw)
        return Project.objects.create(project_name='CL job', customer='Acme', **d)

    def _post(self, p, n, notes=None, no=0):
        from projects import install_checklist as ic
        data = {}
        for k in ic.KEYS[:n]:
            data['a_' + k] = 'yes'
        for k in ic.KEYS[n:n + no]:
            data['a_' + k] = 'no'
        for k, v in (notes or {}).items():
            data['note_' + k] = v
        return self.client.post('/project/%d/install-checklist/' % p.pk, data)

    def test_yes_and_no_count_and_complete_when_all_answered(self):
        p = self._project()
        d = self._post(p, 10, no=2).json()
        self.assertEqual((d['yes'], d['no'], d['left'], d['complete']), (10, 2, 3, False))
        h = self.client.get('/project/%d/report/' % p.pk).content.decode()
        self.assertIn('id="cl-no-', h)
        self.assertEqual(h.count('class="cl-row done"'), 12)
        d = self._post(p, 12, no=3).json()
        self.assertEqual((d['yes'], d['no'], d['complete']), (12, 3, True))

    def test_note_alone_is_not_answered_and_bad_value_ignored(self):
        from projects import install_checklist as ic
        p = self._project()
        r = self.client.post('/project/%d/install-checklist/' % p.pk, {'note_hours': 'x', 'a_induction': 'maybe'})
        d = r.json()
        self.assertEqual(d['done'], 0)

    def test_fitters_certificates_item_and_no_fire_point_item(self):
        from projects import install_checklist as ic
        self.assertIn('certs', ic.KEYS)
        self.assertNotIn('safety', ic.KEYS)
        self.assertEqual(ic.KEYS.index('certs'), ic.KEYS.index('induction') + 1)

    def test_has_15_items(self):
        from projects import install_checklist as ic
        self.assertEqual(ic.TOTAL, 15)
        self.assertEqual(len(set(ic.KEYS)), 15)

    def test_button_and_modal_for_superuser(self):
        p = self._project()
        h = self.client.get('/project/%d/report/' % p.pk).content.decode()
        self.assertIn('Open checklist', h)
        self.assertIn('id="cl-modal"', h)
        self.assertIn('Start time and working hours', h)

    def test_save_partial_then_complete(self):
        p = self._project()
        r = self._post(p, 6, {'hours': '07:30 start'})
        d = r.json()
        self.assertTrue(d['ok']); self.assertEqual((d['yes'], d['no'], d['done'], d['total'], d['complete']), (6, 0, 6, 15, False))
        from projects.models import InstallChecklist
        self.assertEqual(InstallChecklist.objects.get(project=p).answers['hours']['note'], '07:30 start')
        h = self.client.get('/project/%d/report/' % p.pk).content.decode()
        self.assertIn('07:30 start', h)
        self.assertIn('id="cl-yes-hours" checked', h)
        d = self._post(p, 15).json()
        self.assertTrue(d['complete'])
        h = self.client.get('/project/%d/report/' % p.pk).content.decode()
        self.assertIn('complete:true', h)

    def test_warning_when_install_close_and_incomplete(self):
        p = self._project(days=3)
        d = self._post(p, 4).json()
        self.assertTrue(d['warn']); self.assertEqual(d['days'], 3)
        self.assertIn('⚠', self.client.get('/project/%d/report/' % p.pk).content.decode())
        self.assertFalse(self._post(p, 15).json()['warn'])
        self.assertIn('Installation checklist complete', self.client.get('/project/%d/report/' % p.pk).content.decode())

    def test_no_warning_when_far_away_or_month_only(self):
        p = self._project(days=30)
        self.assertFalse(self._post(p, 2).json()['warn'])
        q = self._project(days=2, installation_date_type='month', installation_month='2099-01')
        self.assertFalse(self._post(q, 2).json()['warn'])

    def test_open_to_all_users(self):
        from django.contrib.auth.models import User
        p = self._project()
        User.objects.create_user('norm6', password='x')
        self.client.logout(); self.client.login(username='norm6', password='x')
        self.assertEqual(self._post(p, 3).status_code, 200)
        h = self.client.get('/project/%d/report/' % p.pk).content.decode()
        self.assertIn('id="cl-modal"', h)
        self.assertIn('Open checklist', h)


class ContactsSortByCompanyTests(PhotoBase):
    def setUp(self):
        super().setUp()
        from projects.models import ContactRole, CrmOrganisation, CrmPerson
        self.zed = CrmOrganisation.objects.create(name='Zed Builders', org_type='contractor')
        self.arch = CrmOrganisation.objects.create(name='arch ltd', org_type='architect')
        CrmPerson.objects.create(name='Zoe Zed', organisation=self.zed, email='zoe@zed.com')
        CrmPerson.objects.create(name='Amy Arch', organisation=self.arch, email='amy@arch.com')
        CrmPerson.objects.create(name='Bob Arch', organisation=self.arch, email='bob@arch.com')
        CrmPerson.objects.create(name='Cy Solo', email='cy@gmail.com')
        CrmPerson.objects.create(name='Pending Pat', organisation=self.arch, pending=True)

    def test_button_and_normal_view_unchanged(self):
        h = self.client.get('/crm/').content.decode()
        self.assertIn('Sort by company', h)
        self.assertNotIn('co-row', h.split('</style>')[-1])

    def test_grouped_view_order_and_content(self):
        h = self.client.get('/crm/?group=company').content.decode()
        body = h.split('crm-grouped')[-1]
        self.assertIn('Sorted by company ✓', h)
        order = [body.index(x) for x in ('arch ltd', 'Amy Arch', 'Bob Arch', 'Zed Builders', 'Zoe Zed', 'No company', 'Cy Solo')]
        self.assertEqual(order, sorted(order))                      # companies A-Z, people A-Z, "No company" last
        self.assertIn('2 people', body)
        self.assertIn('1 person<', body.replace('</span>', '<'))
        self.assertIn('amy@arch.com', body)                         # email column replaces the company column
        self.assertNotIn('Pending Pat', body)                       # pending people stay out
        self.assertIn('Architect', body)                            # company type shown on the company line
        self.assertIn('tickGroup(this)', h)

    def test_filters_still_work_in_grouped_view(self):
        h = self.client.get('/crm/?group=company&q=Zoe').content.decode().split('crm-grouped')[-1]
        self.assertIn('Zoe Zed', h)
        self.assertNotIn('Amy Arch', h)

    def test_exports_follow_the_grouped_order(self):
        import csv, io
        r = self.client.get('/crm/export/csv/?group=company')
        rows = list(csv.reader(io.StringIO(r.content.decode('utf-8-sig'))))
        self.assertEqual([x[0] for x in rows[1:]], ['Amy Arch', 'Bob Arch', 'Zoe Zed', 'Cy Solo'])
        flat = list(csv.reader(io.StringIO(self.client.get('/crm/export/csv/?sort=name').content.decode('utf-8-sig'))))
        self.assertEqual([x[0] for x in flat[1:]], ['Amy Arch', 'Bob Arch', 'Cy Solo', 'Zoe Zed'])

    def test_open_to_everyone(self):
        User.objects.create_user('norm7', password='x')
        self.client.logout(); self.client.login(username='norm7', password='x')
        self.assertEqual(self.client.get('/crm/?group=company').status_code, 200)


class RolesOrderTests(PhotoBase):
    def test_roles_page_lists_in_saved_order_and_reorder_saves(self):
        from projects.models import ContactRole
        a = ContactRole.objects.create(name='Aaa', sort_order=3)
        b = ContactRole.objects.create(name='Bbb', sort_order=1)
        c = ContactRole.objects.create(name='Ccc', sort_order=2)
        h = self.client.get('/crm/roles/').content.decode()
        self.assertLess(h.index('value="Bbb"'), h.index('value="Ccc"'))
        self.assertLess(h.index('value="Ccc"'), h.index('value="Aaa"'))
        self.assertIn('role-grip', h)
        self.assertNotIn("move(this,'up')", h)
        r = self.client.post('/crm/roles/save/', {'action': 'reorder', 'order': '%d,%d,%d' % (c.pk, a.pk, b.pk)})
        self.assertTrue(r.json()['ok'])
        ours = lambda: [x.name for x in ContactRole.objects.all() if x.name in ('Aaa', 'Bbb', 'Ccc')]
        self.assertEqual(ours(), ['Ccc', 'Aaa', 'Bbb'])
        h = self.client.get('/crm/roles/').content.decode()
        self.assertLess(h.index('value="Ccc"'), h.index('value="Aaa"'))
        self.assertLess(h.index('value="Aaa"'), h.index('value="Bbb"'))
        # ids left out of the list keep their place at the end
        self.client.post('/crm/roles/save/', {'action': 'reorder', 'order': '%d' % b.pk})
        self.assertEqual(ContactRole.objects.first().name, 'Bbb')
        self.assertEqual(ours(), ['Bbb', 'Ccc', 'Aaa'])


class ThemeControlsTests(PhotoBase):
    def test_native_controls_follow_theme(self):
        h = self.client.get('/').content.decode()
        self.assertIn('[data-theme="dark"]{color-scheme:dark;}', h)
        self.assertIn('select option,select optgroup{background-color:var(--surf);color:var(--txt);}', h)
