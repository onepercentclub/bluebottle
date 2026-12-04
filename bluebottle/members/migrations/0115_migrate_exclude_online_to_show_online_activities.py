from django.db import migrations


def forwards(apps, schema_editor):
    Member = apps.get_model('members', 'Member')
    Member.objects.filter(exclude_online=True).update(show_online_activities='online')


def backwards(apps, schema_editor):
    Member = apps.get_model('members', 'Member')
    Member.objects.filter(show_online_activities='online').update(exclude_online=True)


class Migration(migrations.Migration):

    dependencies = [
        ('members', '0114_member_show_online_activities_alter_member_gender_and_more'),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
