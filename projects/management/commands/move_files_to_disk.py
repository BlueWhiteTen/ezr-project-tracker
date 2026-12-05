"""Move uploaded photos/documents out of the database into files on disk.

Step 1 (safe, repeatable):   python manage.py move_files_to_disk
    Copies every file stored in the database to FILE_STORE_ROOT, re-reads it to check it is
    identical, and records its path. The database copy is left in place.
Step 2 (after checking the site):   python manage.py move_files_to_disk --clear-db
    Empties the database copy of every file that is safely on disk (verified byte for byte
    by size and checksum). The nightly database dump then becomes small.
Use --dry-run with either step to see what would happen without changing anything.
"""
import hashlib
import os
import uuid

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.apps import apps

from projects.fields import StoredBinaryField, abs_path


def stored_fields():
    for model in apps.get_app_config('projects').get_models():
        for f in model._meta.get_fields():
            if isinstance(f, StoredBinaryField):
                yield model, f


class Command(BaseCommand):
    help = 'Move photos and documents from the database to files on disk.'

    def add_arguments(self, parser):
        parser.add_argument('--clear-db', action='store_true', help='Empty the database copy of files already verified on disk.')
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **opts):
        if not getattr(settings, 'FILE_STORE_ROOT', ''):
            raise CommandError('FILE_STORE_ROOT is not set. Add it to /var/www/ezr/.env first.')
        os.makedirs(settings.FILE_STORE_ROOT, exist_ok=True)
        dry = opts['dry_run']
        totals = {'copied': 0, 'skipped': 0, 'cleared': 0, 'problems': 0, 'bytes': 0}
        for model, f in stored_fields():
            name, pname = f.attname, f.path_attname
            qs = model.objects.all().order_by('pk')
            pks = list(qs.values_list('pk', flat=True))
            label = f'{model.__name__}.{name}'
            n_here = 0
            for pk in pks:
                row = model.objects.filter(pk=pk).values(name, pname).first()
                if row is None:
                    continue
                blob, rel = row[name], row[pname]
                if opts['clear_db']:
                    if not blob:
                        continue
                    full = abs_path(rel) if rel else None
                    if not full or not os.path.exists(full):
                        totals['problems'] += 1
                        self.stderr.write(f'  NOT cleared (no file on disk): {label} pk={pk}')
                        continue
                    data = bytes(blob)
                    with open(full, 'rb') as fh:
                        disk = fh.read()
                    if len(disk) != len(data) or hashlib.sha256(disk).digest() != hashlib.sha256(data).digest():
                        totals['problems'] += 1
                        self.stderr.write(f'  NOT cleared (file differs): {label} pk={pk}')
                        continue
                    if not dry:
                        model.objects.filter(pk=pk).update(**{name: None})
                    totals['cleared'] += 1
                    n_here += 1
                else:
                    if not blob:
                        totals['skipped'] += 1
                        continue
                    data = bytes(blob)
                    if not rel:
                        rel = os.path.join(model._meta.model_name, f.name, f'{pk % 256:02x}', f'{pk}-{uuid.uuid4().hex[:8]}.bin')
                    full = abs_path(rel)
                    if dry:
                        totals['copied'] += 1; totals['bytes'] += len(data); n_here += 1
                        continue
                    os.makedirs(os.path.dirname(full), exist_ok=True)
                    tmp = full + '.tmp'
                    with open(tmp, 'wb') as fh:
                        fh.write(data); fh.flush(); os.fsync(fh.fileno())
                    with open(tmp, 'rb') as fh:
                        ok = hashlib.sha256(fh.read()).digest() == hashlib.sha256(data).digest()
                    if not ok:
                        os.remove(tmp)
                        totals['problems'] += 1
                        self.stderr.write(f'  verify failed: {label} pk={pk}')
                        continue
                    os.replace(tmp, full)
                    model.objects.filter(pk=pk).update(**{pname: rel})
                    totals['copied'] += 1; totals['bytes'] += len(data); n_here += 1
            if n_here:
                self.stdout.write(f'{label}: {n_here}')
        mb = totals['bytes'] / 1048576
        self.stdout.write(self.style.SUCCESS(
            f"{'DRY RUN - ' if dry else ''}copied {totals['copied']} ({mb:.0f} MB), cleared {totals['cleared']}, "
            f"already done/empty {totals['skipped']}, problems {totals['problems']}"))
