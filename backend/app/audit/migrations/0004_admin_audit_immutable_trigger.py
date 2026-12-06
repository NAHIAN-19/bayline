from django.db import migrations

# ADR-012 again, for the administrative log: no application path, shell session or stray SQL statement rewrites it.
CREATE = """
CREATE FUNCTION audit_adminauditentry_block_change() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'audit_adminauditentry rows are immutable (% blocked)', TG_OP USING ERRCODE = 'integrity_constraint_violation';
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER audit_adminauditentry_immutable
BEFORE UPDATE OR DELETE ON audit_adminauditentry
FOR EACH ROW EXECUTE FUNCTION audit_adminauditentry_block_change();
"""

DROP = """
DROP TRIGGER IF EXISTS audit_adminauditentry_immutable ON audit_adminauditentry;
DROP FUNCTION IF EXISTS audit_adminauditentry_block_change();
"""


class Migration(migrations.Migration):
    dependencies = [("audit", "0003_admin_audit")]
    operations = [migrations.RunSQL(CREATE, reverse_sql=DROP)]
