from django.db import migrations

# From "categories for photos.xlsx": type -> the choices that are available for it.
TYPES = ['Trimline', 'Longspan', 'Pallet racking', 'Other']
OPTIONS = {
    'colour': [
        ('Blue', ['Trimline', 'Longspan']),
        ('White', ['Trimline']),
        ('Galvanised', ['Longspan']),
        ('Other', ['Trimline', 'Pallet racking', 'Other']),
    ],
    'decking': [
        ('Chipboard', ['Trimline', 'Longspan', 'Pallet racking']),
        ('White MFC', ['Trimline', 'Longspan']),
        ('Metal decks', ['Trimline', 'Longspan']),
        ('Mesh decks', ['Trimline', 'Longspan']),
        ('Timber decks', ['Pallet racking']),
        ('Other', ['Other']),
    ],
    'operation': [
        ('Static', ['Trimline', 'Longspan', 'Pallet racking']),
        ('Mobile', ['Trimline', 'Longspan']),
        ('Trolley', ['Trimline', 'Longspan']),
        ('Other', ['Other']),
    ],
    'application': [
        ('Shoe boxes', ['Trimline', 'Longspan', 'Pallet racking']),
        ('Hanging', ['Trimline', 'Longspan']),
        ('Boxes', ['Trimline', 'Longspan', 'Pallet racking']),
        ('Accessories', ['Trimline', 'Longspan']),
        ('Pigeon holes', ['Trimline']),
        ('Pallets', ['Pallet racking']),
        ('Other', ['Other']),
    ],
}


def seed(apps, schema_editor):
    PhotoCategory = apps.get_model('projects', 'PhotoCategory')
    if PhotoCategory.objects.exists():
        return                      # never overwrite choices someone has already edited
    types = {}
    for i, name in enumerate(TYPES):
        types[name] = PhotoCategory.objects.create(dimension='type', name=name, sort_order=i)
    for dim, rows in OPTIONS.items():
        for i, (name, for_types) in enumerate(rows):
            opt = PhotoCategory.objects.create(dimension=dim, name=name, sort_order=i)
            opt.types.set([types[t] for t in for_types])


class Migration(migrations.Migration):
    dependencies = [('projects', '0127_photo_categories_bulk')]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
