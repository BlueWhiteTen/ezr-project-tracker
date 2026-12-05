"""File storage that can live on disk instead of inside the database.

StoredBinaryField behaves exactly like BinaryField for the rest of the code (you read and
assign bytes), but when settings.FILE_STORE_ROOT is set, saving writes the bytes to a file under
that folder and stores only the file's path in a companion column (<name>_path).
When FILE_STORE_ROOT is empty it behaves as a plain BinaryField, so nothing changes until
the server is switched on.

Reading: if the database still holds the bytes they are used; otherwise the file on disk is read.
"""
import logging
import os
import uuid

from django.conf import settings
from django.db import models
from django.db.models.query_utils import DeferredAttribute

logger = logging.getLogger('projects')


def store_root():
    return getattr(settings, 'FILE_STORE_ROOT', '') or ''


def abs_path(rel):
    root = store_root()
    if not root or not rel:
        return None
    full = os.path.normpath(os.path.join(root, rel))
    if not full.startswith(os.path.normpath(root)):
        return None          # never read outside the store folder
    return full


class StoredBinaryDescriptor(DeferredAttribute):
    # A data descriptor (it has __set__) so that __get__ runs even when the value is in __dict__.
    def __set__(self, instance, value):
        instance.__dict__[self.field.attname] = value
        instance.__dict__.pop('_disk_' + self.field.attname, None)

    def __get__(self, instance, cls=None):
        if instance is None:
            return self
        name = self.field.attname
        value = super().__get__(instance, cls)       # loads from the DB if deferred
        if value:                                      # bytes still held in the database
            return value
        cache = instance.__dict__.get('_disk_' + name)
        if cache is not None:
            return cache
        rel = getattr(instance, self.field.path_attname, '')
        full = abs_path(rel)
        if not full:
            return value
        try:
            with open(full, 'rb') as fh:
                data = fh.read()
        except OSError:
            logger.error('Stored file missing on disk: %s (%s pk=%s)', rel, cls and cls.__name__, instance.pk)
            return value
        instance.__dict__['_disk_' + name] = data
        return data


class StoredBinaryField(models.BinaryField):
    descriptor_class = StoredBinaryDescriptor

    def contribute_to_class(self, cls, name, private_only=False):
        super().contribute_to_class(cls, name, private_only=private_only)
        self.path_attname = name + '_path'
        if not cls._meta.abstract:
            cls.add_to_class(self.path_attname, models.CharField(max_length=300, blank=True, default=''))

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        return name, 'django.db.models.BinaryField', args, kwargs   # same column type as before

    def pre_save(self, model_instance, add):
        value = model_instance.__dict__.get(self.attname)
        if not value or not store_root():
            return value
        data = bytes(value)
        rel = model_instance.__dict__.get(self.path_attname) or ''
        full = abs_path(rel) if rel else None
        if not full:
            rel = os.path.join(
                model_instance._meta.model_name, self.name,
                uuid.uuid4().hex[:2], uuid.uuid4().hex + '.bin')
            full = abs_path(rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        tmp = full + '.tmp'
        with open(tmp, 'wb') as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, full)
        setattr(model_instance, self.path_attname, rel)
        model_instance.__dict__['_disk_' + self.attname] = data
        return None          # the database column stays empty
