import hashlib
import os
import tempfile
from io import StringIO

from django.core.management import call_command
from django.test import override_settings

from projects.models import ProjectDocument, SurveyPhoto
from .test_costing import Base


class FileStoreTests(Base):
    def make_doc(self, data=b'hello world' * 100):
        return ProjectDocument.objects.create(project=self.project, file_data=data, file_mime='text/plain',
                                              file_original_name='a.txt', name='a', uploaded_by=self.user)

    def test_default_keeps_bytes_in_database(self):
        with override_settings(FILE_STORE_ROOT=''):
            d = self.make_doc()
            raw = ProjectDocument.objects.filter(pk=d.pk).values_list('file_data', flat=True).first()
            self.assertTrue(bytes(raw))
            self.assertEqual(ProjectDocument.objects.get(pk=d.pk).file_data_path, '')

    def test_saves_to_disk_when_enabled(self):
        with tempfile.TemporaryDirectory() as root, override_settings(FILE_STORE_ROOT=root):
            d = self.make_doc(b'abc' * 1000)
            raw = ProjectDocument.objects.filter(pk=d.pk).values_list('file_data', flat=True).first()
            self.assertFalse(raw)                                  # database column is empty
            fresh = ProjectDocument.objects.get(pk=d.pk)
            self.assertTrue(os.path.exists(os.path.join(root, fresh.file_data_path)))
            self.assertEqual(bytes(fresh.file_data), b'abc' * 1000)
            # deferred loading works too
            lazy = ProjectDocument.objects.defer('file_data').get(pk=d.pk)
            self.assertEqual(bytes(lazy.file_data), b'abc' * 1000)

    def test_resave_without_touching_file_keeps_it(self):
        with tempfile.TemporaryDirectory() as root, override_settings(FILE_STORE_ROOT=root):
            d = self.make_doc(b'xyz')
            o = ProjectDocument.objects.get(pk=d.pk)
            o.notes = 'changed'
            o.save()
            self.assertEqual(bytes(ProjectDocument.objects.get(pk=d.pk).file_data), b'xyz')

    def test_upload_and_download_through_the_site(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        with tempfile.TemporaryDirectory() as root, override_settings(FILE_STORE_ROOT=root):
            f = SimpleUploadedFile('plan.pdf', b'%PDF-1.4 hello', content_type='application/pdf')
            r = self.client.post(f'/project/{self.project.pk}/documents/', {'file': f, 'doc_type': 'drawing'})
            self.assertEqual(r.status_code, 200)
            doc = ProjectDocument.objects.get()
            self.assertTrue(doc.file_data_path)
            r = self.client.get(f'/document/{doc.pk}/download/')
            self.assertEqual(r.status_code, 200)
            self.assertEqual(b''.join(r.streaming_content) if r.streaming else r.content, b'%PDF-1.4 hello')

    def test_move_command_two_steps(self):
        with tempfile.TemporaryDirectory() as root:
            with override_settings(FILE_STORE_ROOT=''):
                d = self.make_doc(b'move me' * 500)
            with override_settings(FILE_STORE_ROOT=root):
                out = StringIO()
                call_command('move_files_to_disk', '--dry-run', stdout=out)
                self.assertEqual(ProjectDocument.objects.get(pk=d.pk).file_data_path, '')
                call_command('move_files_to_disk', stdout=out)
                o = ProjectDocument.objects.get(pk=d.pk)
                self.assertTrue(o.file_data_path)
                raw = ProjectDocument.objects.filter(pk=d.pk).values_list('file_data', flat=True).first()
                self.assertTrue(raw)                               # step 1 keeps the database copy
                call_command('move_files_to_disk', '--clear-db', stdout=out)
                raw = ProjectDocument.objects.filter(pk=d.pk).values_list('file_data', flat=True).first()
                self.assertFalse(raw)
                self.assertEqual(bytes(ProjectDocument.objects.get(pk=d.pk).file_data), b'move me' * 500)

    def test_clear_refuses_when_file_missing_or_changed(self):
        with tempfile.TemporaryDirectory() as root:
            with override_settings(FILE_STORE_ROOT=''):
                d = self.make_doc(b'precious' * 100)
            with override_settings(FILE_STORE_ROOT=root):
                call_command('move_files_to_disk', stdout=StringIO())
                o = ProjectDocument.objects.get(pk=d.pk)
                with open(os.path.join(root, o.file_data_path), 'wb') as fh:
                    fh.write(b'corrupt')
                call_command('move_files_to_disk', '--clear-db', stdout=StringIO(), stderr=StringIO())
                raw = ProjectDocument.objects.filter(pk=d.pk).values_list('file_data', flat=True).first()
                self.assertTrue(raw)                               # database copy kept

    def test_path_traversal_is_ignored(self):
        from projects.fields import abs_path
        with tempfile.TemporaryDirectory() as root, override_settings(FILE_STORE_ROOT=root):
            self.assertIsNone(abs_path('../../etc/passwd'))
