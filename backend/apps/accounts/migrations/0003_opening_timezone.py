from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0002_tenant_integrity")]
    operations = [
        migrations.AddField(
            model_name="financialaccount",
            name="opening_timezone",
            field=models.CharField(max_length=64, default="UTC", editable=False),
        ),
        migrations.RunSQL(
            """
        UPDATE accounts_financialaccount a SET opening_timezone=o.timezone FROM organizations_organization o WHERE a.organization_id=o.id;
        CREATE FUNCTION fin52_open_zone() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP='INSERT' THEN SELECT timezone INTO STRICT NEW.opening_timezone FROM organizations_organization WHERE id=NEW.organization_id;
          ELSIF NEW.opening_timezone<>OLD.opening_timezone THEN RAISE EXCEPTION 'opening timezone is immutable' USING ERRCODE='23514'; END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER account_open_zone BEFORE INSERT OR UPDATE OF opening_timezone ON accounts_financialaccount FOR EACH ROW EXECUTE FUNCTION fin52_open_zone();
        """,
            "DROP TRIGGER account_open_zone ON accounts_financialaccount; DROP FUNCTION fin52_open_zone();",
        ),
    ]
