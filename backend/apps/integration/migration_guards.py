def refuse_populated_reverse(apps, schema_editor):
    """Run before any stage-07 rollback operation, even on a dependent leaf."""
    with schema_editor.connection.cursor() as cur:
        tables=[t for t in schema_editor.connection.introspection.table_names(cur) if t.startswith("integration_")]
        for table in tables:
            cur.execute("SELECT EXISTS(SELECT 1 FROM %s LIMIT 1)" % schema_editor.quote_name(table))
            if cur.fetchone()[0]:
                raise RuntimeError("Refusing downgrade: retained banking history exists.")
