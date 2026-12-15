from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("billing", "0006_immutable_published_catalog")]
    operations = [
        migrations.CreateModel(
            name="BillingDelivery",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("event_id", models.CharField(max_length=46, unique=True)),
                ("digest", models.CharField(max_length=64)),
                ("payload", models.JSONField()),
                ("status", models.CharField(default="pending", max_length=16)),
                ("attempts", models.PositiveSmallIntegerField(default=0)),
                ("available_at", models.DateTimeField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"indexes": [models.Index(fields=["status", "available_at"], name="billing_delivery_ready")]},
        ),
    ]
