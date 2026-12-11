from django.db import models

class Plan(models.Model):
    code = models.CharField(max_length=32)
    version = models.PositiveIntegerField(default=1)
    limits = models.JSONField(default=dict)
    active = models.BooleanField(default=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=["code", "version"], name="unique_plan_version")]

class Subscription(models.Model):
    organization = models.OneToOneField("organizations.Organization", on_delete=models.PROTECT)
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT)
    status = models.CharField(max_length=16, default="trial")
    trial_ends_at = models.DateTimeField(null=True)
