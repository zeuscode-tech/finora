from django.db import models
from django.db.models import Q

class Currency(models.Model):
    code = models.CharField(max_length=3, primary_key=True)
    name = models.CharField(max_length=80)
    minor_units = models.SmallIntegerField(default=2)
    enabled = models.BooleanField(default=True)
    class Meta:
        constraints = [models.CheckConstraint(condition=Q(minor_units__gte=0) & Q(minor_units__lte=4), name="currency_precision_range")]

from .valuation_models import ExchangeRate, ExchangeRateSnapshot
