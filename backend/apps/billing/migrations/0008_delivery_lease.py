from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("billing", "0007_billing_delivery")]
    operations = [
        migrations.AddField(
            model_name="billingdelivery", name="lease_token",
            field=models.UUIDField(editable=False, null=True),
        ),
        migrations.AddField(
            model_name="billingdelivery", name="lease_until",
            field=models.DateTimeField(null=True),
        ),
    ]
